import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { App } from "./App";
import { ToastHost } from "./ui";
import { initPwa, takeIntakeFromUrl, trackViewport } from "./pwa";

takeIntakeFromUrl(); trackViewport();

createRoot(document.getElementById("root")!).render(
  <StrictMode><ToastHost><App /></ToastHost></StrictMode>,
);

// HTTPS or localhost only; the worker caches just the public app shell (see public/sw.js and pwa.ts).
addEventListener("load", initPwa);
