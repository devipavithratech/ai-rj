/* Analytics + usage (ENG-074/105). Listener counts come from Icecast polling; per-session listening
   time, skips and clients from the player's session beacons (/api/listen/events). */
import { useState } from "react";
import { useAct, useAdmin, useTabLoader } from "../AdminContext.js";
import { Kpi, KeyValueRows, StackTable } from "../components.jsx";
import { fmtTime } from "../../lib/format.js";

const units = (usage, kind) => Math.round(usage.by_kind[kind]?.units ?? 0);

const hm = (s) => {
  if (s == null) return "—";
  if (s < 60) return `${Math.round(s)} s`;
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
};
const pct = (x) => (x == null ? "—" : Math.round(x * 100) + "%");

function Sparkline({ series }) {
  const pts = series.filter((p) => p.listeners != null);
  const max = Math.max(1, ...pts.map((p) => p.listeners));
  const n = series.length || 1;
  const d = series.map((p, i) => (p.listeners == null ? null : `${(i / Math.max(1, n - 1)) * 300},${78 - (p.listeners / max) * 74}`)).filter(Boolean);
  return (
    <svg className="spark" id="an-spark" viewBox="0 0 300 80" preserveAspectRatio="none" role="img" aria-label="Listeners over time">
      {d.length ? <path d={`M${d.join(" L")}`} /> : <text x="8" y="40" fill="currentColor" fontSize="12">No samples yet</text>}
    </svg>
  );
}

export default function AnalyticsTab({ active }) {
  const { api } = useAdmin();
  const act = useAct();
  const [hours, setHours] = useState("24");
  const [a, setA] = useState(null);

  const load = async (h = hours) => setA(await api("/api/admin/analytics?hours=" + h));
  useTabLoader(active, load);

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <label htmlFor="an-hours" style={{ margin: 0 }}>Period</label>
        <select id="an-hours" style={{ width: "auto" }} value={hours}
          onChange={(e) => { setHours(e.target.value); act(() => load(e.target.value))(); }}>
          <option value="1">Last hour</option><option value="24">Last 24 hours</option>
          <option value="168">Last 7 days</option><option value="720">Last 30 days</option>
        </select>
      </div>
      <div className="kpis kpis-even" id="an-kpis">
        {a ? <>
          <Kpi value={a.listeners.current} label="Listeners now" />
          <Kpi value={a.listeners.peak} label="Peak" />
          <Kpi value={a.listeners.avg} label="Average" />
          <Kpi value={a.listener_hours} label="Listener-hours" />
          <Kpi value={a.sessions ? hm(a.sessions.avg_session_s) : "—"} label="Avg listening session" />
          <Kpi value={a.sessions ? hm(a.sessions.total_listen_s) : "—"} label="Total listening time (player)" />
          <Kpi value={a.sessions ? pct(a.sessions.skip_rate) : "—"} label="Skip / drop-off rate" />
          <Kpi value={a.requests.total} label="Requests" />
          <Kpi value={units(a.usage, "tts_chars").toLocaleString()} label="TTS characters" />
          <Kpi value={(units(a.usage, "llm_tokens_input") + units(a.usage, "llm_tokens_output")).toLocaleString()}
               label="LLM tokens (in + out)" />
          <Kpi value={(units(a.usage, "bandwidth_mb") / 1000).toFixed(2) + " GB"} label="Stream bandwidth (est., Icecast)" />
          <Kpi value={"$" + a.usage.total_cost_usd.toFixed(2)} label="AI cost" />
        </> : null}
      </div>
      <div className="grid analytics-grid" style={{ marginTop: 16 }}>
        <div className="panel"><h2>Listeners</h2>
          {a ? <Sparkline series={a.listener_series} /> : <svg className="spark" viewBox="0 0 300 80" />}
          <small id="an-poll">{a && a.last_poll && a.last_poll.at ? `Last Icecast poll ${fmtTime(a.last_poll.at)}: ${a.last_poll.ok ? "ok" : "failed - " + a.last_poll.error}` : ""}</small>
          <h3 style={{ marginTop: 12 }}>Average audience by what was on air</h3>
          <table><tbody id="an-kind">{a ? <KeyValueRows data={a.avg_listeners_by_kind} empty="Not enough data" /> : null}</tbody></table></div>
        <div className="panel" id="an-sessions"><h2>Player sessions</h2>
          {a && a.sessions ? <>
            <table><tbody>
              <tr><td>Sessions</td><td>{a.sessions.sessions}</td></tr>
              <tr><td>Median session</td><td>{hm(a.sessions.median_session_s)}</td></tr>
              <tr><td>Skips per session</td><td>{a.sessions.skips_per_session}</td></tr>
              <tr><td>Pauses</td><td>{a.sessions.pauses}</td></tr>
            </tbody></table>
            <h3 style={{ marginTop: 12 }}>By client</h3>
            <table><tbody id="an-clients"><KeyValueRows data={a.sessions.by_client} empty="No sessions yet" /></tbody></table>
            <small>From the web player's anonymous session beacons (no IP or user data stored). A skip is a stop or pause
              within 20 s of a new item starting.</small>
          </> : <p className="empty">{a ? "Session analytics unavailable (database not migrated?)" : ""}</p>}
        </div>
        <div className="panel"><h2>Requests</h2>
          <table><tbody id="an-req">{a ? <KeyValueRows data={a.requests.by_status} empty="None" /> : null}</tbody></table>
          <h3 style={{ marginTop: 12 }}>Top requested songs</h3>
          <table><tbody id="an-top">
            {a && (a.requests.top_songs.length
              ? a.requests.top_songs.map((s, i) => <tr key={i}><td>{s.song}</td><td>{s.count}</td></tr>)
              : <tr><td className="empty">None</td></tr>)}
          </tbody></table></div>
        <div className="panel wide"><h2>Usage &amp; cost</h2>
          <div className="scroll-x"><StackTable><thead><tr><th>Kind</th><th>Provider</th><th>Units</th><th>USD</th></tr></thead>
            <tbody id="an-usage">
              {a && (a.usage.items.length
                ? a.usage.items.map((u, i) => <tr key={i}><td>{u.kind}</td><td>{u.provider}</td><td>{Math.round(u.units).toLocaleString()}</td><td>{u.cost_usd.toFixed(4)}</td></tr>)
                : <tr><td className="empty" colSpan={4}>No usage recorded</td></tr>)}
            </tbody></StackTable></div></div>
      </div>
    </>
  );
}
