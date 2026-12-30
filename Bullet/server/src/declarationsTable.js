import { readdir, readFile } from 'node:fs/promises';
import path from 'node:path';

const FILE_NAME = /^(import|export)-declarations_(virtual|real)_(\d{4}-\d\d-\d\d)T(\d\d)-(\d\d)-(\d\d)\.json$/;

// App2Do's status codes and its names for them.
const STATUSES = {
  D: 'Bozza',
  E: 'Scaricato',
  U: 'Attesa invio',
  S: 'Controllo form.',
  V: 'Controllo sost.',
  T: 'Accettata',
  C: 'Bloccata',
  X: 'Errore formale',
  Y: 'Errore sost.',
  Z: 'Ann. dogana',
  A: 'Ann. pratica',
};

// What a row's colour stands for. The page has one colour for each of these keys.
const OUTCOMES = {
  draft: 'Bozza',
  waiting: 'Attesa invio',
  sent: 'Controllo form.',
  verified: 'Controllo sost.',
  blocked: 'Bloccata',
  cancelled: 'Annullata',
  accepted: 'Accettata',
  awaitingRelease: 'In attesa di svincolo',
  released: 'Svincolata',
  notReleasable: 'Non svincolabile',
  corrected: 'Rettificata',
  amendment: 'Rettifica',
  cancellation: 'Annullamento',
  amendedAtCustoms: 'Rettificata in dogana',
  cancelledAtCustoms: 'Annullata in dogana',
  other: 'Altro',
};
const OUTCOME_BY_STATUS = {
  D: 'draft',
  P: 'waiting',
  U: 'waiting',
  S: 'sent',
  V: 'verified',
  C: 'blocked',
  Z: 'cancelled',
  A: 'cancelled',
  T: 'accepted',
};

/** Same rules, in the same order, as "rowattr" in App2Do's BolletteRiepilogo.js: later ones win. */
function getOutcome(source) {
  const status = text(source._STATO_BOLLETTA);
  let outcome = OUTCOME_BY_STATUS[status] ?? 'other';
  if (status === 'T') {
    const release = text(source._Svincolo);
    if (release.includes('IN ATTESA DI ESITO')) outcome = 'awaitingRelease';
    if (release.includes('SVINCOLATA') || release.includes('SVINCOLATI')) outcome = 'released';
    if (release.includes('NON SVINCOLABILE') || text(source.FF_NOMEFILE).includes('5-')) {
      outcome = 'notReleasable';
    }
  }
  if (number(source.BT_FLG_RETTIFICA) === 1) outcome = 'corrected';
  if (text(source.BT_TIPO_OPERAZIONE) === 'R') outcome = 'amendment';
  if (text(source.BT_TIPO_OPERAZIONE) === 'A') outcome = 'cancellation';
  if (number(source.RettificataDogana) === 1) outcome = 'amendedAtCustoms';
  if (number(source.AnnullataDogana) === 1) outcome = 'cancelledAtCustoms';
  return outcome;
}

const text = (value) => String(value ?? '').trim();
const number = (value) => (text(value) === '' || Number.isNaN(Number(value)) ? null : Number(value));
const date = (value) => /^\d{4}-\d\d-\d\d/.exec(text(value))?.[0] ?? '';

// Our name for each column: [App2Do's name, how to read it]. Without a name it gets the whole row.
const COLUMNS = {
  id: ['BT_ID', number],
  status: ['_STATO_BOLLETTA', (value) => STATUSES[text(value)] ?? text(value)],
  outcome: [null, (source) => OUTCOMES[getOutcome(source)]],
  acceptedOn: ['BT_DAACC', date],
  mrn: ['BE_CODMRN', text],
  dossier: ['BT_X5', text],
  name: ['BT_TAG_NAME', text],
  sender: ['BT_C2A', text],
  recipient: ['BT_C8A', text],
  originCountry: ['BT_C15A', text],
  destinationCountry: ['BT_C17A', text],
  procedure: ['BT_REGIMATT', text],
  items: ['BT_C5', number],
  packages: ['BT_C6', number],
  grossMass: ['BT_MASSAL', number],
  currency: ['BT_C22A', text],
  invoiceAmount: ['BT_C22B', number],
  tariffCodes: ['strVociDoganaliConcat', text],
  containers: ['strContenitoriConcat', text],
  updatedOn: ['BT_DT_AGG', date],
};
export const COLUMN_NAMES = Object.keys(COLUMNS);

/** The chosen list has not been downloaded yet. */
export class NoDownloadError extends Error {}

