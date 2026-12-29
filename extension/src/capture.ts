export type PageSnapshot = {
  title: string;
  url: string;
  description: string;
  author: string;
  site_name: string;
  language: string;
  canonical_url: string;
  selection: string;
};

/**
 * Self-contained: injected with scripting.executeScript, so it must not reference module scope.
 * Reads metadata only; never touches form fields, password inputs or contenteditable text.
 */
export function extractPageSnapshot(doc: Document = document): PageSnapshot {
  const meta = (...names: string[]): string => {
    for (const n of names) {
      const el = doc.querySelector(`meta[name="${n}" i], meta[property="${n}" i]`);
      const v = el?.getAttribute("content")?.trim();
      if (v) return v;
    }
    return "";
  };
  const isPrivate = (node: Node | null): boolean => {
    let el: Element | null = node instanceof Element ? node : (node?.parentElement ?? null);
    while (el) {
      if (el.matches('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return true;
      el = el.parentElement;
    }
    return false;
  };
  let selection = "";
  const sel = doc.defaultView?.getSelection();
  if (sel && !sel.isCollapsed && sel.rangeCount > 0) {
    const r = sel.getRangeAt(0);
    if (!isPrivate(r.startContainer) && !isPrivate(r.endContainer) && !isPrivate(r.commonAncestorContainer)) {
      selection = sel.toString().trim();
    }
  }
  const canonical = doc.querySelector('link[rel="canonical" i]')?.getAttribute("href") ?? "";
  let canonical_url = "";
  try {
    if (canonical) canonical_url = new URL(canonical, doc.baseURI).href;
  } catch {
    /* ignore bad canonical */
  }
  return {
    title: (doc.title || meta("og:title", "twitter:title")).trim(),
    url: doc.location?.href ?? "",
    description: meta("description", "og:description", "twitter:description").slice(0, 1000),
    author: meta("author", "article:author").slice(0, 1000),
    site_name: meta("og:site_name", "application-name").slice(0, 1000),
    language: (doc.documentElement.lang || meta("og:locale")).slice(0, 1000),
    canonical_url,
    selection,
  };
}
