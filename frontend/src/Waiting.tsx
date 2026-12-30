import { useEffect, useState } from "react";
import { CloudOff, X } from "lucide-react";
import { type Choice } from "./offlineSync";
import { useBackClose } from "./useBack";
import { newKey, put, remove, type Queued } from "./offlineQueue";
import { dayEnd, dayIn, addDays } from "./expiry";
import { getUserTz } from "./util";

export function WaitingPill({ count, onClick }: { count: number; onClick: () => void }) {
  if (!count) return null;
  return <button className="pill shrink-0 !min-h-9 cursor-pointer text-accent" onClick={onClick} aria-label={`${count} waiting to send`}><CloudOff size={14} />{count} waiting</button>;
}

const preview = (c: Queued) => (c.body.trim().split("\n")[0] || (c.photos.length ? "Photo" : "Empty capture")).slice(0, 120);

export function WaitingPanel({ items, busy, onRetry, onCopy, onClose }: { items: Queued[]; busy: boolean; onRetry: () => void; onCopy: (t: string) => void; onClose: () => void }) {
  const upd = (c: Queued, p: Partial<Queued>) => put({ ...c, ...p }).catch(() => {});
  const resend = (c: Queued, expiresAt: string | null) =>
    upd(c, { status: "waiting", reason: undefined, error: undefined, attempts: 0, nextAttemptAt: 0, expiresAt }).then(onRetry);
  const later = (n: number) => dayEnd(addDays(dayIn(new Date(), getUserTz()), n), getUserTz());
  useEffect(() => { if (!items.length) onClose(); }, [items.length]);
  useBackClose(true, onClose);
  return (
    <div className="safe-dlg fixed inset-0 z-50 flex items-end justify-center bg-black/40 sm:items-center" role="dialog" aria-modal="true" aria-label="Waiting to send">
      <div className="card max-h-[85vh] w-full max-w-lg overflow-y-auto p-4">
        <div className="flex items-center gap-2">
          <h2 className="flex-1 text-lg font-semibold">Waiting to send</h2>
          <button className="btn" disabled={busy} onClick={onRetry}>{busy ? "Sending…" : "Retry now"}</button>
          <button className="icon-btn" aria-label="Close" onClick={onClose}><X size={18} /></button>
        </div>
        <p className="mt-1 text-xs text-mute">Saved in this browser, unencrypted, until Elestash confirms it has them.</p>
        <ul className="mt-3 space-y-3">
          {items.map((c) => (
            <li key={c.id} className="rounded-lg border border-line p-3 text-[14px]">
              <div className="truncate font-medium">{preview(c)}</div>
              <div className="text-xs text-mute">
                {c.photos.length > 0 && `${c.photos.length} photo${c.photos.length > 1 ? "s" : ""} · `}Captured {new Date(c.capturedAt).toLocaleString()} · <b>{c.status === "waiting" ? "Waiting" : "Not sent"}</b>
              </div>
              {c.error && <p className="mt-1 text-xs text-danger">{c.error}</p>}
              <div className="mt-2 flex flex-wrap gap-2">
                {c.status === "waiting" && <button className="btn" disabled={busy} onClick={onRetry}>Retry now</button>}
                {c.reason === "expired" && <>
                  <button className="btn" onClick={() => resend(c, null)}>Keep (no expiration)</button>
                  <button className="btn" onClick={() => resend(c, later(1))}>Expire tomorrow</button>
                  <button className="btn" onClick={() => resend(c, later(7))}>Expire in 1 week</button>
                </>}
                {c.reason === "stale" && <button className="btn" onClick={() => { const k = newKey(); // new key: the old one may be past the server's 90-day memory
                  put({ ...c, id: k, captureKey: k, capturedAt: new Date().toISOString(), status: "waiting", reason: undefined, error: undefined, attempts: 0, nextAttemptAt: 0 })
                    .then(() => remove(c.id)).then(onRetry).catch(() => {}); }}>Send as new capture</button>}
                {(c.reason === "rejected" || c.reason === "stale" || c.reason === "mismatch") && c.body && <button className="btn" onClick={() => { onCopy(c.body); onClose(); }}>Copy to composer</button>}
                <button className="btn btn-danger" onClick={() => remove(c.id).catch(() => {})}>{c.reason === "expired" ? "Discard" : "Delete"}</button>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** Mounted once; guardSignOut() asks through a window event so every sign-out path shares one dialog. */
export function UnsentDialog() {
  const [ask, setAsk] = useState<{ count: number; res: (c: Choice) => void } | null>(null);
  useEffect(() => {
    const f = (e: Event) => setAsk((e as CustomEvent).detail);
    window.addEventListener("elestash-unsent", f);
    return () => window.removeEventListener("elestash-unsent", f);
  }, []);
  useBackClose(!!ask, () => { ask?.res("cancel"); setAsk(null); });
  if (!ask) return null;
  const pick = (c: Choice) => { ask.res(c); setAsk(null); };
  return (
    <div className="safe-dlg fixed inset-0 z-[80] flex items-end justify-center bg-black/40 sm:items-center" role="alertdialog" aria-modal="true" aria-label="Unsent captures">
      <div className="card w-full max-w-md space-y-3 p-4 text-[14px]">
        <h2 className="text-lg font-semibold">{ask.count} capture{ask.count > 1 ? "s" : ""} not sent yet</h2>
        <p>They could not be sent just now. <b>Keep on this device</b> hides them until you sign in again as the same user. Kept captures are stored unencrypted in this browser. Or delete them now.</p>
        <div className="flex flex-wrap justify-end gap-2">
          <button className="btn" onClick={() => pick("cancel")}>Cancel</button>
          <button className="btn btn-danger" onClick={() => pick("delete")}>Delete unsent captures and sign out</button>
          <button className="btn btn-primary" onClick={() => pick("keep")}>Keep on this device</button>
        </div>
      </div>
    </div>
  );
}
