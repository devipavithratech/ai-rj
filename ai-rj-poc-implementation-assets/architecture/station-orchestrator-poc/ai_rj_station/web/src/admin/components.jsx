import { useEffect, useRef, useState } from "react";
import { useAdmin } from "./AdminContext.js";

/** A <table> that is a normal table on wide screens and a list of labelled cards on phones
    (styles.css .stack-table): each cell gets data-label = its column header, kept in sync as rows change. */
export function StackTable({ className = "", children, ...rest }) {
  const ref = useRef(null);
  useEffect(() => {
    const table = ref.current;
    if (!table) return undefined;
    const label = () => {
      const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
      table.querySelectorAll("tbody tr").forEach((tr) => [...tr.children].forEach((td, i) => {
        const want = td.colSpan > 1 ? "" : heads[i] || "";
        if ((td.getAttribute("data-label") || "") !== want) {
          if (want) td.setAttribute("data-label", want); else td.removeAttribute("data-label");
        }
      }));
    };
    label();
    const mo = new MutationObserver(label);            // rows added / removed / re-rendered
    mo.observe(table, { childList: true, subtree: true, characterData: true });
    return () => mo.disconnect();
  }, []);
  return <table ref={ref} className={("stack-table " + className).trim()} {...rest}>{children}</table>;
}

export function Kpi({ value, label, className }) {
  return <div className="kpi"><b className={className || ""}>{value}</b><span>{label}</span></div>;
}

/** "Listen" button that fetches an admin-only audio file through the admin API client (session
    cookie + CSRF header, or the emergency token) and swaps itself for a player. */
export function AudioButton({ url, children }) {
  const { api, flash } = useAdmin();
  const [src, setSrc] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);

  if (src) return <audio controls autoPlay src={src} />;
  return (
    <button disabled={busy} onClick={async () => {
      setBusy(true);
      try {
        const r = await api(url);
        setSrc(URL.createObjectURL(await r.blob()));
      } catch (e) {
        setBusy(false);
        if (e.message !== "unauthorised") flash(e.message, true);
      }
    }}>{children}</button>
  );
}

/** Rows for a {key: value} object, or a single "empty" row. */
export function KeyValueRows({ data, empty }) {
  const rows = Object.entries(data || {});
  return rows.length
    ? rows.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)
    : <tr><td className="empty">{empty}</td></tr>;
}
