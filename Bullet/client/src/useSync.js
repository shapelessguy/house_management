import { useEffect, useState } from 'react';
import { getSync } from './api.js';

const ASK_EVERY_MS = 2000;

/**
 * Whether the server's copies of the real lists equal App2Do: { import, export }, or null at
 * first. Asking also makes the server check App2Do more often, so a hidden page doesn't ask.
 */
export function useSync(onSessionEnded) {
  const [sync, setSync] = useState(null);

  useEffect(() => {
    let active = true;
    let asking = false;
    async function ask() {
      if (document.hidden || asking) return;
      asking = true;
      try {
        const next = await getSync();
        if (active) setSync(next);
      } catch (err) {
        if (!active) return;
        if (err.code === 'login_required') return onSessionEnded(err.message);
        const lost = { state: 'not_in_sync', reason: err.code };
        setSync({ import: lost, export: lost });
      } finally {
        asking = false;
      }
    }
    // What was known before the page was hidden may be outdated by now.
    const onVisibility = () => {
      if (document.hidden) setSync(null);
      else ask();
    };
    ask();
    const timer = setInterval(ask, ASK_EVERY_MS);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  return sync;
}
