/* AI-RJ listener player entry (ENG-092/093/094/111). */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../styles.css";
import PlayerApp from "./PlayerApp.jsx";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <PlayerApp />
  </StrictMode>,
);

// PWA shell cache (public/sw.js). Production builds only: in dev it would cache Vite's modules.
if (import.meta.env.PROD && "serviceWorker" in navigator && location.protocol !== "file:") {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
