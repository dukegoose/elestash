import { useCallback, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Bell, Check, Copy, Sparkles, Trash2, X } from "lucide-react";
import { api, type Item, type LinkedAccount, type Me, type Reminder, type UserRow } from "./api";
import { ItemCard } from "./Card";
import { listFor, loadAccount, removeAllFor } from "./offlineQueue";
import { guardSignOut } from "./offlineSync";
import { PUSH_FLAG, checkForUpdate, disconnectPush, getSnapshot, installKind, isIOS, isStandalone, promptInstall, pushKind, subscribe, type UpdateResult } from "./pwa";
import { usageRows, type Usage } from "./usage";
import { ReminderPicker, Switch, ThemeSwitch, useToast } from "./ui";
import { FONTS, PALETTES, errMsg, getFont, getPalette, setFont, setPalette, setUserTz, when, wantsWeekday } from "./util";

// ---------------- Reminders ----------------
export function RemindersView({ onOpen, onCount }: { onOpen: (id: number) => void; onCount: (n: number) => void }) {
  const toast = useToast();
  const [up, setUp] = useState<Reminder[]>([]), [past, setPast] = useState<Reminder[]>([]);
  const [title, setTitle] = useState(""), [pick, setPick] = useState(false), [rep, setRep] = useState("");
  const load = useCallback(() => {
    api.reminders("upcoming").then((r) => { setUp(r); onCount(r.length); }).catch((e) => toast({ msg: errMsg(e) }));
    api.reminders("past").then(setPast).catch(() => {});
  }, []);
  useEffect(load, [load]);
  const act = (p: Promise<unknown>) => p.then(load).catch((e) => toast({ msg: errMsg(e) }));
  const create = (d: Date) => { setPick(false); if (!title.trim()) return toast({ msg: "Add a title first" }); act(api.createReminder({ title: title.trim(), due_at: d.toISOString(), ...(rep && { recurrence: rep === "weekly" ? { freq: "weekly", days: [(d.getDay() + 6) % 7] } : { freq: rep } }) })).then(() => setTitle("")); };
  const list = (rs: Reminder[], isUp: boolean) => rs.map((r) => (
    <li key={r.id} className="flex min-h-14 items-center gap-3 px-4 py-2">
      <button className="min-w-0 flex-1 text-left" disabled={!r.item_id} onClick={() => r.item_id && onOpen(r.item_id)}>
        <div className="truncate text-[15px]">{r.title || "Reminder"}</div>
        <div className="tnum text-xs text-mute">{when(r.due_at)}{r.recurrence && ` · repeats ${(JSON.parse(r.recurrence).freq as string).replace("weekdays", "every weekday")}`}{!isUp && ` · ${r.status}`}</div>
      </button>
      {isUp && <>
        <button className="icon-btn !h-11 !w-11" aria-label="Complete" onClick={() => act(api.reminderAction(r.id, "complete"))}><Check size={18} /></button>
        <button className="icon-btn !h-11 !w-11" aria-label="Dismiss" onClick={() => act(api.reminderAction(r.id, "dismiss"))}><X size={18} /></button>
      </>}
      <button className="icon-btn !h-11 !w-11" aria-label="Delete reminder" onClick={() => act(api.deleteReminder(r.id))}><Trash2 size={17} /></button>
    </li>
  ));
  return (
    <div className="space-y-6">
      <div className="card relative flex gap-2 p-3">
        <input className="input" placeholder="Remind me to…" aria-label="Reminder title" value={title} onChange={(e) => setTitle(e.target.value)} />
        <select className="input !w-auto" aria-label="Repeat" value={rep} onChange={(e) => setRep(e.target.value)}>
          <option value="">Once</option><option value="daily">Daily</option><option value="weekdays">Weekdays</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option>
        </select>
        <button className="btn btn-primary !min-h-11" onClick={() => setPick(!pick)}><Bell size={15} />When</button>
        {pick && <div className="absolute right-3 top-full"><ReminderPicker onPick={create} onClose={() => setPick(false)} /></div>}
      </div>
      <Group title="Upcoming">{up.length ? <ul className="divide-y divide-line">{list(up, true)}</ul> : <Empty>Nothing coming up.</Empty>}</Group>
      <Group title="Past">{past.length ? <ul className="divide-y divide-line">{list(past, false)}</ul> : <Empty>No past reminders.</Empty>}</Group>
    </div>
  );
}

// ---------------- Ask your library ----------------
export function AskView({ goSettings, onOpen, density }: { goSettings: () => void; onOpen: (id: number) => void; density: string }) {
  const [enabled, setEnabled] = useState<boolean | null>(null), [q, setQ] = useState(""), [busy, setBusy] = useState(false);
  const [res, setRes] = useState<{ answer: string; cited: Item[] } | null>(null), [err, setErr] = useState("");
  const [admin, setAdmin] = useState(false);
  useEffect(() => {
    Promise.all([api.settings(), api.me()]).then(([s, m]) => { setEnabled(!!s.ai_enabled); setAdmin(m.is_admin); }).catch(() => setEnabled(false));
  }, []);
  const ask = async () => {
    if (!q.trim() || busy) return;
    setBusy(true); setErr(""); setRes(null);
    try {
      const r = await api.ask(q.trim());
      const cited = (await Promise.all(r.cited_item_ids.map((i) => api.item(i).catch(() => null)))).filter(Boolean) as Item[];
      setRes({ answer: r.answer, cited });
    } catch (e) { setErr(errMsg(e)); }
    setBusy(false);
  };
  if (enabled === null) return null;
  if (!enabled) return (
    <div className="card p-8 text-center">
      <Sparkles className="mx-auto mb-3 text-mute" />
      <h2 className="text-lg font-semibold">Ask Your Library is off</h2>
      <p className="mx-auto mt-1 max-w-sm text-sm text-mute">Elestash is local-first. Your library is only sent to an AI provider if you turn one on, and items marked Local only are never sent.</p>
      {admin ? <button className="btn btn-primary mt-4 !min-h-11" onClick={goSettings}>Open Settings</button>
        : <p className="mt-3 text-sm text-mute">Ask your administrator to turn it on.</p>}
    </div>
  );
  return (
    <div className="space-y-4">
      <div className="card flex gap-2 p-3">
        <input className="input" placeholder="Ask anything about your saved items…" aria-label="Question" value={q} maxLength={2000}
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask()} />
        <button className="btn btn-primary !min-h-11" disabled={busy || !q.trim()} onClick={ask}>{busy ? "Thinking…" : "Ask"}</button>
      </div>
      {err && <p role="alert" className="text-sm text-[var(--danger)]">{err}</p>}
      {res && (
        <>
          <div className="card whitespace-pre-wrap p-5 text-[15px] leading-relaxed">{res.answer}</div>
          {res.cited.length > 0 && <h3 className="px-1 text-sm font-semibold text-mute">Sources</h3>}
          {res.cited.map((it) => <ItemCard key={it.id} item={it} q="" compact={density === "compact"} onTag={() => {}} onOpen={() => onOpen(it.id)} onChange={() => {}} onGone={() => {}} />)}
        </>
      )}
    </div>
  );
}

