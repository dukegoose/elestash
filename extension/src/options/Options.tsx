import { useEffect, useState } from "react";
import { ApiError, checkServerInfo, describeError, disconnectServer, fetchTags, pairWithCode, verifyConnection } from "../api.ts";
import { openTab, removeHostPermission, requestHostPermission, sendMessage } from "../browser.ts";
import type { DisconnectOutcome } from "../queue.ts";
import { QueueList, useQueue } from "../queueui.tsx";
import { buildRecord, CLOUDFLARE_PRESET, HTTPS_ONLY, MAX_HEADERS, type Header } from "../headers.ts";
import { clearHeaderRecord, commitConnection, getConnection, getHeaderRecord, getPrefs, replaceHeaders, setCachedTags, setPrefs, DEFAULT_PREFS, type Connection, type Prefs } from "../storage.ts";
import { isLanHttp, parseServerUrl } from "../url.ts";
import { Mark, useTheme } from "../ui.tsx";

export function Options() {
  const [conn, setConn] = useState<Connection | null | undefined>(undefined);
  const [prefs, setPrefsState] = useState<Prefs>(DEFAULT_PREFS);
  const [notice, setNotice] = useState("");
  const [reconnect, setReconnect] = useState(() => new URLSearchParams(location.search).has("reconnect"));
  useTheme(prefs.theme);

  useEffect(() => {
    void Promise.all([getConnection(), getPrefs()]).then(([c, p]) => { setConn(c); setPrefsState(p); });
  }, []);
  const savePrefs = (p: Prefs) => { setPrefsState(p); void setPrefs(p); };

  return (
    <main className="setup">
      <div className="brand"><Mark /><span>Save to Elestash</span></div>
      <div className="scard"><div className="in">
        {conn === undefined ? null : conn && reconnect ? (
          <>
            <Connect fixed={conn} notice="Your connection expired or was revoked. Reconnect to the same server and account; captures waiting on this device are kept." onConnected={(c) => { setConn(c); setReconnect(false); }} />
            <button className="btn full" onClick={() => setReconnect(false)}>Not now</button>
          </>
        ) : conn ? (
          <Connected conn={conn} prefs={prefs} savePrefs={savePrefs}
            onDisconnect={(msg) => { setConn(null); setNotice(msg); }} onReconnect={() => setReconnect(true)} />
        ) : (
          <Connect notice={notice} onConnected={setConn} />
        )}
      </div></div>
    </main>
  );
}

