import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { downloadDeclarations, findDeclarations } from './api.js';
import ColumnChoice from './ColumnChoice.jsx';
import { ErrorMessage, useTexts } from './language.jsx';
import { recall, remember } from './remember.js';
import Tooltip from './Tooltip.jsx';

const PAGE_SIZES = [100, 250, 500];
const SEARCH_DELAY_MS = 250;

// Icons: an arrow into a tray, and one out of it.
const KINDS = [
  { value: 'import', icon: 'M12 3v11M7 9.5l5 5 5-5M4 15v5h16v-5' },
  { value: 'export', icon: 'M12 15V4M7 8.5l5-5 5 5M4 15v5h16v-5' },
];
// Icons: a customs building, and a laboratory flask.
const MODES = [
  { value: 'real', icon: 'M3 9l9-6 9 6H3zM5 12v6M10 12v6M14 12v6M19 12v6M3 21h18' },
  { value: 'virtual', icon: 'M9 3h6M10 3v6l-6 10a1.5 1.5 0 0 0 1.3 2h13.4a1.5 1.5 0 0 0 1.3-2l-6-10V3M7 15h10' },
];

// Icon: two arrows in a circle.
const REFRESH_ICON = 'M20 11a8 8 0 0 0-14.5-3.5L4 9M4 4v5h5M4 13a8 8 0 0 0 14.5 3.5L20 15M20 20v-5h-5';

const STATE_ICONS = {
  ok: 'M5 12.5l4.5 4.5L19 7.5', // a tick
  bad: 'M12 5v8M12 18v.5', // an exclamation mark
  busy: REFRESH_ICON,
  info: 'M12 6v.5M12 11v7', // an i
};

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

// The browser remembers the hidden columns, so that one added later shows up by itself.
const HIDDEN_COLUMNS_KEY = 'bullet-hidden-columns';
const HIDDEN_BY_DEFAULT = ['status', 'outcome'];

function rememberedHiddenColumns() {
  const names = recall(HIDDEN_COLUMNS_KEY)?.split(',');
  if (!names) return HIDDEN_BY_DEFAULT;
  const known = COLUMNS.map(({ name }) => name).filter((name) => names.includes(name));
  return known.length < COLUMNS.length ? known : HIDDEN_BY_DEFAULT;
}

const DEFAULT_SORT = { sort: 'id', direction: 'desc' };

function describeChanges(changes, texts) {
  if (!changes) return texts.downloaded;
  const parts = ['added', 'changed', 'removed']
    .filter((what) => changes[what] > 0)
    .map((what) => texts[what](changes[what], showNumber(changes[what])));
  return parts.join(', ') || texts.noChanges;
}

const sameTerms = (a, b) =>
  Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((name) => a[name] === b[name]);

