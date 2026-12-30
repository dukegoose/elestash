import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Bell, Hourglass, ChevronLeft, ChevronRight, Monitor, Moon, Sun, X } from "lucide-react";
import { meaningfulTitle } from "./titles";
import { api, type Item } from "./api";
import { applyTheme, getTheme, getUserTz, presets, type Theme } from "./util";
import { dayIn, expiryPresets, shortDay } from "./expiry";

// ---------- toast ----------
type ToastT = { msg: string; action?: { label: string; run: () => void } };
const ToastCtx = createContext<(t: ToastT) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
/** Light and dark variants are both rendered; CSS (.dark) shows one. `mark` is the elephant alone, otherwise the full lockup. */
export function Logo({ mark, className = "" }: { mark?: boolean; className?: string }) {
  const n = mark ? "mark" : "logo";
  return <>
    <img src={`/${n}-light.svg`} alt="Elestash" className={`logo-light w-auto ${className}`} />
    <img src={`/${n}-dark.svg`} alt="" aria-hidden="true" className={`logo-dark w-auto ${className}`} />
  </>;
}

export function ToastHost({ children }: { children: ReactNode }) {
  const [t, setT] = useState<ToastT | null>(null);
  const timer = useRef<number>(0);
  const push = (n: ToastT) => { setT(n); clearTimeout(timer.current); timer.current = window.setTimeout(() => setT(null), 6000); };
  return (
    <ToastCtx.Provider value={push}>
      {children}
      {t && (
        <div role="status" className="frost fixed left-1/2 z-[70] -translate-x-1/2 bottom-[calc(88px+env(safe-area-inset-bottom))] lg:bottom-8 flex items-center gap-4 rounded-full border border-line px-5 py-2.5 text-sm shadow-lg" style={{ animation: "rise .2s" }}>
          <span>{t.msg}</span>
          {t.action && <button className="font-semibold text-accent" onClick={() => { t.action!.run(); setT(null); }}>{t.action.label}</button>}
        </div>
      )}
    </ToastCtx.Provider>
  );
}

// ---------- theme switcher (localStorage instantly, server best-effort) ----------
export function ThemeSwitch({ compact }: { compact?: boolean }) {
  const [t, setT] = useState<Theme>(getTheme());
  const set = (n: Theme) => { setT(n); applyTheme(n); api.putSettings({ theme: n }).catch(() => {}); };
  const opts: [Theme, typeof Sun, string][] = [["light", Sun, "Light"], ["dark", Moon, "Dark"], ["system", Monitor, "System"]];
  return (
    <div role="radiogroup" aria-label="Theme" className="inline-flex rounded-lg bg-sunk p-0.5">
      {opts.map(([k, I, l]) => (
        <button key={k} role="radio" aria-checked={t === k} aria-label={l} title={l} onClick={() => set(k)}
          className={`flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium ${t === k ? "bg-card shadow-sm text-ink" : "text-mute"}`}>
          <I size={14} />{!compact && l}
        </button>
      ))}
    </div>
  );
}

export function Switch({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button role="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)}
      className={`relative h-[31px] w-[51px] shrink-0 rounded-full transition-colors ${on ? "bg-[#34C759]" : "bg-sunk border border-line"}`}>
      <span className={`absolute top-[2px] h-[27px] w-[27px] rounded-full bg-white shadow transition-all ${on ? "left-[22px]" : "left-[2px]"}`} />
    </button>
  );
}

// ---------- reminder picker ----------
export function ReminderPicker({ onPick, onClose }: { onPick: (d: Date) => void; onClose: () => void }) {
  const [custom, setCustom] = useState("");
  return (
    <div className="card absolute z-30 mt-2 w-60 p-2 shadow-xl" onKeyDown={(e) => e.key === "Escape" && onClose()}>
      {presets().map((p) => (
        <button key={p.label} className="flex min-h-11 w-full items-center justify-between rounded-lg px-3 text-left text-sm hover:bg-sunk" onClick={() => onPick(p.date)}>
          {p.label}<span className="tnum text-xs text-mute">{p.date.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })}</span>
        </button>
      ))}
      <div className="mt-1 flex gap-2 border-t border-line p-2">
        <input type="datetime-local" aria-label="Custom time" className="input !min-h-9 !text-sm" value={custom} onChange={(e) => setCustom(e.target.value)} />
        <button className="btn btn-primary" disabled={!custom} onClick={() => onPick(new Date(custom))}>Set</button>
      </div>
    </div>
  );
}
export function ReminderButton({ onPick, label }: { onPick: (d: Date) => void; label?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="relative inline-block">
      {label ? <button className="btn" onClick={() => setOpen(!open)}><Bell size={15} />{label}</button>
        : <button className="icon-btn" aria-label="Remind me" title="Remind me" onClick={() => setOpen(!open)}><Bell size={18} /></button>}
      {open && <ReminderPicker onClose={() => setOpen(false)} onPick={(d) => { setOpen(false); onPick(d); }} />}
    </span>
  );
}

