import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, describeError, fetchTags, sendCapture, type CapturePayload, type CaptureResult } from "../api.ts";
import { activeTab, hasHostPermission, openOptionsPage, openTab, runInTab, sendMessage } from "../browser.ts";
import { extractPageSnapshot, type PageSnapshot } from "../capture.ts";
import { addRecent, getCachedTags, getConnection, getPrefs, noteTagsUsed, setCachedTags, type Connection, type Tag } from "../storage.ts";
import { isCapturablePageUrl } from "../url.ts";
import { Mark, isMac, useTheme } from "../ui.tsx";
import type { Theme } from "../storage.ts";

type View =
  | { s: "loading" }
  | { s: "disconnected" }
  | { s: "restricted" }
  | { s: "form" }
  | { s: "done"; result: CaptureResult }
  | { s: "error"; message: string; reconnect: boolean };

const openSettings = () => void openOptionsPage().then(() => window.close());

export function Popup() {
  const [theme, setTheme] = useState<Theme>("system");
  useTheme(theme);
  const [view, setView] = useState<View>({ s: "loading" });
  const [conn, setConn] = useState<Connection | null>(null);
  const [snap, setSnap] = useState<PageSnapshot | null>(null);
  const [tabInfo, setTabInfo] = useState({ title: "", url: "" });
  const [mode, setMode] = useState<"page" | "selection">("page");
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [note, setNote] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [localOnly, setLocalOnly] = useState(false);
  const [skipPreview, setSkipPreview] = useState(false);
  const [known, setKnown] = useState<{ names: string[]; frequent: string[] }>({ names: [], frequent: [] });
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void (async () => {
      const [c, prefs] = await Promise.all([getConnection(), getPrefs()]);
      setTheme(prefs.theme);
      if (!c) return setView({ s: "disconnected" });
      setConn(c);
      setTags(prefs.defaultTags);
      const cached = await getCachedTags();
      setKnown({ names: cached.tags.filter((t: Tag) => !t.hidden).map((t: Tag) => t.name), frequent: cached.frequent });
      if (c.scopes.some((s) => s === "tags:read" || s === "read")) {
        fetchTags(c.serverUrl, c.token)
          .then(async (t) => {
            await setCachedTags(t);
            setKnown((k) => ({ ...k, names: t.filter((x) => !x.hidden).map((x) => x.name) }));
          })
          .catch(() => {}); // suggestions are optional
      }
      const tab = await activeTab();
      if (!tab?.url || !isCapturablePageUrl(tab.url)) return setView({ s: "restricted" });
      // Script injection can fail (PDF viewers, stores); fall back to the tab's own URL and title.
      const s = tab.id === undefined ? null : await runInTab(tab.id, extractPageSnapshot);
      setSnap(s);
      setTabInfo({ title: tab.title ?? "", url: tab.url });
      setTitle(s?.title || tab.title || "");
      setUrl(tab.url);
      if (s?.selection) setMode("selection");
      setView({ s: "form" });
    })();
  }, []);

  const stash = async () => {
    if (!conn || busy) return;
    setBusy(true);
    try {
      if (!(await hasHostPermission(conn.serverUrl))) {
        return setView({ s: "error", message: "Elestash no longer has permission to reach your server. Reconnect to grant it again.", reconnect: true });
      }
      const useSel = mode === "selection" && !!snap?.selection;
      const payload: CapturePayload = {
        type: useSel ? "selection" : "page",
        url, title: title.trim(), note: note.trim(), tags, local_only: localOnly,
        captured_at: new Date().toISOString(),
        ...(useSel ? { selection: snap!.selection } : {}),
        ...(skipPreview ? { fetch_preview: false } : {}),
        metadata: snap ? {
          ...(snap.description && { description: snap.description }), ...(snap.author && { author: snap.author }),
          ...(snap.site_name && { site_name: snap.site_name }), ...(snap.language && { language: snap.language }),
          ...(snap.canonical_url && { canonical_url: snap.canonical_url }),
        } : {},
      };
      const result = await sendCapture(conn.serverUrl, conn.token, crypto.randomUUID(), payload);
      await Promise.all([noteTagsUsed(tags), addRecent({ title: payload.title || url, url, itemId: result.item_id, at: new Date().toISOString() })]);
      void sendMessage({ type: "badge", text: "✓", color: "#596852", clearAfterMs: 3000 });
      setView({ s: "done", result });
    } catch (e) {
      const reconnect = e instanceof ApiError && (e.kind === "unauthorized" || e.kind === "forbidden");
      setView({ s: "error", message: describeError(e), reconnect });
    } finally {
      setBusy(false);
    }
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      void stash();
    }
  };

  const host = conn ? new URL(conn.serverUrl).host : "";
  return (
    <div className="popup" onKeyDown={view.s === "form" ? onKey : undefined}>
      <div className="hd">
        <Mark />
        <span className="t">Save to Elestash</span>
        <span className="sp" />
        {conn && (
          <span className="dest" title={conn.serverUrl}>
            <i className="dot" />
            <span>{host}</span>
          </span>
        )}
        <button className="gear" aria-label="Settings" title="Settings" onClick={openSettings}>⚙</button>
      </div>

      {view.s === "loading" && <div className="bd"><span className="hint">Loading…</span></div>}

      {view.s === "disconnected" && (
        <div className="res">
          <h3>Connect to your server</h3>
          <p>Link Save to Elestash to your own Elestash server to start stashing.</p>
          <div className="acts"><button className="btn pri" autoFocus onClick={openSettings}>Open setup</button></div>
        </div>
      )}

      {view.s === "restricted" && (
        <div className="res">
          <h3>This page can't be stashed</h3>
          <p>Browser pages, local files and extension stores can't be read. Open a regular web page (https:// or http://) and try again.</p>
        </div>
      )}

      {view.s === "form" && (
        <div className="bd">
          {snap?.selection && (
            <>
              <div className="seg" role="radiogroup" aria-label="What to stash">
                {(["page", "selection"] as const).map((m) => (
                  <button key={m} role="radio" aria-checked={mode === m} onClick={() => setMode(m)}>
                    {m === "page" ? "Stash page" : "Stash selection"}
                  </button>
                ))}
              </div>
              {mode === "selection" && <div className="quote">{snap.selection}</div>}
            </>
          )}
          <div className="f"><label htmlFor="title">Title</label>
            <input id="title" className="inp" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={500} /></div>
          <div className="f"><label htmlFor="url">URL</label>
            <input id="url" className="inp" value={url} onChange={(e) => setUrl(e.target.value)} /></div>
          <div className="f"><label htmlFor="note">Note</label>
            <textarea id="note" className="inp" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note (optional)" maxLength={10000} /></div>
          <TagPicker tags={tags} setTags={setTags} known={known} />
          <label className="chk"><input type="checkbox" checked={localOnly} onChange={(e) => setLocalOnly(e.target.checked)} />
            <span>Local only<small>Keeps this item away from the optional AI provider.</small></span></label>
          <label className="chk"><input type="checkbox" checked={skipPreview} onChange={(e) => setSkipPreview(e.target.checked)} />
            <span>Skip link preview<small>Your server won't fetch this page.</small></span></label>
          <button className="btn pri full" disabled={busy || !url} onClick={() => void stash()}>
            Stash <span className="kbd">{isMac() ? "⌘" : "Ctrl"}+Enter</span>
          </button>
          {!snap && tabInfo.url && <span className="hint">Page details unavailable here. Stashing the address only.</span>}
        </div>
      )}

      {view.s === "done" && conn && (
        <div className="res">
          <div className="circ" aria-hidden>✓</div>
          <h3 role="status">Stashed to Elestash</h3>
          <div className="sub">{title || url}</div>
          <div className="acts">
            <button className="btn pri" autoFocus onClick={() => void openTab(`${conn.serverUrl}/?open=${view.result.item_id}`).then(() => window.close())}>Open in Elestash</button>
            <button className="btn" onClick={() => window.close()}>Done</button>
          </div>
        </div>
      )}

      {view.s === "error" && (
        <div className="res">
          <div className="circ bad" aria-hidden>!</div>
          <h3>Couldn't stash this</h3>
          <p role="alert">{view.message}</p>
          <div className="acts">
            {view.reconnect
              ? <button className="btn pri" autoFocus onClick={openSettings}>Reconnect</button>
              : <button className="btn pri" autoFocus onClick={() => setView({ s: "form" })}>Try again</button>}
            <button className="btn" onClick={() => window.close()}>Close</button>
          </div>
        </div>
      )}
    </div>
  );
}

