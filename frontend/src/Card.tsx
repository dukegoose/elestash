import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Archive, ArchiveRestore, ArrowDown, ArrowUp, Check, ChevronDown, FileText, Hourglass, Link2, Link as LinkIcon, Lock, Mic, MoreHorizontal, Pin, Plus, RotateCcw, Trash2, Video, X } from "lucide-react";
import { api, type Asset, type Item, type Tag } from "./api";
import { Lightbox, useToast } from "./ui";
import { colorStyle } from "./Layouts";
import { ago, bytes, errMsg, exact, getUserTz, host, when } from "./util";
import { expiresSoon, lastDay, shortDay } from "./expiry";
import { cardHeading, cardText, domain, isSelection, meaningfulTitle, previewTitle, repeatsProperty, safeHref, shortLabel, sourceLabel } from "./titles";

export const tagStyle = (c: string) => ({ background: c + "26", color: c });
export const TagChip = ({ t, onClick }: { t: Tag; onClick?: () => void }) => (
  <button className="chip" style={{ "--tc": t.color } as CSSProperties} onClick={(e) => { e.stopPropagation(); onClick?.(); }}>#{t.name}</button>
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

/** Page-1 preview above the PDF filename row; hides itself if the image fails to load. */
function PdfPreview({ a }: { a: Asset }) {
  const [bad, setBad] = useState(false);
  if (!a.has_preview || !a.preview_url || bad) return null;
  return <img src={a.preview_url} alt={`First page of ${a.filename}`} loading="lazy" onError={() => setBad(true)}
    className="max-h-72 w-full rounded-xl border border-line bg-white object-cover object-top" />;
}

export function Media({ item, full }: { item: Item; full?: boolean }) {
  const [box, setBox] = useState<number | null>(null);
  if (!item.assets.length) return null;
  const imgs = item.assets.filter((a) => a.mime.startsWith("image/")), rest = item.assets.filter((a) => !a.mime.startsWith("image/"));
  const alt = (i: number) => meaningfulTitle(item) || `Photo ${i + 1} of ${imgs.length}`;
  const open = (i: number) => (e: React.MouseEvent) => { e.stopPropagation(); setBox(i); };
  return (
    <>
      <div className="flex flex-col gap-2.5">
        {imgs.length === 1 && (
          <button onClick={open(0)} aria-label={`Open ${alt(0)}`} className="block w-full">
            <img src={imgs[0].url} alt={alt(0)} loading="lazy" className="max-h-60 w-full rounded-xl object-cover sm:max-h-80" />
          </button>
        )}
        {imgs.length > 1 && (
          <div className="grid grid-cols-2 gap-1.5">
            {imgs.slice(0, 4).map((a, i) => (
              <button key={a.id} onClick={open(i)} aria-label={imgs.length > 4 && i === 3 ? `Open all ${imgs.length} photos` : `Open ${alt(i)}`} className="relative aspect-[4/3] overflow-hidden rounded-xl">
                <img src={a.url} alt={alt(i)} loading="lazy" className="h-full w-full object-cover" />
                {imgs.length > 4 && i === 3 && <span className="absolute inset-0 flex items-center justify-center bg-black/45 text-2xl font-semibold text-white">+{imgs.length - 3}</span>}
              </button>
            ))}
          </div>
        )}
        {rest.map((a) =>
          a.mime.startsWith("audio/") ? (
            <audio key={a.id} src={a.url} controls preload="none" className="w-full" onClick={(e) => e.stopPropagation()} />
          ) : a.mime.startsWith("video/") ? (
            <video key={a.id} src={a.url} controls preload="metadata" playsInline className="max-h-80 w-full rounded-xl bg-black" onClick={(e) => e.stopPropagation()} />
          ) : a.mime === "application/pdf" && full ? (
            <PdfViewer key={a.id} url={a.url} />
          ) : (
            <div key={a.id} className="flex flex-col gap-2">
              {a.mime === "application/pdf" && <PdfPreview a={a} />}
            <a href={a.url} download={a.filename} onClick={(e) => e.stopPropagation()} className="flex items-center gap-2.5 rounded-xl bg-sunk p-3 text-sm">
              <FileText size={18} className="shrink-0 text-mute" /><span className="min-w-0 truncate">{a.filename}</span><span className="tnum ml-auto shrink-0 text-xs text-mute">{bytes(a.size)}</span>
            </a>
            </div>
          ))}
      </div>
      {box !== null && <Lightbox item={item} start={box} onClose={() => setBox(null)} />}
    </>
  );
}

/** `bare`: the link is the card's only content, so no nested box. `compact`: Board / compact density. */
export function LinkCard({ item, bare, compact }: { item: Item; bare?: boolean; compact?: boolean }) {
  if (!item.url) return null;
  const m = item.meta, pt = previewTitle(item);
  return (
    <a href={item.url} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()}
      className={`flex items-start overflow-hidden ${bare ? "gap-3.5" : "gap-3 rounded-xl border border-line bg-sunk p-2.5"}`}>
      {typeof m.image === "string" && /^https?:\/\//i.test(m.image) && (
        <img src={m.image} alt="" referrerPolicy="no-referrer" loading="lazy" onError={(e) => (e.currentTarget.style.display = "none")}
          className={`shrink-0 rounded-lg object-cover ${compact ? "h-14 w-14" : "h-[72px] w-[72px] sm:h-[88px] sm:w-[88px]"}`} />
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="line-clamp-2 break-words text-[15px] font-semibold leading-5">{pt}</div>
        {!compact && m.description && <div className="line-clamp-2 break-words text-[13px] leading-[18px] text-mute">{m.description}</div>}
        {host(item.url) !== pt && <div className="mt-0.5 truncate text-xs text-accent">{host(item.url)}</div>}
      </div>
    </a>
  );
}

export function Checklist({ item, onChange, editable, limit }: { item: Item; onChange: (i: Item) => void; editable?: boolean; limit?: number }) {
  const toast = useToast();
  const [editing, setEditing] = useState<number | null>(null), [draft, setDraft] = useState(""), [adding, setAdding] = useState("");
  const [subFor, setSubFor] = useState<number | null>(null), [subDraft, setSubDraft] = useState(""), [all, setAll] = useState(false);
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
    <div key={c.id} className={`flex items-center gap-3 py-0.5 ${limit ? "min-h-11 lg:min-h-8" : "min-h-11"} ${sub ? "ml-8" : ""}`} onClick={(e) => e.stopPropagation()}>
      <input type="checkbox" checked={c.done} onChange={() => toggle(c.id)} aria-label={`Mark "${c.text}" ${c.done ? "not done" : "done"}`} className="h-5 w-5 shrink-0 cursor-pointer accent-[var(--accent)]" />
      {editable && editing === c.id ? (
        <input autoFocus className="input !min-h-9 flex-1 !py-1" aria-label="Edit row" value={draft} maxLength={1000} onChange={(e) => setDraft(e.target.value)}
          onBlur={() => save(c)} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); else if (e.key === "Escape") { e.stopPropagation(); setEditing(null); } }} />
      ) : editable ? (
        <button className={`min-w-0 flex-1 break-words text-left ${c.done ? "text-mute line-through" : ""}`} title="Edit" onClick={() => { setEditing(c.id); setDraft(c.text); }}>{c.text}</button>
      ) : (
        <span className={`min-w-0 flex-1 break-words [overflow-wrap:anywhere] ${c.done ? "text-mute line-through" : ""}`}>{c.text}</span>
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
    <div>
      {(limit && !all ? open.slice(0, limit) : open).map(group)}
      {limit && open.length > limit && (
        <button className="min-h-8 text-sm font-medium text-accent" onClick={(e) => { e.stopPropagation(); setAll(!all); }}>{all ? "Show less" : `Show ${open.length - limit} more`}</button>
      )}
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


type Act = { label: string; icon: ReactNode; run: () => void; danger?: boolean; sep?: boolean };
/** Footer "More actions" menu. Fixed-position so scroll containers (Board) cannot clip it; closes on scroll, outside click, Escape. */
function ActionMenu({ acts, name }: { acts: Act[]; name: string }) {
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const btn = useRef<HTMLButtonElement>(null), menu = useRef<HTMLDivElement>(null);
  const open = pos !== null;
  const show = () => {
    const r = btn.current!.getBoundingClientRect(), h = acts.length * (innerWidth < 1024 ? 44 : 36) + 20;
    setPos({ left: Math.max(8, Math.min(r.right - 220, innerWidth - 228)), top: r.bottom + h + 8 > innerHeight && r.top > h + 8 ? r.top - h - 4 : r.bottom + 4 });
  };
  const close = (back?: boolean) => { setPos(null); if (back) btn.current?.focus(); };
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus({ preventScroll: true });
    const down = (e: Event) => { const n = e.target as Node; if (!menu.current?.contains(n) && !btn.current?.contains(n)) setPos(null); };
    const off = () => setPos(null);
    document.addEventListener("mousedown", down); document.addEventListener("touchstart", down);
    window.addEventListener("scroll", off, true); window.addEventListener("resize", off);
    return () => { document.removeEventListener("mousedown", down); document.removeEventListener("touchstart", down); window.removeEventListener("scroll", off, true); window.removeEventListener("resize", off); };
  }, [open]);
  const keys = (e: React.KeyboardEvent) => {
    e.stopPropagation();
    const items = [...(menu.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])], i = items.indexOf(document.activeElement as HTMLElement);
    const go = (n: number) => { e.preventDefault(); items[(n + items.length) % items.length]?.focus(); };
    if (e.key === "ArrowDown") go(i + 1); else if (e.key === "ArrowUp") go(i - 1);
    else if (e.key === "Home") go(0); else if (e.key === "End") go(items.length - 1);
    else if (e.key === "Escape") { e.preventDefault(); close(true); } else if (e.key === "Tab") close();
  };
  return (
    <>
      <button ref={btn} type="button" aria-haspopup="menu" aria-expanded={open} aria-label={`More actions for ${name}`} title="More actions"
        className="icon-btn -my-2 -mr-2 !h-11 !w-11 shrink-0 lg:m-0 lg:!h-7 lg:!w-7"
        onClick={(e) => { e.stopPropagation(); open ? close() : show(); }}
        onKeyDown={(e) => { e.stopPropagation(); if (e.key === "ArrowDown") { e.preventDefault(); show(); } }}>
        <MoreHorizontal size={18} />
      </button>
      {pos && (
        <div ref={menu} role="menu" aria-label="More actions" style={{ top: pos.top, left: pos.left }} onKeyDown={keys} onClick={(e) => e.stopPropagation()}
          className="fixed z-[60] w-[220px] cursor-default rounded-xl border border-line bg-card p-1.5 text-ink shadow-2xl">
          {acts.map((a) => (
            <div key={a.label}>
              {a.sep && <div role="separator" className="mx-1 my-1 h-px bg-line" />}
              <button role="menuitem" tabIndex={-1} onClick={() => { close(true); a.run(); }}
                className={`flex min-h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-sm hover:bg-sunk focus:bg-sunk focus:outline-none focus-visible:outline-offset-[-2px] max-lg:min-h-11 max-lg:text-base ${a.danger ? "text-[var(--danger)]" : ""}`}>
                <span className={a.danger ? "" : "text-mute"}>{a.icon}</span>{a.label}
              </button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

const mediaIcon = (mime: string) => (mime.startsWith("audio/") ? <Mic size={16} /> : mime.startsWith("video/") ? <Video size={16} /> : <FileText size={16} />);
const Dot = () => <span aria-hidden="true" className="opacity-60">·</span>;
const statusText = (it: Item) => {
  const media = it.assets.some((a) => a.kind === "voice" || a.kind === "video") || it.kind === "voice" || it.kind === "video";
  if (it.tags.some((t) => t.name === "needs-media")) return { t: "Needs Media", c: "text-[#B45F00]" };
  if (it.processing_status === "pending" || it.processing_status === "processing") return { t: media ? "Transcribing…" : "Processing…", c: "text-accent" };
  if (it.processing_status === "error") return { t: "Failed", c: "text-[var(--danger)]" };
  return null;
};

export function ItemCard({ item, q, compact, roomy, onOpen, onChange, onGone, onRestored, onTag, onLinked, hiddenTags, selecting, selected, onMove, onDropItem }: {
  onMove?: (dir: -1 | 1) => void; onDropItem?: (draggedId: number) => void; hiddenTags?: Set<string>; selecting?: boolean; selected?: boolean; roomy?: boolean;
  item: Item; q: string; compact: boolean; onTag: (n: string) => void; onLinked?: () => void; onOpen: () => void; onChange: (i: Item) => void; onGone: () => void; onRestored?: () => void;
}) {
  const toast = useToast();
  const [more, setMore] = useState(false), [allTags, setAllTags] = useState(false);
  const run = (p: Promise<any>, then?: (r: any) => void) => p.then(then).catch((e) => toast({ msg: errMsg(e) }));
  const patch = (b: Parameters<typeof api.patch>[1]) => run(api.patch(item.id, b), onChange);
  const trashed = !!item.deleted_at;
  const label = shortLabel(item), text = cardText(item);
  const titleOnly = !item.body.trim() && !(item.content || "").trim() && !item.checklist.length && !item.assets.length && !item.url;
  const heading = titleOnly ? null : cardHeading(item);
  const long = text.length >= 280 || text.split("\n").length > 5;
  const mt = matchType(item, q);
  const transcript = item.kind !== "link" && item.assets.some((a) => a.kind === "voice" || a.kind === "video") ? item.content : "";
  const href = safeHref(item.url), browserImage = item.meta?.browser?.type === "image" && !!href;
  const preview = item.kind === "link" && !!item.url && !isSelection(item);
  const srcLink = !!href && !preview && !item.assets.length;
  const bare = preview && !text && !item.assets.length && !transcript;
  const top = item.checklist.filter((c) => !c.parent_id), openRows = top.filter((c) => !c.done);

  const chips = [
    ...(item.pages || []).map((g) => ({ k: `p${g.id}`, page: g.name, tag: null as Tag | null })),
    ...[...item.tags.filter((t) => !t.auto), ...item.tags.filter((t) => t.auto)]
      .filter((t) => !hiddenTags?.has(t.name) && !repeatsProperty(item, t)).map((t) => ({ k: `t${t.name}`, page: "", tag: t as Tag | null })),
  ];
  const lim = compact ? 2 : 4, vis = allTags ? chips : chips.slice(0, lim);

  const trash = () => run(api.trash(item.id), () => { onGone(); toast({ msg: "Moved to Trash", action: { label: "Undo", run: () => api.restore(item.id).then(() => onRestored?.()) } }); });
  const acts: Act[] = trashed
    ? [{ label: "Restore", icon: <RotateCcw size={16} />, run: () => run(api.restore(item.id), () => onGone()) },
       { label: "Delete forever", icon: <Trash2 size={16} />, danger: true, run: () => confirm("Delete forever? This cannot be undone.") && run(api.purge(item.id), onGone) }]
    : [...(onMove ? [{ label: "Move up", icon: <ArrowUp size={16} />, run: () => onMove(-1) }, { label: "Move down", icon: <ArrowDown size={16} />, run: () => onMove(1) }] : []),
       { label: item.pinned ? "Unpin" : "Pin", icon: <Pin size={16} />, run: () => patch({ pinned: !item.pinned }) },
       { label: item.done ? "Mark not done" : "Mark done", icon: <Check size={16} />, run: () => patch({ done: !item.done }) },
       { label: item.archived ? "Unarchive" : "Archive", icon: item.archived ? <ArchiveRestore size={16} /> : <Archive size={16} />, run: () => run(api.patch(item.id, { archived: !item.archived }), () => onGone()) },
       { label: "Move to Trash", icon: <Trash2 size={16} />, danger: true, sep: true, run: trash }];

  const st = statusText(item), src = sourceLabel(item.source);
  const meta: ReactNode[] = [
    <time key="d" title={exact(item.created_at)} dateTime={item.created_at}>{ago(item.created_at)}</time>,
    browserImage ? <a key="s" href={href!} target="_blank" rel="noopener noreferrer" aria-label={`Source: ${(item.meta?.title as string) || domain(item.url)}`} onClick={(e) => e.stopPropagation()} className="text-accent hover:underline">{domain(item.url)}</a> : src ? <span key="s">{src}</span> : null,
    item.pinned ? <span key="p" className="inline-flex items-center gap-0.5 text-accent"><Pin size={11} />Pinned</span> : null,
    item.done ? <span key="n" className="inline-flex items-center gap-0.5 text-accent"><Check size={12} />Done</span> : null,
    item.expires_at && !trashed ? (() => { const t = `Moves to Trash ${when(item.expires_at)}`;
      return <span key="x" title={t} aria-label={t} className={`inline-flex items-center gap-0.5 ${expiresSoon(item.expires_at) ? "text-accent" : ""}`}><Hourglass size={11} aria-hidden="true" />{shortDay(lastDay(item.expires_at, getUserTz()))}</span>; })() : null,
    item.local_only ? <span key="l" className="inline-flex items-center gap-0.5"><Lock size={11} />Local</span> : null,
    st ? <span key="st" className={st.c}>{st.t}</span> : null,
    mt ? <span key="m" className="text-accent">{mt}</span> : null,
  ].filter(Boolean);

  const first = item.assets[0];
  return (
    <article draggable={!selecting && !trashed} onDragStart={(e) => { e.dataTransfer.setData("application/x-elestash-item", String(item.id)); e.dataTransfer.effectAllowed = "copyMove"; }}
      onDragOver={onDropItem ? (e) => { if (e.dataTransfer.types.includes("application/x-elestash-item")) e.preventDefault(); } : undefined}
      onDrop={onDropItem ? (e) => { const d = +e.dataTransfer.getData("application/x-elestash-item"); if (d && d !== item.id) { e.preventDefault(); onDropItem(d); } } : undefined}
      style={colorStyle(item)} aria-label={`${label}, ${item.kind}, ${ago(item.created_at)}`}
      className={`card feed-card min-w-0 cursor-pointer ${selected ? "is-selected" : ""} ${item.pinned ? "is-pinned" : ""} ${roomy && !compact ? "p-4 lg:p-5" : "p-4"}`} onClick={onOpen} tabIndex={0}
      onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && onOpen()}>
      <div className="flex items-start gap-3">
        {selecting && <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-[var(--accent)]" checked={!!selected} readOnly aria-label={`Select ${label}`} />}
        <div className={`min-w-0 flex-1 ${item.done ? "text-mute" : ""}`}>
          {heading && <h3 className="mb-1.5 line-clamp-2 break-words text-[17px] font-semibold leading-6">{heading}</h3>}
          <div className="flex flex-col gap-2.5 empty:hidden">
            {text && (
              <div>
                <p className={`whitespace-pre-wrap break-words text-base leading-6 [overflow-wrap:anywhere] ${compact ? "line-clamp-3" : !more && long ? "line-clamp-5" : ""}`}>{text}</p>
                {!compact && long && <button className="mt-1 min-h-6 text-sm font-medium text-accent" onClick={(e) => { e.stopPropagation(); setMore(!more); }}>{more ? "Show less" : "Show more"}</button>}
              </div>
            )}
            {item.kind === "checklist" && top.length > 0 && (compact ? (
              <div className="text-sm">
                {openRows.slice(0, 3).map((c) => <div key={c.id} className="flex items-start gap-2 py-0.5"><span aria-hidden="true" className="mt-[3px] h-4 w-4 shrink-0 rounded border border-mute" /><span className="line-clamp-1 min-w-0 break-words">{c.text}</span></div>)}
                <p className="tnum mt-1 text-xs text-mute">{item.checklist.filter((c) => c.done).length}/{item.checklist.length} done</p>
              </div>
            ) : <Checklist item={item} onChange={onChange} limit={5} />)}
            {preview && <LinkCard item={item} bare={bare} compact={compact} />}
            {srcLink && (
              <a href={href!} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()} className="flex min-w-0 items-center gap-1.5 text-[13px] text-accent hover:underline">
                <Link2 size={14} className="shrink-0" /><span className="truncate">{[meaningfulTitle(item), domain(item.url)].filter(Boolean).join(" · ")}</span>
              </a>
            )}
            {compact ? first && (first.mime.startsWith("image/") ? (
              <div className="flex items-center gap-2">
                <img src={first.url} alt={meaningfulTitle(item) || `Photo 1 of ${item.assets.filter((a) => a.mime.startsWith("image/")).length}`} loading="lazy" className="h-14 w-14 rounded-lg object-cover" />
                {item.assets.length > 1 && <span className="text-xs text-mute">+{item.assets.length - 1} more</span>}
              </div>
            ) : <div className="flex items-center gap-2 text-sm text-mute">{mediaIcon(first.mime)}<span className="min-w-0 truncate">{first.filename}</span>{item.assets.length > 1 && <span className="shrink-0 text-xs">+{item.assets.length - 1}</span>}</div>)
              : <Media item={item} />}
            {!compact && transcript && <p className="line-clamp-3 rounded-xl bg-sunk p-3 text-sm leading-5 text-mute"><span className="font-medium text-ink">Transcript · </span>{transcript}</p>}
          </div>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
        {(chips.length > 0 || (!!item.link_count && onLinked)) && (
          <div className={`flex ${!!item.link_count && onLinked && chips.length > 1 ? "max-sm:min-w-[13rem]" : ""} min-w-[7.5rem] flex-1 flex-wrap items-center gap-1.5 [&>*]:max-w-full [&>.chip]:truncate`}>
            {!!item.link_count && onLinked && (() => {
              const t = `Show ${item.link_count} linked ${item.link_count === 1 ? "item" : "items"}`;
              return <button type="button" aria-label={t} title={t} onClick={(e) => { e.stopPropagation(); onLinked(); }} onDoubleClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}
                className="-my-0.5 -ml-1 inline-flex h-7 w-6 shrink-0 cursor-pointer items-center justify-center rounded-full text-mute hover:bg-sunk hover:text-accent"><LinkIcon size={14} aria-hidden="true" /></button>;
            })()}
            {vis.map((c) => c.tag ? <TagChip key={c.k} t={c.tag} onClick={() => onTag(c.tag!.name)} /> : <span key={c.k} className="chip chip-page">{c.page}</span>)}
            {!allTags && chips.length > lim && <button className="chip chip-plus" aria-label={`Show ${chips.length - lim} more tags`} onClick={(e) => { e.stopPropagation(); setAllTags(true); }}>+{chips.length - lim}</button>}
          </div>
        )}
        <div className="ml-auto flex min-w-0 items-center gap-1.5">
          <div className="tnum flex min-w-0 flex-wrap items-center justify-end gap-x-1.5 text-xs text-mute">
            {meta.map((m, i) => <span key={i} className="inline-flex items-center gap-x-1.5">{i > 0 && <Dot />}{m}</span>)}
          </div>
          {!selecting && <ActionMenu acts={acts} name={label} />}
        </div>
      </div>
    </article>
  );
}
