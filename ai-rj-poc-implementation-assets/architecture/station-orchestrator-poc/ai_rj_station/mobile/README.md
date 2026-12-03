# Mobile

**Status: not built (ENG-094).** Native Flutter/Kotlin apps are not part of this repository yet.

What exists today:
- The listener player (`web/`, React; served at `/`) is an installable **PWA** (`manifest.webmanifest`, `sw.js`). On Android or iOS, "Add to Home Screen" gives an app-like player with lock-screen controls through the Media Session API.
- Every app needs the same public API: `GET /api/station`, `GET /api/now-playing`, `GET /api/now-playing/stream` (SSE), `POST /api/requests`, plus the HLS stream `/hls/live.m3u8`.

A native app should use background audio with HLS (ExoPlayer / AVPlayer), now-playing notifications, and the request form. No API changes are needed.
