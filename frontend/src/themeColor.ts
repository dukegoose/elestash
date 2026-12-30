// Browser chrome color per theme: the --canvas values in index.css. Keep in sync with public/theme.js.
const CANVAS: Record<string, string> = { ink: "#000000", navy: "#0B1426", cream: "#F6F0E1", paper: "#FAFAF7" };
export const themeColor = (palette: string, dark: boolean) => CANVAS[palette] ?? (dark ? "#262628" : "#F3F1E8");
