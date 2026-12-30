import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { CheckSquare, Lock, LockOpen, Mic, Paperclip, Send, Square, X, Link as LinkIcon, Bell, Hourglass } from "lucide-react";
import { api } from "./api";
import { ExpiryButton, ReminderButton, useToast } from "./ui";
import { dayEnd, shortDay } from "./expiry";
import { errMsg, getUserTz, named } from "./util";
import { enqueue, loadAccount, newKey, QueueError, unreachable } from "./offlineQueue";
import { captureHeaders } from "./offlineSync";
import { consumeShared } from "./pwa";
import { useReportUnsaved } from "./unsaved";

export type ComposerHandle = { upload: (files: File[]) => Promise<void>; prefill: (t: string) => void; offer: (t: string) => boolean; focus: () => void; dirty: () => boolean };

/** One capture call. Used by the composer, voice memos and drag-and-drop. */
export async function captureForm(f: { text?: string; files?: File[]; checklist?: boolean; localOnly?: boolean; remindAt?: Date | null; expires?: string | null; key?: string }) {
  const fd = new FormData();
  if (f.text) fd.set("text", f.text);
  if (f.checklist) fd.set("kind", "checklist");
  if (f.localOnly) fd.set("local_only", "true");
  if (f.expires) fd.set("expires_at", f.expires);
  fd.set("source", "web");
  for (const file of f.files ?? []) fd.append("file", named(file, "upload"));
  const item = await api.capture(fd, f.key ? captureHeaders(f.key, loadAccount()) : undefined);
  if (f.remindAt) await api.createReminder({ item_id: item.id, due_at: f.remindAt.toISOString() });
  return item;
}

