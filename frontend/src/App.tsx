import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Archive, CircleHelp, Bell, CheckSquare, Folder, Eye, EyeOff, ListChecks, FileSearch, Inbox, LogOut, CloudOff, Pencil, Pin, Plus, Search, Settings, Sparkles, Tag as TagIcon, Trash2, Upload, X, ArrowUp } from "lucide-react";
import { api, type Filter, type Item, type PageInfo, type TagInfo } from "./api";
import { Auth } from "./Auth";
import { FlexView, LayoutSwitch, usePullRefresh, type Layout } from "./Layouts";
import { ItemCard } from "./Card";
import { shortLabel } from "./titles";
import { Composer, type ComposerHandle } from "./Composer";
import { Notices } from "./Notices";
import { BulkBar } from "./Bulk";
import { Logo, ThemeSwitch, useToast } from "./ui";
import { applyTheme, errMsg, setUserTz, useLocal, type Theme } from "./util";
import { PrintButton } from "./Extras";
import { fetchAll } from "./fetchAll";
import { openChangelog, pending, pollUpdate, updateLabel, updateLines, type UpdateInfo } from "./updateNotice";
const RemindersView = lazy(() => import("./Views").then((m) => ({ default: m.RemindersView })));
const BoardView = lazy(() => import("./Layouts").then((m) => ({ default: m.BoardView })));
const CalendarView = lazy(() => import("./Layouts").then((m) => ({ default: m.CalendarView })));
const Drawer = lazy(() => import("./Drawer").then((m) => ({ default: m.Drawer })));
const HelpView = lazy(() => import("./Extras").then((m) => ({ default: m.HelpView })));
const Tour = lazy(() => import("./Extras").then((m) => ({ default: m.Tour })));
const AskView = lazy(() => import("./Views").then((m) => ({ default: m.AskView })));
const SettingsView = lazy(() => import("./Views").then((m) => ({ default: m.SettingsView })));
import { clearAccount, loadAccount, onPing, rememberAccount, signOutGen, unreachable, type Acct } from "./offlineQueue";
import { guardSignOut, useQueue } from "./offlineSync";
import { clearAppData, clearShared, consumeShared, consumeShortcut, disconnectPush, peekShared } from "./pwa";
import { useBackClose } from "./useBack";
import { UnsentDialog, WaitingPanel, WaitingPill } from "./Waiting";

