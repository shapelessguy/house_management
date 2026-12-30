import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { downloadDeclarations, findDeclarations } from './api.js';
import { useSync } from './useSync.js';

const NOT_IN_SYNC = {
  app2do_not_connected: 'press Connect at the top',
  app2do_rejected: 'App2Do refused the account in .env',
  app2do_otp_required: 'enter the App2Do code at the top',
  app2do_not_configured: 'no App2Do account in .env',
  app2do_unavailable: 'App2Do is not responding',
  app2do_no_access: 'the App2Do account may not open this list',
  network: 'cannot reach the Bullet server',
};

const CONNECTION_REASONS = ['app2do_not_connected', 'app2do_rejected', 'app2do_otp_required'];

const PAGE_SIZES = [100, 250, 500];
const SEARCH_DELAY_MS = 250;

// Icons: an arrow into a tray, and one out of it.
const KINDS = [
  { value: 'import', label: 'Import declarations', icon: 'M12 3v11M7 9.5l5 5 5-5M4 15v5h16v-5' },
  { value: 'export', label: 'Export declarations', icon: 'M12 15V4M7 8.5l5-5 5 5M4 15v5h16v-5' },
];
// Icons: a customs building, and a laboratory flask.
const MODES = [
  { value: 'real', label: 'Real declarations', icon: 'M3 9l9-6 9 6H3zM5 12v6M10 12v6M14 12v6M19 12v6M3 21h18' },
  { value: 'virtual', label: 'Virtual declarations', icon: 'M9 3h6M10 3v6l-6 10a1.5 1.5 0 0 0 1.3 2h13.4a1.5 1.5 0 0 0 1.3-2l-6-10V3M7 15h10' },
];

// Icon: two arrows in a circle.
const REFRESH_ICON = 'M20 11a8 8 0 0 0-14.5-3.5L4 9M4 4v5h5M4 13a8 8 0 0 0 14.5 3.5L20 15M20 20v-5h-5';

const showTime = (time) => new Date(time).toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' });
const showDate = (value) => value.split('-').reverse().join('/');
const italianNumber = new Intl.NumberFormat('it-IT', { useGrouping: 'always' });
const showNumber = (value) => italianNumber.format(value);

// Headings as in App2Do, so both lists are easy to compare.
const COLUMNS = [
  { name: 'id', label: 'Id pratica' },
  { name: 'status', label: 'Stato' },
  { name: 'outcome', label: 'Esito' },
  { name: 'acceptedOn', label: 'Data accettazione', show: showDate },
  { name: 'mrn', label: 'MRN' },
  { name: 'dossier', label: 'Dossier' },
  { name: 'name', label: 'Denominazione' },
  { name: 'sender', label: 'Speditore', wide: true },
  { name: 'recipient', label: 'Destinatario', wide: true },
  { name: 'originCountry', label: 'Paese sped.' },
  { name: 'destinationCountry', label: 'Paese dest.' },
  { name: 'procedure', label: 'Regime' },
  { name: 'items', label: 'Articoli', show: showNumber },
  { name: 'packages', label: 'Colli', show: showNumber },
  { name: 'grossMass', label: 'Massa lorda', show: showNumber },
  { name: 'currency', label: 'Valuta' },
  { name: 'invoiceAmount', label: 'Importo fattura', show: showNumber },
  { name: 'tariffCodes', label: 'Voci doganali', wide: true },
  { name: 'containers', label: 'Contenitori', wide: true },
  { name: 'updatedOn', label: 'Ultima modifica', show: showDate },
];

function describeChanges(changes) {
  if (!changes) return 'Downloaded';
  const parts = [
    [changes.added, 'new'],
    [changes.changed, 'changed'],
    [changes.removed, 'removed'],
  ].filter(([count]) => count > 0);
  return parts.map(([count, word]) => `${showNumber(count)} ${word}`).join(', ') || 'No changes';
}

