import { useEffect, useMemo, useState } from 'react';
import { addEntry, addGroup, findByParties, getParties, removeEntry, removeGroup, updateGroup } from './api.js';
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
const MAX_PARTIES = 30; // as on the server
// `parties` holds the last companies of each list and role: { 'import recipient': [name] }.
const DEFAULT_CHOICE = { kind: 'import', role: 'recipient', month: null, parties: {} };

function rememberedChoice() {
  try {
    const { kind, role, month, parties } = JSON.parse(recall(CHOICE_KEY)) ?? {};
    return {
      kind: KINDS.some(({ value }) => value === kind) ? kind : DEFAULT_CHOICE.kind,
      role: ROLES.some(({ value }) => value === role) ? role : DEFAULT_CHOICE.role,
      month: /^\d{4}-\d\d$/.test(month) ? month : null,
      // At first there was a single name for each.
      parties: Object.fromEntries(
        Object.entries(parties ?? {}).map(([key, names]) => [key, [names].flat().filter((name) => typeof name === 'string')]),
      ),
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
  const chosen = choice.parties[`${kind} ${role}`] ?? [];

  // A newer copy of the list on the server. Kept while the answer is missing, as on a hidden page.
  const [version, setVersion] = useState(null);
  const syncedAt = allSync?.[kind]?.downloadedAt;
  useEffect(() => {
    if (syncedAt) setVersion(syncedAt);
  }, [syncedAt]);

  const list = useAnswer(getParties, { kind, role }, version, onSessionEnded);
  const ready = chosen.length > 0 && month !== null;
  const selection = ready ? { kind, role, parties: chosen, month } : null;
  const found = useAnswer(findByParties, selection, version, onSessionEnded);
  const { groups, others, taken, error: groupError, change } = useGroups(selection, shown, onSessionEnded);
  const [activeId, setActiveId] = useState(null);
  const [message, setMessage] = useState('');
  const [openId, setOpenId] = useState(null); // the declaration shown in full
  const active = groups?.find(({ id }) => id === activeId) ?? groups?.at(-1);
  const rows = useMemo(() => new Map((found.data?.rows ?? []).map((row) => [row.id, row])), [found.data]);
  // The groups may also hold declarations of companies that are not chosen now.
  const groupedRows = useMemo(() => new Map([...others.map((row) => [row.id, row]), ...rows]), [others, rows]);
  const free = groups && [...rows.keys()].filter((id) => !taken[id] && !groups.some(({ entries }) => entries.includes(id))).length;

  const selectionKey = JSON.stringify(selection);
  useEffect(() => setMessage(''), [selectionKey]);

  /** What keeps a declaration out of the active group, or null. */
  function whyLocked(id) {
    const other = groups?.find((group) => group !== active && group.entries.includes(id));
    if (other) return t.groups.inOther(nameOf(rows.get(id)), other.number);
    return taken[id] ? t.groups.inOtherMonth(nameOf(rows.get(id)), showMonth(taken[id].month, t.locale)) : null;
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
  const chooseParties = (names) => choose({ parties: { ...choice.parties, [`${kind} ${role}`]: names } });

  // Their most common spellings may have changed since they were chosen.
  const currentNames = found.data?.parties;
  useEffect(() => {
    if (currentNames && currentNames.join('\n') !== chosen.join('\n')) chooseParties(currentNames);
  }, [currentNames]);

  const parties = list.data?.parties;
  const months = useMemo(() => {
    if (!parties) return null;
    const counted = parties.filter(({ name }) => chosen.includes(name));
    const total = {};
    for (const one of counted.length > 0 ? counted : parties) {
      for (const [name, count] of Object.entries(one.months)) total[name] = (total[name] ?? 0) + count;
    }
    return total;
  }, [parties, choice]);
  // The same years for every company, so the table keeps its size.
  const years = useMemo(
    () => [...new Set((parties ?? []).flatMap((one) => Object.keys(one.months).map((name) => name.slice(0, 4))))].sort().reverse(),
    [parties],
  );

  return (
    <div className="invoicing">
      {openId !== null && (
        <Details key={`${kind} ${openId}`} kind={kind} mode="real" id={openId} onClose={() => setOpenId(null)} onSessionEnded={onSessionEnded} />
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
          chosen={chosen}
          placeholder={texts.chooseParty[role]}
          summary={texts.parties[role]}
          onChange={chooseParties}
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
            role={chosen.length > 1 ? role : null}
          />
        )}
      </section>
      {groups && found.data && (found.data.rows.length > 0 || groups.length > 0) && (
        <Groups
          key={`groups ${selectionKey}`}
          groups={groups}
          rows={groupedRows}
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

/** Any number of companies, chosen from a list with a search. */
function PartyChoice({ parties, chosen, placeholder, summary, onChange }) {
  const { invoicing: texts } = useTexts();
  const names = chosen.map((name) => name || texts.noName);
  const shown = names.length === 0 ? placeholder : names.length === 1 ? names[0] : `${summary(names.length)}: ${names.join(', ')}`;

  return (
    <Popover
      className="party-choice"
      label={placeholder}
      button={{ title: names.length > 1 ? names.join('\n') : shown }}
      icon={
        <>
          <span className="party-name">{shown}</span>
          <svg className="chevron" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 9l6 6 6-6" />
          </svg>
        </>
      }
    >
      {() => <PartyList parties={parties} chosen={chosen} label={placeholder} onChange={onChange} />}
    </Popover>
  );
}

function PartyList({ parties, chosen, label, onChange }) {
  const { invoicing: texts } = useTexts();
  const [search, setSearch] = useState('');
  // The ones chosen when the list opened come first. They stay in place while it is open.
  const [first] = useState(chosen);
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const matching = [
    ...parties.filter(({ name }) => first.includes(name)),
    ...parties.filter(({ name }) => !first.includes(name)),
  ].filter(({ name }) => words.every((word) => name.toLowerCase().includes(word)));
  const full = chosen.length >= MAX_PARTIES;

  function toggle(name) {
    if (chosen.includes(name)) onChange(chosen.filter((other) => other !== name));
    else if (!full) onChange([...chosen, name]);
  }

  return (
    <>
      <input
        type="search"
        aria-label={label}
        placeholder={texts.searchParty}
        autoFocus
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== 'Enter' || words.length === 0 || matching.length === 0) return;
          toggle(matching[0].name);
          setSearch('');
        }}
      />
      <div className="party-list">
        {matching.map(({ name, months }) => (
          <label key={name}>
            <input
              type="checkbox"
              checked={chosen.includes(name)}
              disabled={full && !chosen.includes(name)}
              onChange={() => toggle(name)}
            />
            <span className="party-name" title={name}>
              {name || texts.noName}
            </span>
            <span className="hint">{showNumber(Object.values(months).reduce((sum, count) => sum + count, 0))}</span>
          </label>
        ))}
        {matching.length === 0 && <p>{texts.noParty}</p>}
      </div>
      {full && <p className="hint">{texts.maxParties(MAX_PARTIES)}</p>}
      {chosen.length > 0 && (
        <button type="button" className="quiet party-clear" onClick={() => onChange([])}>
          {texts.clearParties(chosen.length)}
        </button>
      )}
    </>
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

/** The box puts a declaration in the active group or takes it out; the rest opens it. `role`: also names that company. */
function Entries({ role, rows, groups, active, whyLocked, onToggle, onOpen }) {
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
                {role && (
                  <span className="entry-line hint">
                    <span className="party-name" title={row[role]}>
                      {row[role] || texts.noName}
                    </span>
                  </span>
                )}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
