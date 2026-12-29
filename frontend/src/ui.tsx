import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Bell, Monitor, Moon, Sun, X } from "lucide-react";
import { api, type Item } from "./api";
import { applyTheme, getTheme, presets, type Theme } from "./util";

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

// ---------- lightbox ----------
export function Lightbox({ item, onClose }: { item: Item; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const a = item.assets[0];
  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/85 p-4" onClick={onClose} role="dialog" aria-label="Media viewer">
      <button className="absolute right-4 top-4 rounded-full bg-white/15 p-2 text-white" aria-label="Close" onClick={onClose}><X /></button>
      <div onClick={(e) => e.stopPropagation()} className="max-h-full max-w-full">
        {a.mime.startsWith("video") ? <video src={a.url} controls autoPlay className="max-h-[90vh] max-w-full rounded-lg" />
          : <img src={a.url} alt={item.title} className="max-h-[90vh] max-w-full rounded-lg object-contain" />}
      </div>
    </div>
  );
}
