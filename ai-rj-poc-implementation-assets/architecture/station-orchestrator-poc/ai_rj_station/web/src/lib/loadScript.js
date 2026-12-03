const loaded = new Map();

/** Inject a third-party <script> once (e.g. Cloudflare Turnstile). */
export function loadScript(src) {
  if (!loaded.has(src)) {
    loaded.set(src, new Promise((ok, fail) => {
      const s = document.createElement("script");
      s.src = src; s.async = true; s.onload = ok;
      s.onerror = (e) => { loaded.delete(src); fail(e); };
      document.head.appendChild(s);
    }));
  }
  return loaded.get(src);
}
