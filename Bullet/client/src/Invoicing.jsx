import { useEffect, useMemo, useState } from 'react';
import { addEntry, addGroup, findByParty, getParties, removeEntry, removeGroup, updateGroup } from './api.js';
import { nameOf, showDate, showNumber } from './format.js';
import Groups, { toneOf } from './Groups.jsx';
import { KINDS } from './kinds.js';
import Details from './Details.jsx';
import { ErrorMessage, useTexts } from './language.jsx';
import Popover from './Popover.jsx';
import { recall, remember } from './remember.js';
import Switch from './Switch.jsx';
import { useGroups } from './useGroups.js';

const ROLES = [{ value: 'sender' }, { value: 'recipient' }];
const CHOICE_KEY = 'bullet-invoicing';
// `parties` holds the last company of each list and role: { 'import recipient': name }.
const DEFAULT_CHOICE = { kind: 'import', role: 'recipient', month: null, parties: {} };

function rememberedChoice() {
  try {
    const { kind, role, month, parties } = JSON.parse(recall(CHOICE_KEY)) ?? {};
    return {
      kind: KINDS.some(({ value }) => value === kind) ? kind : DEFAULT_CHOICE.kind,
      role: ROLES.some(({ value }) => value === role) ? role : DEFAULT_CHOICE.role,
      month: /^\d{4}-\d\d$/.test(month) ? month : null,
      parties: parties && typeof parties === 'object' ? parties : {},
    };
  } catch {
    return DEFAULT_CHOICE;
  }
}

/** Loads again when a `query` value changes. `data` is null until the answer to this very query is there. */
function useAnswer(ask, query, version, onSessionEnded) {
  const [answer, setAnswer] = useState({});
  const key = query && JSON.stringify(query);

  useEffect(() => {
    if (!key) return undefined;
    let active = true;
    ask(JSON.parse(key))
      .then((data) => active && setAnswer({ key, data }))
      .catch((err) => {
        if (!active) return;
        if (err.code === 'login_required') onSessionEnded(err.code);
        else setAnswer({ key, error: err.code });
      });
    return () => {
      active = false;
    };
  }, [key, version]);

  return key && answer.key === key ? { data: answer.data ?? null, error: answer.error } : { data: null };
}

