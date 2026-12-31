import { App2DoNoAccessError, App2DoUnavailableError } from './app2do.js';
import {
  App2DoNotConfiguredError,
  App2DoNotConnectedError,
  App2DoOtpRequiredError,
  App2DoRejectedError,
} from './connection.js';
import { DownloadRunningError, today } from './declarationsDownload.js';

const KINDS = ['import', 'export'];
const MODE = 'real'; // the virtual lists are only updated with the button

const INTERVAL_MS = 10_000;
const IDLE_MS = 30_000; // no open page has asked for this long: slow down
const IDLE_INTERVAL_MS = 5 * 60_000;
const WAITING_INTERVAL_MS = 2_000; // for a person to connect; App2Do is not asked
const MAX_INTERVAL_MS = 5 * 60_000; // after repeated failures

/**
 * Keeps our copies of the real lists equal to App2Do's. Every 10 seconds, or 5 minutes
 * while nobody has Bullet open, it asks App2Do for three counts per list; only when one
 * of them differs from our copy does it download. Signs in to App2Do when needed. The same
 * check tells which mode App2Do is in.
 */
export function createSync({
  connection,
  downloads,
  intervalMs = INTERVAL_MS,
  idleMs = IDLE_MS,
  idleIntervalMs = IDLE_INTERVAL_MS,
}) {
  const lists = Object.fromEntries(
    KINDS.map((kind) => [kind, { state: 'checking', reason: null, checkedAt: null, downloadedAt: null }]),
  );
  const mismatches = {}; // kind -> { key, full }: counts that our last download did not settle
  let lastSeen = -Infinity;
  let wake = () => {}; // ends the current wait
  let running = false;
  let loop; // settles when the last check has ended
  let failures = 0;

  function fail(kind, err) {
    const reason = toReason(err);
    if (lists[kind].reason !== reason) console.warn(`Not in sync (real ${kind}s):`, err.message);
    if (reason === 'error') console.error(err);
    Object.assign(lists[kind], { state: 'not_in_sync', reason });
  }

  const succeed = (kind, checkedAt) =>
    Object.assign(lists[kind], { state: 'in_sync', reason: null, checkedAt });

  /** Returns null when our copy is equal, or else whether to download the whole list. */
  async function compare(source, kind) {
    const checkedAt = Date.now();
    const copy = await downloads.getCopy(kind, MODE);
    lists[kind].downloadedAt = copy?.downloadedAt ?? null;
    // Once a day everything, for whatever the counts cannot show.
    if (!copy || copy.fullOn !== today() || !copy.newestChange) return { full: true };

    const [changed, open, total] = await Promise.all([
      source.count(kind, { changedAfter: copy.newestChange }),
      source.count(kind, { open: true }),
      source.count(kind),
    ]);
    if (changed === 0 && open === copy.open && total === copy.total) {
      delete mismatches[kind];
      succeed(kind, checkedAt);
      return null;
    }

    // The same counts again, although we downloaded because of them: read everything. If
    // even that does not settle it, our way of counting is off; don't download forever.
    const key = JSON.stringify([changed, open, total, copy.newestChange, copy.open, copy.total]);
    const before = mismatches[kind]?.key === key ? mismatches[kind] : null;
    if (before?.full) {
      if (!before.reported) console.warn(`Counts of real ${kind}s differ from a full download: ${key}`);
      before.reported = true;
      succeed(kind, checkedAt);
      return null;
    }
    mismatches[kind] = { key, full: Boolean(before) };
    return { full: Boolean(before) };
  }

  async function update(kind, { full }) {
    const checkedAt = Date.now();
    Object.assign(lists[kind], { state: 'updating', reason: null });
    const result = await downloads.download({ kind, mode: MODE, full });
    lists[kind].downloadedAt = (await downloads.getCopy(kind, MODE)).downloadedAt;
    succeed(kind, checkedAt);
    console.log(`Synced real ${kind}s${result.full ? ' (whole list)' : ''}:`, JSON.stringify(result.changes));
  }

  async function openSource() {
    await connection.ensureConnected();
    try {
      return await connection.openLists({ mode: MODE });
    } catch (err) {
      if (!(err instanceof App2DoNotConnectedError)) throw err;
      await connection.ensureConnected(); // the login had expired
      return connection.openLists({ mode: MODE });
    }
  }

  /** Returns whether both lists could be checked. */
  async function check() {
    let source;
    try {
      source = await openSource();
    } catch (err) {
      KINDS.forEach((kind) => fail(kind, err));
      return false;
    }
    let ok = true;
    const failed = (kind) => (err) => {
      // Somebody pressed the button; look again next time.
      if (err instanceof DownloadRunningError) {
        Object.assign(lists[kind], { state: 'updating', reason: null });
        return null;
      }
      fail(kind, err);
      ok = false;
      return null;
    };
    const needed = await Promise.all(KINDS.map((kind) => compare(source, kind).catch(failed(kind))));
    // One after the other: the downloader refuses two at once.
    for (const [i, kind] of KINDS.entries()) {
      if (needed[i]) await update(kind, needed[i]).catch(failed(kind));
    }
    return ok;
  }

  const isIdle = () => Date.now() - lastSeen >= idleMs;

  const isWaiting = () => connection.status() !== 'connected' && !connection.canSignIn();

  function nextDelay() {
    if (isWaiting()) return Math.min(WAITING_INTERVAL_MS, intervalMs);
    const delay = Math.min(intervalMs * 2 ** failures, MAX_INTERVAL_MS);
    return isIdle() ? Math.max(delay, idleIntervalMs) : delay;
  }

  async function run() {
    while (running) {
      const started = performance.now();
      failures = (await check()) ? 0 : failures + 1;
      if (isWaiting()) failures = 0;
      if (!running) return;
      await new Promise((resolve) => {
        wake = resolve;
        setTimeout(resolve, Math.max(0, nextDelay() - (performance.now() - started))).unref();
      });
    }
  }

  return {
    start() {
      if (running) return;
      running = true;
      loop = run().catch((err) => {
        running = false;
        console.error(err);
      });
    },

    /** Resolves when a check that was under way has ended. */
    async stop() {
      running = false;
      wake();
      await loop;
    },

    /** Called by every open page, which keeps the checks frequent. */
    getState() {
      const wasIdle = isIdle();
      lastSeen = Date.now();
      if (wasIdle) wake(); // the first page to open doesn't wait for the slow check
      const { mode, checkedAt: modeCheckedAt } = connection.lastMode(3 * intervalMs);
      const states = Object.fromEntries(
        KINDS.map((kind) => {
          const { checkedAt, ...list } = lists[kind];
          // Never call an old answer "in sync", as after a pause.
          const stale = list.state === 'in_sync' && Date.now() - checkedAt > 3 * intervalMs;
          return [
            kind,
            {
              ...list,
              state: stale ? 'checking' : list.state,
              checkedAt: checkedAt && new Date(checkedAt).toISOString(),
            },
          ];
        }),
      );
      return {
        ...states,
        app2do: {
          status: connection.status(),
          mode,
          checkedAt: modeCheckedAt && new Date(modeCheckedAt).toISOString(),
        },
      };
    },
  };
}

function toReason(err) {
  if (err instanceof App2DoNotConnectedError) return 'app2do_not_connected';
  if (err instanceof App2DoRejectedError) return 'app2do_rejected';
  if (err instanceof App2DoOtpRequiredError) return 'app2do_otp_required';
  if (err instanceof App2DoNotConfiguredError) return 'app2do_not_configured';
  if (err instanceof App2DoNoAccessError) return 'app2do_no_access';
  if (err instanceof App2DoUnavailableError) return 'app2do_unavailable';
  return 'error';
}
