// Sends queued captures. Only the signed-in user's captures on this server are ever touched.
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";
import { getOne, listFor, onPing, remove, removeAllFor, unreachable, update, withLock, type Acct, type Queued } from "./offlineQueue";
import { named } from "./util";

const DAY = 86400000, STALE = 90 * DAY; // the server keeps idempotency keys for 90 days
const backoff = (n: number) => Math.min(5000 * 2 ** n, 30 * 60000);

export const captureHeaders = (key: string, a: Acct | null): Record<string, string> => ({
  "Idempotency-Key": key, ...(a ? { "X-Elestash-User-Id": String(a.id), ...(a.server_instance_id ? { "X-Elestash-Instance-Id": a.server_instance_id } : {}) } : {}),
});

export function toForm(c: { body: string; localOnly: boolean; checklist: boolean; expiresAt: string | null; photos: Queued["photos"] }) {
  const fd = new FormData();
  if (c.body) fd.set("text", c.body);
  if (c.checklist && !c.photos.length) fd.set("kind", "checklist");
  if (c.localOnly) fd.set("local_only", "true");
  if (c.expiresAt) fd.set("expires_at", c.expiresAt);
  fd.set("source", "web");
  for (const p of c.photos) fd.append("file", named(new File([p.blob], p.name, { type: p.type }), "upload"));
  return fd;
}

const notSent = (c: Queued, reason: NonNullable<Queued["reason"]>, error: string) => update(c.id, { status: "not_sent", reason, error });

/** One pass. `force` ignores backoff (Retry now). Returns "paused" on 401 and "offline" when the server is unreachable. */
export async function syncQueue(a: Acct, force = false): Promise<"done" | "paused" | "offline" | "unsupported"> {
  if (!a.offline_capture) return "unsupported"; // an older server would ignore Idempotency-Key and could duplicate
  const r = await withLock("elestash-offline-sync", async () => {
    for (const c0 of await listFor(a)) {
      const c = await getOne(c0.id); // another tab may have sent or deleted it
      if (!c || c.status !== "waiting" || (!force && c.nextAttemptAt > Date.now())) continue;
      if (Date.now() - Date.parse(c.capturedAt) > STALE) { await notSent(c, "stale", "Saved more than 90 days ago, so it is not sent automatically."); continue; }
      if (c.expiresAt && Date.parse(c.expiresAt) <= Date.now()) { await notSent(c, "expired", "Its expiration passed while it was waiting."); continue; }
      try {
        await api.capture(toForm(c), captureHeaders(c.captureKey, a));
        await remove(c.id); // only now that the server confirmed (201, or 200 replay)
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return "paused" as const;
        if (e instanceof ApiError && e.status === 409) { await notSent(c, /different Elestash/.test(e.message) ? "mismatch" : "rejected", e.message); continue; }
        if (e instanceof ApiError && ![408, 425, 429].includes(e.status) && e.status < 500) { await notSent(c, "rejected", e.message || "The server did not accept this capture."); continue; }
        await update(c.id, (x) => ({ attempts: x.attempts + 1, nextAttemptAt: Date.now() + backoff(x.attempts) }));
        if (unreachable(e)) return "offline" as const; // no point trying the rest
      }
    }
    return "done" as const;
  });
  return r ?? "done";
}

/** Waiting captures for `a`, with the retry triggers: open, foreground, online, backoff timer, and other tabs' changes. */
export function useQueue(a: Acct | null) {
  const [items, setItems] = useState<Queued[]>([]), [busy, setBusy] = useState(false);
  const uid = a?.id, sid = a?.server_instance_id;
  const refresh = useCallback(() => { (a ? listFor(a) : Promise.resolve([])).then(setItems, () => setItems([])); }, [uid, sid]);
  const retry = useCallback(async (force = false) => {
    if (!a) return;
    setBusy(true);
    try { await syncQueue(a, force); } catch { /* IndexedDB trouble: leave the queue as is */ }
    setBusy(false); refresh();
  }, [uid, sid, a?.offline_capture, refresh]);
  useEffect(() => {
    refresh(); retry();
    const vis = () => { if (!document.hidden) retry(); }, on = () => retry();
    document.addEventListener("visibilitychange", vis); window.addEventListener("online", on);
    const t = setInterval(() => { if (!document.hidden) retry(); }, 20000); // sends what is due per its own backoff
    const off = onPing((p) => p === "count" && refresh());
    return () => { document.removeEventListener("visibilitychange", vis); window.removeEventListener("online", on); clearInterval(t); off(); };
  }, [retry, refresh]);
  return { items, busy, retry, refresh };
}

// ---------- sign-out guard ----------
export type Choice = "keep" | "delete" | "cancel";
/** True when sign-out may go ahead. Flushes first; if captures remain, asks (dialog is <UnsentDialog/>). */
export async function guardSignOut(a: Acct | null): Promise<boolean> {
  if (!a) return true;
  try { await syncQueue(a, true); } catch { /* storage trouble: fall through to the check */ }
  let left: Queued[];
  try { left = await listFor(a); } catch { return true; }
  if (!left.length) return true;
  const choice = await new Promise<Choice>((res) => window.dispatchEvent(new CustomEvent("elestash-unsent", { detail: { count: left.length, res } })));
  if (choice === "cancel") return false;
  if (choice === "delete") await removeAllFor(a);
  return true;
}
