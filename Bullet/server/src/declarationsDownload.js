import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { App2DoUnavailableError, isOpen } from './app2do.js';
import { findNewestDownload } from './declarationsTable.js';

// Rows per request; App2Do's own page offers up to 10000. A list that fits in one request is
// also a single snapshot: nobody's save can shift rows between pages.
const PAGE_SIZE = 10_000;
// Newest rows to read again when there is a copy to update. Seconds instead of a quarter minute.
const UPDATE_SIZE = 1000;
// Remembers our own downloads: { 'import real': { files, fullOn } }.
const RECORD_FILE = 'downloads.json';

/** Another download is still running. */
export class DownloadRunningError extends Error {}

/**
 * Brings our copy of the import or export declarations up to date and saves it as
 * JSON (rows exactly as received) and CSV (for Excel). Only reads.
 * With an earlier copy it reads the newest rows and those App2Do dates as changed since;
 * if the result does not add up to App2Do's total, or with `full`, it reads the whole list.
 * Each download replaces the previous one of the same list that is in RECORD_FILE; other
 * files in the folder are left alone.
 */
export function createDeclarationsDownloader({ connection, directory, pageSize = PAGE_SIZE, updateSize = UPDATE_SIZE }) {
  let running = false;
  const copies = {}; // 'import real' -> what getCopy() returns about its newest file

  async function readRecord() {
    try {
      return JSON.parse(await readFile(path.join(directory, RECORD_FILE), 'utf8'));
    } catch (err) {
      if (err.code !== 'ENOENT') console.warn(`${RECORD_FILE} not readable:`, err.message);
      return {};
    }
  }

  async function readAll(opened, kind) {
    const rows = [];
    let total;
    let page = 1;
    do {
      const answer = await opened.getPage(kind, page++, pageSize);
      total = answer.total;
      if (answer.rows.length === 0) break;
      rows.push(...answer.rows);
    } while (rows.length < total);
    const uniqueRows = new Set(rows.map((row) => row.BT_ID)).size;
    if (rows.length !== total || uniqueRows !== total) {
      throw new App2DoUnavailableError(
        `Incomplete ${kind} list: ${rows.length} rows, ${uniqueRows} different, ${total} expected`,
      );
    }
    return rows;
  }

  /** Returns null when the copy cannot be updated reliably. */
  async function readUpdate(opened, kind, copy) {
    const changedSince = newestChangeOf(copy)?.slice(0, 19); // whole seconds
    const [newest, changed] = await Promise.all([
      opened.getPage(kind, 1, updateSize),
      copy.length > updateSize && changedSince ? opened.getPage(kind, 1, updateSize, changedSince) : null,
    ]);
    if (changed && changed.total > changed.rows.length) return null;
    return mergeUpdate(copy, newest, changed?.rows);
  }

  const readRows = async (file) => JSON.parse(await readFile(path.join(directory, file.name), 'utf8'));

  async function run({ kind, mode, full }) {
    const started = performance.now();
    // The data is at least as new as the moment of asking.
    const askedAt = Date.now();
    const opened = await connection.openLists({ mode });
    const copyFile = await findNewestDownload(directory, kind, opened.mode);
    const copy = copyFile && (await readRows(copyFile));
    const updated = copy && !full ? await readUpdate(opened, kind, copy) : null;
    const rows = updated ?? (await readAll(opened, kind));
    const downloadSeconds = secondsSince(started);

    // Always a later name than the copy's: that is how the table and open pages notice it.
    const time = new Date(Math.max(askedAt, copyFile ? Date.parse(copyFile.downloadedAt) + 1000 : 0));
    const name = `${kind}-declarations_${opened.mode}_${time.toISOString().slice(0, 19).replaceAll(':', '-')}`;
    await mkdir(directory, { recursive: true });
    const csvFile = path.join(directory, `${name}.csv`);
    await writeFile(csvFile, toCsv(rows));
    // Renamed when complete: the table reads the newest .json and must not see half a file.
    const jsonFile = path.join(directory, `${name}.json`);
    await writeFile(`${jsonFile}.part`, JSON.stringify(rows, null, 2));
    await rename(`${jsonFile}.part`, jsonFile);

    const list = `${kind} ${opened.mode}`;
    const files = [`${name}.json`, `${name}.csv`];
    const record = await readRecord();
    const previous = record[list];
    const fullOn = updated ? previous?.fullOn : today();
    // First recorded, then removed: a crash in between only leaves a file behind.
    await writeFile(path.join(directory, RECORD_FILE), JSON.stringify({ ...record, [list]: { files, fullOn } }, null, 2));
    copies[list] = describeCopy(`${name}.json`, rows);
    for (const file of previous?.files ?? []) {
      if (files.includes(file)) continue;
      // Not worth failing for: it may be open in Excel.
      await rm(path.join(directory, path.basename(file)), { force: true }).catch((err) =>
        console.warn('Old download not removed:', err.message),
      );
    }

    return {
      kind,
      mode: opened.mode,
      rows: rows.length,
      full: !updated,
      changes: copy ? countChanges(copy, rows) : null,
      downloadSeconds,
      files,
    };
  }

  return {
    async download({ kind, mode, full = false }) {
      if (running) throw new DownloadRunningError('A download is already running');
      running = true;
      try {
        return await run({ kind, mode, full });
      } finally {
        running = false;
      }
    },

    /**
     * What to compare with App2Do: { downloadedAt, newestChange, open, total, fullOn }.
     * `fullOn` is the day of its last whole download. Returns null without a copy.
     */
    async getCopy(kind, mode) {
      const list = `${kind} ${mode}`;
      const file = await findNewestDownload(directory, kind, mode);
      if (!file) return null;
      if (copies[list]?.name !== file.name) {
        copies[list] = describeCopy(file.name, await readRows(file));
      }
      return { ...copies[list], downloadedAt: file.downloadedAt, fullOn: (await readRecord())[list]?.fullOn };
    },
  };
}

