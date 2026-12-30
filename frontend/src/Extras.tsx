// Print/PDF export (#40), help guide and welcome tour (#90). Plain React; PDF = browser "Save as PDF".
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Printer, X } from "lucide-react";
import { api, type Filter, type Item } from "./api";
import { useToast } from "./ui";
import { errMsg, exact } from "./util";
import { cardHeading, previewTitle } from "./titles";

const SIZES = [["letter", "Letter page"], ["cards", "4×6 index cards"], ["receipt", "80 mm receipt roll"]] as const;
const CAP = 500; // sensible bound: never print/fetch more than this many items
type Size = (typeof SIZES)[number][0];

export function PrintButton({ filter, q, reverse }: { filter: Filter; q: string; reverse: boolean }) {
  const toast = useToast();
  const [open, setOpen] = useState(false), [job, setJob] = useState<{ size: Size; items: Item[] } | null>(null), [busy, setBusy] = useState(false);

  const start = async (size: Size) => {
    setBusy(true);
    try {
      let all: Item[] = [];
      for (let off = 0; off < CAP; off += 200) {
        const r = await api.items(filter, q, Math.min(200, CAP - off), off);
        all = all.concat(r);
        if (r.length < Math.min(200, CAP - off)) break;
      }
      if (!all.length) { toast({ msg: "Nothing to print." }); return; }
      if (all.length >= CAP) toast({ msg: `Printing the first ${CAP} items.` });
      setJob({ size, items: reverse ? all.reverse() : all }); setOpen(false);
    } catch (e) { toast({ msg: errMsg(e) }); } finally { setBusy(false); }
  };

  useEffect(() => {
    if (!job) return;
    const done = () => { document.body.classList.remove("printing"); setJob(null); };
    window.addEventListener("afterprint", done, { once: true });
    document.body.classList.add("printing");
    const t = setTimeout(() => window.print(), 50); // let #print-root paint first
    return () => { clearTimeout(t); window.removeEventListener("afterprint", done); document.body.classList.remove("printing"); };
  }, [job]);

  return (
    <>
      <span className="relative">
        <button className="btn !min-h-8" aria-haspopup="menu" aria-expanded={open} aria-label="Print or save as PDF" title="Print or save as PDF" onClick={() => setOpen(!open)}><Printer size={14} />Print</button>
        {open && (
          <div role="menu" className="card absolute right-0 top-9 z-30 w-52 p-1 text-sm" onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
            <p className="px-3 py-1.5 text-xs text-mute">Prints every item matching the current filters (up to {CAP}). Choose “Save as PDF” in the print dialog.</p>
            {SIZES.map(([k, l]) => <button key={k} role="menuitem" disabled={busy} className="flex min-h-10 w-full items-center rounded-lg px-3 text-left hover:bg-sunk disabled:opacity-50" onClick={() => start(k)}>{busy ? "Loading…" : l}</button>)}
          </div>
        )}
      </span>
      {createPortal(<div id="print-root" aria-hidden>
        {job && (
          <div className={`pr-${job.size}`}>
            {job.items.map((it) => (
              <article key={it.id} className="pr-item">
                {(it.kind === "link" ? previewTitle(it) : cardHeading(it)) && <h2>{it.kind === "link" ? previewTitle(it) : cardHeading(it)}</h2>}
                {(it.body || it.content) && <p>{(it.body || it.content).slice(0, 4000)}</p>}
                {it.checklist.map((c) => <p key={c.id}>{c.done ? "☑" : "☐"} {c.text}</p>)}
                {!(it.body || it.content) && !it.checklist.length && it.assets.map((a) => <p key={a.id}>{a.filename}</p>)}
                {it.url && <p className="pr-meta">{it.url}</p>}
                <p className="pr-meta">{exact(it.created_at)}{it.tags.length > 0 && " · " + it.tags.map((t) => "#" + t.name).join(" ")}</p>
              </article>
            ))}
          </div>
        )}
      </div>, document.body)}
    </>
  );
}

const STEPS: [string, string][] = [
  ["Stash anything", "Type, paste, drop files or record a voice note in the box at the top. Everything lands in your private library."],
  ["Find it again", "Search, then narrow by type, source, dates or hashtags. Select several tags and choose Any or All."],
  ["Organize", "Use nested tags, pages, colors and drag to reorder. Select items to tag, archive or trash many at once, with undo."],
  ["See it your way", "Switch between List, Board, Calendar and Flex. Print or save the current filter as a PDF."],
  ["Never forget", "Set reminders on any item, and ask your library questions in plain language."],
];

