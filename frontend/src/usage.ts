export type Usage = { stashes: number; archived: number; trash: number; total_bytes: number; trash_bytes: number };

/** Decimal units like bytes() in util.ts, but 0 stays "0 B" and GB exists. */
export function usageBytes(n: number): string {
  if (!(n > 0)) return "0 B";
  if (n < 1e3) return `${Math.round(n)} B`;
  if (n < 1e6) return `${(n / 1e3).toFixed(1)} KB`;
  if (n < 1e9) return `${(n / 1e6).toFixed(1)} MB`;
  return `${(n / 1e9).toFixed(1)} GB`;
}

const count = (n: number, one: string, many: string) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Row text for Settings: null usage = still loading ("…") or failed ("Unavailable"). */
export function usageRows(u: Usage | null, failed: boolean) {
  if (!u) { const v = failed ? "Unavailable" : "…"; return { stashes: v, storage: v, stashHint: undefined, storageHint: undefined }; }
  return {
    stashes: u.stashes.toLocaleString(),
    stashHint: u.archived ? `Includes ${u.archived.toLocaleString()} archived` : undefined,
    storage: `About ${usageBytes(u.total_bytes)}`,
    storageHint: u.trash ? `Trash: ${count(u.trash, "item", "items")}, ${usageBytes(u.trash_bytes)}` : undefined,
  };
}