/** Picks an expiration day (YYYY-MM-DD in the account timezone) or null for Never. */
export function ExpiryPicker({ current, onPick, onClose }: { current?: string | null; onPick: (day: string | null) => void; onClose: () => void }) {
  const tz = getUserTz(), [custom, setCustom] = useState("");
  const tomorrow = expiryPresets(tz)[0].day;
  return (
    <div className="card w-64 p-2 shadow-xl" onKeyDown={(e) => e.key === "Escape" && onClose()}>
      {expiryPresets(tz).map((p) => (
        <button key={p.label} className="flex min-h-11 w-full items-center justify-between rounded-lg px-3 text-left text-sm hover:bg-sunk" onClick={() => onPick(p.day)}>
          {p.label}<span className="tnum text-xs text-mute">{shortDay(p.day)}</span>
        </button>
      ))}
      {current && <button className="flex min-h-11 w-full items-center rounded-lg px-3 text-left text-sm hover:bg-sunk" onClick={() => onPick(null)}>Never</button>}
      <div className="mt-1 flex gap-2 border-t border-line p-2">
        <input type="date" aria-label="Pick a date" min={dayIn(new Date(), tz)} className="input !min-h-9 !text-sm" value={custom} onChange={(e) => setCustom(e.target.value)} />
        <button className="btn btn-primary" disabled={!custom} onClick={() => onPick(custom)}>Set</button>
      </div>
      <p className="px-2 pb-1 text-xs text-mute">Moves to Trash on this date. You can restore it for 30 days. Restoring keeps it permanently. Ends at midnight, {tz}.</p>
    </div>
  );
}
export function ExpiryButton({ current, onPick, label }: { current?: string | null; onPick: (day: string | null) => void; label?: string }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLSpanElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  useLayoutEffect(() => {
    if (!open || !wrap.current || !pop.current) return;
    const place = () => {
      const b = wrap.current!.getBoundingClientRect();
      const h = pop.current!.offsetHeight, w = pop.current!.offsetWidth;
      const below = b.bottom + 8;
      const top = below + h <= window.innerHeight - 8 ? below : Math.max(8, b.top - h - 8);
      const left = Math.min(Math.max(8, b.left), window.innerWidth - w - 8);
      setPos({ top, left });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open]);
  return (
    <span ref={wrap} className="relative inline-block">
      {label ? <button className="btn" onClick={() => setOpen(!open)}><Hourglass size={15} />{label}</button>
        : <button className="icon-btn icon-btn-label" aria-label="Set expiration" aria-expanded={open} title="Expires" onClick={() => setOpen(!open)}><Hourglass size={18} /><span className="text-xs">Expires</span></button>}
      {open && <div ref={pop} className="fixed z-40" style={pos ? { top: pos.top, left: pos.left } : { top: 0, left: 0, visibility: "hidden" }}>
        <ExpiryPicker current={current} onClose={() => setOpen(false)} onPick={(d) => { setOpen(false); onPick(d); }} />
      </div>}
    </span>
  );
}

// ---------- lightbox ----------
export function Lightbox({ item, start = 0, onClose }: { item: Item; start?: number; onClose: () => void }) {
  const imgs = item.assets.filter((a) => a.mime.startsWith("image/")), list = imgs.length ? imgs : item.assets;
  const [i, setI] = useState(Math.min(start, list.length - 1));
  const go = (d: number) => setI((x) => (x + d + list.length) % list.length);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } else if (e.key === "ArrowLeft") go(-1); else if (e.key === "ArrowRight") go(1); };
    window.addEventListener("keydown", k, true); // capture: Escape closes only the Lightbox, not a Drawer under it
    return () => window.removeEventListener("keydown", k, true);
  }, [onClose, list.length]);
  const a = list[i];
  if (!list.length || !a) return null;
  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/85 p-4" onClick={(e) => { e.stopPropagation(); onClose(); }} role="dialog" aria-modal="true" aria-label="Media viewer">
      <button className="absolute right-4 top-4 rounded-full bg-white/15 p-2 text-white" aria-label="Close" onClick={onClose}><X /></button>
      {list.length > 1 && <>
        <button className="absolute left-3 top-1/2 -translate-y-1/2 rounded-full bg-white/15 p-2 text-white" aria-label="Previous photo" onClick={(e) => { e.stopPropagation(); go(-1); }}><ChevronLeft /></button>
        <button className="absolute right-3 top-1/2 -translate-y-1/2 rounded-full bg-white/15 p-2 text-white" aria-label="Next photo" onClick={(e) => { e.stopPropagation(); go(1); }}><ChevronRight /></button>
        <span className="tnum absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full bg-black/50 px-3 py-1 text-sm text-white" aria-live="polite">{i + 1} / {list.length}</span>
      </>}
      <div onClick={(e) => e.stopPropagation()} className="max-h-full max-w-full">
        {a.mime.startsWith("video") ? <video key={a.id} src={a.url} controls autoPlay className="max-h-[90vh] max-w-full rounded-lg" />
          : <img key={a.id} src={a.url} alt={meaningfulTitle(item) || `Photo ${i + 1} of ${list.length}`} className="max-h-[90vh] max-w-full rounded-lg object-contain" />}
      </div>
    </div>
  );
}
