import { createContext, useCallback, useContext, useEffect, useRef } from "react";

/** { api, flash, setCounts, getAuth, me, can } shared by every admin tab.
    `me` is GET /api/auth/me ({user, via, permissions}); `can("live.control")` gates buttons. The API
    enforces the same permissions, so hiding a button is only a convenience, never the protection. */
export const AdminContext = createContext(null);
export const useAdmin = () => useContext(AdminContext);

/** Wrap an async action: flash `ok` on success, the error message on failure (except 401,
    which already sent the user back to the sign-in form). */
export function useAct() {
  const { flash } = useAdmin();
  return useCallback((fn, ok) => async (...a) => {
    try {
      const r = await fn(...a);
      if (ok && r !== false) flash(ok);
    } catch (e) {
      if (e.message !== "unauthorised") flash(e.message, true);
    }
  }, [flash]);
}

/** Run `load` whenever the tab becomes active (and every `everyMs` while it stays active). */
export function useTabLoader(active, load, everyMs) {
  const act = useAct();
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    if (!active) return undefined;
    const run = act(() => loadRef.current());
    run();
    if (!everyMs) return undefined;
    const t = setInterval(run, everyMs);
    return () => clearInterval(t);
  }, [active, everyMs, act]);
}
