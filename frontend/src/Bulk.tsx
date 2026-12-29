import { useState } from "react";
import { Archive, Link2, Tag as TagIcon, Trash2, X } from "lucide-react";
import { api, type PageInfo } from "./api";
import { useToast } from "./ui";
import { errMsg } from "./util";

/** Bottom bar in select mode: tag, archive, trash, link or file the selected items in one atomic action, with undo. */
export function BulkBar({ ids, pages, onDone, onExit }: { ids: number[]; pages: PageInfo[]; onDone: () => void; onExit: () => void }) {
  const toast = useToast();
  const [tagging, setTagging] = useState(false), [tags, setTags] = useState(""), [busy, setBusy] = useState(false);
  const n = ids.length;
  const guard = async (p: () => Promise<void>) => {
    setBusy(true);
    try { await p(); } catch (e) { toast({ msg: errMsg(e) }); }
    setBusy(false);
  };
  const act = (action: "tag" | "archive" | "trash", label: string, names: string[] = []) => guard(async () => {
    const r = await api.bulk(ids, action, names);
    onDone(); setTagging(false); setTags("");
    toast({ msg: `${label} ${r.count} item${r.count === 1 ? "" : "s"}`, action: { label: "Undo", run: () => api.bulkUndo(r.undo).then(onDone).catch((e) => toast({ msg: errMsg(e) })) } });
    if (action !== "tag") onExit();
  });
  const toPage = (pid: number) => guard(async () => {
    await Promise.all(ids.map((i) => api.pageItem(pid, i)));
    toast({ msg: `Added ${n} to page` }); onDone();
  });
  const link = () => guard(async () => { await api.link(ids); toast({ msg: `Linked ${n} items` }); onDone(); });
  const names = tags.split(/[\s,]+/).map((x) => x.replace(/^#/, "").toLowerCase()).filter(Boolean);
  return (
    <div role="toolbar" aria-label="Bulk actions" className="frost fixed inset-x-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-30 lg:bottom-0 lg:left-60 border-t border-line px-3 py-2">
      <div className="mx-auto flex max-w-3xl flex-wrap items-center gap-2 text-sm">
        <span className="tnum mr-auto font-medium">{n} selected</span>
        {tagging ? (
          <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); names.length && act("tag", "Tagged", names); }}>
            <input className="input !min-h-9 w-40" autoFocus placeholder="tags, e.g. recipe" aria-label="Tags to add" value={tags} onChange={(e) => setTags(e.target.value)} />
            <button className="btn btn-primary !min-h-9" disabled={busy || !names.length}>Add</button>
          </form>
        ) : (
          <>
            <button className="btn !min-h-9" disabled={!n || busy} onClick={() => setTagging(true)}><TagIcon size={15} />Tag</button>
            <button className="btn !min-h-9" disabled={!n || busy} onClick={() => act("archive", "Archived")}><Archive size={15} />Archive</button>
            <button className="btn !min-h-9" disabled={!n || busy} onClick={() => act("trash", "Trashed")}><Trash2 size={15} />Trash</button>
            <button className="btn !min-h-9" disabled={n < 2 || busy} onClick={link}><Link2 size={15} />Link</button>
            {pages.length > 0 && (
              <select className="input !min-h-9 !w-auto" aria-label="Move to page" disabled={!n || busy} value="" onChange={(e) => e.target.value && toPage(+e.target.value)}>
                <option value="">Move to page…</option>{pages.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            )}
          </>
        )}
        <button className="icon-btn" aria-label="Exit select mode" onClick={onExit}><X size={17} /></button>
      </div>
    </div>
  );
}
