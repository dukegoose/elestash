import { useEffect, useState } from "react";
import { Download, Lock, LockOpen, X } from "lucide-react";
import { api, type Item, type Reminder } from "./api";
import { Checklist, LinkCard, Media, StatusBadge } from "./Card";
import { ReminderButton, useToast } from "./ui";
import { errMsg, exact, when } from "./util";

type Tab = "details" | "text";

export function Drawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const toast = useToast();
  const [item, setItem] = useState<Item | null>(null), [rem, setRem] = useState<Reminder[]>([]);
  const [title, setTitle] = useState(""), [body, setBody] = useState(""), [tags, setTags] = useState("");
  const [tab, setTab] = useState<Tab>("details"), [busy, setBusy] = useState(false);

  const load = (it: Item) => {
    setItem(it); setTitle(it.title); setBody(it.body);
    setTags(it.tags.filter((t) => !t.auto).map((t) => t.name).join(" "));
  };
  useEffect(() => {
    api.item(id).then(load).catch((e) => toast({ msg: errMsg(e) }));
    api.reminders("upcoming").then((r) => setRem(r.filter((x) => x.item_id === id))).catch(() => {});
  }, [id]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);

  const run = async (p: Promise<Item>) => {
    setBusy(true);
    try { load(await p); onChange(); } catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  const save = () => {
    if (!item) return;
    const t = tags.split(/[\s,]+/).map((x) => x.replace(/^#/, "").toLowerCase()).filter(Boolean);
    run(api.patch(item.id, { title, tags: t, ...(item.kind !== "checklist" ? { body } : {}) }));
  };
  const remind = async (d: Date) => {
    try {
      const r = await api.createReminder({ item_id: id, due_at: d.toISOString() });
      setRem((p) => [...p, r]); toast({ msg: `Reminder set for ${when(r.due_at)}` });
    } catch (e) { toast({ msg: errMsg(e) }); }
  };

  const isMedia = item?.assets.some((a) => a.kind === "voice" || a.kind === "video");
  const textLabel = isMedia ? "Transcript" : item?.kind === "link" ? "Archived article" : "Extracted text";
  const hasText = !!item?.content;

  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-label="Item details">
      <div className="absolute inset-0 bg-black/30" style={{ animation: "fade .2s" }} onClick={onClose} />
      <aside className="frost absolute inset-y-0 right-0 flex w-full flex-col border-l border-line shadow-2xl sm:w-[480px]" style={{ animation: "slide-in .22s ease-out" }}>
        <header className="safe-t flex items-center gap-2 border-b border-line px-4 py-3">
          <h2 className="flex-1 text-lg font-semibold">Details</h2>
          {item && <StatusBadge item={item} />}
          <button className="icon-btn !h-11 !w-11" aria-label="Close" onClick={onClose}><X size={20} /></button>
        </header>
        {!item ? <p className="p-6 text-mute">Loading…</p> : (
          <div className="flex-1 space-y-5 overflow-y-auto p-4 safe-b">
            <div role="tablist" className="flex gap-1 rounded-lg bg-sunk p-0.5 text-sm">
              {([["details", "Details"], ["text", textLabel]] as [Tab, string][]).map(([k, l]) => (
                <button key={k} role="tab" aria-selected={tab === k} disabled={k === "text" && !hasText}
                  className={`min-h-9 flex-1 rounded-md font-medium disabled:opacity-40 ${tab === k ? "bg-card shadow-sm" : "text-mute"}`} onClick={() => setTab(k)}>{l}</button>
              ))}
            </div>

            {tab === "text" ? (
              <div>
                <h3 className="mb-2 text-sm font-semibold text-mute">{textLabel}</h3>
                <p className="whitespace-pre-wrap break-words text-[15px] leading-relaxed">{item.content}</p>
              </div>
            ) : (
              <>
                <input className="input !text-lg !font-semibold" aria-label="Title" placeholder="Title (optional)" value={title} maxLength={500} onChange={(e) => setTitle(e.target.value)} />
                {item.kind === "checklist" ? <Checklist editable item={item} onChange={(i) => { load(i); onChange(); }} /> : (
                  <textarea className="input !min-h-40 py-3" aria-label="Body" placeholder="Write something…" value={body} onChange={(e) => setBody(e.target.value)} />
                )}
                <label className="block text-sm"><span className="mb-1 block font-medium text-mute">Tags</span>
                  <input className="input" placeholder="space-separated, e.g. recipe travel" value={tags} onChange={(e) => setTags(e.target.value)} />
                </label>
                <LinkCard item={item} />
                <Media item={item} full />
                <div className="card divide-y divide-line">
                  <Row label="Local only" hint="Never sent to the AI provider">
                    <button className={`btn ${item.local_only ? "text-accent" : ""}`} aria-pressed={item.local_only} disabled={busy}
                      onClick={() => run(api.patch(item.id, { local_only: !item.local_only }))}>
                      {item.local_only ? <Lock size={15} /> : <LockOpen size={15} />}{item.local_only ? "On" : "Off"}</button>
                  </Row>
                  <Row label="Type" hint={item.kind}>
                    {(item.kind === "note" || item.kind === "checklist") && (
                      <button className="btn" disabled={busy} onClick={() => run(api.convert(item.id, item.kind === "note" ? "checklist" : "note"))}>
                        Convert to {item.kind === "note" ? "checklist" : "note"}</button>)}
                  </Row>
                  <Row label="Reminder" hint={rem.length ? rem.map((r) => when(r.due_at)).join(", ") : "None"}>
                    <ReminderButton label="Add" onPick={remind} />
                  </Row>
                </div>
                {item.assets.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {item.assets.map((a) => <a key={a.id} className="btn" href={a.url} download={a.filename}><Download size={15} />{a.filename}</a>)}
                  </div>
                )}
                <p className="tnum text-xs text-mute">Created {exact(item.created_at)} · Updated {exact(item.updated_at)}</p>
                <button className="btn btn-primary w-full !min-h-11" disabled={busy} onClick={save}>Save changes</button>
              </>
            )}
          </div>
        )}
      </aside>
    </div>
  );
}

const Row = ({ label, hint, children }: { label: string; hint?: string; children?: React.ReactNode }) => (
  <div className="flex min-h-14 items-center gap-3 px-4 py-2">
    <div className="min-w-0 flex-1"><div className="text-[15px]">{label}</div>{hint && <div className="truncate text-xs text-mute">{hint}</div>}</div>
    {children}
  </div>
);
