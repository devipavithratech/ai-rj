/* Optional browser error tracking (ENG-063). The Sentry SDK is a separate lazy chunk: it is only
   downloaded when a DSN is configured, either at build time (VITE_SENTRY_DSN) or at run time by the
   API (SENTRY_DSN_WEB -> GET /api/station -> sentry.dsn). No PII: no IPs, no request bodies, and the
   admin token never leaves the Authorization header (headers are not captured). */
let started = null;

export function initSentry(station, app) {
  const cfg = (station && station.sentry) || {};
  const dsn = import.meta.env.VITE_SENTRY_DSN || cfg.dsn;
  if (!dsn || started) return started;
  started = import("@sentry/browser")
    .then((Sentry) => {
      Sentry.init({
        dsn,
        environment: import.meta.env.VITE_SENTRY_ENVIRONMENT || cfg.environment || "production",
        release: import.meta.env.VITE_SENTRY_RELEASE || undefined,
        sendDefaultPii: false,
        tracesSampleRate: 0,                    // errors only: no performance tracing, no replay
        beforeSend(event) {
          if (event.request) { delete event.request.headers; delete event.request.cookies; }
          return event;
        },
      });
      Sentry.setTag("app", app);
      return Sentry;
    })
    .catch(() => { started = null; return null; });
  return started;
}
