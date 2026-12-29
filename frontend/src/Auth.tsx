import { useState, type FormEvent } from "react";
import { api } from "./api";
import { errMsg } from "./util";

export function Auth({ setup, onDone }: { setup: boolean; onDone: () => void }) {
  const [user, setUser] = useState(""), [pw, setPw] = useState(""), [pw2, setPw2] = useState("");
  const [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr("");
    if (setup && pw.length < 10) return setErr("Password must be at least 10 characters.");
    if (setup && pw !== pw2) return setErr("Passwords don't match.");
    setBusy(true);
    try { await (setup ? api.setup(user.trim(), pw) : api.login(user.trim(), pw)); onDone(); }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  };
  return (
    <main className="flex min-h-full items-center justify-center p-6">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4 p-8">
        <img src="/icon.svg" alt="" className="mx-auto h-16 w-16 rounded-[16px]" />
        <div className="text-center">
          <h1 className="text-2xl font-semibold">{setup ? "Welcome to Elestash" : "Sign in"}</h1>
          <p className="mt-1 text-sm text-mute">{setup ? "Create your admin account to get started." : "Save anything. Find it instantly."}</p>
        </div>
        <input className="input" placeholder="Email or username" aria-label="Email or username" autoComplete="username" autoFocus
          value={user} onChange={(e) => setUser(e.target.value)} required maxLength={64} />
        <input className="input" type="password" placeholder="Password" aria-label="Password" autoComplete={setup ? "new-password" : "current-password"}
          value={pw} onChange={(e) => setPw(e.target.value)} required />
        {setup && <input className="input" type="password" placeholder="Confirm password" aria-label="Confirm password" autoComplete="new-password"
          value={pw2} onChange={(e) => setPw2(e.target.value)} required />}
        {err && <p role="alert" className="text-sm text-[#FF3B30]">{err}</p>}
        <button className="btn btn-primary w-full !min-h-11" disabled={busy}>{setup ? "Create account" : "Sign in"}</button>
      </form>
    </main>
  );
}
