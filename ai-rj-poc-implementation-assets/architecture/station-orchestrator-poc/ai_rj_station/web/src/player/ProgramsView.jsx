/* Listener "Programs" tab: the week's schedule (GET /api/schedule), the same day tabs and cards as the admin
   Programs page, read-only, with the show on air marked LIVE. Refetched when the schedule next changes. */
import { useEffect, useState } from "react";
import { publicApi } from "../lib/api.js";

const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const LABEL = { sun: "Sunday", mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday" };

function ampm(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return `${String(h % 12 || 12).padStart(2, "0")}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

export default function ProgramsView({ active }) {
  const [data, setData] = useState(null);
  const [day, setDay] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!active) return undefined;
    let alive = true, timer = null;
    const load = () => publicApi("/api/schedule").then((s) => {
      if (!alive) return;
      setData(s);
      setError("");
      setDay((d) => d || s.today);
      const wait = s.next_change_s != null ? s.next_change_s * 1000 + 2000 : 15 * 60 * 1000;
      timer = setTimeout(load, Math.min(15 * 60 * 1000, Math.max(5000, wait)));
    }, () => { if (alive) { setError("The schedule is not available right now."); timer = setTimeout(load, 60000); } });
    load();
    return () => { alive = false; clearTimeout(timer); };
  }, [active]);

  const current = data && data.days.find((d) => d.day === day);
  return (
    <section className="panel programs-panel" aria-labelledby="prog-h">
      <h2 id="prog-h">Programs</h2>
      <div className="day-tabs" role="tablist" aria-label="Day of the week">
        {DAYS.map((d) => (
          <button key={d} role="tab" aria-selected={d === day} onClick={() => setDay(d)}>{LABEL[d]}</button>
        ))}
      </div>
      {error ? <p className="muted">{error}</p> : null}
      {!data && !error ? <p className="muted">Loading...</p> : null}
      <div className="programs-scroll">
      <div className="prog-grid listener-grid" id="listener-programs">
        {current && !current.programs.length ? <p className="muted">No programs on {LABEL[day]}.</p> : null}
        {current && current.programs.map((p, i) => (
          <div key={`${p.id}-${i}`} className={"prog-card" + (p.live ? " is-live" : "")}>
            {p.live ? <span className="chip live-chip">● LIVE</span> : null}
            <div className="prog-time">{ampm(p.start)} - {ampm(p.end)}</div>
            <div className="prog-name">{p.name}</div>
            {p.host ? <div className="prog-host">{p.host}</div> : null}
          </div>
        ))}
      </div>
      </div>
      {data && data.timezone ? <small className="muted">Times in {data.timezone}</small> : null}
    </section>
  );
}
