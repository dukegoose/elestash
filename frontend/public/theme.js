// Runs before first paint: no flash of the wrong theme.
(function () {
  var t = localStorage.getItem("theme") || "system";
  var dark = t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
})();
