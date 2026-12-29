import { useEffect, useState } from "react";

export const ago = (iso: string) => {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "Just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 604800) return `${Math.floor(s / 86400)}d ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
};
export const exact = (iso: string) => new Date(iso).toLocaleString();
export const when = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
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
export type Theme = "light" | "dark" | "system";
export const getTheme = () => (localStorage.getItem("theme") as Theme) || "system";
export function applyTheme(t: Theme) {
  localStorage.setItem("theme", t);
  const dark = t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => applyTheme(getTheme()));
