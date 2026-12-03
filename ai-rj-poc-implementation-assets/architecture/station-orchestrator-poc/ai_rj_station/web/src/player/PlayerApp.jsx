import { useStation } from "./useStation.js";
import { useNowPlaying } from "./useNowPlaying.js";
import { useAudioPlayer } from "./useAudioPlayer.js";
import { useListenBeacons } from "./useListenBeacons.js";
import { useOnAirProgram } from "./useOnAirProgram.js";
import NowPlaying from "./NowPlaying.jsx";
import History from "./History.jsx";
import RequestForm from "./RequestForm.jsx";
import Disclosure from "./Disclosure.jsx";
import ProgramsView from "./ProgramsView.jsx";
import { useState } from "react";

// Sections hidden from listeners for now; set to true to show them again.
const SHOW_REQUESTS = false;   // "Send a request or dedication" (+ voice note)
const SHOW_ABOUT = false;      // "About this station" (AI disclosure text)

export default function PlayerApp() {
  const { station, ready } = useStation();
  // live | programs; #programs in the address opens the Programs tab (shareable link)
  const [view, setViewState] = useState(() => (typeof location !== "undefined" && location.hash === "#programs" ? "programs" : "live"));
  const setView = (v) => {
    setViewState(v);
    try { history.replaceState(null, "", v === "programs" ? "#programs" : location.pathname + location.search); } catch { /* ignore */ }
  };
  const { current, history, offline, onair } = useNowPlaying(ready);
  const player = useAudioPlayer(station);
  const { program, timeline } = useOnAirProgram(ready);
  useListenBeacons(station, player.audible, current);

  return (
    <main className="wrap">
      {/* header + Live / Programs bar: fixed at the top while the page scrolls */}
      <div className="player-top">
        <header className="station">
          <img src="/icon.svg" alt="" />
          <div className="grow">
            <h1 id="station-name">{station.name}</h1>
            <span className="live" id="live">LIVE</span> <small id="conn">{offline ? "(offline)" : ""}</small>
          </div>
        </header>

        <div className="view-tabs" role="tablist" aria-label="Sections">
          <button role="tab" aria-selected={view === "live"} onClick={() => setView("live")}>Live</button>
          <button role="tab" aria-selected={view === "programs"} onClick={() => setView("programs")}>Programs</button>
        </div>
      </div>

      {/* Live stays mounted so the audio keeps playing while the Programs tab is open */}
      <div hidden={view !== "live"}>
        <NowPlaying station={station} current={current} onair={onair} player={player} timeline={timeline} />

        <section className="panel" aria-labelledby="hist-h">
          <h2 id="hist-h">On air now</h2>
          <History items={history} program={program} onair={onair} />
        </section>

        {SHOW_REQUESTS ? <RequestForm station={station} /> : null}

        {SHOW_ABOUT ? <Disclosure station={station} /> : null}
      </div>
      {view === "programs" ? <ProgramsView active /> : null}
    </main>
  );
}
