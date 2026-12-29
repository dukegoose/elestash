// Runs before first paint: no flash of the wrong theme. Keep in sync with paint() in src/util.ts.
(function () {
  var D = { ink: 1, navy: 1, cream: 0, paper: 0 }, el = document.documentElement;
  var t = localStorage.getItem("theme") || "system", p = localStorage.getItem("palette") || "";
  var dark = p in D ? !!D[p] : t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  el.classList.toggle("dark", dark);
  if (p in D) el.setAttribute("data-palette", p);
  el.setAttribute("data-font", localStorage.getItem("font") || "sans");
})();
