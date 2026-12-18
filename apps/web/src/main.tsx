import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./theme.css";
import { App } from "./App";

const prefs = (() => {
  try {
    return JSON.parse(localStorage.getItem("nexus.prefs") ?? "{}") as { density?: string; palette?: string; theme?: string };
  } catch {
    return {};
  }
})();
document.documentElement.dataset.density = prefs.density ?? "normal";
document.documentElement.dataset.palette = prefs.palette ?? "standard";
document.documentElement.dataset.theme = prefs.theme ?? "light";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
