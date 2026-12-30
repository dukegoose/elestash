import { useEffect, useRef } from "react";

// Each open drawer/sheet/dialog pushes one history entry; Back closes the newest. Visible Close buttons still work (they drop their entry).
// shortcut: closing layers out of order can leave one stale entry, which costs a spare Back press; fine until stacks get deeper.
const stack: { close: () => void | boolean }[] = [];
let skip = 0, wired = false;
/** `close` may return false to veto a Back press: the entry is restored and the layer stays open. */
export function useBackClose(active: boolean, close: () => void | boolean) {
  const ref = useRef(close); ref.current = close;
  useEffect(() => {
    if (!active) return;
    if (!wired) { wired = true; addEventListener("popstate", () => { if (skip) skip--; else { const e = stack.pop(); if (e && e.close() === false) { stack.push(e); history.pushState(history.state, ""); } } }); }
    const e = { close: () => ref.current() };
    stack.push(e); history.pushState(history.state, "");
    return () => { const i = stack.indexOf(e); if (i < 0) return; stack.splice(i, 1); if (i === stack.length) { skip++; history.back(); } };
  }, [active]);
}
