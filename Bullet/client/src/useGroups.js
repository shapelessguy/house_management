import { useEffect, useRef, useState } from 'react';
import { getGroups } from './api.js';

const NONE = []; // always the same one, so that nothing is worked out again
const ASK_EVERY_MS = 5000; // others may be working on the same groups

/**
 * The groups of a `selection`, or of none when it is null: { groups, others, taken, error, change }.
 * `groups` is null until they are there. `change` runs a request, resolves to its answer (or to
 * undefined after an error) and shows the new groups by then.
 */
export function useGroups(selection, shown, onSessionEnded) {
  const [answer, setAnswer] = useState({});
  const [error, setError] = useState('');
  const latest = useRef(0); // answers to earlier questions are ignored
  const changing = useRef(0);
  const key = selection && JSON.stringify(selection);
  const currentKey = useRef(key);
  currentKey.current = key;

  function fail(err) {
    if (err.code === 'login_required') onSessionEnded(err.code);
    else setError(err.code ?? 'unknown');
  }

  async function load() {
    const question = ++latest.current;
    const asked = currentKey.current;
    if (!asked) return;
    try {
      const data = await getGroups(JSON.parse(asked));
      if (question === latest.current) setAnswer({ key: asked, data });
    } catch (err) {
      if (question === latest.current) fail(err);
    }
  }

  useEffect(() => {
    setError('');
    if (!key || !shown) return undefined;
    load();
    const timer = setInterval(() => {
      if (!document.hidden && changing.current === 0) load();
    }, ASK_EVERY_MS);
    return () => {
      latest.current += 1;
      clearInterval(timer);
    };
  }, [key, shown]);

  async function change(action) {
    setError('');
    changing.current += 1;
    let result;
    try {
      result = await action();
    } catch (err) {
      fail(err);
    }
    await load();
    changing.current -= 1;
    return result;
  }

  const data = key && answer.key === key ? answer.data : null;
  return { groups: data?.groups ?? null, others: data?.others ?? NONE, taken: data?.taken ?? {}, error, change };
}
