import { useEffect, useState } from "react";
import { Archive, ArchiveRestore, ArrowDown, ArrowUp, Check, ChevronDown, FileText, Lock, Pin, Plus, RotateCcw, Trash2, X } from "lucide-react";
import { api, type Item, type Tag } from "./api";
import { Lightbox, useToast } from "./ui";
import { colorStyle } from "./Layouts";
import { ago, bytes, errMsg, exact, host } from "./util";

export const tagStyle = (c: string) => ({ background: c + "26", color: c });
export const TagChip = ({ t, onClick }: { t: Tag; onClick?: () => void }) => (
  <button className="tag-chip" style={tagStyle(t.color)} onClick={(e) => { e.stopPropagation(); onClick?.(); }}>#{t.name}</button>
);

/** Lazily fetches a protected file so it can be shown in an iframe (the media route sends a sandbox CSP + frame deny). */
export function PdfViewer({ url }: { url: string }) {
  const [src, setSrc] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let u = "", cancelled = false;
    setSrc(""); setFailed(false);
    fetch(url, { credentials: "same-origin" })
      .then((r) => { if (!r.ok) throw new Error("failed"); return r.blob(); })
      .then((b) => { u = URL.createObjectURL(b); if (cancelled) URL.revokeObjectURL(u); else setSrc(u); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; if (u) URL.revokeObjectURL(u); };
  }, [url]);
  if (failed) return <p className="text-sm text-mute">Couldn't load this PDF.</p>;
  return src ? <iframe src={src} title="PDF" className="h-[70vh] w-full rounded-lg border border-line" /> : <p className="text-sm text-mute">Loading PDF…</p>;
}

export function StatusBadge({ item }: { item: Item }) {
  const media = item.assets.some((a) => a.kind === "voice" || a.kind === "video") || item.kind === "voice" || item.kind === "video";
  if (item.tags.some((t) => t.name === "needs-media")) return <span className="pill text-[#FF9500]">Needs Media</span>;
  if (item.processing_status === "pending" || item.processing_status === "processing")
    return <span className="pill text-accent">{media ? "Transcribing…" : "Processing…"}</span>;
  if (item.processing_status === "error") return <span className="pill text-[var(--danger)]">Failed</span>;
  return media ? <span className="pill text-[#34C759]">Ready</span> : null;
}

export function Media({ item, full }: { item: Item; full?: boolean }) {
  const [box, setBox] = useState(false);
  return (
    <>
      {item.assets.map((a) =>
        a.mime.startsWith("image/") ? (
          <button key={a.id} onClick={(e) => { e.stopPropagation(); setBox(true); }} aria-label={`Open ${a.filename}`}>
            <img src={a.url} alt={a.filename} loading="lazy" className="mt-2 max-h-72 rounded-xl object-cover" />
          </button>
        ) : a.mime.startsWith("audio/") ? (
          <audio key={a.id} src={a.url} controls preload="none" className="mt-2 w-full" onClick={(e) => e.stopPropagation()} />
        ) : a.mime.startsWith("video/") ? (
          <video key={a.id} src={a.url} controls preload="metadata" playsInline className="mt-2 max-h-80 w-full rounded-xl bg-black" onClick={(e) => e.stopPropagation()} />
        ) : a.mime === "application/pdf" && full ? (
          <PdfViewer key={a.id} url={a.url} />
        ) : (
          <a key={a.id} href={a.url} download={a.filename} onClick={(e) => e.stopPropagation()} className="mt-2 flex items-center gap-2 rounded-xl bg-sunk p-3 text-sm">
            <FileText size={18} className="text-mute" /><span className="truncate">{a.filename}</span><span className="tnum ml-auto text-xs text-mute">{bytes(a.size)}</span>
          </a>
        ))}
      {box && <Lightbox item={item} onClose={() => setBox(false)} />}
    </>
  );
}

