// Refetch `total` items in pages of at most `max` (the backend caps limit at 200). Nothing is returned unless every page succeeds.
export async function fetchAll<T>(page: (limit: number, offset: number) => Promise<T[]>, total: number, signal?: AbortSignal, max = 200): Promise<T[]> {
  const out: T[] = [];
  while (out.length < total) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const n = Math.min(max, total - out.length);
    const r = await page(n, out.length);
    out.push(...r);
    if (r.length < n) break;
  }
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  return out;
}
