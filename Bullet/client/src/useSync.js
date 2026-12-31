import { useEffect, useRef, useState } from 'react';
import { getSync } from './api.js';

const ASK_EVERY_MS = 2000;

/**
 * What the server's regular check of App2Do found: { sync, askAgain }. `sync` is as in getSync(),
 * or null at first; its `app2do` is null when the server can't be reached. Asking also makes the
 * server check App2Do more often, so a hidden page doesn't ask. `askAgain` is for right after an action.
 */
export function useSync(onSessionEnded) {
  const [sync, setSync] = useState(null);
  const askNow = useRef(null);

  useEffect(() => {
    let active = true;
    let latest = 0; // answers to earlier questions are ignored
    let asking = false;
    async function ask() {
      const question = ++latest;
      const counts = () => active && question === latest;
      asking = true;
      try {
        const next = await getSync();
        if (counts()) setSync(next);
      } catch (err) {
        if (!counts()) return;
        if (err.code === 'login_required') return onSessionEnded(err.code);
        const lost = { state: 'not_in_sync', reason: err.code };
        setSync({ import: lost, export: lost, app2do: null });
      } finally {
        if (question === latest) asking = false;
      }
    }
    const askRegularly = () => {
      if (!document.hidden && !asking) ask();
    };
    // What was known before the page was hidden may be outdated by now.
    const onVisibility = () => {
      if (document.hidden) {
        latest += 1;
        asking = false;
        setSync(null);
      } else askRegularly();
    };
    askNow.current = ask;
    askRegularly();
    const timer = setInterval(askRegularly, ASK_EVERY_MS);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  return { sync, askAgain: () => askNow.current() };
}
