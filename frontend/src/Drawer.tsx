import { useEffect, useState } from "react";
import { useReportUnsaved } from "./unsaved";
import { Download, Link2, Lock, LockOpen, X } from "lucide-react";
import { api, type Item, type PageInfo, type Reminder, type Suggestions } from "./api";
import { Checklist, LinkCard, Media, StatusBadge } from "./Card";
import { ColorPicker } from "./Layouts";
import { ExpiryButton, ReminderButton, useToast } from "./ui";
import { lastDay, shortDay } from "./expiry";
import { errMsg, exact, getUserTz, when } from "./util";
import { isPlainNote, meaningfulTitle, shortLabel } from "./titles";

type Tab = "details" | "text";

export function Drawer({ id, pages, onOpen, onClose, onChange }: { id: number; pages: PageInfo[]; onOpen: (id: number) => void; onClose: () => void; onChange: () => void }) {
  const toast = useToast();
  const [item, setItem] = useState<Item | null>(null), [rem, setRem] = useState<Reminder[]>([]);
  const [title, setTitle] = useState(""), [body, setBody] = useState(""), [tags, setTags] = useState("");
  const [related, setRelated] = useState<Item[]>([]), [lq, setLq] = useState(""), [hits, setHits] = useState<Item[]>([]);
  const [tab, setTab] = useState<Tab>("details"), [busy, setBusy] = useState(false);
  const [showTitle, setShowTitle] = useState(false), [titleDirty, setTitleDirty] = useState(false);

  useReportUnsaved(!!item && (body !== item.body || title !== item.title || tags !== item.tags.filter((t) => !t.auto).map((t) => t.name).join(" ")));
  const load = (it: Item) => {
    setItem(it); setTitle(it.title); setBody(it.body); setShowTitle(!!meaningfulTitle(it) && !isPlainNote(it)); setTitleDirty(false);
    setTags(it.tags.filter((t) => !t.auto).map((t) => t.name).join(" "));
  };
  useEffect(() => {
    api.item(id).then(load).catch((e) => toast({ msg: errMsg(e) }));
    api.reminders("upcoming").then((r) => setRem(r.filter((x) => x.item_id === id))).catch(() => {});
  }, [id]);
  const loadRel = () => api.related(id).then(setRelated).catch(() => setRelated([]));
  useEffect(() => { setLq(""); setHits([]); loadRel(); }, [id]);
  useEffect(() => {
    if (!lq.trim()) { setHits([]); return; }
    const t = setTimeout(() => api.items({}, lq, 6).then((r) => setHits(r.filter((x) => x.id !== id && !related.some((y) => y.id === x.id)))).catch(() => {}), 250);
    return () => clearTimeout(t);
  }, [lq, id, related]);
  const guard = (p: Promise<unknown>, after: () => void) => p.then(after).catch((e) => toast({ msg: errMsg(e) }));
  const [sug, setSug] = useState<Suggestions | null>(null);
  const loadSug = () => api.suggestions(id).then(setSug).catch(() => setSug(null));
  useEffect(() => { loadSug(); }, [id, item?.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps
  const reload = () => api.item(id).then(setItem).then(onChange).catch(() => {});
  const label = shortLabel;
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
    run(api.patch(item.id, { ...(titleDirty && title !== item.title ? { title } : {}), tags: t, ...(item.kind !== "checklist" ? { body } : {}) }));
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
                {showTitle && (
                  <div className="flex items-start gap-2">
                    <input className="input !text-lg !font-semibold" aria-label={item.title ? "Title" : "Title (optional)"} placeholder="Title (optional)" value={title} maxLength={500} autoFocus={!item.title}
                      onChange={(e) => { setTitle(e.target.value); setTitleDirty(true); }} />
                    {item.title && <button className="btn !min-h-9 shrink-0 text-xs" onClick={() => { setTitle(""); setTitleDirty(true); setShowTitle(false); }}>Remove title</button>}
                  </div>
                )}
                {item.kind === "checklist" ? <Checklist editable item={item} onChange={(i) => { load(i); onChange(); }} /> : (
                  <textarea className="input !min-h-40 py-3" aria-label="Body" placeholder="Write something…" value={body} onChange={(e) => setBody(e.target.value)} />
                )}
                {!showTitle && !isPlainNote(item) && (
                  <button className="text-sm text-mute underline-offset-2 hover:underline" onClick={() => { setTitle(""); setShowTitle(true); }}>Add title</button>
                )}
                <label className="block text-sm"><span className="mb-1 block font-medium text-mute">Tags</span>
                  <input className="input" placeholder="space-separated, e.g. recipe travel" value={tags} onChange={(e) => setTags(e.target.value)} />
                </label>
                <LinkCard item={item} />
                <BrowserMeta meta={item.meta?.browser} />
                <Media item={item} full />
                {item.assets.some((a) => a.mime.startsWith("image/") && a.ocr_text?.trim()) && (
                  <details className="rounded-xl bg-sunk p-3 text-sm">
                    <summary className="cursor-pointer font-medium text-mute">Recognized text</summary>
                    <div className="mt-2 space-y-2">
                      {item.assets.filter((a) => a.mime.startsWith("image/") && a.ocr_text?.trim()).map((a) => (
                        <p key={a.id} className="whitespace-pre-wrap break-words leading-5 [overflow-wrap:anywhere]">{a.ocr_text}</p>
                      ))}
                    </div>
                  </details>
                )}
                {sug && (sug.tags.length > 0 || sug.pages.length > 0 || sug.reminder) && (
                  <section aria-label="Suggestions" className="card space-y-2 p-4">
                    <h3 className="text-sm font-semibold text-mute">Suggestions</h3>
                    {sug.tags.map((t) => (
                      <div key={`t${t.name}`} className="flex items-center gap-2 text-sm">
                        <span className="min-w-0 flex-1 break-words">Add tag #{t.name} <span className="text-mute">· {t.reason}</span></span>
                        <button className="btn !min-h-9" onClick={() => run(api.patch(id, { tags: [...item.tags.filter((x) => !x.auto).map((x) => x.name), t.name] }))}>Add</button>
                        <button className="icon-btn !h-9 !w-9" aria-label={`Ignore tag ${t.name}`} onClick={() => guard(api.ignoreSuggestion(id, "tag", t.name), reload)}><X size={14} /></button>
                      </div>
                    ))}
                    {sug.pages.map((g) => (
                      <div key={`p${g.id}`} className="flex items-center gap-2 text-sm">
                        <span className="min-w-0 flex-1 break-words">Put on page {g.name} <span className="text-mute">· {g.reason}</span></span>
                        <button className="btn !min-h-9" onClick={() => guard(api.pageItem(g.id, id), reload)}>Add</button>
                        <button className="icon-btn !h-9 !w-9" aria-label={`Ignore page ${g.name}`} onClick={() => guard(api.ignoreSuggestion(id, "page", g.name), reload)}><X size={14} /></button>
                      </div>
                    ))}
                    {sug.reminder && (
                      <div className="flex items-center gap-2 text-sm">
                        <span className="min-w-0 flex-1">Remind me {when(sug.reminder.due_at)}</span>
                        <button className="btn !min-h-9" onClick={() => remind(new Date(sug.reminder!.due_at)).then(loadSug)}>Set</button>
                        <button className="icon-btn !h-9 !w-9" aria-label="Ignore reminder suggestion" onClick={() => guard(api.ignoreSuggestion(id, "reminder"), reload)}><X size={14} /></button>
                      </div>
                    )}
                  </section>
                )}
                <section aria-label="Pages" className="card space-y-2 p-4">
                  <h3 className="text-sm font-semibold text-mute">Pages</h3>
                  <div className="flex flex-wrap gap-1.5">
                    {item.pages.length === 0 && <span className="text-sm text-mute">Not on a page</span>}
                    {item.pages.map((g) => <span key={g.id} className="pill">{g.name}<button aria-label={`Remove from ${g.name}`} className="ml-1" onClick={() => guard(api.pageItem(g.id, id, false), reload)}><X size={12} /></button></span>)}
                  </div>
                  {pages.some((g) => !item.pages.some((x) => x.id === g.id)) && (
                    <select className="input" aria-label="Move to page" value="" onChange={(e) => e.target.value && guard(api.pageItem(+e.target.value, id), reload)}>
                      <option value="">Move to page…</option>
                      {pages.filter((g) => !item.pages.some((x) => x.id === g.id)).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                    </select>
                  )}
                </section>
                <section aria-label="Related items" className="card space-y-2 p-4">
                  <h3 className="flex items-center gap-1.5 text-sm font-semibold text-mute"><Link2 size={14} />Related</h3>
                  {related.map((r) => (
                    <div key={r.id} className="flex items-center gap-2">
                      <button className="min-h-9 min-w-0 flex-1 truncate text-left text-accent" onClick={() => onOpen(r.id)}>{label(r)}</button>
                      <button className="icon-btn !h-8 !w-8" aria-label={`Unlink ${label(r)}`} onClick={() => guard(api.unlink(id, r.id), () => { loadRel(); onChange(); })}><X size={14} /></button>
                    </div>
                  ))}
                  <input className="input" type="search" placeholder="Search to link an item" aria-label="Search items to link" value={lq} onChange={(e) => setLq(e.target.value)} />
                  {hits.map((h) => <button key={h.id} className="block min-h-9 w-full truncate rounded-lg px-2 text-left hover:bg-sunk" onClick={() => guard(api.link([id, h.id]), () => { setLq(""); loadRel(); onChange(); })}>+ {label(h)}</button>)}
                </section>
                <section aria-label="Color" className="card space-y-2 p-4">
                  <h3 className="text-sm font-semibold text-mute">Color</h3>
                  <ColorPicker item={item} onSet={(c, t) => run(api.patch(item.id, { color: c, color_target: t }))} />
                </section>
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
                  <Row label="Expires" hint={item.expires_at ? `Moves to Trash after ${shortDay(lastDay(item.expires_at, getUserTz()))}` : "Never"}>
                    <ExpiryButton label={item.expires_at ? "Change" : "Set"} current={item.expires_at} onPick={(d) => run(api.patch(item.id, { expires_at: d }))} />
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

const safeHref = (u: unknown) => { try { const x = new URL(String(u)); return /^https?:$/.test(x.protocol) ? x.href : null; } catch { return null; } };
function BrowserMeta({ meta }: { meta?: Record<string, any> }) {
  if (!meta || typeof meta !== "object") return null;
  const href = safeHref(meta.canonical_url), rows: [string, string][] = [
    ["Capture type", meta.type], ["Site", meta.site_name], ["Author", meta.author], ["Description", meta.description],
    ["Captured", meta.captured_at && !isNaN(Date.parse(meta.captured_at)) ? when(meta.captured_at) : ""],
  ].filter((r): r is [string, string] => typeof r[1] === "string" && !!r[1]);
  if (!rows.length && !href) return null;
  return (
    <section aria-label="Browser capture" className="card space-y-1.5 p-4 text-sm">
      <h3 className="text-sm font-semibold text-mute">Browser capture</h3>
      {rows.map(([k, v]) => <div key={k} className="flex gap-3"><span className="w-24 shrink-0 text-mute">{k}</span><span className="min-w-0 break-words">{v}</span></div>)}
      {href && <div className="flex gap-3"><span className="w-24 shrink-0 text-mute">Canonical</span><a className="min-w-0 break-all text-accent underline" href={href} target="_blank" rel="noopener noreferrer">{href}</a></div>}
    </section>
  );
}
