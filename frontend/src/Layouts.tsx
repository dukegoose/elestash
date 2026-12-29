import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight } from "lucide-react";
import { api, type Item, type Reminder } from "./api";

export type Layout = "list" | "board" | "calendar" | "flex";
export const LAYOUTS: [Layout, string][] = [["list", "List"], ["board", "Board"], ["calendar", "Calendar"], ["flex", "Flex"]];
export const COLORS: [string, string][] = [["red", "#c0392b"], ["orange", "#d9730d"], ["yellow", "#c9a227"], ["green", "#2f8f5b"], ["teal", "#1f8a8a"], ["blue", "#2f6fd0"], ["purple", "#7b4fc4"], ["pink", "#c8467f"], ["gray", "#6b7280"]];

/** Tints are mixed with the theme's own colours, so text stays readable in light and dark. */
export function colorStyle(it: Pick<Item, "color" | "color_target">): React.CSSProperties | undefined {
  const c = it.color;
  if (!c || !/^#[0-9a-f]{6}$/i.test(c)) return undefined;
  if (it.color_target === "text") return { color: `color-mix(in srgb, ${c} 70%, var(--ink))` };
  if (it.color_target === "border") return { border: `2px solid ${c}` };
  return { background: `color-mix(in srgb, ${c} 16%, var(--card))` };
}

export function LayoutSwitch({ value, onChange }: { value: Layout; onChange: (l: Layout) => void }) {
  return (
    <div role="radiogroup" aria-label="View" className="inline-flex rounded-lg bg-sunk p-0.5">
      {LAYOUTS.map(([k, l]) => (
        <button key={k} role="radio" aria-checked={value === k} onClick={() => onChange(k)}
          className={`min-h-8 rounded-md px-2.5 text-xs font-medium ${value === k ? "bg-card text-ink shadow-sm" : "text-mute"}`}>{l}</button>
      ))}
    </div>
  );
}

export function ColorPicker({ item, onSet }: { item: Item; onSet: (color: string, target: string) => void }) {
  const target = item.color_target || "card";
  return (
    <div className="space-y-2">
      <div role="group" aria-label="Color target" className="inline-flex rounded-lg bg-sunk p-0.5">
        {["card", "text", "border"].map((t) => (
          <button key={t} aria-pressed={target === t} onClick={() => onSet(item.color || "", t)}
            className={`min-h-8 rounded-md px-3 text-xs font-medium capitalize ${target === t ? "bg-card text-ink shadow-sm" : "text-mute"}`}>{t}</button>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {COLORS.map(([n, c]) => (
          <button key={n} aria-label={`Color ${n}`} aria-pressed={item.color === c} title={n} onClick={() => onSet(c, target)}
            className={`h-8 w-8 rounded-full border-2 ${item.color === c ? "border-ink" : "border-transparent"}`} style={{ background: c }} />
        ))}
        <button className="btn !min-h-8" disabled={!item.color} onClick={() => onSet("", target)}>Clear</button>
      </div>
    </div>
  );
}

/** Pull down from the top of the scroller to refresh (touch only; desktop has the sync-free poll and reload). */
export function usePullRefresh(el: React.RefObject<HTMLElement | null>, onRefresh: () => void) {
  const [pull, setPull] = useState(0);
  const y0 = useRef<number | null>(null), last = useRef(0), cb = useRef(onRefresh);
  cb.current = onRefresh;
  useEffect(() => {
    const n = el.current;
    if (!n) return;
    const start = (e: TouchEvent) => { y0.current = n.scrollTop <= 0 ? e.touches[0].clientY : null; };
    const move = (e: TouchEvent) => { if (y0.current !== null) { last.current = Math.max(0, Math.min(90, (e.touches[0].clientY - y0.current) / 2)); setPull(last.current); } };
    const end = () => { if (y0.current !== null && last.current >= 45) cb.current(); y0.current = null; last.current = 0; setPull(0); };
    n.addEventListener("touchstart", start, { passive: true }); n.addEventListener("touchmove", move, { passive: true });
    n.addEventListener("touchend", end); n.addEventListener("touchcancel", end);
    return () => { n.removeEventListener("touchstart", start); n.removeEventListener("touchmove", move); n.removeEventListener("touchend", end); n.removeEventListener("touchcancel", end); };
  }, [el]);
  return pull;
}

type Render = (it: Item) => ReactNode;

export function FlexView({ items, render }: { items: Item[]; render: Render }) {
  return <div className="columns-1 gap-3 sm:columns-2 xl:columns-3">{items.map((it) => <div key={it.id} className="mb-3 break-inside-avoid">{render(it)}</div>)}</div>;
}

/** Columns are the selected tags, or Not done / Done. Cards move with the arrow buttons or by dragging onto a column. */
export function BoardView({ items, tags, render, onMove }: { items: Item[]; tags: string[]; render: Render; onMove: (it: Item, from: string, to: string) => void }) {
  const cols = tags.length ? tags : ["Not done", "Done"];
  const inCol = (it: Item, c: string) => (tags.length ? it.tags.some((t) => t.name === c) : (c === "Done") === it.done);
  const [over, setOver] = useState("");
  const from = (it: Item) => (tags.length ? cols.find((c) => inCol(it, c)) ?? "" : it.done ? "Done" : "Not done");
  return (
    <div className="flex snap-x gap-3 overflow-x-auto pb-2">
      {cols.map((c, ci) => (
        <section key={c} aria-label={c} className={`w-72 shrink-0 snap-start space-y-2 rounded-2xl bg-sunk p-2 ${over === c ? "ring-2 ring-[var(--accent)]" : ""}`}
          onDragOver={(e) => { if (e.dataTransfer.types.includes("application/x-elestash-item")) { e.preventDefault(); setOver(c); } }}
          onDragLeave={() => setOver("")}
          onDrop={(e) => { setOver(""); const it = items.find((x) => x.id === +e.dataTransfer.getData("application/x-elestash-item")); if (it && !inCol(it, c)) { e.preventDefault(); onMove(it, from(it), c); } }}>
          <h2 className="px-2 pt-1 text-sm font-semibold">{tags.length ? `#${c}` : c} <span className="tnum text-mute">{items.filter((i) => inCol(i, c)).length}</span></h2>
          {items.filter((i) => inCol(i, c)).map((it) => (
            <div key={it.id}>
              {render(it)}
              <div className="mt-1 flex justify-between px-1">
                <button className="icon-btn !h-9 !w-9" aria-label={`Move to ${cols[ci - 1]}`} disabled={ci === 0} onClick={() => onMove(it, c, cols[ci - 1])}><ArrowLeft size={16} /></button>
                <button className="icon-btn !h-9 !w-9" aria-label={`Move to ${cols[ci + 1]}`} disabled={ci === cols.length - 1} onClick={() => onMove(it, c, cols[ci + 1])}><ArrowRight size={16} /></button>
              </div>
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}

const dayKey = (d: Date) => `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;

/** Month grid; a day holds items created that day and reminders due that day. */
export function CalendarView({ items, render, onOpen }: { items: Item[]; render: Render; onOpen: (id: number) => void }) {
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [day, setDay] = useState(dayKey(new Date()));
  const [rems, setRems] = useState<Reminder[]>([]);
  useEffect(() => { Promise.all([api.reminders("upcoming"), api.reminders("past")]).then(([a, b]) => setRems([...a, ...b])).catch(() => {}); }, []);
  const by = new Map<string, { items: Item[]; rems: Reminder[] }>();
  const slot = (k: string) => { if (!by.has(k)) by.set(k, { items: [], rems: [] }); return by.get(k)!; };
  items.forEach((i) => slot(dayKey(new Date(i.created_at))).items.push(i));
  rems.forEach((r) => slot(dayKey(new Date(r.due_at))).rems.push(r));
  const lead = month.getDay(), days = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const cur = by.get(day);
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <button className="icon-btn" aria-label="Previous month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}><ChevronLeft size={18} /></button>
        <h2 className="font-semibold">{month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</h2>
        <button className="icon-btn" aria-label="Next month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}><ChevronRight size={18} /></button>
      </div>
      <div className="grid grid-cols-7 gap-1 text-center text-xs text-mute">{["S", "M", "T", "W", "T", "F", "S"].map((d, i) => <span key={i}>{d}</span>)}</div>
      <div className="grid grid-cols-7 gap-1">
        {Array.from({ length: lead }, (_, i) => <span key={`b${i}`} />)}
        {Array.from({ length: days }, (_, i) => {
          const k = dayKey(new Date(month.getFullYear(), month.getMonth(), i + 1)), s = by.get(k);
          return (
            <button key={k} aria-pressed={day === k} aria-label={`${month.toLocaleDateString(undefined, { month: "long" })} ${i + 1}: ${s?.items.length ?? 0} items, ${s?.rems.length ?? 0} reminders`}
              onClick={() => setDay(k)} className={`card flex min-h-14 flex-col items-center justify-start gap-0.5 p-1 text-sm ${day === k ? "ring-2 ring-[var(--accent)]" : ""}`}>
              <span className="tnum">{i + 1}</span>
              {s && <span className="tnum text-[10px] text-accent">{s.items.length ? `${s.items.length} ▪` : ""}{s.rems.length ? ` ${s.rems.length} ⏰` : ""}</span>}
            </button>
          );
        })}
      </div>
      <div className="space-y-2">
        {cur?.rems.map((r) => <button key={r.id} className="card block w-full p-3 text-left text-sm" onClick={() => r.item_id && onOpen(r.item_id)}>⏰ {r.title || "Reminder"} · {new Date(r.due_at).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}</button>)}
        {cur?.items.map((it) => <div key={it.id}>{render(it)}</div>)}
        {!cur && <p className="py-6 text-center text-sm text-mute">Nothing on this day.</p>}
      </div>
    </div>
  );
}
