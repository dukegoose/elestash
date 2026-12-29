import { useEffect, useState } from "react";
import { ApiError, checkServerInfo, describeError, fetchTags, pairWithCode, verifyConnection } from "../api.ts";
import { openTab, removeHostPermission, requestHostPermission, sendMessage } from "../browser.ts";
import type { DisconnectOutcome } from "../queue.ts";
import { QueueList, useQueue } from "../queueui.tsx";
import { getConnection, getPrefs, setCachedTags, setConnection, setPrefs, DEFAULT_PREFS, type Connection, type Prefs } from "../storage.ts";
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

  const parsed = parseServerUrl(server);
  const needsAck = parsed.ok && isLanHttp(parsed.url);

  const connect = async (method: "code" | "token") => {
    setError("");
    if (!parsed.ok) return setError(parsed.error);
    if (needsAck && !ack) return setError("Confirm the HTTP warning to continue.");
    if (method === "code" && !code.trim()) return setError("Enter the pairing code from Elestash.");
    if (method === "token" && !token.trim()) return setError("Paste an API token.");
    const url = parsed.url;
    setBusy(true);
    try {
      // First await in the click handler: the permission prompt needs the user gesture.
      if (!(await requestHostPermission(url))) throw new Error("Permission to reach your server was not granted.");
      try {
        await checkServerInfo(url);
        let c: Connection;
        if (method === "code") {
          const p = await pairWithCode(url, code);
          c = { serverUrl: url, token: p.token, username: p.username, userId: p.user_id, scopes: p.scopes, expiresAt: p.expires_at, serverInstanceId: p.server_instance_id, httpWarningAccepted: needsAck, connectedAt: new Date().toISOString() };
        } else {
          const t = token.trim();
          const v = await verifyConnection(url, t);
          c = { serverUrl: url, token: t, username: v.username, userId: v.user_id, scopes: v.scopes, expiresAt: v.expires_at, serverInstanceId: v.server_instance_id, httpWarningAccepted: needsAck, connectedAt: new Date().toISOString() };
        }
        // Reconnecting must be the same server and account, or the queued captures would be sent to the wrong place.
        if (fixed && (c.serverUrl !== fixed.serverUrl || c.userId !== fixed.userId)) throw new Error("That is a different server or account. Disconnect first to switch.");
        await setConnection(c);
        await sendMessage({ type: "reconnected" }).catch(() => {}); // clears the auth pause and flushes the queue
        if (c.scopes.some((s) => s === "tags:read" || s === "read")) {
          await fetchTags(url, c.token).then(setCachedTags).catch(() => {});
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