export function LinkCard({ item }: { item: Item }) {
  if (!item.url) return null;
  const m = item.meta;
  return (
    <a href={item.url} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()}
      className="mt-2 flex overflow-hidden rounded-xl border border-line bg-sunk">
      {typeof m.image === "string" && /^https?:\/\//i.test(m.image) && <img src={m.image} alt="" referrerPolicy="no-referrer" loading="lazy" className="h-24 w-24 shrink-0 object-cover" onError={(e) => (e.currentTarget.style.display = "none")} />}
      <div className="min-w-0 p-3">
        <div className="truncate text-sm font-medium">{m.title || item.title || host(item.url)}</div>
        {m.description && <div className="line-clamp-2 text-xs text-mute">{m.description}</div>}
        <div className="mt-1 text-xs text-accent">{host(item.url)}</div>
      </div>
    </a>
  );
}

export function Checklist({ item, onChange, editable }: { item: Item; onChange: (i: Item) => void; editable?: boolean }) {
  const toast = useToast();
  const [editing, setEditing] = useState<number | null>(null), [draft, setDraft] = useState(""), [adding, setAdding] = useState("");
  const [subFor, setSubFor] = useState<number | null>(null), [subDraft, setSubDraft] = useState("");
  // One level of sub-items; a done parent folds into "done" together with its sub-items.
  const top = item.checklist.filter((c) => !c.parent_id), kids = (p: number) => item.checklist.filter((c) => c.parent_id === p);
  const open = top.filter((c) => !c.done), done = top.filter((c) => c.done);
  const run = (p: Promise<Item>) => p.then(onChange).catch((e) => toast({ msg: errMsg(e) }));
  const toggle = (cid: number) => run(api.toggleCheck(item.id, cid));
  const save = (c: (typeof open)[0]) => {
    const t = draft.trim(); setEditing(null);
    if (t && t !== c.text) run(api.editCheck(item.id, c.id, t));
  };
  const add = () => { const t = adding.trim(); if (t) { setAdding(""); run(api.addCheck(item.id, t)); } };
  const addSub = (pid: number) => { const t = subDraft.trim(); setSubFor(null); setSubDraft(""); if (t) run(api.addCheck(item.id, t, pid)); };
  const row = (c: (typeof open)[0], sub = false) => (
    <div key={c.id} className={`flex min-h-11 items-center gap-3 py-0.5 ${sub ? "ml-8" : ""}`} onClick={(e) => e.stopPropagation()}>
      <input type="checkbox" checked={c.done} onChange={() => toggle(c.id)} aria-label={`Mark "${c.text}" ${c.done ? "not done" : "done"}`} className="h-5 w-5 shrink-0 cursor-pointer accent-[var(--accent)]" />
      {editable && editing === c.id ? (
        <input autoFocus className="input !min-h-9 flex-1 !py-1" aria-label="Edit row" value={draft} maxLength={1000} onChange={(e) => setDraft(e.target.value)}
          onBlur={() => save(c)} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); else if (e.key === "Escape") { e.stopPropagation(); setEditing(null); } }} />
      ) : editable ? (
        <button className={`min-w-0 flex-1 break-words text-left ${c.done ? "text-mute line-through" : ""}`} title="Edit" onClick={() => { setEditing(c.id); setDraft(c.text); }}>{c.text}</button>
      ) : (
        <span className={`flex-1 ${c.done ? "text-mute line-through" : ""}`}>{c.text}</span>
      )}
      {editable && !sub && <button className="icon-btn !h-11 !w-11 shrink-0" aria-label={`Add sub-item to "${c.text}"`} title="Add sub-item" onClick={() => { setSubFor(subFor === c.id ? null : c.id); setSubDraft(""); }}><Plus size={16} /></button>}
      {editable && <button className="icon-btn !h-11 !w-11 shrink-0" aria-label={`Remove "${c.text}"`} title="Remove" onMouseDown={(e) => e.preventDefault()} onClick={() => run(api.deleteCheck(item.id, c.id))}><X size={16} /></button>}
    </div>
  );
  const group = (c: (typeof open)[0]) => (
    <div key={c.id}>
      {row(c)}
      {kids(c.id).map((k) => row(k, true))}
      {editable && subFor === c.id && (
        <form className="ml-8 flex items-center gap-2" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); addSub(c.id); }}>
          <input autoFocus className="input !min-h-10 flex-1" aria-label={`New sub-item of ${c.text}`} placeholder="Add a sub-item…" value={subDraft} maxLength={1000} onChange={(e) => setSubDraft(e.target.value)} />
          <button type="submit" className="btn !min-h-10" disabled={!subDraft.trim()}>Add</button>
        </form>
      )}
    </div>
  );
  return (
    <div className="mt-1">
      {open.map(group)}
      {editable && (
        <form className="mt-1 flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <input className="input !min-h-10 flex-1" aria-label="New row" placeholder="Add an item…" value={adding} maxLength={1000} onChange={(e) => setAdding(e.target.value)} />
          <button type="submit" className="btn !min-h-10" disabled={!adding.trim()}><Plus size={15} />Add</button>
        </form>
      )}
      {done.length > 0 && (
        <details onClick={(e) => e.stopPropagation()}>
          <summary className="flex cursor-pointer items-center gap-1 py-1 text-sm text-mute"><ChevronDown size={14} />{done.length} done</summary>
          {done.map(group)}
        </details>
      )}
    </div>
  );
}

