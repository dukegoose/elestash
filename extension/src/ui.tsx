import { useEffect } from "react";
import type { Theme } from "./storage.ts";

/** Follows the user's choice; "system" removes the attribute so prefers-color-scheme applies. */
export function useTheme(theme: Theme): void {
  useEffect(() => {
    if (theme === "system") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
  }, [theme]);
}

export function Mark() {
  return (
    <>
      <img className="mk-l" src="mark-light.svg" alt="" />
      <img className="mk-d" src="mark-dark.svg" alt="" />
    </>
  );
}

export const isMac = () => /Mac|iPhone|iPad/.test(navigator.platform);
