export type UpdateInfo = { available: boolean; latest: string | null; current: string };
export const CHANGELOG_URL = "https://github.com/dukegoose/elestash/blob/main/CHANGELOG.md";

/** Only a real, strictly newer result shows the notice. */
export const pending = (u: UpdateInfo | null): u is UpdateInfo & { latest: string } => !!u && u.available && !!u.latest;
export const updateLines = (u: { latest: string; current: string }) => [`Update available: v${u.latest}`, `(you have v${u.current})`] as const;
export const updateLabel = (u: { latest: string; current: string }) => updateLines(u).join(" ");
export const openChangelog = () => { window.open(CHANGELOG_URL, "_blank", "noopener,noreferrer"); };

/** Reads the server's cached result now, shortly after the startup check, then hourly. Errors are ignored. Returns a cleanup function. */
export function pollUpdate(load: () => Promise<UpdateInfo>, set: (u: UpdateInfo | null) => void, delays = [0, 15_000], every = 3_600_000): () => void {
  let dead = false;
  const run = () => load().then((u) => { if (!dead) set(u); }).catch(() => {});
  const ids: ReturnType<typeof setTimeout>[] = delays.map((d) => setTimeout(run, d));
  const iv = setInterval(run, every);
  return () => { dead = true; ids.forEach(clearTimeout); clearInterval(iv); };
}
