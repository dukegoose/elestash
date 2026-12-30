import { test } from "node:test";
import assert from "node:assert/strict";
import { cardHeading, cardText, meaningfulTitle, previewTitle, repeatsProperty, shortLabel, sourceLabel, isPlainNote } from "./titles.ts";

const mk = (o: Record<string, any> = {}) => ({ title: "", body: "", content: "", kind: "note", url: null, source: "web", meta: {}, assets: [], checklist: [], ...o }) as any;
const asset = (filename: string, kind = "image") => ({ id: "a", filename, mime: "", size: 1, kind, url: "" });
const row = (text: string) => ({ id: 1, text });

test("generated title is hidden", () => assert.equal(cardHeading(mk({ kind: "file", title: "Pay rent", body: "Pay rent\nby Friday", assets: [asset("x.pdf", "pdf")] })), null));
test("80-character generated title is hidden", () => {
  const line = "x".repeat(120);
  assert.equal(cardHeading(mk({ kind: "file", title: line.slice(0, 80), body: line, assets: [asset("a.txt", "text")] })), null);
});
test("distinct title is shown (non-note)", () => assert.equal(cardHeading(mk({ kind: "file", title: "Lease", body: "Pay rent", assets: [asset("a.pdf", "pdf")] })), "Lease"));
test("short title is not hidden just because the body starts with the same letters", () =>
  assert.equal(cardHeading(mk({ kind: "file", title: "Pay", body: "Pay rent", assets: [asset("a.pdf", "pdf")] })), "Pay"));
test("empty title", () => assert.equal(cardHeading(mk({ kind: "file", body: "hi", assets: [asset("a.pdf")] })), null));
test("title-only item shows its title", () => {
  assert.equal(cardHeading(mk({ title: "Only title" })), "Only title");
  assert.equal(cardHeading(mk({ kind: "checklist", title: "Only" })), "Only");
});
test("notes never show a typed title", () => {
  assert.ok(isPlainNote(mk()));
  assert.equal(cardHeading(mk({ title: "My custom title", body: "Something else" })), null);
  assert.equal(shortLabel(mk({ title: "My custom title", body: "Something else" })), "Something else");
});
test("checklist: derived title hidden, list name shown", () => {
  assert.equal(cardHeading(mk({ kind: "checklist", title: "Milk", checklist: [row("Milk"), row("Eggs")] })), null);
  assert.equal(cardHeading(mk({ kind: "checklist", title: "Groceries", checklist: [row("Milk")] })), "Groceries");
});
test("checklist conversion: markers are ignored", () => {
  assert.equal(cardHeading(mk({ kind: "checklist", title: "- [ ] Milk", checklist: [row("Milk")] })), null);
  assert.equal(cardHeading(mk({ kind: "checklist", title: "Milk", body: "- [x] Milk\n- Eggs", checklist: [row("Eggs")] })), null);
});
test("email without subject", () => {
  assert.equal(cardHeading(mk({ source: "email", title: "(no subject)", body: "Hello there" })), null);
  assert.equal(cardHeading(mk({ source: "email", title: "(no subject)" })), "(no subject)");
  assert.equal(cardHeading(mk({ source: "email", title: "Invoice", body: "Hello" })), "Invoice");
  assert.equal(cardHeading(mk({ source: "email", title: "Hello", body: "Hello\nmore" })), null);
});
test("link with preview", () => {
  const it = mk({ kind: "link", url: "https://example.com/a", title: "Page", meta: { title: "Page" } });
  assert.equal(cardHeading(it), null);
  assert.equal(previewTitle(it), "Page");
  assert.equal(previewTitle(mk({ kind: "link", url: "https://example.com/a", title: "https://example.com/a", meta: { title: "Preview" } })), "Preview");
});
test("link without preview falls back to domain", () => {
  assert.equal(previewTitle(mk({ kind: "link", url: "https://www.example.com/a", title: "https://www.example.com/a" })), "example.com");
});
test("renamed link keeps the user's title", () => {
  const it = mk({ kind: "link", url: "https://example.com/a", title: "My name", meta: { title: "Page" } });
  assert.equal(previewTitle(it), "My name");
  assert.equal(meaningfulTitle(it), "My name");
});
test("browser selection: title is the page title", () => {
  const it = mk({ kind: "link", source: "browser", url: "https://example.com/p", title: "Page title", body: "selected text", meta: { browser: { type: "selection" } } });
  assert.equal(previewTitle(it), "Page title");
  assert.equal(shortLabel(it), "Page title");
});
test("browser image hides page title and file name", () => {
  const it = mk({ kind: "image", source: "browser", url: "https://example.com/p", title: "Page title", assets: [asset("image.png")], meta: { browser: { type: "image" } } });
  assert.equal(cardHeading(it), null);
  assert.equal(shortLabel(it), "image.png");
  assert.equal(cardHeading(mk({ kind: "image", title: "upload.png", assets: [asset("upload.png")] })), null);
});
test("short label falls back through excerpt, file, domain, kind", () => {
  assert.equal(shortLabel(mk({ body: "x".repeat(100) })).length, 60);
  assert.equal(shortLabel(mk({ kind: "voice", title: "voice-memo.webm", assets: [asset("voice-memo.webm", "voice")] })), "voice-memo.webm");
  assert.equal(shortLabel(mk({ kind: "link", url: "https://example.com/x" })), "example.com");
  assert.equal(shortLabel(mk({ kind: "checklist" })), "checklist");
});
test("source label hides web", () => {
  assert.equal(sourceLabel("web"), "");
  assert.equal(sourceLabel("browser"), "Browser");
  assert.equal(sourceLabel("api"), "API");
});
test("only automatic source/type tags are hidden", () => {
  const it = mk({ source: "browser", kind: "link" });
  assert.ok(repeatsProperty(it, { name: "web", auto: true }));
  assert.ok(repeatsProperty(it, { name: "browser", auto: true }));
  assert.ok(!repeatsProperty(it, { name: "web", auto: false }));
  assert.ok(!repeatsProperty(it, { name: "recipes", auto: true }));
});
test("card text: title-only shows title; link body equal to URL is hidden", () => {
  assert.equal(cardText(mk({ title: "Only" })), "Only");
  assert.equal(cardText(mk({ title: "T", body: "Hello" })), "Hello");
  assert.equal(cardText(mk({ kind: "link", url: "https://a.com/x", body: "https://a.com/x" })), "");
  assert.equal(cardText(mk({ kind: "image", title: "a.png", assets: [asset("a.png")] })), "");
  assert.equal(cardText(mk({ kind: "checklist", title: "T", checklist: [row("a")] })), "");
});

import { safeHref } from "./titles.ts";
test("safeHref allows only http(s)", () => {
  assert.equal(safeHref("https://a.com/x"), "https://a.com/x");
  assert.equal(safeHref("javascript:alert(1)"), null);
  assert.equal(safeHref("data:text/html,x"), null);
  assert.equal(safeHref(null), null);
  assert.equal(safeHref("nope"), null);
});
