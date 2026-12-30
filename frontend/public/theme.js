// Runs before first paint: no flash of the wrong theme. Keep in sync with paint() in src/util.ts.
(function () {
  var D = { ink: 1, navy: 1, cream: 0, paper: 0 }, el = document.documentElement;
  var t = localStorage.getItem("theme") || "system", p = localStorage.getItem("palette") || "";
  var dark = p in D ? !!D[p] : t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  el.classList.toggle("dark", dark);
  if (p in D) el.setAttribute("data-palette", p);
  // Keep these colors in sync with src/themeColor.ts (the --canvas values in src/index.css).
  var C = { ink: "#000000", navy: "#0B1426", cream: "#F6F0E1", paper: "#FAFAF7" }, m = document.querySelector('meta[name="theme-color"]');
  if (m) m.setAttribute("content", p in C ? C[p] : dark ? "#262628" : "#F3F1E8");
  el.setAttribute("data-font", localStorage.getItem("font") || "sans");
})();
