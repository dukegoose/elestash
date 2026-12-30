// Tiny registry: Composer and Drawer report whether they hold unsent/unsaved work, so the update banner can warn before Reload.
import { useEffect, useRef } from "react";
const dirty = new Set<object>();
export const hasUnsaved = () => dirty.size > 0;
export function useReportUnsaved(isDirty: boolean) {
  const k = useRef({}).current;
  useEffect(() => { if (isDirty) dirty.add(k); else dirty.delete(k); return () => { dirty.delete(k); }; }, [isDirty, k]);
}
