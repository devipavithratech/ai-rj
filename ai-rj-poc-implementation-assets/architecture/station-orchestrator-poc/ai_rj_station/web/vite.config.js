// AI-RJ web (React + Vite). Two pages, same URLs as the old static site:
//   /            index.html  -> listener player (PWA)
//   /admin.html  admin.html  -> admin console
// Production: `npm run build` writes dist/, which ops/web/Dockerfile copies into nginx
// (web/nginx.conf proxies /api/, /ws/, the streams and /hls/ on the same origin).
// Local dev (`./airj web`): the dev server on :3000 proxies the same paths, so the app code
// never needs a cross-origin API URL. Override the targets with AIRJ_API_URL / AIRJ_ICECAST_URL,
// and the port with AIRJ_WEB_PORT (Grafana in the compose "ops" profile also wants :3000).
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

const page = (name) => fileURLToPath(new URL(name, import.meta.url));

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const api = env.AIRJ_API_URL || "http://localhost:8080";
  const icecast = env.AIRJ_ICECAST_URL || "http://localhost:8000";
  const port = Number(env.AIRJ_WEB_PORT) || 3000;
  const proxy = {
    "/api": { target: api, changeOrigin: true },
    "/ws": { target: api, changeOrigin: true, ws: true },
    // the player appends ?t=<now> to join at the live edge, so a query string must still match
    "^/(live|standby)\\.(mp3|aac)(\\?.*)?$": { target: icecast, changeOrigin: true },
    "/status-json.xsl": { target: icecast, changeOrigin: true },
    "^/listen\.(pls|m3u|xspf)$": { target: api, changeOrigin: true },   // station playlists (ENG-095)
  };
  return {
    plugins: [react()],
    appType: "mpa",   // no SPA fallback: unknown paths (e.g. /hls/ in dev) 404 instead of returning index.html
    build: {
      outDir: "dist",
      emptyOutDir: true,
      chunkSizeWarningLimit: 700,   // hls.js (~600 kB) is its own lazy chunk, fetched on first Play
      rollupOptions: {
        input: { index: page("index.html"), admin: page("admin.html") },
        // react: shared by both pages; sentry: lazy, only fetched when a DSN is configured (ENG-063)
        output: { manualChunks: (id) => (/node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id) ? "react"
          : /node_modules[\\/]@sentry/.test(id) ? "sentry" : undefined) },
      },
    },
    server: { host: true, port, strictPort: true, proxy },
    preview: { host: true, port, strictPort: true, proxy },
  };
});