export function Composer({ onCaptured, ref }: { onCaptured: () => void; ref?: Ref<ComposerHandle> }) {
  const [text, setText] = useState(""), [files, setFiles] = useState<File[]>([]);
  const [checklist, setChecklist] = useState(false), [localOnly, setLocalOnly] = useState(false);
  const [remind, setRemind] = useState<Date | null>(null), [expires, setExpires] = useState<string | null>(null), [busy, setBusy] = useState(false), [focus, setFocus] = useState(false);
  const ta = useRef<HTMLTextAreaElement>(null), pick = useRef<HTMLInputElement>(null);
  const toast = useToast();
  const rec = useRecorder(async (blob) => {
    try { await captureForm({ files: [named(blob, "voice-memo")], localOnly }); onCaptured(); toast({ msg: "Voice memo stashed. Transcribing…" }); }
    catch (e) { toast({ msg: errMsg(e) }); }
  });

  useReportUnsaved(!!text.trim() || files.length > 0 || rec.on);
  const [pend, setPend] = useState(""); // shared text that arrived while a draft was unsent: shown, never saved automatically
  const key = useRef<string | null>(null); // made when Stash is first pressed; reused by every retry of the same content
  useEffect(() => { key.current = null; }, [text, files, checklist, localOnly, expires]);
  useEffect(() => { const t = ta.current!; t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 320) + "px"; }, [text]);

  const submit = async () => {
    if (busy || (!text.trim() && !files.length)) return;
    setBusy(true);
    const k = key.current ??= newKey(), acct = loadAccount(), photosOnly = files.every((f) => f.type.startsWith("image/"));
    const done = () => { setText(""); setFiles([]); setRemind(null); setExpires(null); setChecklist(false); onCaptured(); };
    const save = async () => { // IndexedDB first; the composer is cleared only after it succeeds
      try {
        await enqueue(acct!, { body: text, localOnly, checklist, expiresAt: expires ? dayEnd(expires, getUserTz()) : null,
          photos: files.map((f) => { const n = named(f, "upload"); return { name: n.name, type: n.type, blob: n as Blob }; }) }, k);
        done(); toast({ msg: "Saved on this device. It will send when Elestash is reachable." });
      } catch (e) { toast({ msg: e instanceof QueueError ? e.message : errMsg(e) }); }
    };
    const queueable = !remind && photosOnly && !!acct?.offline_capture;
    try {
      if (!navigator.onLine) {
        if (remind) toast({ msg: "Reminders need a connection. Remove the reminder, or try again when connected. Your note is still here." });
        else if (!photosOnly) toast({ msg: "Offline capture supports notes and photos only. Your note and files are still here." });
        else if (!acct?.offline_capture) toast({ msg: "This server does not support offline capture. Your note is still here." });
        else await save();
      } else {
        await captureForm({ text, files, checklist: checklist && !files.length, localOnly, remindAt: remind, expires, key: k });
        done();
      }
    } catch (e) { if (queueable && unreachable(e)) await save(); else toast({ msg: errMsg(e) }); }
    setBusy(false);
  };

  useImperativeHandle(ref, () => ({
    upload: async (fs) => {
      try { for (const f of fs) await captureForm({ files: [f], localOnly }); onCaptured(); toast({ msg: `Stashed ${fs.length} file${fs.length > 1 ? "s" : ""}` }); }
      catch (e) { toast({ msg: errMsg(e) }); }
    },
    prefill: (t) => { setText(t); ta.current?.focus(); },
    offer: (t) => { if (text.trim() || files.length) { setPend(t); return false; } setText(t); ta.current?.focus(); return true; }, // never replaces an unsent draft
    focus: () => ta.current?.focus(),
    dirty: () => !!text.trim() || files.length > 0,
  }));

  const first = text.trim().split("\n")[0];
  const hint = /^https?:\/\/\S+$/i.test(text.trim()) ? "Link" : /^\s*[-*] /.test(first) && text.includes("\n") ? "Checklist" : "";
  const open = focus || text || files.length || rec.on;

  const note = pend && (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line px-4 py-2 text-[13px]">
      <span className="min-w-0 flex-1 basis-48 truncate text-mute">Shared text is waiting: {pend.replace(/\s+/g, " ").slice(0, 80)}</span>
      <button className="btn !min-h-8" onClick={() => { setText((t) => (t.trim() ? t + "\n" : "") + pend); consumeShared(); setPend(""); }}>Use shared text</button>
      <button className="btn !min-h-8 !bg-transparent text-mute" onClick={() => { consumeShared(); setPend(""); }}>Dismiss</button>
    </div>
  );
  return (
    <section className={`card transition-shadow ${open ? "shadow-lg" : ""}`} aria-label="Quick capture">
      <textarea id="composer" ref={ta} rows={open ? 3 : 1} value={text} placeholder={checklist ? "One item per line…" : "Stash a note, link, or idea…"}
        aria-label="Quick capture"
        className="block w-full resize-none bg-transparent px-4 pt-3.5 text-[17px] outline-none placeholder:text-mute"
        onChange={(e) => setText(e.target.value)} onFocus={() => setFocus(true)} onBlur={() => setFocus(false)}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); } }}
        onPaste={(e) => { const fs = [...e.clipboardData.files]; if (fs.length) { e.preventDefault(); setFiles((p) => [...p, ...fs]); } }} />
      {(files.length > 0 || hint || remind || expires || localOnly) && (
        <div className="flex flex-wrap gap-2 px-4 pt-1">
          {hint && <span className="pill text-accent">{hint === "Link" ? <LinkIcon size={12} /> : <CheckSquare size={12} />}{hint} detected</span>}
          {localOnly && <span className="pill"><Lock size={12} />Local only</span>}
          {remind && <span className="pill"><Bell size={12} />{remind.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
            <button aria-label="Remove reminder" onClick={() => setRemind(null)}><X size={12} /></button></span>}
          {expires && <span className="pill"><Hourglass size={12} />Expires {shortDay(expires)}
            <button aria-label="Remove expiration" onClick={() => setExpires(null)}><X size={12} /></button></span>}
          {files.map((f, i) => (
            <span key={i} className="pill max-w-48"><span className="truncate">{f.name || "Pasted image"}</span>
              <button aria-label="Remove attachment" onClick={() => setFiles(files.filter((_, j) => j !== i))}><X size={12} /></button></span>
          ))}
        </div>
      )}
      {rec.on && (
        <div className="flex items-center gap-3 px-4 pt-2 text-sm" role="status">
          <span className="wave" aria-hidden>{[0, 1, 2, 3, 4, 5, 6].map((i) => <i key={i} style={{ animationDelay: `${i * 0.12}s` }} />)}</span>
          <span className="tnum font-medium">{Math.floor(rec.sec / 60)}:{String(rec.sec % 60).padStart(2, "0")}</span>
          <span className="text-mute">Recording…</span>
          <button className="btn btn-danger ml-auto" onClick={rec.cancel}>Cancel</button>
          <button className="btn btn-primary" onClick={rec.stop}><Square size={14} fill="currentColor" />Stash</button>
        </div>
      )}
      <div className="flex items-center gap-0.5 px-2 pb-2 pt-1">
        <input ref={pick} type="file" multiple hidden accept="image/*,video/*,audio/*,.pdf,.txt,.md,.csv,.json"
          onChange={(e) => { setFiles((p) => [...p, ...(e.target.files ?? [])]); e.target.value = ""; }} />
        <button className="icon-btn" aria-label="Attach file, photo or video" title="Attach" onClick={() => pick.current?.click()}><Paperclip size={18} /></button>
        <button className={`icon-btn ${rec.on ? "on" : ""}`} aria-label="Record voice memo" title="Record voice memo" onClick={rec.on ? rec.stop : rec.start}><Mic size={18} /></button>
        <button className={`icon-btn ${checklist ? "on" : ""}`} aria-pressed={checklist} aria-label="Checklist mode" title="Checklist mode" onClick={() => setChecklist(!checklist)}><CheckSquare size={18} /></button>
        <button className={`icon-btn ${localOnly ? "on" : ""}`} aria-pressed={localOnly} aria-label="Local only (never sent to AI)" title="Local only: never sent to AI" onClick={() => setLocalOnly(!localOnly)}>
          {localOnly ? <Lock size={18} /> : <LockOpen size={18} />}</button>
        <ReminderButton onPick={setRemind} />
        <ExpiryButton current={expires} onPick={setExpires} />
        <span className="ml-auto hidden text-xs text-mute sm:block">⌘↵ to stash</span>
        <button className="btn btn-primary ml-2 !min-h-9" disabled={busy || (!text.trim() && !files.length)} aria-label="Stash" onClick={submit}><Send size={15} />Stash</button>
      </div>
      {note}
    </section>
  );
}

