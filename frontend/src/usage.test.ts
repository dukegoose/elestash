import { test } from "node:test";
import assert from "node:assert/strict";
import { usageBytes, usageRows } from "./usage.ts";

test("usageBytes units", () => {
  assert.deepEqual([0, -1, NaN, 1, 999, 1000, 1500, 999949, 1e6, 412e6, 2.5e9].map(usageBytes),
    ["0 B", "0 B", "0 B", "1 B", "999 B", "1.0 KB", "1.5 KB", "999.9 KB", "1.0 MB", "412.0 MB", "2.5 GB"]);
});
test("usageRows states", () => {
  assert.equal(usageRows(null, false).stashes, "…");
  assert.equal(usageRows(null, true).storage, "Unavailable");
  const z = usageRows({ stashes: 0, archived: 0, trash: 0, total_bytes: 0, trash_bytes: 0 }, false);
  assert.deepEqual([z.stashes, z.storage, z.stashHint, z.storageHint], ["0", "About 0 B", undefined, undefined]);
  const r = usageRows({ stashes: 128, archived: 12, trash: 1, total_bytes: 412e6, trash_bytes: 24e6 }, false);
  assert.equal(r.stashHint, "Includes 12 archived");
  assert.equal(r.storageHint, "Trash: 1 item, 24.0 MB");
});
