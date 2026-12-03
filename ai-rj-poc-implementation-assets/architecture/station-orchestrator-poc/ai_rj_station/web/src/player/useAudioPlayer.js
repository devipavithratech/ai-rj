import { useCallback, useEffect, useRef, useState } from "react";
import { STREAM_OVERRIDE } from "../lib/api.js";

/** Live playback: HLS (native on Safari/iOS, hls.js elsewhere, loaded on first play) with an MP3
    fallback, plus Media Session controls. Returns props for the <audio> element. */
export function useAudioPlayer(station) {
  const audioRef = useRef(null);
  const hlsRef = useRef(null);
  const stationRef = useRef(station);
  const playingRef = useRef(false);      // read inside media / hls.js callbacks
  const usingHlsRef = useRef(false);
  const [playing, setPlayingState] = useState(false);
  const [message, setMessage] = useState("");
  const [volume, setVolume] = useState(0.9);
  const [audible, setAudible] = useState(false);   // audio actually flowing (listen-session beacons)
  stationRef.current = station;

  const setPlaying = (v) => { playingRef.current = v; setPlayingState(v); };
  const destroyHls = () => { if (hlsRef.current) { hlsRef.current.destroy(); hlsRef.current = null; } };

  const playMp3 = useCallback(() => {
    const audio = audioRef.current;
    usingHlsRef.current = false;
    destroyHls();
    const url = STREAM_OVERRIDE || stationRef.current.streams.mp3 || "/live.mp3";
    audio.src = url + (url.includes("?") ? "&" : "?") + "t=" + Date.now();   // always join at the live edge
    return audio.play();
  }, []);

  const fallback = useCallback(() => {
    setMessage("Switching to the MP3 stream...");
    playMp3().then(() => setMessage(""), (e) => setMessage("Could not start the stream: " + e.message));
  }, [playMp3]);

  const playHls = useCallback(async () => {
    const audio = audioRef.current;
    const url = stationRef.current.streams.hls;
    if (audio.canPlayType("application/vnd.apple.mpegurl")) {          // Safari / iOS: native HLS
      usingHlsRef.current = true;
      audio.src = url;
      return audio.play();
    }
    if (!window.MediaSource) throw new Error("no MSE");
    const { default: Hls } = await import("hls.js");
    if (!Hls.isSupported()) throw new Error("hls.js unsupported");
    return new Promise((ok, fail) => {
      let started = false;
      const hls = new Hls({ liveSyncDurationCount: 3, lowLatencyMode: false });
      hlsRef.current = hls;
      hls.on(Hls.Events.ERROR, (_e, data) => {
        if (!data.fatal) return;
        if (!started) fail(new Error("hls fatal: " + data.details));   // start() falls back to MP3
        else if (playingRef.current) fallback();
      });
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        usingHlsRef.current = true;
        audio.play().then(() => { started = true; ok(); }, fail);
      });
      hls.loadSource(url);
      hls.attachMedia(audio);
    });
  }, [fallback]);

  const start = useCallback(async () => {
    setPlaying(true); setMessage("Connecting...");
    try {
      if (STREAM_OVERRIDE || !stationRef.current.streams.hls) await playMp3();
      else await playHls().catch(() => playMp3());
      setMessage("");
    } catch {
      setPlaying(false);
      setMessage("The stream is not reachable right now. Please try again in a moment.");
    }
  }, [playHls, playMp3]);

  const stop = useCallback(() => {
    const audio = audioRef.current;
    setPlaying(false);
    setAudible(false);
    audio.pause();
    destroyHls();
    audio.removeAttribute("src"); audio.load();                         // drop the live buffer
  }, []);

  const toggle = useCallback(() => (playingRef.current ? stop() : start()), [start, stop]);

  useEffect(() => { if (audioRef.current) audioRef.current.volume = volume; }, [volume]);

  useEffect(() => {
    if (!("mediaSession" in navigator)) return undefined;
    const ms = navigator.mediaSession;
    ms.setActionHandler("play", start);
    ms.setActionHandler("pause", stop);
    try { ms.setActionHandler("stop", stop); } catch { /* older browsers */ }
    return () => {
      for (const a of ["play", "pause", "stop"]) { try { ms.setActionHandler(a, null); } catch { /* ignore */ } }
    };
  }, [start, stop]);

  useEffect(() => destroyHls, []);

  const audioProps = {
    ref: audioRef,
    preload: "none",
    onError: () => { if (playingRef.current && usingHlsRef.current) fallback(); },
    onStalled: () => { if (playingRef.current) setMessage("Buffering..."); },
    onPlaying: () => { setMessage(""); if (playingRef.current) setAudible(true); },
  };

  return { playing, audible, toggle, message, setMessage, volume, setVolume, audioProps };
}