/** The newest downloaded file of a list, { name, downloadedAt }, or undefined. */
export async function findNewestDownload(directory, kind, mode) {
  const names = await readdir(directory).catch((err) => {
    if (err.code === 'ENOENT') return [];
    throw err;
  });
  return names
    .map((name) => FILE_NAME.exec(name))
    .filter((match) => match?.[1] === kind && match[2] === mode)
    .map(([name, , , day, h, m, s]) => ({ name, downloadedAt: `${day}T${h}:${m}:${s}Z` }))
    .sort((a, b) => b.downloadedAt.localeCompare(a.downloadedAt))[0];
}

/** Searches the newest downloaded file of each list. Never contacts App2Do. */
export function createDeclarationsTable({ directory }) {
  const cache = {}; // 'import real' -> its newest file

  async function loadNewest(wantedKind, wantedMode) {
    const list = `${wantedKind} ${wantedMode}`;
    const newest = await findNewestDownload(directory, wantedKind, wantedMode);
    if (!newest) throw new NoDownloadError(`No downloaded ${list} declarations`);
    if (cache[list]?.name !== newest.name) {
      const loading = readFile(path.join(directory, newest.name), 'utf8').then((json) =>
        JSON.parse(json).map(toEntry),
      );
      const file = { ...newest, entries: loading, outcomes: loading.then(countOutcomes) };
      cache[list] = file;
      file.outcomes.catch(() => {}); // reported through `entries`
      // A failed read must not stay cached.
      loading.catch(() => {
        if (cache[list] === file) delete cache[list];
      });
    }
    return cache[list];
  }

  /**
   * `search`: every word must appear somewhere in the row.
   * `filters`: the same, but within one column: { sender: 'acme' }.
   */
  return async function findDeclarations({
    kind = 'import',
    mode = 'real',
    search = '',
    filters = {},
    sort = 'id',
    direction = 'desc',
    page = 1,
    pageSize = 100,
  }) {
    const file = await loadNewest(kind, mode);
    const { downloadedAt } = file;
    const [entries, outcomes] = await Promise.all([file.entries, file.outcomes]);
    const words = toWords(search);
    const columnWords = Object.entries(filters).flatMap(([name, value]) =>
      toWords(value).map((word) => [name, word]),
    );
    const matching = entries.filter(
      (entry) =>
        words.every((word) => entry.searchText.includes(word)) &&
        columnWords.every(([name, word]) => entry.columnTexts[name].includes(word)),
    );
    matching.sort((a, b) => compare(a.row[sort], b.row[sort], direction) || b.row.id - a.row.id);
    const start = (page - 1) * pageSize;
    return {
      kind,
      mode,
      downloadedAt,
      total: entries.length,
      outcomes,
      matching: matching.length,
      page,
      pageSize,
      rows: matching.slice(start, start + pageSize).map((entry) => entry.row),
    };
  };
}

/** For the legend: the outcomes present in the file, most common first. */
function countOutcomes(entries) {
  const counts = new Map();
  for (const { row } of entries) counts.set(row.outcomeKey, (counts.get(row.outcomeKey) ?? 0) + 1);
  return [...counts]
    .map(([key, count]) => ({ key, label: OUTCOMES[key], count }))
    .sort((a, b) => b.count - a.count);
}

// One shared formatter: value.toLocaleString() is about 30 times slower.
const italianNumber = new Intl.NumberFormat('it-IT', { useGrouping: 'always' });
const toWords = (value) => value.toLowerCase().split(/\s+/).filter(Boolean);

function toEntry(source) {
  const row = { outcomeKey: getOutcome(source) };
  const columnTexts = {};
  for (const [name, [sourceName, read]] of Object.entries(COLUMNS)) {
    const value = read(sourceName ? source[sourceName] : source);
    row[name] = value;
    const searchable = value === null ? [] : [String(value)];
    // Also as the page shows them: 30/12/2026 and 1.234,5
    if (value && read === date) searchable.push(value.split('-').reverse().join('/'));
    if (value !== null && read === number) {
      searchable.push(italianNumber.format(value));
    }
    columnTexts[name] = searchable.join('\n').toLowerCase();
  }
  return { row, columnTexts, searchText: Object.values(columnTexts).join('\n') };
}

const collator = new Intl.Collator('it', { numeric: true });

/** Empty values always come last. */
function compare(a, b, direction) {
  const emptyA = a === null || a === '';
  const emptyB = b === null || b === '';
  if (emptyA || emptyB) return emptyA - emptyB;
  const order = typeof a === 'number' ? a - b : collator.compare(a, b);
  return direction === 'desc' ? -order : order;
}