export default function Invoicing({ shown, allSync, onSessionEnded }) {
  const t = useTexts();
  const texts = t.invoicing;
  const [choice, setChoice] = useState(rememberedChoice);
  const { kind, role, month } = choice;
  const party = choice.parties[`${kind} ${role}`]; // undefined until chosen

  // A newer copy of the list on the server. Kept while the answer is missing, as on a hidden page.
  const [version, setVersion] = useState(null);
  const syncedAt = allSync?.[kind]?.downloadedAt;
  useEffect(() => {
    if (syncedAt) setVersion(syncedAt);
  }, [syncedAt]);

  const list = useAnswer(getParties, { kind, role }, version, onSessionEnded);
  const ready = party !== undefined && month !== null;
  const selection = ready ? { kind, role, party, month } : null;
  const found = useAnswer(findByParty, selection, version, onSessionEnded);
  const { groups, taken, error: groupError, change } = useGroups(selection, shown, onSessionEnded);
  const [activeId, setActiveId] = useState(null);
  const [message, setMessage] = useState('');
  const [openId, setOpenId] = useState(null); // the declaration shown in full
  const active = groups?.find(({ id }) => id === activeId) ?? groups?.at(-1);
  const rows = useMemo(() => new Map((found.data?.rows ?? []).map((row) => [row.id, row])), [found.data]);
  const free = groups && [...rows.keys()].filter((id) => !taken[id] && !groups.some(({ entries }) => entries.includes(id))).length;

  const selectionKey = JSON.stringify(selection);
  useEffect(() => setMessage(''), [selectionKey]);

  /** What keeps a declaration out of the active group, or null. */
  function whyLocked(id) {
    const other = groups?.find((group) => group !== active && group.entries.includes(id));
    if (other) return t.groups.inOther(nameOf(rows.get(id)), other.number);
    if (!taken[id]) return null;
    const { number, party: name, month: when } = taken[id];
    return t.groups.inOtherSelection(nameOf(rows.get(id)), number, name || texts.noName, showMonth(when, t.locale));
  }

  function toggle(id) {
    const locked = whyLocked(id);
    setMessage(locked ?? (active ? '' : t.groups.addFirst));
    if (locked || !active) return;
    change(() => (active.entries.includes(id) ? removeEntry : addEntry)(active.id, id));
  }

  async function add() {
    setMessage('');
    const added = await change(() => addGroup(selection));
    if (added) setActiveId(added.id);
  }

  function choose(change) {
    const next = { ...choice, ...change };
    setChoice(next);
    remember(CHOICE_KEY, JSON.stringify(next));
  }
  const chooseParty = (name) => choose({ parties: { ...choice.parties, [`${kind} ${role}`]: name } });

  // Its most common spelling may have changed since it was chosen.
  const currentName = found.data?.party;
  useEffect(() => {
    if (currentName !== undefined && currentName !== party) chooseParty(currentName);
  }, [currentName]);

  const parties = list.data?.parties;
  const months = useMemo(() => {
    if (!parties) return null;
    const chosen = parties.find(({ name }) => name === party);
    const total = {};
    for (const one of chosen ? [chosen] : parties) {
      for (const [name, count] of Object.entries(one.months)) total[name] = (total[name] ?? 0) + count;
    }
    return total;
  }, [parties, party]);
  // The same years for every company, so the table keeps its size.
  const years = useMemo(
    () => [...new Set((parties ?? []).flatMap((one) => Object.keys(one.months).map((name) => name.slice(0, 4))))].sort().reverse(),
    [parties],
  );

  return (
    <div className="invoicing">
      {openId !== null && (
        <Details kind={kind} mode="real" id={openId} onClose={() => setOpenId(null)} onSessionEnded={onSessionEnded} />
      )}
      <section className="invoicing-choice" aria-label={texts.choices}>
        <div className="group">
          <Switch
            label={t.table.kindGroup}
            options={KINDS}
            names={t.table.kinds}
            shortNames={t.table.kindsShort}
            value={kind}
            onChange={(next) => choose({ kind: next })}
          />
          <Switch
            label={texts.roleGroup}
            options={ROLES}
            names={texts.roles}
            shortNames={texts.rolesShort}
            value={role}
            onChange={(next) => choose({ role: next })}
          />
        </div>
        <PartyChoice
          key={`${kind} ${role}`}
          parties={parties ?? []}
          value={party}
          placeholder={texts.chooseParty[role]}
          onChange={chooseParty}
        />
        {months && years.length > 0 && (
          <MonthChoice years={years} months={months} value={month} onChange={(next) => choose({ month: next })} />
        )}
        <ErrorMessage code={list.error ?? found.error ?? groupError} />
        {!list.error && !found.error && (
          <p className="hint" role="status">
            {!ready
              ? texts.choose
              : !found.data
                ? t.table.loading
                : found.data.rows.length === 0
                  ? texts.none
                  : t.table.total(found.data.rows.length, showNumber(found.data.rows.length))}
            {found.data?.rows.length > 0 && groups?.length > 0 && ` · ${t.groups.free(showNumber(free))}`}
          </p>
        )}
        {message && (
          <p className="hint warning" role="alert">
            {message}
          </p>
        )}
        {found.data?.rows.length > 0 && (
          <Entries
            key={selectionKey}
            rows={found.data.rows}
            groups={groups ?? []}
            active={active}
            whyLocked={whyLocked}
            onToggle={toggle}
            onOpen={setOpenId}
          />
        )}
      </section>
      {groups && found.data && (found.data.rows.length > 0 || groups.length > 0) && (
        <Groups
          key={`groups ${selectionKey}`}
          groups={groups}
          rows={rows}
          active={active}
          onPick={setActiveId}
          onOpen={setOpenId}
          onAdd={add}
          onUpdate={(id, values) => change(() => updateGroup(id, values))}
          onRemove={(id) => change(() => removeGroup(id))}
          onRemoveEntry={(id, entry) => change(() => removeEntry(id, entry))}
        />
      )}
    </div>
  );
}