// ---------------- Settings ----------------
const Group = ({ title, children, footer }: { title: string; children: ReactNode; footer?: string }) => (
  <section><h2 className="mb-1.5 px-4 text-[13px] font-medium uppercase tracking-wide text-mute">{title}</h2>
    <div className="card overflow-hidden">{children}</div>{footer && <p className="mt-1.5 px-4 text-xs text-mute">{footer}</p>}</section>
);
const Empty = ({ children }: { children: ReactNode }) => <p className="p-4 text-sm text-mute">{children}</p>;
const Row = ({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) => (
  <div className="flex min-h-12 items-center gap-3 border-b border-line px-4 py-2 last:border-0">
    <div className="w-36 shrink-0 text-[15px] sm:w-44">{label}{hint && <div className="text-xs text-mute">{hint}</div>}</div>
    <div className="flex min-w-0 flex-1 justify-end">{children}</div>
  </div>
);
const field = "w-full min-w-0 bg-transparent text-right text-[15px] outline-none placeholder:text-mute";

type Conn = Record<string, any>;
function Connector({ name, title, footer, fields, extra }: {
  name: "imap" | "telegram" | "slack" | "ai"; title: string; footer?: string; extra?: ReactNode;
  fields: { key: string; label: string; type?: "text" | "number" | "secret" | "list" | "switch"; ph?: string }[];
}) {
  const toast = useToast();
  const [c, setC] = useState<Conn | null>(null), [secrets, setSecrets] = useState<Conn>({}), [busy, setBusy] = useState(false);
  useEffect(() => { api.settings().then((s) => setC(s.connectors?.[name] ?? null)).catch(() => {}); }, [name]);
  if (!c) return null;
  const set = (k: string, v: any) => setC({ ...c, [k]: v });
  const save = async () => {
    setBusy(true);
    const body: Conn = {};
    for (const f of fields) {
      if (f.type === "secret") { if (secrets[f.key]) body[f.key] = secrets[f.key]; }
      else if (f.type === "list") body[f.key] = toList(c[f.key]);
      else if (f.type === "number") body[f.key] = Number(c[f.key]) || 0;
      else body[f.key] = c[f.key];
    }
    body.enabled = !!c.enabled;
    try { setC(await api.putConnector(name, body)); setSecrets({}); toast({ msg: `${title} saved` }); } catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  return (
    <Group title={title} footer={footer}>
      <Row label="Enabled"><Switch on={!!c.enabled} onChange={(v) => set("enabled", v)} label={`Enable ${title}`} /></Row>
      {fields.map((f) => (
        <Row key={f.key} label={f.label}>
          {f.type === "switch" ? <Switch on={!!c[f.key]} onChange={(v) => set(f.key, v)} label={f.label} />
            : f.type === "secret" ? (
              <input className={field} type="password" autoComplete="off" aria-label={f.label} value={secrets[f.key] ?? ""}
                placeholder={c[`${f.key}_set`] ? "•••••••• (saved)" : f.ph ?? "Not set"} onChange={(e) => setSecrets({ ...secrets, [f.key]: e.target.value })} />
            ) : (
              <input className={field} aria-label={f.label} type={f.type === "number" ? "number" : "text"} placeholder={f.ph}
                value={Array.isArray(c[f.key]) ? c[f.key].join(", ") : c[f.key] ?? ""} onChange={(e) => set(f.key, e.target.value)} />
            )}
        </Row>
      ))}
      <div className="flex justify-end gap-2 p-3">
        {extra}
        <button className="btn btn-primary" disabled={busy} onClick={save}>Save</button>
      </div>
    </Group>
  );
}
const toList = (v: any): string[] => (Array.isArray(v) ? v : String(v ?? "").split(/[,\n]+/)).map((x) => String(x).trim()).filter(Boolean);

function BrowserExtension() {
  const toast = useToast();
  const [name, setName] = useState(""), [tags, setTags] = useState(true), [code, setCode] = useState<{ code: string; expires_at: string } | null>(null);
  const [left, setLeft] = useState(0), [busy, setBusy] = useState(false);
  const [list, setList] = useState<Awaited<ReturnType<typeof api.tokens>>["tokens"]>([]);
  const load = () => api.tokens().then((r) => setList(r.tokens.filter((t) => t.expires_at && !t.revoked_at))).catch(() => {});
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!code) return;
    const tick = () => setLeft(Math.max(0, Math.round((Date.parse(code.expires_at) - Date.now()) / 1000)));
    tick(); const t = setInterval(tick, 1000); return () => clearInterval(t);
  }, [code]);
  const create = async () => {
    setBusy(true);
    try { setCode(await api.extensionCode(name.trim(), tags ? ["capture:write", "tags:read"] : ["capture:write"])); }
    catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  const perm = (label: string, scope: string, hint: string, on: boolean, set?: (v: boolean) => void) => (
    <label className="flex items-start gap-3 border-b border-line px-4 py-3">
      <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-[var(--accent)]" checked={on} disabled={!set || !!code} onChange={(e) => set?.(e.target.checked)} />
      <span className="text-[15px]">{label} <code className="text-xs text-mute">{scope}</code><span className="block text-xs text-mute">{hint}</span></span>
    </label>
  );
  const day = (d: string) => new Date(d).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  return (<>
    <Group title="Browser extension" footer="Enter this code in the Save to Elestash extension along with this server's address. A code works once and expires after 10 minutes.">
      <div className="flex flex-wrap gap-x-4 gap-y-1 border-b border-line px-4 py-3 text-[15px]">
        <a className="text-accent underline" href="https://github.com/dukegoose/elestash/releases" target="_blank" rel="noopener noreferrer">Download extension</a>
        <a className="text-accent underline" href="https://github.com/dukegoose/elestash/blob/main/docs/BROWSER_EXTENSION.md#install" target="_blank" rel="noopener noreferrer">Install steps</a>
      </div>
      <div className="border-b border-line p-4">
        <label className="mb-1 block text-[15px]" htmlFor="ext-name">Device name</label>
        <input id="ext-name" className="input" placeholder="Work laptop Firefox" value={name} maxLength={100} disabled={!!code} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="px-4 pt-3 text-[15px]">Permissions this code will grant</div>
      {perm("Save captures", "capture:write", "Lets this browser save pages, selections, links, and images to your library.", true)}
      {perm("Read your tags", "tags:read", "Lets the extension suggest your existing tags. It cannot read your items.", tags, setTags)}
      <div className="p-4">
        {code ? (
          <div className="space-y-3">
            <div className="rounded-xl bg-sunk p-3">
              <code className="block text-xl font-semibold tracking-widest" aria-label="Pairing code">{code.code}</code>
              <p className="mt-1 text-xs text-mute" role="timer">{left > 0 ? `Works once · expires in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "This code has expired. Make a new one."}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button className="btn" onClick={() => navigator.clipboard.writeText(code.code).then(() => toast({ msg: "Copied" }), () => toast({ msg: "Could not copy" }))}><Copy size={14} />Copy</button>
              <button className="btn btn-primary" disabled={busy || !name.trim()} onClick={create}>New code</button>
              <button className="btn" onClick={() => { setCode(null); setName(""); load(); }}>Done</button>
            </div>
          </div>
        ) : <button className="btn btn-primary" disabled={busy || !name.trim()} onClick={create}>Create pairing code</button>}
      </div>
    </Group>
    <Group title="Connected browsers" footer="Disconnecting a browser revokes its token.">
      {list.length === 0 && <Empty>No browsers connected yet.</Empty>}
      {list.map((t) => {
        const expired = !!t.expires_at && Date.parse(t.expires_at) < Date.now();
        return (
          <Row key={t.id} label={t.name} hint={`${t.scopes.replace(/,/g, " · ")} · ${expired ? "Expired" : "Expires"} ${day(t.expires_at!)}`}>
            <button className="btn btn-danger" onClick={() => confirm(`Disconnect "${t.name}"?`) && api.revokeToken(t.id).then(load).catch((e) => toast({ msg: errMsg(e) }))}>Disconnect</button>
          </Row>
        );
      })}
    </Group>
  </>);
}

function Tokens() {
  const toast = useToast();
  const [list, setList] = useState<Awaited<ReturnType<typeof api.tokens>>["tokens"]>([]);
  const [name, setName] = useState(""), [scopes, setScopes] = useState<string[]>(["capture:write"]), [fresh, setFresh] = useState("");
  const load = () => api.tokens().then((r) => setList(r.tokens)).catch(() => {});
  useEffect(() => { load(); }, []);
  const create = async () => {
    try { const r = await api.createToken(name.trim() || "iOS Shortcut", scopes); setFresh(r.token); setName(""); load(); }
    catch (e) { toast({ msg: errMsg(e) }); }
  };
  const origin = location.origin;
  return (
    <Group title="API Tokens & iOS Shortcut" footer="Tokens are shown once. Revoke any token instantly.">
      <div className="space-y-3 border-b border-line p-4">
        <input className="input" placeholder="Token name, e.g. iPhone Shortcut" aria-label="Token name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
        <div className="flex flex-wrap gap-3 text-sm">
          {[["capture:write", "Capture only"], ["read", "Read"], ["admin", "Full access"]].map(([s, l]) => (
            <label key={s} className="flex min-h-9 items-center gap-2">
              <input type="checkbox" className="h-5 w-5 accent-[var(--accent)]" checked={scopes.includes(s)}
                onChange={(e) => setScopes(e.target.checked ? [...scopes, s] : scopes.filter((x) => x !== s))} />{l}</label>
          ))}
        </div>
        <button className="btn btn-primary !min-h-11" disabled={!scopes.length} onClick={create}>Create token</button>
        {fresh && (
          <div className="rounded-xl bg-sunk p-3 text-sm">
            <p className="mb-1 font-medium">Copy it now. It won't be shown again.</p>
            <code className="block break-all text-xs">{fresh}</code>
            <button className="btn mt-2" onClick={() => { navigator.clipboard.writeText(fresh); toast({ msg: "Copied" }); }}><Copy size={14} />Copy</button>
          </div>
        )}
      </div>
      {list.filter((t) => !t.revoked_at && !t.expires_at).map((t) => (
        <Row key={t.id} label={t.name} hint={t.scopes.replace(/,/g, " · ")}>
          <button className="btn btn-danger" onClick={() => confirm(`Revoke "${t.name}"?`) && api.revokeToken(t.id).then(load)}>Revoke</button>
        </Row>
      ))}
      <details className="p-4 text-sm">
        <summary className="min-h-9 cursor-pointer font-medium text-accent">iOS Shortcut guide: TikTok, Instagram, Safari, Photos</summary>
        <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-mute">
          <li>Create a token above (Capture only) and copy it.</li>
          <li>Shortcuts app → <b>+</b> → name it <b>Save to Elestash</b> → Details → turn on <b>Show in Share Sheet</b> (accept Any input).</li>
          <li>Add <b>Get Contents of URL</b>: URL <code>{origin}/api/v1/capture</code>, Method <b>POST</b>.</li>
          <li>Headers: <code>Authorization</code> = <code>Bearer YOUR_TOKEN</code>. Request Body: <b>Form</b>.</li>
          <li>Add form fields: <code>url</code> (Text) = Shortcut Input for links; or <code>file</code> (File) = Shortcut Input for photos and videos. Add <code>source</code> = <code>ios</code>.</li>
          <li><b>TikTok / Instagram:</b> Share → Save to Elestash. The link is saved instantly; captions or audio are transcribed locally.</li>
          <li><b>Safari:</b> Share → Save to Elestash saves the page and archives its text.</li>
          <li><b>Photos:</b> select photos or videos → Share → Save to Elestash.</li>
          <li>Needs HTTPS when you're away from home. See docs/IOS_SHORTCUT.md for details.</li>
        </ol>
      </details>
    </Group>
  );
}

function SignOutEverywhere({ onSignedOut }: { onSignedOut: () => void }) {
  const toast = useToast();
  const [asking, setAsking] = useState(false), [integ, setInteg] = useState(false), [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try {
      if (!(await guardSignOut(loadAccount()))) { setBusy(false); return; }
      await disconnectPush(api.pushSubscribe, api.pushDelete);
      await api.logoutAll(integ); onSignedOut();
    }
    catch (e) { toast({ msg: errMsg(e) }); setBusy(false); }
  };
  return (
    <>
      {asking && (
        <div className="p-3 text-[14px]" role="alertdialog" aria-label="Sign out everywhere">
          <p>This signs out every web browser and device, including this one. You will need to sign in again.</p>
          <label className="mt-3 flex cursor-pointer items-start gap-2">
            <input type="checkbox" className="mt-0.5 h-5 w-5" checked={integ} onChange={(e) => setInteg(e.target.checked)} />
            <span>Also disconnect API tokens, browser extensions, and push notifications</span>
          </label>
          <p className="mt-1 text-mute">Unchecked, those connections stay active. Email, Telegram, and Slack saving connections are only removed by deleting your account.</p>
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2 p-3">
        {asking && <button className="btn" disabled={busy} onClick={() => { setAsking(false); setInteg(false); }}>Cancel</button>}
        <button className="btn" disabled={busy} onClick={asking ? go : () => setAsking(true)}>{busy ? "Signing out…" : asking ? "Sign out everywhere now" : "Sign out everywhere"}</button>
      </div>
    </>
  );
}

function CopyBtn({ text, label = "Copy" }: { text: string; label?: string }) {
  const toast = useToast();
  return <button type="button" className="btn" onClick={() => navigator.clipboard.writeText(text).then(() => toast({ msg: "Copied" }), () => toast({ msg: "Copy failed; select the text instead" }))}>{label}</button>;
}

function RecoveryCodes({ codes, done }: { codes: string[]; done: () => void }) {
  return (
    <div className="p-3 text-[14px]" role="alertdialog" aria-label="Recovery codes">
      <p>Save these recovery codes somewhere safe. Each works once if you lose your authenticator. They are shown only now.</p>
      <pre className="my-2 select-all rounded bg-sunk p-3 font-mono text-[15px]">{codes.join("\n")}</pre>
      <div className="flex justify-end gap-2"><CopyBtn text={codes.join("\n")} /><button className="btn btn-primary" onClick={done}>I saved them</button></div>
    </div>
  );
}

function TwoFactor({ enabled, onChanged }: { enabled: boolean; onChanged: () => void }) {
  const toast = useToast(), qc = onChanged;
  const [mode, setMode] = useState<"" | "setup" | "key" | "disable" | "regen">(""), [pw, setPw] = useState(""), [code, setCode] = useState("");
  const [key, setKey] = useState<{ secret: string; otpauth_url: string } | null>(null), [codes, setCodes] = useState<string[] | null>(null), [busy, setBusy] = useState(false);
  const reset = () => { setMode(""); setPw(""); setCode(""); setKey(null); setBusy(false); };
  const run = async (f: () => Promise<void>) => { setBusy(true); try { await f(); } catch (e) { toast({ msg: errMsg(e) }); } setBusy(false); };
  const finish = () => { setCodes(null); reset(); qc(); };
  if (codes) return <RecoveryCodes codes={codes} done={finish} />;
  const pwRow = <Row label="Current password"><input className={field} type="password" autoComplete="current-password" aria-label="Current password for two-factor" autoFocus value={pw} onChange={(e) => setPw(e.target.value)} /></Row>;
  const codeRow = <Row label="Code" hint="Authenticator or recovery code"><input className={field} autoComplete="one-time-code" aria-label="Authenticator or recovery code" value={code} onChange={(e) => setCode(e.target.value)} /></Row>;
  return (
    <>
      <Row label="Two-factor sign-in" hint={enabled ? "Asks for an authenticator code after your password" : "Off"}><span className="text-[15px] text-mute">{enabled ? "Enabled" : "Not set up"}</span></Row>
      {mode === "setup" && pwRow}
      {mode === "key" && key && (
        <div className="space-y-2 p-3 text-[14px]">
          <p>Add this key to your authenticator app (choose “enter a setup key”), then type the 6-digit code it shows. Nothing is sent to any other service.</p>
          <div className="flex items-center gap-2"><code className="select-all break-all rounded bg-sunk px-2 py-1 font-mono text-[15px]">{key.secret}</code><CopyBtn text={key.secret} /></div>
          <p><a className="underline" href={key.otpauth_url}>Open in authenticator app</a></p>
          <input className="input" inputMode="numeric" autoComplete="one-time-code" aria-label="6-digit code" placeholder="123456" maxLength={7} autoFocus value={code} onChange={(e) => setCode(e.target.value)} />
        </div>
      )}
      {(mode === "disable" || mode === "regen") && <>{pwRow}{codeRow}</>}
      <div className="flex flex-wrap justify-end gap-2 p-3">
        {mode && <button className="btn" disabled={busy} onClick={reset}>Cancel</button>}
        {!enabled && !mode && <button className="btn" onClick={() => setMode("setup")}>Set up two-factor sign-in</button>}
        {mode === "setup" && <button className="btn btn-primary" disabled={busy || !pw} onClick={() => run(async () => { setKey(await api.totpSetup(pw)); setPw(""); setMode("key"); })}>Continue</button>}
        {mode === "key" && <button className="btn btn-primary" disabled={busy || !code.trim()} onClick={() => run(async () => { const r = await api.totpConfirm(code); setCodes(r.recovery_codes); toast({ msg: "Two-factor sign-in is on. Other devices were signed out." }); })}>Turn on</button>}
        {enabled && !mode && <>
          <button className="btn" onClick={() => setMode("regen")}>Regenerate recovery codes</button>
          <button className="btn btn-danger" onClick={() => setMode("disable")}>Disable two-factor sign-in</button>
        </>}
        {mode === "regen" && <button className="btn btn-primary" disabled={busy || !pw || !code.trim()} onClick={() => run(async () => { setCodes((await api.totpRecovery(pw, code)).recovery_codes); })}>Regenerate</button>}
        {mode === "disable" && <button className="btn btn-danger" disabled={busy || !pw || !code.trim()} onClick={() => run(async () => { await api.totpDisable(pw, code); toast({ msg: "Two-factor sign-in is off" }); reset(); qc(); })}>Disable</button>}
      </div>
    </>
  );
}

function Account({ me, onSignedOut, onChanged }: { me: Me; onSignedOut: () => void; onChanged: () => void }) {
  const toast = useToast();
  const [cur, setCur] = useState(""), [pw, setPw] = useState(""), [pw2, setPw2] = useState(""), [busy, setBusy] = useState(false);
  const save = async () => {
    if (pw.length < 10) return toast({ msg: "New password must be at least 10 characters" });
    if (pw !== pw2) return toast({ msg: "New passwords don't match" });
    setBusy(true);
    try { await api.changePassword(cur, pw); setCur(""); setPw(""); setPw2(""); toast({ msg: "Password changed. Other devices were signed out." }); }
    catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  const linked = me.mappings.email;
  const pwField = (label: string, v: string, set: (s: string) => void, ac: string) => (
    <Row label={label}><input className={field} type="password" autoComplete={ac} aria-label={label} value={v} onChange={(e) => set(e.target.value)} /></Row>
  );
  return (
    <Group title="Account" footer={linked.length ? `Email linked by your administrator: ${linked.join(", ")}` : "Email saving is set up by your administrator."}>
      <Row label="Signed in as" hint={me.is_admin ? "Administrator" : undefined}><span className="text-[15px] text-mute">{me.username}</span></Row>
      {pwField("Current password", cur, setCur, "current-password")}
      {pwField("New password", pw, setPw, "new-password")}
      {pwField("Confirm new", pw2, setPw2, "new-password")}
      <div className="flex justify-end p-3"><button className="btn btn-primary" disabled={busy || !cur || !pw} onClick={save}>Change password</button></div>
      <TwoFactor enabled={me.totp_enabled} onChanged={onChanged} />
      <SignOutEverywhere onSignedOut={onSignedOut} />
    </Group>
  );
}

function YourData({ totp }: { totp: boolean }) {
  const toast = useToast();
  const [trash, setTrash] = useState(false), [asking, setAsking] = useState(false), [pw, setPw] = useState(""), [otp, setOtp] = useState(""), [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try {
      const r = await api.exportLibrary(pw, trash, otp);
      setPw(""); setOtp(""); setAsking(false);
      const a = document.createElement("a"); // the browser streams the ZIP to disk; nothing is buffered in JS
      a.href = r.download_url; a.download = r.filename; document.body.appendChild(a); a.click(); a.remove();
      toast({ msg: r.missing_files.length ? `Download started. ${r.missing_files.length} file(s) were missing on the server: ${r.missing_files.map((f) => f.filename).join(", ")}` : "Download started" });
    } catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  const [usage, setUsage] = useState<Usage | null>(null);
  const [usageFailed, setUsageFailed] = useState(false);
  useEffect(() => {
    let live = true; // ignore a late answer after leaving Settings
    api.usage().then((u) => live && setUsage(u)).catch(() => live && setUsageFailed(true));
    return () => { live = false; };
  }, []);
  const ur = usageRows(usage, usageFailed);
  return (
    <Group title="Your data" footer="A ZIP with all your items, notes as Markdown, and original files. It is private to you; keep it safe. Archived and Local only items are included.">
      <Row label="Stashes" hint={ur.stashHint}><span className="text-right text-[15px] text-mute">{ur.stashes}</span></Row>
      <Row label="Storage used" hint={ur.storageHint}><span className="text-right text-[15px] text-mute">{ur.storage}</span></Row>
      <Row label="Include Trash"><input type="checkbox" className="h-5 w-5 cursor-pointer" aria-label="Include Trash" checked={trash} onChange={(e) => setTrash(e.target.checked)} /></Row>
      {asking && (
        <Row label="Current password">
          <input className={field} type="password" autoComplete="current-password" aria-label="Current password for export" autoFocus value={pw}
            onChange={(e) => setPw(e.target.value)} onKeyDown={(e) => e.key === "Enter" && pw && !busy && go()} />
        </Row>
      )}
      {asking && totp && (
        <Row label="Two-factor code" hint="Authenticator or recovery code">
          <input className={field} autoComplete="one-time-code" aria-label="Two-factor code for export" value={otp} onChange={(e) => setOtp(e.target.value)} onKeyDown={(e) => e.key === "Enter" && pw && otp && !busy && go()} />
        </Row>
      )}
      <div className="flex flex-wrap justify-end gap-2 p-3">
        {asking && <button className="btn" disabled={busy} onClick={() => { setAsking(false); setPw(""); setOtp(""); }}>Cancel</button>}
        <button className="btn btn-primary" disabled={busy || (asking && (!pw || (totp && !otp.trim())))} onClick={asking ? go : () => setAsking(true)}>{busy ? "Preparing…" : "Download my library"}</button>
      </div>
    </Group>
  );
}

function ChatAccounts({ enabled }: { enabled: { telegram: boolean; slack: boolean } }) {
  const toast = useToast();
  const [list, setList] = useState<LinkedAccount[]>([]), [code, setCode] = useState<{ code: string; expires_at: string } | null>(null);
  const load = () => api.linkedAccounts().then(setList).catch(() => {});
  useEffect(() => { load(); }, []);
  const make = () => api.pairingCode().then(setCode).catch((e) => toast({ msg: errMsg(e) }));
  const unlink = (a: LinkedAccount) => confirm(`Unlink this ${a.kind === "slack" ? "Slack" : "Telegram"} account?`) &&
    api.unlinkAccount(a).then(() => { toast({ msg: "Unlinked" }); load(); }).catch((e) => toast({ msg: errMsg(e) }));
  const where = [enabled.telegram && "Telegram", enabled.slack && "Slack"].filter(Boolean).join(" or ");
  return (
    <Group title="Stash from Chat" footer={where
      ? `Create a code, then send it to the Elestash bot in a private ${where} chat${enabled.slack ? " (in Slack: a direct message)" : ""}. A code works once and expires after 10 minutes.`
      : "Telegram and Slack are off. Ask your administrator to turn one on."}>
      {list.map((a) => (
        <Row key={a.kind + a.external_id} label={a.kind === "slack" ? "Slack" : "Telegram"} hint={a.external_id}>
          <button className="btn btn-danger" onClick={() => unlink(a)}>Unlink</button>
        </Row>
      ))}
      {where && (
        <div className="space-y-3 p-4">
          {code && (
            <div className="rounded-xl bg-sunk p-3 text-sm">
              <code className="block text-center text-2xl font-semibold tracking-widest" aria-label="Pairing code">{code.code}</code>
              <p className="mt-1 text-center text-xs text-mute">Expires at {new Date(code.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</p>
            </div>
          )}
          <button className="btn btn-primary" onClick={make}>{code ? "New code" : "Create pairing code"}</button>
          {code && <button className="btn ml-2" onClick={() => { load(); setCode(null); }}>Done</button>}
        </div>
      )}
    </Group>
  );
}

function UserEditor({ u, reload }: { u: UserRow; reload: () => void }) {
  const toast = useToast();
  const [tg, setTg] = useState(u.mappings.telegram.join(", ")), [em, setEm] = useState(u.mappings.email.join(", ")), [pw, setPw] = useState("");
  const run = (p: Promise<unknown>, ok: string) => p.then(() => { toast({ msg: ok }); reload(); }).catch((e) => toast({ msg: errMsg(e) }));
  return (
    <div className="space-y-1 bg-sunk/50 px-1 pb-2">
      <Row label="Telegram IDs"><input className={field} aria-label={`Telegram IDs for ${u.username}`} placeholder="123456789, …" value={tg} onChange={(e) => setTg(e.target.value)} /></Row>
      <Row label="Email addresses"><input className={field} aria-label={`Email addresses for ${u.username}`} placeholder="name@example.com, …" value={em} onChange={(e) => setEm(e.target.value)} /></Row>
      <div className="flex justify-end px-3">
        <button className="btn" onClick={() => run(api.setMappings(u.id, { telegram: toList(tg), email: toList(em) }), "Links saved")}>Save links</button>
      </div>
      {!u.is_admin && <>
        <Row label="New password"><input className={field} type="password" autoComplete="new-password" aria-label={`New password for ${u.username}`} value={pw} onChange={(e) => setPw(e.target.value)} /></Row>
        <div className="flex flex-wrap justify-end gap-2 px-3">
          <button className="btn" disabled={pw.length < 10} onClick={() => run(api.resetPassword(u.id, pw).then(() => setPw("")), "Password reset. They were signed out.")}>Reset password</button>
          {u.totp_enabled && <button className="btn" onClick={() => confirm(`Turn off two-factor sign-in for ${u.username}? They will be signed out.`) && run(api.resetTotp(u.id), "Two-factor sign-in reset. They were signed out.")}>Reset 2FA</button>}
          <button className="btn" onClick={() => run(api.userAction(u.id, u.disabled ? "enable" : "disable"), u.disabled ? "Account enabled" : "Account disabled")}>{u.disabled ? "Enable" : "Disable"}</button>
          <button className="btn btn-danger" onClick={() => confirm(`Remove ${u.username} and permanently delete their whole library?`) && run(api.removeUser(u.id), "User removed")}>Remove</button>
        </div>
      </>}
    </div>
  );
}

function Users() {
  const toast = useToast();
  const [list, setList] = useState<UserRow[]>([]), [name, setName] = useState(""), [pw, setPw] = useState("");
  const load = () => api.users().then(setList).catch(() => {});
  useEffect(() => { load(); }, []);
  const add = async () => {
    try { await api.createUser(name.trim(), pw); setName(""); setPw(""); toast({ msg: "User added" }); load(); } catch (e) { toast({ msg: errMsg(e) }); }
  };
  return (
    <Group title="Users" footer="Each person has a private library that nobody else, including you, can read. Disabling or removing an account signs them out and revokes their API tokens.">
      {list.map((u) => (
        <details key={u.id} className="border-b border-line last:border-0">
          <summary className="flex min-h-12 cursor-pointer items-center gap-3 px-4 py-2 text-[15px]">
            <span className="min-w-0 flex-1 truncate">{u.username}</span>
            <span className="text-xs text-mute">{u.is_admin ? "Administrator" : u.disabled ? "Disabled" : "Active"}</span>
          </summary>
          <UserEditor key={JSON.stringify([u.mappings, u.disabled, u.totp_enabled])} u={u} reload={load} />
        </details>
      ))}
      <div className="space-y-2 border-t border-line p-4">
        <input className="input" placeholder="New username" aria-label="New username" autoComplete="off" maxLength={64} value={name} onChange={(e) => setName(e.target.value)} />
        <input className="input" type="password" placeholder="Temporary password (10+ characters)" aria-label="Temporary password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} />
        <button className="btn btn-primary" disabled={!name.trim() || pw.length < 10} onClick={add}>Add user</button>
      </div>
    </Group>
  );
}

function AppearanceExtras() {
  const [pal, setPal] = useState(getPalette()), [font, setF] = useState(getFont()), [wd, setWd] = useState(wantsWeekday());
  return (<>
    <Row label="Extra theme" hint="This device only">
      <select className={field + " cursor-pointer"} aria-label="Extra theme" value={pal} onChange={(e) => { setPal(e.target.value); setPalette(e.target.value); }}>
        <option value="">None</option>{Object.entries(PALETTES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
      </select>
    </Row>
    <Row label="Font">
      <select className={field + " cursor-pointer"} aria-label="Font" value={font} onChange={(e) => { setF(e.target.value); setFont(e.target.value); }}>
        {Object.entries(FONTS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
      </select>
    </Row>
    <Row label="Weekday names on dates"><Switch on={wd} label="Weekday names on dates" onChange={(v) => { setWd(v); localStorage.setItem("weekday", v ? "1" : "0"); }} /></Row>
  </>);
}

export function SettingsView({ density, setDensity, onTour, onSignedOut }: { density: string; setDensity: (d: string) => void; onTour: () => void; onSignedOut: () => void }) {
  const toast = useToast();
  const [tz, setTz] = useState("UTC"), [me, setMe] = useState<Me | null>(null), [chat, setChat] = useState({ telegram: false, slack: false });
  const [rt, setRt] = useState("09:00"), [chans, setChans] = useState<string[] | null>(null);
  useEffect(() => { api.settings().then((s) => { setTz(s.timezone); setChat(s.chat_enabled); setRt(s.default_reminder_time); setChans(s.delivery_channels); }).catch(() => {}); api.me().then(setMe).catch(() => {}); }, []);
  const [ocr, setOcr] = useState(true);
  useEffect(() => { api.settings().then((s) => setOcr(s.ocr_enabled !== false)).catch(() => {}); }, []);
  const [dg, setDg] = useState({ on: false, hour: 8, channel: "chat" });
  useEffect(() => { api.settings().then((s) => setDg({ on: s.digest_enabled, hour: s.digest_hour, channel: s.digest_channel })).catch(() => {}); }, []);
  const putDigest = (n: typeof dg) => { setDg(n); api.putSettings({ digest_enabled: n.on, digest_hour: n.hour, digest_channel: n.channel }).catch((er) => toast({ msg: errMsg(er) })); };
  const zones: string[] = (Intl as any).supportedValuesOf?.("timeZone") ?? ["UTC"];
  const [testing, setTesting] = useState(false);
  const test = async () => {
    setTesting(true);
    try { await api.testAI(); toast({ msg: "Connection OK" }); } catch (e) { toast({ msg: errMsg(e) }); }
    setTesting(false);
  };
  return (
    <div className="space-y-7 pb-8">
      <Group title="General">
        <Row label="Appearance"><ThemeSwitch /></Row>
        <AppearanceExtras />
        <OfflineRow />
        <InstallRows />
        <Row label="Timezone">
          <select className={field + " cursor-pointer"} aria-label="Timezone" value={tz}
            onChange={(e) => { setTz(e.target.value); setUserTz(e.target.value); api.putSettings({ timezone: e.target.value }).catch((er) => toast({ msg: errMsg(er) })); }}>
            {[...new Set([tz, ...zones])].map((z) => <option key={z}>{z}</option>)}
          </select>
        </Row>
        <Row label="Card density">
          <div className="inline-flex rounded-lg bg-sunk p-0.5">
            {["normal", "compact"].map((d) => (
              <button key={d} aria-pressed={density === d} className={`min-h-8 rounded-md px-3 text-sm capitalize ${density === d ? "bg-card shadow-sm" : "text-mute"}`} onClick={() => setDensity(d)}>{d}</button>
            ))}
          </div>
        </Row>
      </Group>
      <Group title="Images & search">
        <Row label="Recognize text in images" hint="Off stops new text recognition and backfill for your account. Text already recognized stays searchable unless the item is deleted.">
          <Switch on={ocr} label="Recognize text in images" onChange={(v) => { setOcr(v); api.putSettings({ ocr_enabled: v }).catch((er) => { setOcr(!v); toast({ msg: errMsg(er) }); }); }} />
        </Row>
      </Group>
      <Group title="Reminders">
        <Row label="Default time" hint="Used when you give only a day">
          <input type="time" className={field} aria-label="Default reminder time" value={rt}
            onChange={(e) => { setRt(e.target.value); if (e.target.value) api.putSettings({ default_reminder_time: e.target.value }).catch((er) => toast({ msg: errMsg(er) })); }} />
        </Row>
        <Row label="Delivery" hint="First that works is used; in-app is the last fallback">
          <div className="flex flex-wrap justify-end gap-x-4 gap-y-1">
            {[["push", "Push"], ["telegram", "Telegram"], ["slack", "Slack"], ["email", "Email"], ["inapp", "In-app"]].map(([k, l]) => (
              <label key={k} className="flex min-h-9 items-center gap-1.5 text-[15px]">
                <input type="checkbox" checked={(chans ?? ["telegram", "email"]).includes(k)} onChange={(e) => {
                  const cur = chans ?? ["telegram", "email"], next = ["push", "telegram", "slack", "email", "inapp"].filter((c) => (c === k ? e.target.checked : cur.includes(c)));
                  setChans(next); api.putSettings({ delivery_channels: next }).catch((er) => toast({ msg: errMsg(er) }));
                }} />{l}
              </label>
            ))}
          </div>
        </Row>
      </Group>
      <Group title="Notifications">
        <PushRow />
        <Row label="Morning digest" hint="Today's reminders and what you stashed yesterday"><Switch on={dg.on} label="Morning digest" onChange={(v) => putDigest({ ...dg, on: v })} /></Row>
        {dg.on && <>
          <Row label="Digest hour"><select className={field} aria-label="Digest hour" value={dg.hour} onChange={(e) => putDigest({ ...dg, hour: +e.target.value })}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}</select></Row>
          <Row label="Digest via"><select className={field} aria-label="Digest channel" value={dg.channel} onChange={(e) => putDigest({ ...dg, channel: e.target.value })}>
            <option value="chat">Chat (email if chat fails)</option><option value="email">Email (chat if email fails)</option></select></Row>
        </>}
      </Group>
      <Group title="Help"><Row label="Welcome tour"><button className="btn" onClick={onTour}>Replay</button></Row></Group>
      {me && <Account me={me} onSignedOut={onSignedOut} onChanged={() => api.me().then(setMe).catch(() => {})} />}
      <div id="your-data"><YourData totp={!!me?.totp_enabled} /></div>
      {me && <ChatAccounts enabled={chat} />}
      <BrowserExtension />
      <Tokens />
      {me?.is_admin && <>
      <Users />
      <Connector name="imap" title="Email Intake" footer="Off by default. Only senders linked to a user (under Users) are saved, into that user's library. Passwords are encrypted and never shown again."
        fields={[
          { key: "host", label: "IMAP host", ph: "imap.example.com" }, { key: "port", label: "Port", type: "number" },
          { key: "username", label: "Username" }, { key: "password", label: "Password", type: "secret" },
          { key: "folder", label: "Folder", ph: "INBOX" },
          { key: "smtp_host", label: "SMTP host", ph: "for reminder emails" }, { key: "smtp_port", label: "SMTP port", type: "number" },
          { key: "notify_to", label: "Admin reminders to", ph: "you@example.com" },
          { key: "authserv_id", label: "Trusted authserv-id", ph: "mx.example.com (email reminders stay off until set)" },
        ]} />
      <Connector name="telegram" title="Telegram Bot" footer="Off by default. People link their own chat in Settings with a pairing code; only linked chats can save items, into their own library."
        fields={[
          { key: "bot_token", label: "Bot token", type: "secret", ph: "From @BotFather" },
          { key: "confirm", label: "Reply on save", type: "switch" },
        ]} />
      <Connector name="slack" title="Slack App" footer="Off by default. Needs a Slack app (see the README for the manifest): paste its bot token (xoxb-…) and app-level token (xapp-…). Uses Socket Mode, so no inbound port is needed. Tokens are encrypted and never shown again."
        fields={[
          { key: "bot_token", label: "Bot token", type: "secret", ph: "xoxb-…" },
          { key: "app_token", label: "App-level token", type: "secret", ph: "xapp-…" },
          { key: "confirm", label: "Reply on save", type: "switch" },
        ]} />
      <Connector name="ai" title="AI Provider (Optional)" footer="Off by default. When on, questions and the matching items are sent to this provider. Items marked Local only are never sent."
        fields={[
          { key: "base_url", label: "Base URL", ph: "https://api.openai.com/v1" }, { key: "model", label: "Model", ph: "gpt-4o-mini" },
          { key: "api_key", label: "API key", type: "secret" },
        ]}
        extra={<button className="btn" disabled={testing} onClick={test}>{testing ? "Testing…" : "Test Connection"}</button>} />
      </>}
      {me && !me.is_admin && <DeleteAccount me={me} onDeleted={onSignedOut} />}
    </div>
  );
}

function DeleteAccount({ me, onDeleted }: { me: Me; onDeleted: () => void }) {
  const toast = useToast();
  const [asking, setAsking] = useState(false), [pw, setPw] = useState(""), [otp, setOtp] = useState(""), [name, setName] = useState(""), [busy, setBusy] = useState(false);
  const [unsent, setUnsent] = useState(0);
  useEffect(() => { const a = loadAccount(); if (a) listFor(a).then((l) => setUnsent(l.length), () => {}); }, []);
  const ready = !!pw && name === me.username && (!me.totp_enabled || !!otp.trim());
  const go = async () => {
    setBusy(true);
    try {
      await api.deleteAccount(pw, name, otp);
      const a = loadAccount(); if (a) await removeAllFor(a).catch(() => {}); // the deleted account's unsent captures go too
      onDeleted();
    }
    catch (e) { toast({ msg: errMsg(e) }); setBusy(false); }
  };
  return (
    <div className="mt-8 border-t border-line pt-6">
      <Group title="Delete account">
        {asking && (
          <div className="p-3 text-[14px]" role="alertdialog" aria-label="Delete account">
            <p><button type="button" className="underline" onClick={() => document.getElementById("your-data")?.scrollIntoView({ behavior: "smooth" })}>Download my library first</button> (see Your data above); you cannot get it back afterwards.</p>
            {unsent > 0 && <p className="mt-2 font-medium">{unsent} unsent capture{unsent > 1 ? "s" : ""} saved on this device will be deleted too.</p>}
            <p className="mt-2">Deleting is immediate and permanent. All your items, Trash, media files, reminders, integrations, and email/Telegram/Slack connections are removed. Older server backups keep your data until those backups are removed.</p>
          </div>
        )}
        {asking && <Row label="Current password"><input className={field} type="password" autoComplete="current-password" aria-label="Current password to delete account" value={pw} onChange={(e) => setPw(e.target.value)} /></Row>}
        {asking && me.totp_enabled && <Row label="Two-factor code" hint="Authenticator or recovery code"><input className={field} autoComplete="one-time-code" aria-label="Two-factor code to delete account" value={otp} onChange={(e) => setOtp(e.target.value)} /></Row>}
        {asking && <Row label="Type your username" hint={me.username}><input className={field} autoComplete="off" aria-label="Type your username to confirm" value={name} onChange={(e) => setName(e.target.value)} /></Row>}
        <div className="flex flex-wrap justify-end gap-2 p-3">
          {asking && <button className="btn" disabled={busy} onClick={() => { setAsking(false); setPw(""); setOtp(""); setName(""); }}>Cancel</button>}
          <button className="btn btn-danger" disabled={busy || (asking && !ready)} onClick={asking ? go : () => setAsking(true)}>{busy ? "Deleting…" : asking ? "Permanently delete my account" : "Delete my account"}</button>
        </div>
      </Group>
    </div>
  );
}

function PushRow() {
  const toast = useToast();
  const [on, setOn] = useState(false), [busy, setBusy] = useState(false), [perm, setPerm] = useState(() => "Notification" in window ? Notification.permission : "denied");
  const secure = window.isSecureContext, supported = secure && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  useEffect(() => { if (supported) navigator.serviceWorker.getRegistration("/sw.js").then((r) => r?.pushManager.getSubscription()).then((s) => setOn(!!s)).catch(() => {}); }, [supported]);
  const kind = pushKind({ secure, ios: isIOS(navigator), standalone: isStandalone(window), supported, permission: perm, subscribed: on, wasOn: localStorage.getItem(PUSH_FLAG) === "1" });
  const toggle = async () => {
    setBusy(true);
    try {
      if (on) {
        const cur = await (await navigator.serviceWorker.getRegistration("/sw.js"))?.pushManager.getSubscription();
        await cur?.unsubscribe(); localStorage.removeItem(PUSH_FLAG); setOn(false);
      } else {
        const p = await Notification.requestPermission(); // first await, so the browser still counts the click
        setPerm(p);
        if (p !== "granted") throw new Error("Notifications were not allowed in this browser");
        const reg = await navigator.serviceWorker.register("/sw.js");
        const k = (await api.pushKey()).replace(/-/g, "+").replace(/_/g, "/");
        const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: Uint8Array.from(atob(k), (c) => c.charCodeAt(0)) });
        await api.pushSubscribe(sub.toJSON());
        localStorage.setItem(PUSH_FLAG, "1"); setOn(true);
      }
    } catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  const hint = {
    http: "Needs HTTPS (or localhost) for lock-screen alerts. This page is on plain HTTP.",
    "ios-tab": "On iPhone and iPad, lock-screen alerts work only in Elestash added to the Home Screen. Add it there, open it from the Home Screen, then enable push.",
    blocked: "Notifications are blocked for Elestash. Allow them in this browser's site settings, then enable push.",
    unsupported: "This browser doesn't support lock-screen alerts.",
    again: "Alerts need to be enabled again on this device.",
    ready: "Reminders show as “You have a reminder”, with no details",
  }[kind];
  return (
    <div className="flex min-h-12 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-2 last:border-0">
      <div className="min-w-0 flex-1 basis-48 text-[15px]">Lock-screen alerts<div className="text-xs text-mute">{hint}</div></div>
      {kind !== "ios-tab" && <div className="flex basis-full justify-end sm:basis-auto"><button className="btn" disabled={busy || kind === "http" || kind === "unsupported"} onClick={toggle}>{on ? "Turn off on this device" : "Enable push"}</button></div>}
    </div>
  );
}

const CHECK_MSG: Record<UpdateResult | "checking", string> = {
  checking: "Checking…", current: "Elestash is up to date.", ready: "A new version is ready.",
  unavailable: "Could not check for updates. Check your connection or sign in again.", failed: "Could not check for updates. Check your connection or sign in again.",
};
function InstallRows() {
  const s = useSyncExternalStore(subscribe, getSnapshot);
  const kind = installKind(s, navigator);
  const [res, setRes] = useState<UpdateResult | "checking" | "">("");
  const check = async () => { setRes("checking"); setRes(await checkForUpdate(true)); };
  const row = "flex min-h-12 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-2 last:border-0";
  const hint = (t: string) => <div className="text-xs text-mute">{t}</div>;
  const plain: Record<string, string> = {
    http: "Elestash works as usual in this browser. Installing, reopening offline, and push alerts need HTTPS (or localhost).",
    safari: "In Safari, choose File, then Add to Dock.",
    other: "Use this browser's install or app menu if it has one. Chrome and Edge can install Elestash.",
    installed: "Elestash is installed on this device.",
  };
  const b = (t: string) => <b className="font-semibold">{t}</b>;
  return (
    <>
      <div className={row}>
        <div className="min-w-0 flex-1 basis-48">
          <div className="flex items-baseline justify-between gap-3"><span className="text-[15px]">Install app</span>{kind === "installed" && <span className="text-sm font-medium">Installed</span>}</div>
          {kind === "installable" && hint("Add Elestash to this device. It opens in its own window.")}
          {kind === "ios" && (
            <ol className="mt-2 flex flex-col gap-2">
              {[<>Tap {b("Share")} in the browser toolbar.</>, <>Choose {b("Add to Home Screen")}.</>, <>If you see {b("Open as Web App")}, turn it on, then tap {b("Add")}.</>].map((t, i) => (
                <li key={i} className="flex items-start gap-2.5 text-sm leading-snug"><span className="-mt-px inline-flex h-[22px] w-[22px] flex-none items-center justify-center rounded-full bg-sunk text-xs font-semibold">{i + 1}</span><span>{t}</span></li>
              ))}
            </ol>
          )}
          {plain[kind] && hint(plain[kind])}
        </div>
        {kind === "installable" && <button className="btn btn-primary min-h-11 w-full sm:min-h-0 sm:w-auto" onClick={() => { promptInstall(); }}>Install Elestash</button>}
      </div>
      <div className={row}>
        <div className="w-36 shrink-0 text-[15px] sm:w-44">Installed version{res && <div role="status" className="text-xs text-mute">{CHECK_MSG[res]}</div>}</div>
        <div className="flex min-w-0 flex-1 items-center justify-end gap-3"><span className="tnum text-sm text-mute">v{__APP_VERSION__}</span>
          <button className="btn" disabled={res === "checking"} onClick={check}>Check for updates</button></div>
      </div>
    </>
  );
}

function OfflineRow() {
  const [sw, setSw] = useState(false);
  useEffect(() => { if ("serviceWorker" in navigator) navigator.serviceWorker.getRegistration("/sw.js").then((r) => setSw(!!r), () => {}); }, []);
  const ok = window.isSecureContext && "serviceWorker" in navigator;
  return (
    <Row label="Offline capture" hint={ok ? (sw ? "Elestash can reopen offline on this device" : "Reload once to enable reopening offline")
      : "Plain HTTP: captures are saved only while this tab stays open. Reopening offline needs HTTPS or localhost."}>
      <span className="text-sm text-mute">{ok ? "Notes and photos" : "Open tabs only"}</span>
    </Row>
  );
}
