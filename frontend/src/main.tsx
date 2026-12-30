import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { App } from "./App";
import { ToastHost } from "./ui";

createRoot(document.getElementById("root")!).render(
  <StrictMode><ToastHost><App /></ToastHost></StrictMode>,
);

// HTTPS or localhost only; the worker caches just the public app shell (see public/sw.js).
if ("serviceWorker" in navigator && window.isSecureContext) addEventListener("load", () => { navigator.serviceWorker.register("/sw.js").catch(() => {}); });