function useRecorder(onDone: (b: Blob) => void) {
  const [on, setOn] = useState(false), [sec, setSec] = useState(0);
  const mr = useRef<MediaRecorder | null>(null), chunks = useRef<Blob[]>([]), tm = useRef(0), keep = useRef(true);
  const toast = useToast();
  useEffect(() => () => { keep.current = false; mr.current?.state === "recording" && mr.current.stop(); clearInterval(tm.current); }, []);
  const end = (save: boolean) => { keep.current = save; mr.current?.stop(); };
  return {
    on, sec, stop: () => end(true), cancel: () => end(false),
    start: async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const mime = ["audio/webm;codecs=opus", "audio/mp4"].find((m) => MediaRecorder.isTypeSupported(m));
        const r = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
        chunks.current = []; keep.current = true; mr.current = r;
        r.ondataavailable = (e) => e.data.size && chunks.current.push(e.data);
        r.onstop = () => {
          stream.getTracks().forEach((t) => t.stop()); clearInterval(tm.current); setOn(false);
          if (keep.current && chunks.current.length) onDone(new Blob(chunks.current, { type: r.mimeType }));
        };
        r.start(); setSec(0); setOn(true);
        tm.current = window.setInterval(() => setSec((s) => s + 1), 1000);
      } catch { toast({ msg: "Microphone unavailable. Check browser permissions (HTTPS required)." }); }
    },
  };
}