type View = "all" | "pinned" | "reminders" | "archived" | "trash" | "notag" | "ask" | "settings" | "help";
const NAV: [View, string, typeof Inbox][] = [
  ["all", "All Items", Inbox], ["pinned", "Pinned", Pin], ["reminders", "Reminders", Bell],
  ["archived", "Archived", Archive], ["trash", "Trash", Trash2], ["notag", "No Tag", TagIcon],
];
const KINDS = ["note", "checklist", "link", "image", "voice", "video", "file"];
const PAGE_SIZE = 50;
const SOURCES = ["web", "shortcut", "email", "telegram", "slack", "browser"];
const DATE_HINT = /\b(today|yesterday|this week|last week|this month|last month|last \d+ days)\b/i;
const useDesktop = () => {
  const [d, setD] = useState(() => matchMedia("(min-width:1024px)").matches);
  useEffect(() => {
    const m = matchMedia("(min-width:1024px)"), f = () => setD(m.matches);
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, []);
  return d;
};

export function App() {
  const toast = useToast();
  const [phase, setPhase] = useState<"loading" | "setup" | "login" | "app" | "offline">("loading");
  const boot = useCallback(async () => {
    const g = signOutGen();
    try {
      if ((await api.setupStatus()).setup_required) return setPhase("setup");
      const m = await api.me();
      if (g !== signOutGen()) return setPhase("login"); // signed out (here or in another tab) while this was in flight
      rememberAccount(m, g);
      setPhase("app");
    } catch (e) { setPhase(unreachable(e) && loadAccount() ? "offline" : "login"); } // a 401 is not "offline"
  }, []);
  useEffect(() => {
    boot();
    const f = () => setPhase("login"), off = onPing((p) => { if (p === "signout") { clearShared(); setPhase("login"); } });
    window.addEventListener("unauth", f);
    return () => { window.removeEventListener("unauth", f); off(); };
  }, [boot]);
  useEffect(() => { // while offline, come back as soon as the browser or a poll says the server is reachable
    if (phase !== "offline") return;
    const t = setInterval(boot, 15000);
    window.addEventListener("online", boot);
    return () => { clearInterval(t); window.removeEventListener("online", boot); };
  }, [phase, boot]);
  const signOut = async () => {
    if (!(await guardSignOut(loadAccount()))) return;
    await disconnectPush(api.pushSubscribe, api.pushDelete); // this device only, while the session is still valid
    let confirmed = true;
    try { await api.logout(); } catch (e) { confirmed = !unreachable(e); }
    clearAccount(); setPhase("login"); void clearAppData();
    if (!confirmed) toast({ msg: "Signed out on this device. Elestash could not be reached to confirm, so the server session may still be active." });
  };
  const signedOut = () => { clearAccount(); setPhase("login"); void clearAppData(); };
  return (
    <>
      <UnsentDialog />
      {phase === "loading" ? null
        : phase === "setup" || phase === "login" ? <Auth setup={phase === "setup"} onDone={boot} />
        : phase === "offline" ? <OfflineShell acct={loadAccount()!} onSignOut={signOut} onRetry={boot} />
        : <Shell onLogout={signOut} onSignedOut={signedOut} />}
    </>
  );
}

function OfflineShell({ acct, onSignOut, onRetry }: { acct: Acct; onSignOut: () => void; onRetry: () => void }) {
  const q = useQueue(acct), [open, setOpen] = useState(false), composer = useRef<ComposerHandle>(null);
  useEffect(() => { // shared text and the "Stash a note" shortcut land in the offline composer too; the search shortcut has nothing to focus here
    const s = peekShared(), st = consumeShortcut("stash"); consumeShortcut("search");
    if (s || st) setTimeout(() => { if (s && composer.current?.offer(s)) consumeShared(); else composer.current?.focus(); }, 100);
  }, []);
  return (
    <div className="safe-pg mx-auto max-w-xl space-y-4">
      <Notices />
      <div className="flex items-center gap-2"><Logo mark className="h-8" /><span className="flex-1 truncate text-sm text-mute">{acct.username}</span>
        <WaitingPill count={q.items.length} onClick={() => setOpen(true)} />
        <button className="btn" onClick={onSignOut}><LogOut size={15} />Sign out</button></div>
      <div role="status" className="card flex items-center gap-3 p-3 text-[14px]">
        <CloudOff size={18} className="shrink-0" />
        <span className="flex-1">Offline. Captures are saved on this device and will send when Elestash is reachable.</span>
        <button className="btn" onClick={onRetry}>Try again</button>
      </div>
      <Composer ref={composer} onCaptured={q.refresh} />
      {q.items.length === 0 && <p className="text-sm text-mute">Nothing waiting to send.</p>}
      {open && <WaitingPanel items={q.items} busy={q.busy} onRetry={() => q.retry(true)} onCopy={(t) => composer.current?.prefill(t)} onClose={() => setOpen(false)} />}
    </div>
  );
}

function Shell({ onLogout, onSignedOut }: { onLogout: () => void; onSignedOut: () => void }) {
  const toast = useToast(), desktop = useDesktop();
  const [view, setView] = useState<View>("all"), [sel, setSel] = useState<string[]>([]), [match, setMatch] = useState<"any" | "all">("any"), [multi, setMulti] = useState(false), [showHidden, setShowHidden] = useState(false), [kind, setKind] = useState(""), [source, setSource] = useState(""), [start, setStart] = useState(""), [end, setEnd] = useState("");
  const [q, setQ] = useState(""), [dq, setDq] = useState(""), [sort, setSort] = useLocal<"new" | "old">("sort", "new");
  const [density, setDensityL] = useLocal("density", "normal");
  const [layout, setLayout] = useLocal<Layout>("view", "list"); // localStorage: remembered per device, not synced
  const [items, setItems] = useState<Item[]>([]), [tags, setTags] = useState<TagInfo[]>([]), [loading, setLoading] = useState(true), [more, setMore] = useState(false);
  const ctl = useRef<AbortController | null>(null), count = useRef(0);
  count.current = items.length;
  const [open, setOpen] = useState<number | null>(null), [sheet, setSheet] = useState(false), [dragging, setDragging] = useState(false);
  const [pages, setPages] = useState<PageInfo[]>([]), [page, setPage] = useState<number | null>(null), [linked, setLinked] = useState<{ id: number; label: string } | null>(null), [dropOn, setDropOn] = useState<number | null>(null), [selecting, setSelecting] = useState(false), [picked, setPicked] = useState<number[]>([]);
  const [tour, setTour] = useState(() => localStorage.getItem("tourSeen") !== "1");
  const closeTour = () => { localStorage.setItem("tourSeen", "1"); setTour(false); };
  const [remCount, setRemCount] = useState(0), [editTags, setEditTags] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  // Update notice: administrators only; reads the server's cached daily check. Shell remounts per sign-in, so nothing leaks between users.
  const [upn, setUpn] = useState<UpdateInfo | null>(null), [tip, setTip] = useState(false), [arrow, setArrow] = useState(143), updBtn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    let stop = () => {}, dead = false;
    api.me().then((m) => { if (m.is_admin && !dead) stop = pollUpdate(api.updateStatus, setUpn); }).catch(() => {});
    return () => { dead = true; stop(); };
  }, []);
  useEffect(() => {
    if (!tip) return;
    const k = (e: KeyboardEvent) => e.key === "Escape" && setTip(false);
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [tip]);
  const showTip = () => { const b = updBtn.current; if (b) setArrow(Math.max(10, Math.min(195, b.offsetLeft + b.offsetWidth / 2 - 17))); setTip(true); };
  const composer = useRef<ComposerHandle>(null), search = useRef<HTMLInputElement>(null);
  const acct = useMemo(loadAccount, []), wq = useQueue(acct), [waitOpen, setWaitOpen] = useState(false), waited = useRef(0);
  useBackClose(open !== null, () => setOpen(null));
  const discardOk = () => !composer.current?.dirty() || confirm("Discard this unsent draft?"); // the sheet's draft, asked before Back, Close or the backdrop closes it
  const closeSheet = () => discardOk() && setSheet(false);
  useBackClose(sheet && !desktop, () => (discardOk() ? setSheet(false) : false));
  useBackClose(view !== "all", () => go("all"));
  const copyToComposer = (t: string) => (desktop ? composer.current?.prefill(t) : (setSheet(true), setTimeout(() => composer.current?.prefill(t), 50)));

  const setDensity = (d: string) => { setDensityL(d); api.putSettings({ preferences: { density: d } }).catch(() => {}); };

  // Apply server-side theme/density once; local choice already painted by the inline script.
  useEffect(() => {
    api.settings().then((s) => {
      setUserTz(s.timezone);
      if (s.theme) applyTheme(s.theme as Theme, true);
      if (s.preferences?.density) setDensityL(s.preferences.density);
    }).catch(() => {});
  }, []);

  useEffect(() => { const t = setTimeout(() => setDq(q), 200); return () => clearTimeout(t); }, [q]);

  const pickedSet = useMemo(() => new Set(picked), [picked]);
  const loadTags = useCallback(() => { api.tags().then(setTags).catch(() => {}); api.pages().then(setPages).catch(() => {}); }, []);
  const loadRem = useCallback(() => { api.reminders("upcoming").then((r) => setRemCount(r.length)).catch(() => {}); }, []);
  const badRange = !!start && !!end && end < start;
  const tag = sel.join(","); // stable dependency key
  const filter: Filter = { kind, source, tags: sel, match, start: badRange ? undefined : start, end: badRange ? undefined : end, no_tag: view === "notag", pinned: view === "pinned", archived: view === "archived", trash: view === "trash", page: page ?? undefined, linked_to: linked?.id };
  const isFeed = !["reminders", "ask", "settings", "help"].includes(view);
  const load = useCallback(() => {
    if (!isFeed) return;
    ctl.current?.abort();
    const c = ctl.current = new AbortController();
    // Refetch everything already loaded (polls shouldn't collapse extra pages).
    fetchAll((l, o) => api.items(filter, dq, l, o, c.signal), Math.max(count.current, PAGE_SIZE), c.signal)
      .then((r) => { setItems(r); setMore(r.length >= PAGE_SIZE && r.length % PAGE_SIZE === 0); setLoading(false); })
      .catch((e) => { if (e?.name === "AbortError") return; toast({ msg: errMsg(e) }); setLoading(false); });
    loadTags(); loadRem();
  }, [view, page, linked?.id, tag, match, kind, source, start, end, badRange, dq]);
  const loadMore = () => {
    ctl.current?.abort();
    const c = ctl.current = new AbortController();
    api.items(filter, dq, PAGE_SIZE, count.current, c.signal)
      .then((r) => { setItems((p) => [...p, ...r.filter((x) => !p.some((y) => y.id === x.id))]); setMore(r.length === PAGE_SIZE); })
      .catch((e) => { if (e?.name !== "AbortError") toast({ msg: errMsg(e) }); });
  };
  useEffect(() => () => ctl.current?.abort(), []);
  useEffect(() => { // /?open=<id> deep link (from the browser extension): the Drawer fetches the item itself
    const m = (e: MessageEvent) => { if (e.data?.type === "OPEN_REMINDERS") go("reminders"); }; // reminder notification clicked while this window is open
    navigator.serviceWorker?.addEventListener("message", m);
    const u = new URL(location.href), id = Number(u.searchParams.get("open"));
    if (u.searchParams.get("view") === "reminders") { go("reminders"); u.searchParams.delete("view"); history.replaceState(null, "", u.pathname + u.search + u.hash); }
    if (u.searchParams.has("open")) {
      if (Number.isInteger(id) && id > 0) setOpen(id);
      u.searchParams.delete("open");
      history.replaceState(null, "", u.pathname + u.search + u.hash);
    }
    return () => navigator.serviceWorker?.removeEventListener("message", m);
  }, []);
  useEffect(() => { setLoading(true); setItems([]); count.current = 0; load(); }, [load]);
  useEffect(() => { if (wq.items.length < waited.current) load(); waited.current = wq.items.length; }, [wq.items.length]); // queued captures just arrived on the server
  // Poll while the worker is still transcribing / fetching.
  const isBusy = (i: Item) => i.processing_status === "pending" || i.processing_status === "processing";
  const busy = items.some(isBusy);
  const itemsRef = useRef(items); itemsRef.current = items;
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(async () => { // refetch only the still-busy items, not the whole feed
      if (document.hidden) return;
      const ids = itemsRef.current.filter(isBusy).map((i) => i.id).slice(0, 20);
      const rs = await Promise.allSettled(ids.map((id) => api.item(id)));
      let done = false;
      for (const r of rs) if (r.status === "fulfilled") { upd(r.value); if (!isBusy(r.value)) done = true; }
      if (done) loadTags();
    }, 4000);
    return () => clearInterval(t);
  }, [busy]);

  // Share target + shortcuts (read from the address bar at startup by pwa.ts, which also keeps them across sign-in)
  useEffect(() => {
    const s = peekShared(), st = consumeShortcut("stash"), sr = consumeShortcut("search");
    if (s || st) {
      const f = () => { if (s && composer.current?.offer(s)) consumeShared(); else composer.current?.focus(); }; // an unsent draft stays; the share stays pending
      desktop ? setTimeout(f, 100) : (setSheet(true), setTimeout(f, 150));
    }
    if (sr) setTimeout(() => search.current?.focus(), 100);
  }, []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); go("all"); search.current?.focus(); }
      const el = e.target as HTMLElement;
      if (e.key.toLowerCase() === "n" && !e.metaKey && !e.ctrlKey && !/INPUT|TEXTAREA|SELECT/.test(el.tagName) && !el.isContentEditable) {
        e.preventDefault(); desktop ? document.getElementById("composer")?.focus() : setSheet(true);
      }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [desktop]);

  // Full-window drag and drop
  useEffect(() => {
    let n = 0;
    const has = (e: DragEvent) => e.dataTransfer?.types.includes("Files");
    const enter = (e: DragEvent) => { if (has(e)) { n++; setDragging(true); } };
    const leave = (e: DragEvent) => { if (has(e) && --n <= 0) { n = 0; setDragging(false); } };
    const over = (e: DragEvent) => has(e) && e.preventDefault();
    const drop = (e: DragEvent) => {
      if (!has(e)) return;
      e.preventDefault(); n = 0; setDragging(false);
      const fs = [...(e.dataTransfer?.files ?? [])];
      if (fs.length) composer.current?.upload(fs);
    };
    window.addEventListener("dragenter", enter); window.addEventListener("dragleave", leave);
    window.addEventListener("dragover", over); window.addEventListener("drop", drop);
    return () => { window.removeEventListener("dragenter", enter); window.removeEventListener("dragleave", leave); window.removeEventListener("dragover", over); window.removeEventListener("drop", drop); };
  }, []);

  const pick = (n: string, add = multi) => { setLinked(null); setSel((p) => (add ? (p.includes(n) ? p.filter((x) => x !== n) : [...p, n]) : [n])); };
  const toggleHide = (t: TagInfo) => api.updateTag(t.id, { hidden: !t.hidden }).then(loadTags).catch((e) => toast({ msg: errMsg(e) }));
  const hiddenSet = new Set(tags.filter((t) => t.hidden).map((t) => t.name));
  const treeTags = [...tags].sort((a, b) => (a.name.replace(/\//g, "\0") < b.name.replace(/\//g, "\0") ? -1 : 1));
  const barTags = treeTags.filter((t) => showHidden || !t.hidden || sel.includes(t.name));
  const hasHidden = tags.some((t) => t.hidden);
  const go = (v: View) => { setView(v); setSel([]); setPage(null); setLinked(null); setOpen(null); };
  const showLinked = (it: Item) => { // enter with all other filters cleared so every linked item shows
    go("all"); setQ(""); setDq(""); setKind(""); setSource(""); setStart(""); setEnd(""); setSheet(false);
    setLinked({ id: it.id, label: shortLabel(it) });
  };
  const home = () => { go("all"); setQ(""); setDq(""); setKind(""); setSource(""); setStart(""); setEnd(""); setSheet(false); };
  const exitSelect = () => { setSelecting(false); setPicked([]); };
  const dropOnPage = (pid: number, e: React.DragEvent) => {
    e.preventDefault(); setDropOn(null);
    const id = +e.dataTransfer.getData("application/x-elestash-item");
    if (id) api.pageItem(pid, id).then(() => { toast({ msg: "Added to page" }); loadTags(); load(); }).catch((x) => toast({ msg: errMsg(x) }));
  };
  const newPage = () => { const n = prompt("Page name"); if (n?.trim()) api.createPage(n.trim()).then(loadTags).catch((x) => toast({ msg: errMsg(x) })); };
  const pull = usePullRefresh(mainRef, () => { load(); toast({ msg: "Refreshed" }); });
  const canOrder = sort === "new" && !dq && view !== "trash" && !selecting && (layout === "list" || layout === "flex");
  // Move `id` to where `targetId` is, inside its pinned/unpinned group. Only the range in between is re-keyed.
  const reorder = (id: number, targetId: number) => {
    const it = items.find((x) => x.id === id), grp = items.filter((x) => x.pinned === it?.pinned);
    const a = grp.findIndex((x) => x.id === id), b = grp.findIndex((x) => x.id === targetId);
    if (!it || a < 0 || b < 0 || a === b) return;
    const lo = Math.min(a, b), hi = Math.max(a, b);
    if (hi - lo + 1 > 200) { toast({ msg: "Too far to move at once; use a smaller step." }); return; }
    const range = grp.slice(lo, hi + 1);
    range.splice(a - lo, 1); range.splice(b - lo, 0, it);
    const ng = [...grp.slice(0, lo), ...range, ...grp.slice(hi + 1)], other = items.filter((x) => x.pinned !== it.pinned);
    setItems(it.pinned ? [...ng, ...other] : [...other, ...ng]);
    api.reorder(range.map((x) => x.id)).catch((e) => { toast({ msg: errMsg(e) }); load(); });
  };
  const step = (it: Item, dir: -1 | 1) => { const g = items.filter((x) => x.pinned === it.pinned), n = g[g.findIndex((x) => x.id === it.id) + dir]; if (n) reorder(it.id, n.id); };
  const boardMove = (it: Item, from: string, to: string) => {
    const body = sel.length ? { tags: [...it.tags.filter((t) => !t.auto && t.name !== from).map((t) => t.name), to] } : { done: to === "Done" };
    api.patch(it.id, body).then(upd).catch((e) => toast({ msg: errMsg(e) }));
  };
  const upd = (it: Item) => setItems((p) => p.map((x) => (x.id === it.id ? it : x)));
  const gone = (id: number) => { setItems((p) => p.filter((x) => x.id !== id)); loadTags(); };
  const captured = () => { setSheet(false); if (view !== "all" && isFeed) go("all"); else load(); };

  const shown = sort === "old" ? [...items].reverse() : items;
  const title = linked ? "Linked items" : page !== null ? pages.find((g) => g.id === page)?.name ?? "Page" : sel.length ? sel.map((x) => `#${x}`).join(match === "all" ? " + " : " or ") : NAV.find((n) => n[0] === view)?.[1] ?? { ask: "Ask Your Library", settings: "Settings", help: "Help" }[view as "ask"];
  const dateHint = DATE_HINT.exec(q)?.[0];

  const isHome = view === "all" && !sel.length && page === null && !linked;
  const navOn = (v: View) => v === "all" ? isHome : view === v && !sel.length;
  const navGo = (v: View) => v === "all" ? home() : go(v);
  const navBtn = (v: View, label: string, Icon: typeof Inbox) => (
    <button key={v} aria-current={navOn(v)} onClick={() => navGo(v)}
      className={`flex min-h-10 w-full items-center gap-3 rounded-lg px-3 text-[15px] ${navOn(v) ? "bg-accent/10 font-medium text-accent" : "hover:bg-sunk"}`}>
      <Icon size={18} />{label}{v === "reminders" && remCount > 0 && <span className="tnum ml-auto rounded-full bg-accent px-2 text-xs text-on-accent">{remCount}</span>}
    </button>
  );

  const [hint, setHint] = useState(false), hintBox = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!hint) return;
    const away = (e: Event) => { if (!hintBox.current?.contains(e.target as Node)) setHint(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setHint(false); };
    document.addEventListener("pointerdown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [hint]);
  const searchBar = (
    <div className="relative flex-1" ref={hintBox}>
      <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-mute" />
      <input ref={search} className="input !pl-9 !pr-28" type="search" placeholder="Search by words or meaning" aria-label="Search" value={q}
        onChange={(e) => { setQ(e.target.value); if (!isFeed) go("all"); }} />
      {q.trim() && <span className="pill absolute right-11 top-1/2 -translate-y-1/2 text-accent">Hybrid</span>}
      <button type="button" aria-label="Search tips" aria-expanded={hint} title="Search tips" onClick={() => setHint(!hint)}
        className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-lg text-mute hover:bg-sunk"><CircleHelp size={16} /></button>
      {hint && (
        <div role="dialog" aria-label="Search tips" className="card absolute -right-12 top-full z-30 mt-2 w-[min(22rem,calc(100vw-1rem))] p-3 text-sm sm:right-0">
          <b className="block pb-1">Search tips</b>
          <ul className="space-y-1 text-mute">
            <li><code className="text-ink">"hay delivery"</code> exact phrase</li>
            <li><code className="text-ink">invoice AND barn</code> both words (a space also means AND once you use quotes or operators)</li>
            <li><code className="text-ink">hay OR straw</code> either one</li>
            <li><code className="text-ink">invoice NOT paid</code> or <code className="text-ink">invoice -paid</code> leave out a word</li>
            <li><code className="text-ink">#finance OR #barn</code>, <code className="text-ink">-#finance</code> tags work too</li>
            <li><code className="text-ink">(hay OR straw) -#finance</code> parentheses group</li>
          </ul>
          <p className="pt-2 text-xs text-mute">AND, OR and NOT must be uppercase.</p>
        </div>
      )}
    </div>
  );

  return (
    <div className="flex h-full">
      {tour && <Suspense fallback={null}><Tour onClose={closeTour} /></Suspense>}
      {/* Sidebar (desktop) */}
      <aside className="frost relative hidden w-60 shrink-0 flex-col border-r border-line lg:flex">
        <div className="flex items-center gap-2 px-5 pb-3 pt-5">
          <button type="button" aria-label="Go to main view" onClick={home} className="logo-home cursor-pointer"><Logo className="h-8" /></button>
          {pending(upn) ? (
            <button type="button" ref={updBtn} className="upd-pill tnum" aria-label={updateLabel(upn)} onClick={openChangelog}
              onMouseEnter={showTip} onMouseLeave={() => setTip(false)} onFocus={showTip} onBlur={() => setTip(false)}>
              <ArrowUp size={12} strokeWidth={2.5} aria-hidden="true" /><span>v{upn.latest}</span>
            </button>
          ) : <span className="tnum text-xs text-mute">v{__APP_VERSION__}</span>}
        </div>
        {tip && pending(upn) && <div className="upd-tip" aria-hidden="true" style={{ "--upd-arrow": `${arrow}px` } as React.CSSProperties}><b>{updateLines(upn)[0]}</b>{updateLines(upn)[1]}</div>}
        <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-3" aria-label="Library">
          {NAV.map(([v, l, I]) => navBtn(v, l, I))}
          {navBtn("ask", "Ask Your Library", Sparkles)}
          {navBtn("help", "Help", CircleHelp)}
          <div className="flex items-center justify-between px-3 pb-1 pt-5 text-xs font-medium uppercase tracking-wide text-mute">
            Hashtags
            <span>
              <button className="icon-btn !h-6 !w-6" aria-label="Edit tags" aria-pressed={editTags} onClick={() => setEditTags(!editTags)}><Pencil size={13} /></button>
              <button className="icon-btn !h-6 !w-6" aria-label="Select several tags" title="Select several tags" aria-pressed={multi} onClick={() => setMulti(!multi)}><ListChecks size={13} /></button>
              {hasHidden && <button className="icon-btn !h-6 !w-6" aria-label="Show hidden tags" title="Show hidden tags" aria-pressed={showHidden} onClick={() => setShowHidden(!showHidden)}><Eye size={13} /></button>}
              <NewTag onDone={loadTags} />
            </span>
          </div>
                    {(editTags ? treeTags : barTags).map((t) => editTags ? <TagEditor key={t.id} t={t} onHide={() => toggleHide(t)} onDone={() => { loadTags(); load(); }} />
            : <TagRow key={t.id} t={t} on={sel.includes(t.name)} onPick={(add) => { setView("all"); pick(t.name, add); }} onHide={() => toggleHide(t)} />)}
          <div className="flex items-center justify-between px-3 pb-1 pt-5 text-xs font-medium uppercase tracking-wide text-mute">
            Pages<button className="icon-btn !h-6 !w-6" aria-label="New page" title="New page" onClick={newPage}><Plus size={13} /></button>
          </div>
          {pages.map((g) => (
            <div key={g.id} className="group flex items-center">
              <button aria-current={page === g.id} onClick={() => { setView("all"); setSel([]); setLinked(null); setPage(g.id); }}
                onDragOver={(e) => { if (e.dataTransfer.types.includes("application/x-elestash-item")) { e.preventDefault(); setDropOn(g.id); } }}
                onDragLeave={() => setDropOn(null)} onDrop={(e) => dropOnPage(g.id, e)}
                className={`flex min-h-9 flex-1 items-center gap-2 rounded-lg px-3 text-[15px] ${page === g.id ? "bg-accent/10 font-medium text-accent" : "hover:bg-sunk"} ${dropOn === g.id ? "ring-2 ring-[var(--accent)]" : ""}`}>
                <Folder size={16} /><span className="truncate">{g.name}</span><span className="tnum ml-auto text-xs text-mute">{g.count}</span>
              </button>
              {editTags && <button className="icon-btn !h-8 !w-8" aria-label={`Delete page ${g.name}`} onClick={() => confirm(`Delete page “${g.name}”? Items are kept.`) && api.deletePage(g.id).then(() => { page === g.id && setPage(null); loadTags(); }).catch((x) => toast({ msg: errMsg(x) }))}><Trash2 size={14} /></button>}
            </div>
          ))}
        </nav>
        <div className="space-y-2 border-t border-line p-3">
          {navBtn("settings", "Settings", Settings)}
          <div className="flex items-center justify-between px-1"><ThemeSwitch compact /><button className="icon-btn" aria-label="Sign out" title="Sign out" onClick={onLogout}><LogOut size={17} /></button></div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Header */}
        <header className="frost safe-t sticky top-0 z-20 border-b border-line">
          <div className="mx-auto flex max-w-3xl items-center gap-2 px-3 py-2.5 lg:px-6">
            <button type="button" aria-label="Go to main view" onClick={home} className="shrink-0 logo-home cursor-pointer lg:hidden"><Logo mark className="h-8" /></button>
            {isFeed ? searchBar : <h1 className="flex-1 truncate px-1 text-xl font-semibold lg:text-2xl">{title}</h1>}
            <WaitingPill count={wq.items.length} onClick={() => setWaitOpen(true)} />
            <button className="icon-btn !h-11 !w-11 lg:hidden" aria-label="Ask Your Library" onClick={() => go("ask")}><Sparkles size={20} /></button>
            <div className="hidden lg:block"><ThemeSwitch compact /></div>
          </div>
          {isFeed && (
            <div className="mx-auto max-w-3xl px-3 pb-2 lg:px-6">
              <div className="hide-scroll flex items-center gap-2 overflow-x-auto text-sm">
                {!desktop && (
                  <>
                    {NAV.map(([v, l]) => <Chip key={v} on={navOn(v)} onClick={() => navGo(v)}>{l}</Chip>)}
                    {barTags.map((t) => <Chip key={t.id} on={sel.includes(t.name)} dim={!!t.hidden} onClick={() => { setView("all"); pick(t.name, multi); }}>#{t.name}</Chip>)}
                    {pages.map((g) => <Chip key={`p${g.id}`} on={page === g.id} onClick={() => { setView("all"); setSel([]); setLinked(null); setPage(g.id); }}>{g.name}</Chip>)}
                    <Chip on={multi} onClick={() => setMulti(!multi)}>Select several</Chip>
                    {hasHidden && <Chip on={showHidden} onClick={() => setShowHidden(!showHidden)}>Show hidden</Chip>}
                    <span className="mx-1 h-5 w-px shrink-0 bg-line" />
                  </>
                )}
                <Select label="Type" value={kind} set={setKind} opts={KINDS} />
                <Select label="Source" value={source} set={setSource} opts={SOURCES} />
                <DateRange start={start} end={end} setStart={setStart} setEnd={setEnd} bad={badRange} />
                <span className="ml-auto flex shrink-0 gap-2">
                  <PrintButton filter={filter} q={dq} reverse={sort === "old"} />
                  <LayoutSwitch value={layout} onChange={setLayout} />
                  <button className="btn !min-h-8" aria-pressed={selecting} onClick={() => (selecting ? exitSelect() : setSelecting(true))}><CheckSquare size={14} />Select</button>
                  <button className="btn !min-h-8" onClick={() => setSort(sort === "new" ? "old" : "new")} aria-label="Toggle sort order">{sort === "new" ? "Newest" : "Oldest"}</button>
                  <button className="btn !min-h-8" onClick={() => setDensity(density === "compact" ? "normal" : "compact")} aria-label="Toggle card density">{density === "compact" ? "Compact" : "Normal"}</button>
                </span>
              </div>
              {dateHint && <p className="mt-1.5 text-xs text-mute">Date filter: “{dateHint}” is applied. Try today, this week, last 7 days.</p>}
            </div>
          )}
        </header>
        <Notices />

        <main ref={mainRef} className="flex-1 overflow-y-auto" id="main">
          {pull > 0 && <div className="text-center text-xs text-mute" style={{ height: pull }} aria-hidden>{pull >= 45 ? "Release to refresh" : "Pull to refresh"}</div>}
          <div className={`mx-auto ${isFeed && layout !== "list" ? "max-w-6xl" : "max-w-3xl"} space-y-3 px-3 pb-32 pt-4 lg:px-6 lg:pb-12`}>
            {isFeed && desktop && <Composer ref={composer} onCaptured={captured} />}
            {!isFeed && <h1 className="hidden text-3xl font-semibold lg:block">{title}</h1>}
            {view === "reminders" && <RemindersView onOpen={setOpen} onCount={setRemCount} />}
            {view === "ask" && <Suspense fallback={null}><AskView goSettings={() => go("settings")} onOpen={setOpen} density={density} /></Suspense>}
            {view === "settings" && <Suspense fallback={null}><SettingsView density={density} setDensity={setDensity} onTour={() => setTour(true)} onSignedOut={onSignedOut} /></Suspense>}
            {view === "help" && <Suspense fallback={null}><HelpView onTour={() => setTour(true)} /></Suspense>}
            {isFeed && (
              <>
                {linked && (
                  <p className="flex items-center gap-2 px-1 text-sm text-mute">
                    <button type="button" onClick={() => setLinked(null)} aria-label={`Clear filter: linked to ${linked.label}`} title="Clear linked filter"
                      className="inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-full bg-accent/10 pl-3 pr-2 text-accent">
                      <span className="truncate" title={`Linked to: ${linked.label}`}>Linked to: {linked.label}</span><X size={14} aria-hidden="true" />
                    </button>
                  </p>
                )}
                {sel.length > 0 && (
                  <p className="flex flex-wrap items-center gap-x-2 gap-y-1 px-1 text-sm text-mute">
                    Filtering by {sel.map((x) => `#${x}`).join(", ")}
                    {sel.length > 1 && (
                      <span role="group" aria-label="Match mode" className="inline-flex overflow-hidden rounded-full bg-sunk">
                        {(["any", "all"] as const).map((m) => <button key={m} aria-pressed={match === m} onClick={() => setMatch(m)} className={`min-h-8 px-3 ${match === m ? "bg-accent text-on-accent" : ""}`}>{m === "any" ? "Any" : "All"}</button>)}
                      </span>
                    )}
                    {sel.length === 1 && tags.find((t) => t.name === sel[0]) && (() => { const t = tags.find((x) => x.name === sel[0])!; return <button className="min-h-8 text-accent" onClick={() => toggleHide(t)}>{t.hidden ? "Unhide tag" : "Hide tag"}</button>; })()}
                    <button className="min-h-8 text-accent" onClick={() => setSel([])}>Clear</button>
                  </p>
                )}
                {(() => {
                  const card = (it: Item, ordered = false) => (
                    <ItemCard key={it.id} item={it} q={dq} compact={density === "compact" || layout === "board"} roomy={layout === "list"} selecting={selecting} selected={pickedSet.has(it.id)}
                      onOpen={() => (selecting ? setPicked((p) => (p.includes(it.id) ? p.filter((x) => x !== it.id) : p.length < 200 ? [...p, it.id] : p)) : setOpen(it.id))} onChange={upd}
                      onMove={ordered && canOrder ? (d) => step(it, d) : undefined} onDropItem={ordered && canOrder ? (d) => reorder(d, it.id) : undefined}
                      hiddenTags={hiddenSet} onGone={() => gone(it.id)} onRestored={() => { load(); loadTags(); }} onTag={(n) => { setView("all"); pick(n); }} onLinked={() => showLinked(it)} />
                  );
                  if (layout === "board") return <Suspense fallback={null}><BoardView items={shown} tags={sel} render={(it) => card(it)} onMove={boardMove} /></Suspense>;
                  if (layout === "calendar") return <Suspense fallback={null}><CalendarView items={shown} render={(it) => card(it)} onOpen={setOpen} /></Suspense>;
                  if (layout === "flex") return <FlexView items={shown} render={(it) => card(it, true)} />;
                  return shown.map((it) => card(it, true));
                })()}
                {!loading && !items.length && (
                  <div className="py-16 text-center text-mute">
                    <FileSearch className="mx-auto mb-2" />{dq ? "Nothing matches that search." : linked ? "No linked items remain. Clear the filter to go back." : view === "all" && !sel.length ? "Your library is empty. Stash something above." : "Nothing here."}
                  </div>
                )}
                {more && <button className="btn mx-auto my-3 block text-sm text-accent" onClick={loadMore}>Load more</button>}
              </>
            )}
          </div>
        </main>

        {/* Mobile tab bar */}
        <nav className="frost safe-b fixed inset-x-0 bottom-0 z-30 border-t border-line lg:hidden" aria-label="Main">
          <div className="mx-auto grid max-w-lg grid-cols-5">
            <Tab on={view === "all" && !tag} icon={Inbox} label="Feed" onClick={() => { go("all"); scrollTo(0, 0); }} />
            <Tab on={false} icon={Search} label="Search" onClick={() => { go("all"); setTimeout(() => search.current?.focus(), 0); }} />
            <button className="flex min-h-14 flex-col items-center justify-center gap-0.5 text-xs text-accent" aria-label="Capture" onClick={() => setSheet(true)}>
              <span className="flex h-9 w-9 items-center justify-center rounded-full bg-accent text-on-accent"><Plus size={22} /></span>
            </button>
            <Tab on={view === "reminders"} icon={Bell} label="Reminders" badge={remCount} onClick={() => go("reminders")} />
            <Tab on={view === "settings"} icon={Settings} label="Settings" onClick={() => go("settings")} />
          </div>
        </nav>
      </div>

      {waitOpen && <WaitingPanel items={wq.items} busy={wq.busy} onRetry={() => wq.retry(true)} onCopy={copyToComposer} onClose={() => setWaitOpen(false)} />}
      {/* Mobile capture sheet */}
      {sheet && !desktop && (
        <div className="fixed inset-0 z-40 flex flex-col justify-end" role="dialog" aria-label="Capture">
          <div className="absolute inset-0 bg-black/30" onClick={closeSheet} />
          <div className="safe-b relative max-h-[100dvh] overflow-y-auto rounded-t-3xl bg-canvas p-3 pb-6" style={{ animation: "rise .2s", maxHeight: "var(--vvh, 100dvh)" }}>
            <div className="mb-2 flex items-center justify-between px-1"><h2 className="text-lg font-semibold">New stash</h2>
              <button className="icon-btn !h-11 !w-11" aria-label="Close" onClick={closeSheet}><X size={20} /></button></div>
            <Composer ref={composer} onCaptured={captured} />
          </div>
        </div>
      )}
      {selecting && isFeed && <BulkBar ids={picked} pages={pages} onExit={exitSelect} onDone={() => { setPicked((p) => p); load(); }} />}
      {open !== null && <Suspense fallback={null}><Drawer id={open} pages={pages} onOpen={setOpen} onClose={() => setOpen(null)} onChange={() => { load(); loadRem(); }} /></Suspense>}
      {dragging && (
        <div className="pointer-events-none fixed inset-0 z-[90] flex items-center justify-center bg-accent/15 backdrop-blur-sm" style={{ animation: "fade .15s" }}>
          <div className="card flex items-center gap-3 px-8 py-6 text-lg font-medium"><Upload />Drop to stash in Elestash</div>
        </div>
      )}
    </div>
  );
}

const Chip = ({ on, onClick, children, dim }: { on: boolean; onClick: () => void; children: React.ReactNode; dim?: boolean }) => (
  <button onClick={onClick} aria-pressed={on} className={`min-h-9 shrink-0 rounded-full px-3 ${on ? "bg-accent text-on-accent" : "bg-sunk"} ${dim ? "opacity-60" : ""}`}>{children}</button>
);
const Select = ({ label, value, set, opts }: { label: string; value: string; set: (v: string) => void; opts: string[] }) => (
  <select aria-label={`Filter by ${label.toLowerCase()}`} value={value} onChange={(e) => set(e.target.value)}
    className={`min-h-9 shrink-0 rounded-full px-3 ${value ? "bg-accent text-on-accent" : "bg-sunk"}`}>
    <option value="">{label}: any</option>{opts.map((o) => <option key={o} value={o}>{o}</option>)}
  </select>
);
const fmtDay = (d: string) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });
const dateInput = "min-h-10 min-w-0 flex-1 rounded-lg bg-sunk px-2 [color-scheme:light] dark:[color-scheme:dark]";
function DateRange({ start, end, setStart, setEnd, bad }: { start: string; end: string; setStart: (v: string) => void; setEnd: (v: string) => void; bad: boolean }) {
  const [open, setOpen] = useState(false), on = !!(start || end);
  const label = start && end ? `${fmtDay(start)} – ${fmtDay(end)}` : start ? `From ${fmtDay(start)}` : end ? `Until ${fmtDay(end)}` : "Date";
  const clear = () => { setStart(""); setEnd(""); };
  return (
    <>
      <span className={`inline-flex min-h-9 shrink-0 items-center rounded-full ${on ? "bg-accent text-on-accent" : "bg-sunk"}`}>
        <button className="min-h-9 pl-3 pr-3" aria-expanded={open} onClick={() => setOpen(!open)}>{label}</button>
        {on && <button className="min-h-9 pr-3" aria-label="Clear date range" onClick={clear}><X size={14} /></button>}
      </span>
      {open && (
        <div className="fixed inset-x-3 top-28 z-30 mx-auto flex max-w-sm flex-wrap items-center gap-2 rounded-xl border border-line bg-card p-3 shadow-lg">
          <label className="flex min-w-[8rem] flex-1 flex-col gap-1 text-xs text-mute">From
            <input type="date" className={dateInput} value={start} max={end || undefined} onChange={(e) => setStart(e.target.value)} /></label>
          <label className="flex min-w-[8rem] flex-1 flex-col gap-1 text-xs text-mute">To
            <input type="date" className={dateInput} value={end} min={start || undefined} onChange={(e) => setEnd(e.target.value)} /></label>
          {bad && <p className="w-full text-xs text-[var(--danger)]">End date is before the start date.</p>}
          <button className="btn !min-h-9" onClick={clear}>Clear</button>
          <button className="btn !min-h-9 ml-auto" onClick={() => setOpen(false)}>Done</button>
        </div>
      )}
    </>
  );
}
const Tab = ({ on, icon: I, label, onClick, badge }: { on: boolean; icon: typeof Inbox; label: string; onClick: () => void; badge?: number }) => (
  <button onClick={onClick} aria-current={on} className={`relative flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] ${on ? "text-accent" : "text-mute"}`}>
    <I size={22} />{label}
    {!!badge && <span className="tnum absolute right-[22%] top-1.5 rounded-full bg-[#B3261E] px-1.5 text-[10px] text-white">{badge}</span>}
  </button>
);

function NewTag({ onDone }: { onDone: () => void }) {
  const toast = useToast();
  return (
    <button className="icon-btn !h-6 !w-6" aria-label="New tag" onClick={async () => {
      const n = prompt("New tag name");
      if (!n) return;
      try { await api.createTag(n.trim().replace(/^#/, "").toLowerCase()); onDone(); } catch (e) { toast({ msg: errMsg(e) }); }
    }}><Plus size={14} /></button>
  );
}

/** One tree row. Double-click / double-tap, or the H key while focused, hides (or unhides) the tag; the eye button does the same. */
function TagRow({ t, on, onPick, onHide }: { t: TagInfo; on: boolean; onPick: (add?: boolean) => void; onHide: () => void }) {
  const depth = t.name.split("/").length - 1, leaf = t.name.split("/").pop();
  return (
    <div className={`group flex items-center rounded-lg ${on ? "bg-sunk font-medium" : "hover:bg-sunk"} ${t.hidden ? "opacity-60" : ""}`} style={{ paddingLeft: depth * 14 }}>
      <button aria-pressed={on} title={`${t.name} (double-click or press H to ${t.hidden ? "unhide" : "hide"})`} onClick={(e) => onPick(e.shiftKey || e.metaKey || e.ctrlKey || undefined)} onDoubleClick={onHide}
        onKeyDown={(e) => e.key.toLowerCase() === "h" && !e.metaKey && !e.ctrlKey && !e.altKey && (e.preventDefault(), onHide())}
        className="flex min-h-9 min-w-0 flex-1 touch-manipulation items-center gap-2 px-3 text-left text-[15px]">
        <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: t.color }} /><span className="truncate">{leaf}</span>
        {!!t.hidden && <EyeOff size={12} className="shrink-0 text-mute" />}
        <span className="tnum ml-auto text-xs text-mute">{t.count}</span>
      </button>
    </div>
  );
}

function TagEditor({ t, onDone, onHide }: { t: TagInfo; onDone: () => void; onHide: () => void }) {
  const toast = useToast();
  const [name, setName] = useState(t.name), [kw, setKw] = useState(t.trigger_keywords.join(", "));
  const go = (p: Promise<unknown>) => p.then(onDone).catch((e) => toast({ msg: errMsg(e) }));
  return (
    <div className="px-2 py-1">
    <div className="flex items-center gap-1.5">
      <input type="color" aria-label={`Color for ${t.name}`} defaultValue={t.color} className="h-6 w-6 shrink-0 cursor-pointer rounded-full border-0 bg-transparent p-0"
        onBlur={(e) => e.target.value !== t.color && go(api.updateTag(t.id, { color: e.target.value }))} />
      <input className="min-w-0 flex-1 rounded-md bg-sunk px-2 py-1 text-sm outline-none" aria-label={`Rename ${t.name}`} value={name} onChange={(e) => setName(e.target.value)}
        onBlur={() => name && name !== t.name && go(api.updateTag(t.id, { name: name.toLowerCase() }))} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} />
      <button className="icon-btn !h-7 !w-7" aria-label={t.hidden ? `Unhide tag ${t.name}` : `Hide tag ${t.name}`} onClick={onHide}>{t.hidden ? <EyeOff size={14} /> : <Eye size={14} />}</button>
      <button className="icon-btn !h-7 !w-7" aria-label={`Delete tag ${t.name}`} onClick={() => confirm(`Delete #${t.name}? Items are kept.`) && go(api.deleteTag(t.id))}><Trash2 size={14} /></button>
    </div>
    <input className="mt-1 w-full rounded-md bg-sunk px-2 py-1 text-xs outline-none" aria-label={`Trigger keywords for ${t.name}`} placeholder="Keywords that file items here, e.g. rake, compost" value={kw} maxLength={400}
      onChange={(e) => setKw(e.target.value)} onBlur={() => kw !== t.trigger_keywords.join(", ") && go(api.updateTag(t.id, { trigger_keywords: kw.split(",").map((x) => x.trim()).filter(Boolean) }))} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} />
    </div>
  );
}
