export const fmtTime = (s) => (s ? new Date(s).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "");

export const clockTime = (s) => {
  if (!s) return "";
  const t = new Date(s).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return t === "Invalid Date" ? "" : t;
};

export const dur = (s) => (s == null ? "" : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`);