export default function DeclarationsTable({ allSync, onSessionEnded }) {
  const t = useTexts();
  const texts = t.table;
  // `search` covers every column; the other keys are column names.
  const [typed, setTyped] = useState({ search: '' });
  const [query, setQuery] = useState({
    kind: 'import',
    mode: 'real',
    terms: {},
    ...DEFAULT_SORT,
    page: 1,
    pageSize: PAGE_SIZES[0],
  });
  const [hidden, setHidden] = useState(rememberedHiddenColumns);
  const columns = COLUMNS.filter(({ name }) => !hidden.includes(name));
  const scroller = useRef(null);
  const header = useRef(null);
  const keepPlace = useRef(false); // the next answer is the same view with newer data
  const [widths, setWidths] = useState([]);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState('');
  const [update, setUpdate] = useState(null); // what the last one brought: { list, changes }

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
        if (err.code === 'login_required') onSessionEnded(err.code);
        else setError(err.code);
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

  // The headings are a table of their own, so that the scrollbar starts below them in every
  // browser. They copy the column widths of the rows.
  const hasTable = Boolean(result);
  useLayoutEffect(() => {
    if (!hasTable) return undefined;
    const table = scroller.current.querySelector('table');
    const measure = () => {
      if (!table.offsetWidth) return; // on a hidden tab, where nothing has a size
      setWidths(Array.from(table.tHead.rows[0].cells, (cell) => cell.getBoundingClientRect().width));
    };
    measure();
    const observer = new ResizeObserver(measure);
    for (const cell of table.tHead.rows[0].cells) observer.observe(cell);
    return () => observer.disconnect();
  }, [hasTable, hidden]);

  /** Keeps headings and rows together, also when tabbing to a search box further right. */
  function syncScroll(from, to) {
    to.scrollLeft = from.scrollLeft;
    from.scrollLeft = to.scrollLeft;
  }

  async function download() {
    const { kind, mode } = query;
    setDownloading(true);
    setDownloadError('');
    setUpdate(null);
    try {
      const { changes } = await downloadDeclarations(kind, mode);
      setUpdate({ list: `${kind} ${mode}`, changes });
      keepPlace.current = true;
      setQuery((current) => ({ ...current })); // shows the new copy, keeping search and page
    } catch (err) {
      if (err.code === 'login_required') onSessionEnded(err.code);
      else setDownloadError(err.code);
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

  function hideColumns(next) {
    setHidden(next);
    remember(HIDDEN_COLUMNS_KEY, next.join(','));
    // A column out of sight must not keep filtering or ordering the rows.
    setTyped((current) => Object.fromEntries(Object.entries(current).filter(([name]) => !next.includes(name))));
    if (next.includes(query.sort) && query.sort !== DEFAULT_SORT.sort) {
      setQuery((current) => ({ ...current, ...DEFAULT_SORT, page: 1 }));
    }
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
        {t.tabs.declarations}
      </h1>
      <div className="group table-tools">
        <Switch
          label={texts.kindGroup}
          options={KINDS}
          names={texts.kinds}
          shortNames={texts.kindsShort}
          value={query.kind}
          onChange={(kind) => showList({ kind })}
        />
        <Switch
          label={texts.modeGroup}
          options={MODES}
          names={texts.modes}
          shortNames={texts.modesShort}
          value={query.mode}
          onChange={(mode) => showList({ mode })}
        />
        <input
          type="search"
          aria-label={texts.searchAll}
          placeholder={`${texts.searchAll}…`}
          maxLength={200}
          value={typed.search}
          onChange={(event) => type('search', event.target.value)}
        />
        {Object.values(typed).some(Boolean) && (
          <button type="button" className="quiet" onClick={() => setTyped({ search: '' })}>
            {texts.clearSearch}
          </button>
        )}
        {result && (
          <>
            <span role="status">
              {Object.keys(query.terms).length > 0
                ? texts.matching(showNumber(result.matching), showNumber(result.total))
                : texts.total(result.total, showNumber(result.total))}
            </span>
            {query.mode === 'real' ? (
              <SyncState sync={sync} downloadedAt={result.downloadedAt} />
            ) : (
              <StateIcon
                kind="info"
                label={texts.virtualFrom[query.kind](showTime(result.downloadedAt))}
                detail={`${texts.virtualFrom[query.kind](showTime(result.downloadedAt))}. ${texts.virtualHint}.`}
              />
            )}
          </>
        )}
        <div className="group update">
          <span className="hint" role="status">
            {downloading
              ? t.updating
              : update?.list === `${query.kind} ${query.mode}` && describeChanges(update.changes, texts)}
          </span>
          <button
            type="button"
            className="quiet"
            aria-label={texts.update}
            title={texts.update}
            disabled={downloading}
            onClick={download}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true" className={downloading ? 'spinning' : undefined}>
              <path d={REFRESH_ICON} />
            </svg>
          </button>
        </div>
      </div>

      <ErrorMessage code={downloadError || error} />
      {!result && !error && <p>{texts.loading}</p>}

      {result && (
        <>
          <div className="table-frame">
            <div className="table-head" ref={header} onScroll={() => syncScroll(header.current, scroller.current)}>
              <table style={{ width: widths.reduce((sum, width) => sum + width, 0) }}>
                <colgroup>
                  {columns.map(({ name }, i) => (
                    <col key={name} style={{ width: widths[i] }} />
                  ))}
                </colgroup>
                <thead>
                  <tr>
                    {columns.map(({ name, label, show }) => {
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
                            aria-label={texts.searchColumn(label)}
                            placeholder={texts.search}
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
                    {columns.map(({ name, label }) => (
                      <th key={name} scope="col">
                        <div className="column-size">{label}</div>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.rows.map((row) => (
                    <tr key={row.id} className={`outcome-${row.outcomeKey}`}>
                      {columns.map(({ name, show, wide }) => {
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
              {result.rows.length === 0 && <p className="no-rows">{texts.noRows}</p>}
            </div>
          </div>
          <div className="table-footer">
            <ColumnChoice
              columns={COLUMNS}
              hidden={hidden}
              onShow={(name) => hideColumns(hidden.filter((other) => other !== name))}
              onHide={(name) => hideColumns([...hidden, name])}
              onReset={() => hideColumns(HIDDEN_BY_DEFAULT)}
            />
            <ul className="legend" aria-label={texts.legend}>
              {result.outcomes.map(({ key, label, count }) => (
                <li key={key}>
                  <span className={`swatch outcome-${key}`} aria-hidden="true" />
                  {label} ({showNumber(count)})
                </li>
              ))}
            </ul>
            <nav className="group pager" aria-label={texts.pages}>
              <button
                type="button"
                className="quiet"
                aria-label={texts.previousPage}
                title={texts.previousPage}
                disabled={query.page <= 1}
                onClick={() => goTo(query.page - 1)}
              >
                ‹
              </button>
              <span>{texts.page(result.page, pages)}</span>
              <button
                type="button"
                className="quiet"
                aria-label={texts.nextPage}
                title={texts.nextPage}
                disabled={query.page >= pages}
                onClick={() => goTo(query.page + 1)}
              >
                ›
              </button>
              <select
                aria-label={texts.rowsPerPage}
                value={query.pageSize}
                onChange={(event) =>
                  setQuery((current) => ({ ...current, pageSize: Number(event.target.value), page: 1 }))
                }
              >
                {PAGE_SIZES.map((size) => (
                  <option key={size} value={size}>
                    {texts.rows(size)}
                  </option>
                ))}
              </select>
            </nav>
          </div>
        </>
      )}
    </section>
  );
}

/** Says "in sync" only when the server has just confirmed it, for the copy on screen. */
function SyncState({ sync, downloadedAt }) {
  const t = useTexts();
  const texts = t.table;
  if (sync?.state === 'not_in_sync') {
    const why = texts.notInSync(
      texts.notInSyncReasons[sync.reason] ?? texts.notInSyncReasons.unknown,
      showTime(sync.checkedAt ?? downloadedAt),
    );
    return <StateIcon kind="bad" label={why} detail={why} />;
  }
  if (sync?.state === 'in_sync' && sync.downloadedAt === downloadedAt) {
    const time = new Date(sync.checkedAt).toLocaleTimeString('it-IT');
    return <StateIcon kind="ok" label={texts.inSync} detail={texts.inSyncDetail(time)} />;
  }
  const doing = sync?.state === 'updating' ? t.updating : t.checking;
  return <StateIcon kind="busy" label={doing} detail={doing} />;
}

/** `label` is for screen readers, which hear it when it changes; `detail` is the tooltip. */
function StateIcon({ kind, label, detail }) {
  return (
    <Tooltip text={detail}>
      <span className={`state-icon state-icon-${kind}`}>
        <svg viewBox="0 0 24 24" aria-hidden="true" className={kind === 'busy' ? 'spinning' : undefined}>
          <path d={STATE_ICONS[kind]} />
        </svg>
      </span>
      <span className="visually-hidden" role={kind === 'bad' ? 'alert' : 'status'}>
        {label}
      </span>
    </Tooltip>
  );
}

/** Joined buttons of which exactly one is chosen. */
function Switch({ label, options, names, shortNames, value, onChange }) {
  return (
    <div className="switch" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          title={names[option.value]}
          onClick={() => option.value !== value && onChange(option.value)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d={option.icon} />
          </svg>
          {shortNames[option.value]}
        </button>
      ))}
    </div>
  );
}
