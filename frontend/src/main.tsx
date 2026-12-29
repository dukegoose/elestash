import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { App } from "./App";
import { ToastHost } from "./ui";

createRoot(document.getElementById("root")!).render(
  <StrictMode><ToastHost><App /></ToastHost></StrictMode>,
);