const describeCopy = (name, rows) => ({
  name,
  newestChange: newestChangeOf(rows),
  open: rows.filter(isOpen).length,
  total: rows.length,
});

/** The latest "last changed" time, as App2Do writes it: 2026-12-29 16:37:41.537 */
function newestChangeOf(rows) {
  return rows.reduce((last, { BT_DT_AGG: time }) => (TIME.test(time) && time > last ? time : last), '') || null;
}
const TIME = /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d{1,3})?$/;

/** The local day, as 2026-12-30. */
export const today = () => new Date().toLocaleDateString('sv-SE');

/**
 * The newest rows, followed by the part of our copy that comes after them. Both are in
 * App2Do's order, which is not always that of the ids. Returns null when that does not add
 * up to App2Do's total: something further back was added or deleted.
 */
export function mergeUpdate(copy, newest, changed = []) {
  const ids = new Set(newest.rows.map((row) => row.BT_ID));
  let older = [];
  if (newest.rows.length < newest.total) {
    const lastId = newest.rows.at(-1)?.BT_ID;
    const position = copy.findIndex((row) => row.BT_ID === lastId);
    if (position === -1) return null;
    const changedById = new Map(changed.map((row) => [row.BT_ID, row]));
    older = copy
      .slice(position + 1)
      .filter((row) => !ids.has(row.BT_ID))
      .map((row) => changedById.get(row.BT_ID) ?? row);
  }
  const rows = [...newest.rows, ...older];
  const unique = new Set(rows.map((row) => row.BT_ID)).size;
  return rows.length === newest.total && unique === newest.total ? rows : null;
}

/** _recordCount is the length of the whole list, repeated in every row. */
function countChanges(before, after) {
  const content = (row) => JSON.stringify({ ...row, _recordCount: null });
  const old = new Map(before.map((row) => [row.BT_ID, row]));
  const changes = { added: 0, changed: 0, removed: 0 };
  for (const row of after) {
    const previous = old.get(row.BT_ID);
    if (!previous) changes.added += 1;
    else if (previous !== row && content(previous) !== content(row)) changes.changed += 1;
    old.delete(row.BT_ID);
  }
  changes.removed = old.size;
  return changes;
}

const secondsSince = (start) => Math.round(performance.now() - start) / 1000;

/** Semicolons and a BOM, so that Excel opens it correctly with European settings. */
export function toCsv(rows) {
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  const cell = (value) => {
    if (value === null || value === undefined) return '';
    const text = typeof value === 'object' ? JSON.stringify(value) : String(value);
    return /[";\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  const lines = [columns, ...rows.map((row) => columns.map((column) => row[column]))];
  return `\uFEFF${lines.map((line) => line.map(cell).join(';')).join('\r\n')}\r\n`;
}
