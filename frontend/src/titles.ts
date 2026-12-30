// Shared, pure title rules for the drawer, related rows, print and (batch B) cards. See .design-ref/plan.md.
import type { Item } from "./api";

type T = Pick<Item, "title" | "body" | "content" | "kind" | "url" | "source" | "meta" | "assets" | "checklist">;

const norm = (s: string) => s.replace(/\s+/g, " ").trim().toLowerCase();
const unmark = (s: string) => s.replace(/^\s*(?:[-*•]\s*)?(?:\[[ xX]\]\s*)?/, "");
const firstLine = (s: string) => (s || "").split(/\r?\n/).find((l) => l.trim()) ?? "";

/** True when `title` equals the first non-empty line of `text`, or its first 80 characters (the generated-title length). */
function dupOfLine(title: string, text: string): boolean {
  const t = norm(title), l = firstLine(text);
  if (!t || !l) return false;
  const ts = [t, norm(unmark(title))];
  return [l, l.slice(0, 80), unmark(l), unmark(l).slice(0, 80)].some((c) => ts.includes(norm(c)));
}

const bodyText = (it: T) => it.body || "";
const browserType = (it: T): string => (it.meta?.browser?.type as string) || "";
const hasOther = (it: T) => !!(it.body.trim() || it.content?.trim() || it.checklist.length || it.assets.length || it.url);
const isDupOfContent = (it: T) =>
  dupOfLine(it.title, bodyText(it)) || it.checklist.some((c, i) => i === 0 && dupOfLine(it.title, c.text));
const isFileName = (it: T) => !!norm(it.title) && it.assets.some((a) => norm(a.filename) === norm(it.title));

/** A note that is not a link, email or media item: it never shows a title. */
export const isPlainNote = (it: T) => it.kind === "note" && it.source !== "email" && !it.url && !it.assets.length && !browserType(it);

export const domain = (url: string | null | undefined) => { try { return new URL(url || "").hostname.replace(/^www\./, ""); } catch { return ""; } };

/** Title that adds information for a non-note item (drawer editable title). Links keep a title distinct from body and URL. */
export function meaningfulTitle(it: T): string | null {
  const title = it.title.trim();
  if (!title) return null;
  if (isPlainNote(it)) return hasOther(it) ? null : title; // never blank
  if (!hasOther(it)) return title; // title-only item: the title is the main text
  if (it.source === "email") return norm(title) === "(no subject)" || dupOfLine(title, bodyText(it)) ? null : title;
  if (it.url && (it.kind === "link" || !it.assets.length)) {
    return norm(title) === norm(it.url) || dupOfLine(title, bodyText(it)) ? null : title;
  }
  if (browserType(it) === "image" || isFileName(it) || isDupOfContent(it)) return null;
  return title;
}

/** Heading to show above the content on a card or print: null when there should be none. Links use previewTitle instead. */
export const cardHeading = (it: T): string | null => (it.kind === "link" ? null : meaningfulTitle(it));

/** One title for the link preview: item title if distinct, else preview title, else the domain. */
export const previewTitle = (it: T): string =>
  meaningfulTitle(it) || String(it.meta?.title || "").trim() || domain(it.url) || it.url || "";

/** Short label for related rows and accessibility: meaningful title, else excerpt (60 chars), file name, domain, or type. */
export function shortLabel(it: T): string {
  const t = meaningfulTitle(it);
  if (t) return t.slice(0, 60);
  const ex = unmark(firstLine(it.body) || firstLine(it.content) || it.checklist[0]?.text || "").trim().slice(0, 60);
  return ex || it.assets[0]?.filename || (it.kind === "link" ? previewTitle(it).slice(0, 60) : "") || domain(it.url) || it.kind || "item";
}

export const isSelection = (it: T) => browserType(it) === "selection";

/** Source shown in the card footer: nothing for web, plain text for the rest. */
const SOURCES: Record<string, string> = { browser: "Browser", email: "Email", telegram: "Telegram", slack: "Slack", shortcut: "Shortcut", api: "API" };
export const sourceLabel = (source: string) => (source === "web" ? "" : SOURCES[source] ?? (source ? source[0].toUpperCase() + source.slice(1) : ""));

const AUTO_TAGS = new Set(["web", "note", "link", "image", "file", "voice", "video", "checklist", "email", "browser", "telegram", "slack", "shortcut", "api"]);
/** True for automatic source/type tags that only repeat the item's own properties. Manual and keyword tags stay. */
export const repeatsProperty = (it: T, t: { name: string; auto: boolean }) => t.auto && (AUTO_TAGS.has(t.name) || t.name === it.source || t.name === it.kind);

/** Text to show as the card's main text: title-only items show their title; links hide a body that is just the URL. */
export function cardText(it: T): string {
  const body = it.body.trim(), has = (it.content || "").trim() || it.checklist.length || it.assets.length || it.url;
  if (it.kind === "checklist" && it.checklist.length) return "";
  if (it.kind === "link" && it.url && norm(body) === norm(it.url)) return "";
  if (body) return it.body;
  if (has) return it.assets.length || it.url ? "" : it.content;
  return it.title.trim();
}

/** Only http(s) URLs may become an href; anything else (javascript:, data:) renders as plain text. */
export const safeHref = (u?: string | null): string | null => { try { const x = new URL(String(u)); return /^https?:$/.test(x.protocol) ? x.href : null; } catch { return null; } };