function TagPicker({ tags, setTags, known }: { tags: string[]; setTags: (t: string[]) => void; known: { names: string[]; frequent: string[] } }) {
  const [text, setText] = useState("");
  const ref = useRef<HTMLInputElement>(null);
  const add = (raw: string) => {
    const t = raw.trim().replace(/^#/, "").slice(0, 200);
    if (t && !tags.includes(t) && tags.length < 30) setTags([...tags, t]);
    setText("");
  };
  const suggestions = useMemo(() => {
    const q = text.trim().toLowerCase();
    const pool = [...known.frequent, ...known.names.filter((n) => !known.frequent.includes(n))];
    return pool.filter((n) => !tags.includes(n) && n.toLowerCase().includes(q)).slice(0, 6);
  }, [text, tags, known]);
  return (
    <div className="f">
      <label htmlFor="tag-input">Tags</label>
      <div className="tags">
        {tags.map((t) => (
          <span className="chip" key={t}>{t}
            <button aria-label={`Remove tag ${t}`} onClick={() => setTags(tags.filter((x) => x !== t))}>×</button>
          </span>
        ))}
      </div>
      <input id="tag-input" ref={ref} className="inp" value={text} placeholder="Add a tag, press Enter"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if ((e.key === "Enter" && !e.ctrlKey && !e.metaKey) || e.key === ",") { e.preventDefault(); add(text); }
          else if (e.key === "Backspace" && !text && tags.length) setTags(tags.slice(0, -1));
        }} />
      {suggestions.length > 0 && (
        <div className="tags" aria-label="Tag suggestions">
          {suggestions.map((s) => <button key={s} className="chip sug" onClick={() => { add(s); ref.current?.focus(); }}>+ {s}</button>)}
        </div>
      )}
    </div>
  );
}
