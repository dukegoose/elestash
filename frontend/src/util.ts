import { useEffect, useState } from "react";
import { themeColor } from "./themeColor";

export const wantsWeekday = () => localStorage.getItem("weekday") === "1";
export const ago = (iso: string) => {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "Just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 604800) return `${Math.floor(s / 86400)}d ago`;
  return new Date(iso).toLocaleDateString(undefined, { ...(wantsWeekday() && { weekday: "short" }), month: "short", day: "numeric", year: "numeric" });
};
export const exact = (iso: string) => new Date(iso).toLocaleString(undefined, wantsWeekday() ? { weekday: "short", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" } : undefined);
let userTz: string | undefined; // the account timezone from Settings, so reminder times match what the server uses
export const setUserTz = (z?: string) => { userTz = z; };
export const getUserTz = () => userTz || "UTC"; // the server falls back to UTC too
export const when = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { timeZone: userTz, weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
export const host = (u: string) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return u; } };
export const bytes = (n: number) => (n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB");
export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));

const EXT: Record<string, string> = {
  "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/heic": "heic",
  "audio/webm": "webm", "audio/mp4": "m4a", "audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/wav": "wav", "video/webm": "webm",
  "video/mp4": "mp4", "video/quicktime": "mov", "application/pdf": "pdf",
};
/** Backend validates by extension; clipboard/recorder blobs often have none. */
export function named(f: File | Blob, fallback = "file"): File {
  const orig = (f as File).name || "";
  if (/\.\w{2,5}$/.test(orig)) return f as File;
  const ext = EXT[f.type.split(";")[0]] ?? "bin";
  return new File([f], `${orig || fallback}.${ext}`, { type: f.type });
}

// ---- reminder presets ----
export const presets = () => {
  const now = Date.now(), t = new Date();
  t.setDate(t.getDate() + 1); t.setHours(9, 0, 0, 0);
  return [
    { label: "In 1 hour", date: new Date(now + 3600e3) },
    { label: "Tomorrow 9am", date: t },
    { label: "In 1 day", date: new Date(now + 86400e3) },
    { label: "In 1 week", date: new Date(now + 7 * 86400e3) },
  ];
};

export function useLocal<T>(key: string, init: T) {
  const [v, setV] = useState<T>(() => { try { return JSON.parse(localStorage.getItem(key) ?? "") as T; } catch { return init; } });
  useEffect(() => localStorage.setItem(key, JSON.stringify(v)), [key, v]);
  return [v, setV] as const;
}

// ---- theme ----
// Light/dark/system sync to the server. Extra palettes, fonts and weekday names are per-device (localStorage only).
export type Theme = "light" | "dark" | "system";
export const PALETTES: Record<string, { label: string; dark: boolean }> = {
  ink: { label: "Ink", dark: true }, navy: { label: "Navy", dark: true }, cream: { label: "Cream", dark: false }, paper: { label: "Paper", dark: false },
};
export const FONTS: Record<string, string> = { sans: "Sans", serif: "Serif", mono: "Mono", rounded: "Rounded" };
export const getTheme = () => (localStorage.getItem("theme") as Theme) || "system";
export const getPalette = () => { const p = localStorage.getItem("palette") || ""; return p in PALETTES ? p : ""; };
export const getFont = () => { const f = localStorage.getItem("font") || "sans"; return f in FONTS ? f : "sans"; };
export function paint() {
  const p = getPalette(), t = getTheme(), el = document.documentElement;
  const dark = p ? PALETTES[p].dark : t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  el.classList.toggle("dark", dark);
  p ? el.setAttribute("data-palette", p) : el.removeAttribute("data-palette");
  el.setAttribute("data-font", getFont());
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", themeColor(p, dark));
}
export function applyTheme(t: Theme, keepPalette = false) {
  localStorage.setItem("theme", t);
  if (!keepPalette) localStorage.removeItem("palette"); // picking Light/Dark/System leaves any extra palette
  paint();
}
export const setPalette = (p: string) => { p ? localStorage.setItem("palette", p) : localStorage.removeItem("palette"); paint(); };
export const setFont = (f: string) => { localStorage.setItem("font", f); paint(); };
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", paint);
