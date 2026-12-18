import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./tt.css";
import { TTApp } from "./App";

createRoot(document.getElementById("tt-root")!).render(
  <StrictMode>
    <TTApp />
  </StrictMode>,
);
