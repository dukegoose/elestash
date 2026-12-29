import { useCallback, useEffect, useState } from "react";
import { sendMessage } from "./browser.ts";
import type { QueueState } from "./queue.ts";

/** Queue state lives in the background worker; this hook just asks it. Opening a page also nudges a retry. */
export function useQueue(): [QueueState, (m: { type: string; [k: string]: unknown }) => Promise<void>] {
  const [state, setState] = useState<QueueState>({ items: [], authPaused: false });
  const call = useCallback(async (m: { type: string; [k: string]: unknown }) => {
    const r = await sendMessage(m).catch(() => null);
    if (r && Array.isArray(r.items)) setState(r);
  }, []);
  useEffect(() => { void call({ type: "queue-state" }).then(() => call({ type: "queue-flush" })); }, [call]);
  return [state, call];
}

export function QueueList({ state, call, onEdit }: { state: QueueState; call: (m: { type: string; [k: string]: unknown }) => Promise<void>; onEdit: (id: string) => void }) {
  if (!state.items.length) return null;
  return (
    <section className="qlist" aria-label="Offline queue">
      <div className="qhd">
        <strong>Waiting on this device ({state.items.length})</strong>
      </div>
      <ul>
        {state.items.map((i) => (
          <li key={i.id}>
            <div className="qt" title={i.url}>{i.title || i.url}</div>
            {i.status === "waiting"
              ? <div className="hint">Waiting to send{i.errorMessage ? ` · ${i.errorMessage}` : ""}</div>
              : <div className="ferr" role="alert">Not sent: {i.errorMessage}</div>}
            <div className="acts">
              {i.status === "waiting" && <button className="btn" onClick={() => void call({ type: "queue-flush", force: true })}>Retry now</button>}
              {i.status === "failed" && <button className="btn" onClick={() => onEdit(i.id)}>Edit as new</button>}
              <button className="btn dgr" onClick={() => void call({ type: "queue-delete", id: i.id })}>Delete</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