export function Tour({ onClose }: { onClose: () => void }) {
  const [i, setI] = useState(0), last = i === STEPS.length - 1;
  useEffect(() => { const k = (e: KeyboardEvent) => e.key === "Escape" && onClose(); addEventListener("keydown", k); return () => removeEventListener("keydown", k); }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-3 sm:items-center" role="dialog" aria-modal="true" aria-label="Welcome tour">
      <div className="card w-full max-w-sm space-y-3 p-5" style={{ animation: "rise .2s" }}>
        <div className="flex items-start justify-between">
          <p className="text-xs font-medium uppercase tracking-wide text-mute">Step {i + 1} of {STEPS.length}</p>
          <button className="icon-btn" aria-label="Close tour" onClick={onClose}><X size={16} /></button>
        </div>
        <h2 className="text-xl font-semibold">{STEPS[i][0]}</h2>
        <p className="text-[15px] text-mute">{STEPS[i][1]}</p>
        <div className="flex justify-between pt-1">
          <button className="btn" disabled={!i} onClick={() => setI(i - 1)}>Back</button>
          <button className="btn btn-primary" autoFocus onClick={() => (last ? onClose() : setI(i + 1))}>{last ? "Done" : "Next"}</button>
        </div>
      </div>
    </div>
  );
}

const HELP: [string, string][] = [
  ["Stashing", "Type or paste text and links, drop files, take a photo or record audio. You can also send things by email, Telegram, Slack or the iOS Shortcut."],
  ["Searching and filters", "Search matches words and meaning. Filter by type, source and dates. Dates in the search box like “last week” work too."],
  ["Tags, subtags and pages", "Tags starting with # can nest. Hide tags you rarely use (Show hidden reveals them). Pages are folders; an item can be on several."],
  ["Multi-tag filtering", "Choose Select several, pick tags, then switch between Any (matches at least one) and All (matches every tag)."],
  ["Views", "List, Board (columns by tag, or done / not done), Calendar and Flex. Your choice is remembered on this device."],
  ["Selecting many items", "Press Select, tick items, then tag, archive or trash them together. Undo appears for a few seconds; trash keeps items for 30 days."],
  ["Related items", "Open an item and use Related to search for another item and link it. Links work both ways; open either item from the other, or unlink with the ×."],
  ["Reordering and colors", "Drag a card (or use Move up and Move down in the More actions menu) to put items in your own order. In an item, pick a color for the card, its text or its border; send “color red” in chat to color the last item."],
  ["Chat shortcuts", "Right after you stash something in Telegram, Slack or by email, send just #tag, page:Name or a color name (like red) within 10 minutes to add it to that item. Anything else is stashed as usual."],
  ["Lists by chat", "Send #createlist Groceries to make a list, or say “add eggs to my grocery list” (several items: “eggs, milk”). The list is created if it doesn't exist."],
  ["Sub-items and lists", "In a list, press + on a row to add a sub-item (one level). Checked rows fold into Done with their sub-items. Convert a note to a list and back from the item, and add a reminder to a list like any item."],
  ["Auto-filing and suggestions", "Edit tags (pencil) to give a tag trigger keywords. New stashes that mention a tag name or keyword get the tag automatically. Open an item to see suggested tags, pages and reminders; accept or ignore each one. Suggestions are computed on your server."],
  ["Reminders", "Add a reminder from an item, or in chat: “remind me to call Sam tomorrow”. Say a day only and it uses your default time (Settings → Reminders); reply “at 4pm” within 10 minutes to change it. Repeat with “every weekday”, “every mon, wed”, “daily” or “monthly”, or pick Repeat in Reminders. Choose where reminders arrive (Telegram, Slack, email, in-app) in Settings; the first channel that works is used, and in-app is always the last fallback. Manage them from chat or email: “list reminders”, “cancel 3”, “move 3 to tomorrow 5pm”. Lock-screen alerts (Settings → Notifications → Enable push) need HTTPS or localhost; they only say “You have a reminder”. Add Push to your delivery order, and turn on the Morning digest to get today's reminders and yesterday's stashes at an hour you pick. Reminder commands and their replies by email stay off until an admin sets “Trusted authserv-id” under Email Intake."],
  ["Install as an app", "In Settings → General, Install app adds Elestash to your device: Chrome and Edge show an Install Elestash button; on iPhone and iPad tap Share, choose Add to Home Screen, and turn on Open as Web App if you see it. Installing needs HTTPS (or localhost). When a new version is ready, a notice offers Reload or Later; nothing reloads until you choose, and Check for updates in Settings looks on demand. The Home Screen app on iPhone may keep its own storage and ask you to sign in again."],
  ["Printing", "Print opens the print dialog for everything matching your filters, as a Letter page, 4×6 index cards or an 80 mm receipt. Choose Save as PDF there to make a file."],
  ["Themes and fonts", "Settings → Appearance: Light, Dark, System, plus Ink, Navy, Cream and Paper themes, four font styles, and weekday names on dates. These stay on this device."],
  ["Privacy", "Your library is private to your account. Items marked Local only are never sent to an AI provider."],
];

export function HelpView({ onTour }: { onTour: () => void }) {
  return (
    <div className="space-y-4 pb-8">
      <button className="btn btn-primary" onClick={onTour}>Replay welcome tour</button>
      <div className="card divide-y divide-line">
        {HELP.map(([t, b]) => (
          <details key={t} className="group px-4 py-3"><summary className="min-h-8 cursor-pointer text-[15px] font-medium">{t}</summary><p className="pt-1 text-[15px] text-mute">{b}</p></details>
        ))}
      </div>
    </div>
  );
}
