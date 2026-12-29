import { beforeEach, describe, expect, it } from "vitest";
import { extractPageSnapshot } from "../../src/capture.ts";

const setup = (html: string, head = "") => {
  document.head.innerHTML = head;
  document.body.innerHTML = html;
  document.documentElement.lang = "";
};
const select = (node: Node, a = 0, b?: number) => {
  const r = document.createRange();
  r.selectNodeContents(node);
  if (b !== undefined && node.firstChild) { r.setStart(node.firstChild, a); r.setEnd(node.firstChild, b); }
  const s = window.getSelection()!;
  s.removeAllRanges();
  s.addRange(r);
};

beforeEach(() => window.getSelection()?.removeAllRanges());

describe("extractPageSnapshot", () => {
  it("collects metadata", () => {
    setup("<p>x</p>", `<title>Hello</title>
      <meta name="description" content="Desc"><meta name="author" content="Ann">
      <meta property="og:site_name" content="Site"><link rel="canonical" href="/canon">`);
    document.documentElement.lang = "en";
    const s = extractPageSnapshot(document);
    expect(s).toMatchObject({ title: "Hello", description: "Desc", author: "Ann", site_name: "Site", language: "en", selection: "" });
    expect(s.canonical_url).toMatch(/\/canon$/);
  });
  it("falls back to Open Graph", () => {
    setup("", `<meta property="og:title" content="OG"><meta property="og:description" content="OGD">`);
    document.title = "";
    expect(extractPageSnapshot(document)).toMatchObject({ title: "OG", description: "OGD" });
  });
  it("reads plain selections", () => {
    setup("<p id=p>quoted text</p>");
    select(document.getElementById("p")!);
    expect(extractPageSnapshot(document).selection).toBe("quoted text");
  });
  it.each([
    ["textarea", "<textarea id=n>secret</textarea>"],
    ["input", "<input id=n value=secret>"],
    ["password", "<input id=n type=password value=secret>"],
    ["contenteditable", "<div id=n contenteditable=true>secret</div>"],
    ["nested in contenteditable", "<div contenteditable><p><b id=n>secret</b></p></div>"],
  ])("skips selection in %s", (_l, html) => {
    setup(html);
    const n = document.getElementById("n")!;
    const target = n.firstChild ?? n;
    select(target);
    window.getSelection()!.selectAllChildren(n);
    expect(extractPageSnapshot(document).selection).toBe("");
  });
  it("skips a selection spanning into a form field", () => {
    setup("<p id=p>public</p><div contenteditable id=e>private</div>");
    const r = document.createRange();
    r.setStart(document.getElementById("p")!.firstChild!, 0);
    r.setEnd(document.getElementById("e")!.firstChild!, 3);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(r);
    expect(extractPageSnapshot(document).selection).toBe("");
  });
});