const sameTerms = (a, b) =>
  Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((name) => a[name] === b[name]);

export default function DeclarationsTable({ onSessionEnded, onConnectionChange }) {
  // `search` covers every column; the other keys are column names.
  const [typed, setTyped] = useState({ search: '' });
  const [query, setQuery] = useState({
    kind: 'import',
    mode: 'real',
    terms: {},
    sort: 'id',
    direction: 'desc',
    page: 1,
    pageSize: PAGE_SIZES[0],
  });
  const scroller = useRef(null);
  const header = useRef(null);
  const keepPlace = useRef(false); // the next answer is the same view with newer data
  const allSync = useSync(onSessionEnded);
  const [widths, setWidths] = useState([]);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState('');
  const [changes, setChanges] = useState({}); // what the last update brought: { list, text }

  useEffect(() => {
    const timer = setTimeout(() => {
      const terms = Object.fromEntries(
        Object.entries(typed)
          .map(([name, value]) => [name, value.trim()])
          .filter(([, value]) => value),
      );
      setQuery((current) => (sameTerms(current.terms, terms) ? current : { ...current, terms, page: 1 }));
    }, SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [typed]);

  useEffect(() => {
    let active = true; // ignores answers that arrive after a newer search
    const { terms, ...options } = query;
    findDeclarations({ ...terms, ...options })
      .then((next) => {
        if (!active) return;
        setResult(next);
        setError('');
        if (scroller.current && !keepPlace.current) scroller.current.scrollTop = 0;
        keepPlace.current = false;
      })
      .catch((err) => {
        if (!active) return;
        if (err.code === 'login_required') onSessionEnded(err.message);
        else setError(err.message);
      });
    return () => {
      active = false;
    };
  }, [query]);

  // Only the real lists are kept in sync.
  const sync = query.mode === 'real' ? allSync?.[query.kind] : null;

  const syncedAt = sync?.downloadedAt;
  const shownAt = result?.downloadedAt;
  useEffect(() => {
    // Also after "not downloaded yet", when there is nothing shown.
    if (!syncedAt || (shownAt ? syncedAt <= shownAt : !error)) return;
    keepPlace.current = true;
    setQuery((current) => ({ ...current }));
  }, [syncedAt, shownAt, error]);

  // The server signs in by itself, so the top bar has to be told when that changes.
  const connection = CONNECTION_REASONS.includes(sync?.reason)
    ? sync.reason
    : sync?.state === 'in_sync' || sync?.state === 'updating'
      ? 'connected'
      : null;
  const lastConnection = useRef(null);
  useEffect(() => {
    if (!connection || connection === lastConnection.current) return;
    lastConnection.current = connection;
    onConnectionChange();
  }, [connection]);

  // The headings are a table of their own, so that the scrollbar starts below them in every
  // browser. They copy the column widths of the rows.
  const hasTable = Boolean(result);
  useLayoutEffect(() => {
    if (!hasTable) return undefined;
    const table = scroller.current.querySelector('table');
    const measure = () =>
      setWidths(Array.from(table.tHead.rows[0].cells, (cell) => cell.getBoundingClientRect().width));
    measure();
    const observer = new ResizeObserver(measure);
    for (const cell of table.tHead.rows[0].cells) observer.observe(cell);
    return () => observer.disconnect();
  }, [hasTable]);

  /** Keeps headings and rows together, also when tabbing to a search box further right. */
  function syncScroll(from, to) {
    to.scrollLeft = from.scrollLeft;
    from.scrollLeft = to.scrollLeft;
  }

  async function download() {
    const { kind, mode } = query;
    setDownloading(true);
    setDownloadError('');
    setChanges({});
    try {
      const update = await downloadDeclarations(kind, mode);
      setChanges({ list: `${kind} ${mode}`, text: describeChanges(update.changes) });
      keepPlace.current = true;
      setQuery((current) => ({ ...current })); // shows the new copy, keeping search and page
    } catch (err) {
      if (err.code === 'login_required') onSessionEnded(err.message);
      else setDownloadError(err.message);
    } finally {
      setDownloading(false);
    }
  }

  function showList(change) {
    keepPlace.current = false;
    setResult(null); // never show one list's rows under another's name
    setError('');
    setDownloadError('');
    setQuery((current) => ({ ...current, ...change, page: 1 }));
  }

  function sortBy(name) {
    setQuery((current) => ({
      ...current,
      sort: name,
      direction: current.sort === name && current.direction === 'asc' ? 'desc' : 'asc',
      page: 1,
    }));
  }

  const pages = result ? Math.max(1, Math.ceil(result.matching / result.pageSize)) : 1;
  const type = (name, value) => setTyped((current) => ({ ...current, [name]: value }));
  const goTo = (page) => setQuery((current) => ({ ...current, page }));

  return (
    <section className="declarations" aria-labelledby="declarations-title">
      <h1 id="declarations-title" className="visually-hidden">
        Declarations
      </h1>
      <div className="group table-tools">
        <IconChoice
          label="Import or export"
          options={KINDS}
          value={query.kind}
          onChange={(kind) => showList({ kind })}
        />
        <IconChoice
          label="Real or virtual"
          options={MODES}
          value={query.mode}
          onChange={(mode) => showList({ mode })}
        />
        <div className="group icon-choice">
          <button
            type="button"
            className="quiet"
            aria-label="Update this list from App2Do"
            title="Update this list from App2Do"
            disabled={downloading}
            onClick={download}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true" className={downloading ? 'spinning' : undefined}>
              <path d={REFRESH_ICON} />
            </svg>
          </button>
          <span className="hint" role="status">
            {downloading ? 'Updating…' : changes.list === `${query.kind} ${query.mode}` && changes.text}
          </span>
        </div>
        <input
          type="search"
          aria-label="Search all columns"
          placeholder="Search all columns…"
          maxLength={200}
          value={typed.search}
          onChange={(event) => type('search', event.target.value)}
        />
        {Object.values(typed).some(Boolean) && (
          <button type="button" className="quiet" onClick={() => setTyped({ search: '' })}>
            Clear search
          </button>
        )}
        {result && (
          <>
            <span role="status">
              {Object.keys(query.terms).length > 0
                ? `${showNumber(result.matching)} of ${showNumber(result.total)} match`
                : `${showNumber(result.total)} declarations`}
            </span>
            {query.mode === 'real' ? (
              <SyncState sync={sync} downloadedAt={result.downloadedAt} />
            ) : (
              <span className="hint" title="Changes made in App2Do since then appear after the next update">
                Virtual {result.kind}s from {showTime(result.downloadedAt)}
              </span>
            )}
            <nav className="group pager" aria-label="Pages">
              <button
                type="button"
                className="quiet"
                aria-label="Previous page"
                title="Previous page"
                disabled={query.page <= 1}
                onClick={() => goTo(query.page - 1)}
              >
                ‹
              </button>
              <span>
                Page {result.page} of {pages}
              </span>
              <button
                type="button"
                className="quiet"
                aria-label="Next page"
                title="Next page"
                disabled={query.page >= pages}
                onClick={() => goTo(query.page + 1)}
              >
                ›
              </button>
              <select
                aria-label="Rows per page"
                value={query.pageSize}
                onChange={(event) =>
                  setQuery((current) => ({ ...current, pageSize: Number(event.target.value), page: 1 }))
                }
              >
                {PAGE_SIZES.map((size) => (
                  <option key={size} value={size}>
                    {size} rows
                  </option>
                ))}
              </select>
            </nav>
          </>
        )}
      </div>

      {(downloadError || error) && (
        <p className="error" role="alert">
          {downloadError || error}
        </p>
      )}
      {!result && !error && <p>Loading…</p>}

      {result && (
        <>
          <ul className="legend" aria-label="Row colours">
            {result.outcomes.map(({ key, label, count }) => (
              <li key={key}>
                <span className={`swatch outcome-${key}`} aria-hidden="true" />
                {label} ({showNumber(count)})
              </li>
            ))}
          </ul>
          <div className="table-frame">
            <div className="table-head" ref={header} onScroll={() => syncScroll(header.current, scroller.current)}>
              <table style={{ width: widths.reduce((sum, width) => sum + width, 0) }}>
                <colgroup>
                  {COLUMNS.map(({ name }, i) => (
                    <col key={name} style={{ width: widths[i] }} />
                  ))}
                </colgroup>
                <thead>
                  <tr>
                    {COLUMNS.map(({ name, label, show }) => {
                      const sorted = query.sort === name;
                      const ascending = query.direction === 'asc';
                      return (
                        <th
                          key={name}
                          scope="col"
                          className={show === showNumber ? 'number' : undefined}
                          aria-sort={sorted ? (ascending ? 'ascending' : 'descending') : undefined}
                        >
                          <button type="button" onClick={() => sortBy(name)}>
                            {label}
                            {sorted && <span aria-hidden="true">{ascending ? ' ▲' : ' ▼'}</span>}
                          </button>
                          <input
                            type="search"
                            aria-label={`Search ${label}`}
                            placeholder="Search…"
                            maxLength={200}
                            value={typed[name] ?? ''}
                            onChange={(event) => type(name, event.target.value)}
                          />
                        </th>
                      );
                    })}
                  </tr>
                </thead>
              </table>
            </div>
            <div
              className="table-scroll"
              ref={scroller}
              tabIndex={0}
              role="region"
              aria-labelledby="declarations-title"
              onScroll={() => syncScroll(scroller.current, header.current)}
            >
              <table>
                {/* Not visible: names the columns for screen readers and keeps them wide enough. */}
                <thead>
                  <tr>
                    {COLUMNS.map(({ name, label }) => (
                      <th key={name} scope="col">
                        <div className="column-size">{label}</div>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.rows.map((row) => (
                    <tr key={row.id} className={`outcome-${row.outcomeKey}`}>
                      {COLUMNS.map(({ name, show, wide }) => {
                        const value = row[name];
                        const shown = value === null || value === '' ? '' : show ? show(value) : value;
                        return (
                          <td
                            key={name}
                            className={show === showNumber ? 'number' : wide ? 'wide' : undefined}
                            title={wide ? shown : undefined}
                          >
                            {shown}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              {result.rows.length === 0 && <p className="no-rows">No declarations match this search.</p>}
            </div>
          </div>
        </>
      )}
    </section>
  );
}

/** Says "in sync" only when the server has just confirmed it, for the copy on screen. */
function SyncState({ sync, downloadedAt }) {
  if (sync?.state === 'not_in_sync') {
    return (
      <span className="state state-real" role="alert">
        Not in sync: {NOT_IN_SYNC[sync.reason] ?? 'something went wrong'} (data from{' '}
        {showTime(sync.checkedAt ?? downloadedAt)})
      </span>
    );
  }
  const current = sync?.state === 'in_sync' && sync.downloadedAt === downloadedAt;
  return (
    <span className="group">
      <span className={`state ${current ? 'state-on' : ''}`} role="status">
        {current ? 'In sync' : sync?.state === 'updating' ? 'Updating…' : 'Checking…'}
      </span>
      {current && <span className="hint">Checked {new Date(sync.checkedAt).toLocaleTimeString('it-IT')}</span>}
    </span>
  );
}

function IconChoice({ label, options, value, onChange }) {
  return (
    <div className="group icon-choice" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className={option.value === value ? undefined : 'quiet'}
          aria-pressed={option.value === value}
          aria-label={option.label}
          title={option.label}
          onClick={() => option.value !== value && onChange(option.value)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d={option.icon} />
          </svg>
        </button>
      ))}
    </div>
  );
}
