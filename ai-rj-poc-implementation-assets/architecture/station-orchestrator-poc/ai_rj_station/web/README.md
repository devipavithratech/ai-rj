# AI-RJ web (React + Vite)

The listener player and the admin console as one React project with two pages. URLs, markup, CSS class
names and `src/styles.css` match the earlier static site, so the UI and layout are unchanged.

| URL | Entry | Code |
|---|---|---|
| `/` (`/index.html`) | `index.html` → `src/player/main.jsx` | Listener player, installable PWA (ENG-092/093/094/111) |
| `/admin.html` | `admin.html` → `src/admin/main.jsx` | Admin console (ENG-059..062, 074, 075, 105, 113) |
| `/player.html` | `public/player.html` | Redirect to `/` (kept for old links, ENG-043) |

## Architecture

```text
                 build (ops/web/Dockerfile, stage 1: node:22)          runtime (stage 2: nginx)
web/  ──npm ci && vite build──►  dist/ (index.html, admin.html,  ──►  /usr/share/nginx/html
                                 assets/*-[hash].js|css, sw.js)        + web/nginx.conf template:
                                                                        /api/, /ws/ → api:8080
                                                                        /live.mp3   → icecast:8000
                                                                        /hls/       → shared volume
```

- **Same origin everywhere.** In production nginx proxies the API, the streams and HLS. In dev the Vite server
  proxies them the same way (`vite.config.js`). The app always calls relative paths like `/api/...`.
  `?api=http://host:8080` (or `VITE_API_URL` at build time) points a page at another backend, and
  `?stream=URL` points the player at another stream.
- **Player** (`src/player/`): hooks hold the logic and components render the existing markup.
  - `useStation`: `GET /api/station`
  - `useNowPlaying`: SSE `/api/now-playing/stream`; if SSE fails, polls every 10 s for a minute, then retries SSE
  - `useAudioPlayer`: HLS with an MP3 fallback, plus Media Session controls. `hls.js` is an npm dependency
    loaded as a lazy chunk the first time someone presses Play.
- **Admin** (`src/admin/`): `AdminApp` handles sign-in (Bearer token in `sessionStorage`), tabs, flash messages
  and an `AdminContext` that holds `{api, flash, setCounts}`. Each tab is a component in `src/admin/tabs/`.
  Tabs stay mounted while hidden, so filters, an open content file and unsaved edits survive tab switches.
  The Live tab refreshes every 5 s while it is open.
- **Shared** (`src/lib/`): `api.js` has the public and admin fetch clients and the API base. `format.js` has
  date and duration helpers. `loadScript.js` loads Cloudflare Turnstile.
- **PWA** (`public/sw.js`, `public/manifest.webmanifest`): network-first shell cache that also caches the hashed
  `/assets/*` bundles at runtime. It never caches the API, the streams, HLS or admin pages. It is registered
  only in production builds.
- **Caching** (`nginx.conf`): `/assets/*` (content-hashed) is cached for 1 year. HTML entry points and `sw.js`
  are always revalidated.

## Commands

From the repo root, `./airj web [dev|build|preview]` (or `.\airj.ps1 web ...`). It installs dependencies on
the first run. Node.js 20+ is required.

| Command | What it does |
|---|---|
| `./airj web` / `npm run dev` | Dev server with hot reload on http://localhost:3000/ (admin: `/admin.html`) |
| `./airj web build` / `npm run build` | Production build into `dist/` |
| `./airj web preview` / `npm run preview` | Build, then serve `dist/` on :3000 with the same proxy |

The dev proxy targets come from `AIRJ_API_URL` (default `http://localhost:8080`, which is the API port
compose publishes) and `AIRJ_ICECAST_URL` (default `http://localhost:8000`). The port comes from
`AIRJ_WEB_PORT` (default 3000). Grafana in the `ops` profile also uses 3000. See `.env.example`, and put
overrides in `.env.local`.

HLS is only served by nginx, so under the dev server the player falls back to the MP3 stream.
`docker compose up -d --build web` builds and runs the real edge on http://localhost/.