const terms = (q: string) => q.toLowerCase().split(/\s+/).filter((w) => w.length > 1);
/** Backend doesn't label match type; "Exact" = every term appears literally, otherwise it surfaced by meaning. */
export function matchType(it: Item, q: string) {
  const t = terms(q);
  if (!t.length) return null;
  const hay = `${it.title} ${it.body} ${it.content} ${it.tags.map((x) => x.name).join(" ")}`.toLowerCase();
  return t.every((w) => hay.includes(w)) ? "Exact" : "Semantic";
}

export function ItemCard({ item, q, compact, onOpen, onChange, onGone, onTag, hiddenTags, selecting, selected, onMove, onDropItem }: {
  onMove?: (dir: -1 | 1) => void; onDropItem?: (draggedId: number) => void; hiddenTags?: Set<string>; selecting?: boolean; selected?: boolean;
  item: Item; q: string; compact: boolean; onTag: (n: string) => void; onOpen: () => void; onChange: (i: Item) => void; onGone: () => void;
}) {
  const toast = useToast();
  const [more, setMore] = useState(false);
  const run = (p: Promise<any>, then?: (r: any) => void) => p.then(then).catch((e) => toast({ msg: errMsg(e) }));
  const patch = (b: Parameters<typeof api.patch>[1]) => run(api.patch(item.id, b), onChange);
  const trashed = !!item.deleted_at;
  const text = item.kind === "checklist" ? "" : item.body || (item.assets.length || item.url ? "" : item.content);
  const long = text.length > 280 || text.split("\n").length > 5;
  const mt = matchType(item, q);
  const transcript = item.kind !== "link" && item.assets.some((a) => a.kind === "voice" || a.kind === "video") ? item.content : "";
  const manual = item.tags.filter((t) => !t.auto), auto = item.tags.filter((t) => t.auto);

  const trash = () => run(api.trash(item.id), () => { onGone(); toast({ msg: "Moved to Trash", action: { label: "Undo", run: () => api.restore(item.id).then(onChange) } }); });
  const A = ({ label, on, children, onClick }: { label: string; on?: boolean; children: React.ReactNode; onClick: () => void }) => (
    <button className={`icon-btn !h-11 !w-11 lg:!h-8 lg:!w-8 ${on ? "on" : ""}`} aria-label={label} aria-pressed={on} title={label}
      onClick={(e) => { e.stopPropagation(); onClick(); }}>{children}</button>
  );

  return (
    <article draggable={!selecting && !trashed} onDragStart={(e) => { e.dataTransfer.setData("application/x-elestash-item", String(item.id)); e.dataTransfer.effectAllowed = "copyMove"; }}
      onDragOver={onDropItem ? (e) => { if (e.dataTransfer.types.includes("application/x-elestash-item")) e.preventDefault(); } : undefined}
      onDrop={onDropItem ? (e) => { const d = +e.dataTransfer.getData("application/x-elestash-item"); if (d && d !== item.id) { e.preventDefault(); onDropItem(d); } } : undefined}
      style={colorStyle(item)}
      className={`card cursor-pointer ${selected ? "ring-2 ring-[var(--accent)]" : ""} ${compact ? "px-3 py-2" : "p-4"} ${item.pinned ? "ring-1 ring-[var(--accent)]/30" : ""}`} onClick={onOpen} tabIndex={0}
      onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && onOpen()}>
      <div className="flex flex-wrap items-start gap-x-2 lg:flex-nowrap">
        {selecting && <input type="checkbox" className="mt-1 h-5 w-5 shrink-0 accent-[var(--accent)]" checked={!!selected} readOnly aria-label={`Select ${item.title || "item"}`} />}
        <div className={`min-w-0 flex-1 ${selecting ? "" : "basis-full lg:basis-0"}`}>
          {item.title && <h3 className={`font-semibold ${compact ? "text-[15px]" : "text-[17px]"} ${item.done ? "line-through opacity-60" : ""}`}>{item.title}</h3>}
          <div className="tnum mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-mute">
            <time title={exact(item.created_at)} dateTime={item.created_at}>{ago(item.created_at)}</time>
            <span className="pill">{item.source}</span><span className="pill">{item.kind}</span>
            {item.local_only && <span className="pill"><Lock size={11} />Local</span>}
            <StatusBadge item={item} />
            {mt && <span className="pill text-accent">{mt}</span>}
          </div>
        </div>
        <div className="-mr-2 flex shrink-0 justify-end max-lg:ml-auto lg:-mt-1">
          {selecting ? null : trashed ? (
            <>
              <A label="Restore" onClick={() => run(api.restore(item.id), () => onGone())}><RotateCcw size={17} /></A>
              <A label="Delete forever" onClick={() => confirm("Delete forever? This cannot be undone.") && run(api.purge(item.id), onGone)}><Trash2 size={17} /></A>
            </>
          ) : (
            <>
              {onMove && <A label="Move up" onClick={() => onMove(-1)}><ArrowUp size={17} /></A>}
              {onMove && <A label="Move down" onClick={() => onMove(1)}><ArrowDown size={17} /></A>}
              <A label={item.pinned ? "Unpin" : "Pin"} on={item.pinned} onClick={() => patch({ pinned: !item.pinned })}><Pin size={17} /></A>
              <A label={item.done ? "Mark not done" : "Mark done"} on={item.done} onClick={() => patch({ done: !item.done })}><Check size={17} /></A>
              <A label={item.archived ? "Unarchive" : "Archive"} onClick={() => run(api.patch(item.id, { archived: !item.archived }), () => onGone())}>
                {item.archived ? <ArchiveRestore size={17} /> : <Archive size={17} />}</A>
              <A label="Move to Trash" onClick={trash}><Trash2 size={17} /></A>
            </>
          )}
        </div>
      </div>
      {!compact && (
        <>
          {text && (
            <p className={`mt-2 whitespace-pre-wrap break-words ${!more && long ? "line-clamp-5" : ""}`}>{text}</p>
          )}
          {text && long && (
            <button className="mt-1 text-sm font-medium text-accent" onClick={(e) => { e.stopPropagation(); setMore(!more); }}>{more ? "Show less" : "Show more"}</button>
          )}
          {item.kind === "checklist" && <Checklist item={item} onChange={onChange} />}
          {item.kind === "link" && <LinkCard item={item} />}
          <Media item={item} />
          {transcript && <p className="mt-2 line-clamp-3 rounded-xl bg-sunk p-3 text-sm text-mute"><span className="font-medium text-ink">Transcript · </span>{transcript}</p>}
        </>
      )}
      {compact && item.kind === "checklist" && <p className="tnum text-xs text-mute">{item.checklist.filter((c) => c.done).length}/{item.checklist.length} done</p>}
      {(item.tags.length > 0 || item.pages?.length > 0) && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {item.pages?.map((g) => <span key={g.id} className="pill">{g.name}</span>)}
          {[...manual, ...auto].filter((t) => !hiddenTags?.has(t.name)).map((t) => <TagChip key={t.name} t={t} onClick={() => onTag(t.name)} />)}
        </div>
      )}
    </article>
  );
}