function Connect({ notice, onConnected, fixed }: { notice: string; onConnected: (c: Connection) => void; fixed?: Connection }) {
  const [server, setServer] = useState(fixed?.serverUrl ?? "");
  const [code, setCode] = useState("");
  const [token, setToken] = useState("");
  const [ack, setAck] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<Header[]>([]);

  const parsed = parseServerUrl(server);
  const isHttp = parsed.ok && !parsed.url.startsWith("https:");
  const needsAck = parsed.ok && isLanHttp(parsed.url);

  const connect = async (method: "code" | "token") => {
    setError("");
    if (!parsed.ok) return setError(parsed.error);
    if (needsAck && !ack) return setError("Confirm the HTTP warning to continue.");
    if (method === "code" && !code.trim()) return setError("Enter the pairing code from Elestash.");
    if (method === "token" && !token.trim()) return setError("Paste an API token.");
    const url = parsed.url;
    const entered = rows.filter((r) => r.name || r.value);
    if (entered.length && isHttp) return setError(HTTPS_ONLY);
    const b = buildRecord(url, entered);
    if (!b.ok) return setError(b.error);
    // Unsaved headers go straight into the calls below; with none entered, a reconnect keeps using the stored ones.
    const custom = b.record ?? (fixed ? undefined : null);
    setBusy(true);
    try {
      // First await in the click handler: the permission prompt needs the user gesture.
      if (!(await requestHostPermission(url))) throw new Error("Permission to reach your server was not granted.");
      try {
        await checkServerInfo(url, custom);
        let c: Connection;
        if (method === "code") {
          const p = await pairWithCode(url, code, custom);
          c = { serverUrl: url, token: p.token, username: p.username, userId: p.user_id, scopes: p.scopes, expiresAt: p.expires_at, serverInstanceId: p.server_instance_id, httpWarningAccepted: needsAck, connectedAt: new Date().toISOString() };
        } else {
          const t = token.trim();
          const v = await verifyConnection(url, t, custom);
          c = { serverUrl: url, token: t, username: v.username, userId: v.user_id, scopes: v.scopes, expiresAt: v.expires_at, serverInstanceId: v.server_instance_id, httpWarningAccepted: needsAck, connectedAt: new Date().toISOString() };
        }
        // Reconnecting must be the same server and account, or the queued captures would be sent to the wrong place.
        if (fixed && (c.serverUrl !== fixed.serverUrl || c.userId !== fixed.userId)) {
          if (method === "code") await disconnectServer(url, c.token).catch(() => {}); // best-effort: revoke the token we just minted
          throw new Error("That is a different server or account. Disconnect first to switch.");
        }
        await commitConnection(c, b.record ?? (fixed ? await getHeaderRecord() : null));
        await sendMessage({ type: "reconnected" }).catch(() => {}); // clears the auth pause and flushes the queue
        if (c.scopes.some((s) => s === "tags:read" || s === "read")) {
          await fetchTags(url, c.token, custom).then(setCachedTags).catch(() => {});
        }
        onConnected(c);
      } catch (e) {
        if (!fixed) await removeHostPermission(url);
        throw e;
      }
    } catch (e) {
      setError(describeError(e));
      if (e instanceof ApiError && e.kind === "admin_token_refused") setToken("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h1>Connect Save to Elestash</h1>
      <p className="lead">Stashes only when you ask. Sends data only to your own Elestash server.</p>
      {notice && <div className="banner warn" role="status">{notice}</div>}
      <ol className="steps">
        <li>Open Elestash and sign in.</li>
        <li>Go to Settings → Browser extension, name this device, and create a pairing code.</li>
        <li>Enter your server URL and the code here, then click Connect.</li>
      </ol>
      <div className="sf">
        <label htmlFor="server">Server URL</label>
        <input id="server" className="sinp" value={server} placeholder="https://stash.example.com" autoComplete="off" spellCheck={false}
          readOnly={!!fixed} onChange={(e) => setServer(e.target.value)} />
      </div>
      {needsAck && (
        <div className="banner warn">
          <strong>This connection is not encrypted.</strong> Anyone on your network could read your token and stashed content. Prefer HTTPS where you can.
          <label className="chk">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
            <span>I understand and want to connect over HTTP.</span>
          </label>
        </div>
      )}
      <HeaderFields rows={rows} setRows={setRows} isHttp={isHttp} />
      <div className="sf">
        <label htmlFor="code">Pairing code</label>
        <input id="code" className="sinp code" value={code} placeholder="ABCD-EFGH-JKLM" autoComplete="off" spellCheck={false}
          onChange={(e) => setCode(e.target.value.toUpperCase())}
          onKeyDown={(e) => { if (e.key === "Enter") void connect("code"); }} />
      </div>
      {error && <div className="ferr" role="alert">{error}</div>}
      <button className="btn pri full" disabled={busy} onClick={() => void connect("code")}>{busy ? "Connecting…" : "Connect"}</button>
      <details className="alt">
        <summary>Use a manual API token instead</summary>
        <div className="body">
          <span className="hint">Create a token in Elestash Settings with only capture:write and tags:read. Tokens with admin access are refused.</span>
          <div className="sf">
            <label htmlFor="token">API token</label>
            <input id="token" className="sinp" type="password" value={token} autoComplete="off" spellCheck={false}
              onChange={(e) => setToken(e.target.value)} />
          </div>
          <button className="btn full" disabled={busy} onClick={() => void connect("token")}>Connect with token</button>
        </div>
      </details>
    </>
  );
}

const GUIDE = "https://github.com/dukegoose/elestash/blob/main/docs/REMOTE_ACCESS.md";

function HeaderFields({ rows, setRows, isHttp }: { rows: Header[]; setRows: (r: Header[]) => void; isHttp: boolean }) {
  const set = (i: number, k: keyof Header, v: string) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return (
    <details className="alt">
      <summary>Remote access headers (optional)</summary>
      <div className="body">
        {isHttp ? <div className="banner warn">{HTTPS_ONLY} Use an https:// address to add headers.</div> : (
          <>
            <span className="hint">Sent only to your Elestash server over HTTPS. <a href={GUIDE} target="_blank" rel="noreferrer">Remote access guide</a></span>
            {rows.map((r, i) => (
              <div className="sf" key={i}>
                <input className="sinp" aria-label={`Header ${i + 1} name`} value={r.name} placeholder="Header name" autoComplete="off" spellCheck={false} onChange={(e) => set(i, "name", e.target.value)} />
                <input className="sinp" type="password" aria-label={`Header ${i + 1} value`} value={r.value} placeholder="Value" autoComplete="off" spellCheck={false} onChange={(e) => set(i, "value", e.target.value)} />
                <button type="button" className="btn" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button>
              </div>
            ))}
            <div className="acts">
              <button type="button" className="btn" onClick={() => setRows(CLOUDFLARE_PRESET.map((h) => ({ ...h })))}>Cloudflare Access</button>
              <button type="button" className="btn" disabled={rows.length >= MAX_HEADERS} onClick={() => setRows([...rows, { name: "", value: "" }])}>Add header</button>
            </div>
          </>
        )}
      </div>
    </details>
  );
}

function RemoteHeaders({ conn }: { conn: Connection }) {
  const [names, setNames] = useState<string[]>([]);
  const [editing, setEditing] = useState(false);
  const [rows, setRows] = useState<Header[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const https = conn.serverUrl.startsWith("https:");
  const load = () => void getHeaderRecord().then((r) => setNames(r && r.origin === new URL(conn.serverUrl).origin ? r.headers.map((h) => h.name) : []));
  useEffect(load, [conn.serverUrl]);
  const save = async () => {
    setBusy(true); setError("");
    try {
      await replaceHeaders(conn.serverUrl, rows.filter((r) => r.name || r.value), (rec) => verifyConnection(conn.serverUrl, conn.token, rec));
      await sendMessage({ type: "reconnected" }).catch(() => {}); // retry queued captures with the new headers
      setEditing(false); setRows([]); load();
    } catch (e) {
      setError(describeError(e)); // the previous headers are still in place
    } finally { setBusy(false); }
  };
  if (!https) return null;
  return (
    <div className="sf">
      <span className="lbl">Remote access headers</span>
      {!editing && <span>{names.length ? names.join(", ") : "None"}</span>}
      {editing ? (
        <>
          <HeaderFields rows={rows} setRows={setRows} isHttp={false} />
          {error && <div className="ferr" role="alert">{error}</div>}
          <div className="acts">
            <button className="btn pri" disabled={busy} onClick={() => void save()}>{busy ? "Testing…" : "Test and save"}</button>
            <button className="btn" onClick={() => { setEditing(false); setError(""); }}>Cancel</button>
          </div>
        </>
      ) : (
        <div className="acts">
          <button className="btn" onClick={() => { setRows(names.length ? [] : CLOUDFLARE_PRESET.map((h) => ({ ...h }))); setEditing(true); }}>{names.length ? "Replace" : "Add remote access headers"}</button>
          {names.length > 0 && <button className="btn dgr" onClick={() => void clearHeaderRecord().then(load)}>Remove</button>}
        </div>
      )}
    </div>
  );
}

function Connected({ conn, prefs, savePrefs, onDisconnect, onReconnect }: { conn: Connection; prefs: Prefs; savePrefs: (p: Prefs) => void; onDisconnect: (msg: string) => void; onReconnect: () => void }) {
  const [tagText, setTagText] = useState(prefs.defaultTags.join(", "));
  const [busy, setBusy] = useState(false);
  const https = conn.serverUrl.startsWith("https:");
  const [guard, setGuard] = useState<{ waiting: number; failed: number } | null>(null);
  const [queue, queueCall] = useQueue();
  const disconnect = async (force: boolean) => {
    setBusy(true);
    const o = (await sendMessage({ type: "disconnect", force })) as DisconnectOutcome;
    setBusy(false);
    if (o.status === "guard") return setGuard(o);
    onDisconnect(o.warning);
  };
  return (
    <>
      <h1>Connected</h1>
      <div className="kv">
        <div><span>Server</span><span>{conn.serverUrl} <span className="pill">{https ? "HTTPS" : "HTTP LAN"}</span></span></div>
        <div><span>Signed in as</span><span>{conn.username}</span></div>
        <div><span>Permissions</span><span>{conn.scopes.join(", ")}</span></div>
        <div><span>Token expires</span><span>{conn.expiresAt ? new Date(conn.expiresAt).toLocaleDateString() : "Never"}</span></div>
      </div>

      <RemoteHeaders conn={conn} />
      <div className="sf">
        <span className="lbl" id="theme-l">Theme</span>
        <div className="seg" role="radiogroup" aria-labelledby="theme-l">
          {(["system", "light", "dark"] as const).map((t) => (
            <button key={t} role="radio" aria-checked={prefs.theme === t} onClick={() => savePrefs({ ...prefs, theme: t })}>
              {t[0].toUpperCase() + t.slice(1)}
            </button>
          ))}
        </div>
      </div>
      <div className="sf">
        <label htmlFor="deftags">Default tags</label>
        <input id="deftags" className="sinp" value={tagText} placeholder="research, reading" autoComplete="off"
          onChange={(e) => setTagText(e.target.value)}
          onBlur={() => savePrefs({ ...prefs, defaultTags: [...new Set(tagText.split(",").map((t) => t.trim().replace(/^#/, "")).filter(Boolean))].slice(0, 30) })} />
        <span className="hint">Comma separated. Added to every stash.</span>
      </div>
      <div className="sf">
        <span className="lbl" id="cm-l">Right-click menu</span>
        <div className="seg" role="radiogroup" aria-labelledby="cm-l">
          {([["immediate", "Stash immediately"], ["annotate", "Open note window"]] as const).map(([v, label]) => (
            <button key={v} role="radio" aria-checked={prefs.contextMenuMode === v} onClick={() => savePrefs({ ...prefs, contextMenuMode: v })}>{label}</button>
          ))}
        </div>
      </div>
      {queue.authPaused && <div className="banner warn" role="alert">This connection expired or was revoked. <button className="btn pri" onClick={onReconnect}>Reconnect</button></div>}
      <QueueList state={queue} call={queueCall} onEdit={(id) => void openTab(`${location.origin}/popup.html?edit=${id}`)} />
      {guard ? (
        <div className="banner warn" role="alertdialog" aria-label="Queued captures">
          <strong>{guard.waiting + guard.failed} capture{guard.waiting + guard.failed === 1 ? " is" : "s are"} still on this device.</strong> Disconnecting would lose {guard.waiting + guard.failed === 1 ? "it" : "them"}.
          <div className="acts">
            <button className="btn pri" disabled={busy} onClick={() => void queueCall({ type: "queue-flush", force: true }).then(() => disconnect(false))}>Retry queue now</button>
            <button className="btn dgr" disabled={busy} onClick={() => void disconnect(true)}>Delete queued items and disconnect</button>
            <button className="btn" onClick={() => setGuard(null)}>Cancel</button>
          </div>
        </div>
      ) : (
        <button className="btn dgr full" disabled={busy} onClick={() => void disconnect(false)}>Disconnect</button>
      )}
    </>
  );
}
