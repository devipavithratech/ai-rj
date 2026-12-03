/* AI-RJ admin console entry (ENG-059..062, 074, 075, 105, 113). */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../styles.css";
import AdminApp from "./AdminApp.jsx";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <AdminApp />
  </StrictMode>,
);