function PartyChoice({ parties, value, placeholder, onChange }) {
  const { invoicing: texts } = useTexts();
  const [search, setSearch] = useState('');
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const matching = parties.filter(({ name }) => words.every((word) => name.toLowerCase().includes(word)));
  const show = (name) => name || texts.noName;

  return (
    <Popover
      className="party-choice"
      label={placeholder}
      button={{ title: value === undefined ? placeholder : show(value) }}
      icon={
        <>
          <span className="party-name">{value === undefined ? placeholder : show(value)}</span>
          <svg className="chevron" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 9l6 6 6-6" />
          </svg>
        </>
      }
    >
      {(close) => {
        const pick = (name) => {
          onChange(name);
          setSearch('');
          close();
        };
        return (
          <>
            <input
              type="search"
              aria-label={placeholder}
              placeholder={texts.searchParty}
              autoFocus
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== 'Enter' || matching.length === 0) return;
                event.preventDefault(); // or it would also press the button that gets the focus back
                pick(matching[0].name);
              }}
            />
            <div className="party-list">
              {matching.map(({ name, months }) => (
                <button key={name} type="button" className="quiet" aria-pressed={name === value} onClick={() => pick(name)}>
                  <span className="party-name">{show(name)}</span>
                  <span className="hint">{showNumber(Object.values(months).reduce((sum, count) => sum + count, 0))}</span>
                </button>
              ))}
              {matching.length === 0 && <p>{texts.noParty}</p>}
            </div>
          </>
        );
      }}
    </Popover>
  );
}

const showMonth = (month, locale, options = { month: 'long', year: 'numeric' }) =>
  new Intl.DateTimeFormat(locale, options).format(new Date(`${month}-15T12:00:00`));

const MONTHS = Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, '0'));

/** Years as rows and months as columns; each cell says how many declarations there are. */
function MonthChoice({ years, months, value, onChange }) {
  const { invoicing: texts, locale } = useTexts();

  return (
    <table className="months" aria-label={texts.months}>
      <thead>
        <tr>
          <td />
          {MONTHS.map((month) => (
            <th key={month} scope="col">
              {showMonth(`2026-${month}`, locale, { month: 'short' }).slice(0, 3)}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {years.map((year) => (
          <tr key={year}>
            <th scope="row">{year}</th>
            {MONTHS.map((month) => {
              const name = `${year}-${month}`;
              const count = months[name] ?? 0;
              const label = texts.monthCount(showMonth(name, locale), count);
              return (
                <td key={month}>
                  <button
                    type="button"
                    aria-pressed={name === value}
                    aria-label={label}
                    title={label}
                    disabled={count === 0 && name !== value}
                    onClick={() => onChange(name)}
                  >
                    {count || '·'}
                  </button>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The box puts a declaration in the active group or takes it out; the rest opens it. */
function Entries({ rows, groups, active, whyLocked, onToggle, onOpen }) {
  const { invoicing: texts, groups: groupTexts } = useTexts();
  return (
    <ul className="entries" aria-label={texts.choices}>
      {rows.map((row) => {
        const group = groups.find(({ entries }) => entries.includes(row.id));
        const locked = whyLocked(row.id);
        const mine = Boolean(group) && group === active;
        return (
          <li key={row.id} className={mine ? 'entry-mine' : locked ? 'entry-elsewhere' : undefined}>
            <span className={`entry-outcome outcome-${row.outcomeKey}`} title={row.outcome} />
            <button
              type="button"
              className={`entry-toggle ${locked ? 'entry-locked' : ''}`}
              aria-label={mine ? groupTexts.takeOut(nameOf(row)) : groupTexts.putIn(nameOf(row))}
              aria-pressed={mine}
              aria-disabled={Boolean(locked)}
              title={locked ?? (mine ? groupTexts.takeOut(nameOf(row)) : groupTexts.putIn(nameOf(row)))}
              onClick={() => onToggle(row.id)}
            >
              <span className={`entry-group ${group ? toneOf(group.number) : ''}`}>
                {group ? group.number : locked ? '×' : '+'}
              </span>
            </button>
            <button type="button" className="entry-open" onClick={() => onOpen(row.id)}>
              <span className="entry-texts">
                <span className="entry-line">
                  <strong>{nameOf(row)}</strong>
                  <span className="entry-amount">
                    {row.invoiceAmount !== null && `${showNumber(row.invoiceAmount)} ${row.currency}`}
                  </span>
                </span>
                <span className="entry-line hint">
                  <span className="party-name" title={row.name}>
                    {row.name}
                  </span>
                  <span className="entry-amount">
                    {row.id} · {showDate(row.acceptedOn)}
                  </span>
                </span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
