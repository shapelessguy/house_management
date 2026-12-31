import { useEffect, useRef, useState } from 'react';
import { nameOf, showCents, showNumber } from './format.js';
import { useTexts } from './language.jsx';
import { countUnits, readPrice, UNITS, writePrice } from './price.js';

const SAVE_DELAY_MS = 800;
const COPIED_MS = 3000;
const COPY_ICON = 'M9 9h11v11H9zM5 15H4V4h11v1';
const DONE_ICON = 'M5 12.5l4.5 4.5L19 7.5';
const TONES = 6;
export const toneOf = (number) => `tone-${(number - 1) % TONES}`;

/** `rows` are the declarations of the selection by id. */
function sumUp(group, rows) {
  const found = group.entries.filter((id) => rows.has(id));
  const counts = found.map((id) => countUnits(rows.get(id), group.unit));
  const quantity = counts.reduce((sum, count) => sum + count, 0);
  return {
    quantity,
    cents: quantity * (group.priceCents ?? 0),
    uncounted: counts.filter((count) => count === 0).length,
    missing: group.entries.length - found.length,
  };
}

export default function Groups({ groups, rows, active, onPick, onOpen, onAdd, onUpdate, onRemove, onRemoveEntry }) {
  const { groups: texts } = useTexts();
  const dialog = useRef(null);
  const [removing, setRemoving] = useState(null);
  const sums = groups.map((group) => sumUp(group, rows));

  function askToRemove(group) {
    if (group.entries.length === 0) return onRemove(group.id);
    setRemoving(group);
    dialog.current.showModal();
  }

  return (
    <section className="groups" aria-label={texts.title}>
      <div className="group-cards">
        {groups.length === 0 && <p className="hint">{texts.empty}</p>}
        {groups.map((group, i) => (
          <GroupCard
            key={group.id}
            group={group}
            sum={sums[i]}
            rows={rows}
            active={group === active}
            onPick={() => onPick(group.id)}
            onOpen={onOpen}
            onUpdate={(values) => onUpdate(group.id, values)}
            onRemove={() => askToRemove(group)}
            onRemoveEntry={(entry) => onRemoveEntry(group.id, entry)}
          />
        ))}
        <button type="button" className="quiet" onClick={onAdd}>
          + {texts.add}
        </button>
      </div>
      {groups.length > 0 && (
        <div className="groups-total">
          <span>{texts.total}</span>
          <strong>{showCents(sums.reduce((total, { cents }) => total + cents, 0))}</strong>
        </div>
      )}

      <dialog ref={dialog} aria-labelledby="remove-group-title">
        <h2 id="remove-group-title">{texts.removeTitle(removing?.number)}</h2>
        <p>{texts.removeText}</p>
        <form method="dialog" className="group">
          <button autoFocus>{texts.cancel}</button>
          <button type="submit" className="danger" onClick={() => onRemove(removing.id)}>
            {texts.removeConfirm}
          </button>
        </form>
      </dialog>
    </section>
  );
}

function GroupCard({ group, sum, rows, active, onPick, onOpen, onUpdate, onRemove, onRemoveEntry }) {
  const { groups: texts } = useTexts();
  const { number, priceCents, unit, entries } = group;

  return (
    <article className={`group-card ${active ? 'group-card-active' : ''}`} onClick={() => !active && onPick()}>
      <div className="group">
        <button type="button" className={`group-name ${toneOf(number)}`} aria-pressed={active} onClick={onPick}>
          {texts.name(number)}
        </button>
        <PriceInput label={texts.price(number)} value={priceCents} onSave={(next) => onUpdate({ priceCents: next })} />
        <span>€ {texts.per}</span>
        <select aria-label={texts.unit(number)} value={unit} onChange={(event) => onUpdate({ unit: event.target.value })}>
          {UNITS.map((name) => (
            <option key={name} value={name}>
              {texts.units[name](1)}
            </option>
          ))}
        </select>
        <CopyButton group={group} rows={rows} />
        <button
          type="button"
          className="quiet group-remove"
          aria-label={texts.remove(number)}
          title={texts.remove(number)}
          onClick={(event) => {
            event.stopPropagation();
            onRemove();
          }}
        >
          ×
        </button>
      </div>
      <div className="chips">
        {entries.map((id) => (
          <span key={id} className={`chip ${rows.has(id) ? toneOf(number) : 'chip-missing'}`}>
            <button
              type="button"
              title={rows.has(id) ? undefined : texts.gone}
              onClick={(event) => {
                event.stopPropagation(); // looking at one does not pick the group
                onOpen(id);
              }}
            >
              {rows.has(id) ? nameOf(rows.get(id)) : id}
            </button>
            <button
              type="button"
              aria-label={texts.takeOut(rows.has(id) ? nameOf(rows.get(id)) : id)}
              title={texts.takeOut(rows.has(id) ? nameOf(rows.get(id)) : id)}
              onClick={() => onRemoveEntry(id)}
            >
              ×
            </button>
          </span>
        ))}
        {entries.length === 0 && <span className="hint">{texts.pick}</span>}
      </div>
      <div className="group-sum">
        {priceCents === null ? (
          <span className="warning">{texts.noPrice}</span>
        ) : (
          <span>
            {showNumber(sum.quantity)} {texts.units[unit](sum.quantity)} × {showCents(priceCents)}
          </span>
        )}
        <strong>{showCents(sum.cents)}</strong>
      </div>
      {sum.uncounted > 0 && <p className="hint warning">{texts.uncounted[unit]?.(sum.uncounted)}</p>}
      {sum.missing > 0 && <p className="hint warning">{texts.missing(sum.missing)}</p>}
    </article>
  );
}

/** What is copied for a group: for now its MRNs. Declarations without one are left out. */
const textToCopy = (mrns) => mrns.join(';');

function CopyButton({ group, rows }) {
  const { groups: texts } = useTexts();
  const [result, setResult] = useState(null); // { ok, text }, for a moment after a click
  const timer = useRef(null);

  useEffect(() => () => clearTimeout(timer.current), []);

  async function copy(event) {
    event.stopPropagation(); // copying does not pick the group
    const mrns = group.entries.map((id) => rows.get(id)?.mrn).filter(Boolean);
    const without = group.entries.length - mrns.length;
    let next = { ok: false, text: texts.nothingToCopy };
    if (mrns.length > 0) {
      try {
        await navigator.clipboard.writeText(textToCopy(mrns));
        next = { ok: true, text: texts.copied(mrns.length, without) };
      } catch {
        next = { ok: false, text: texts.copyFailed };
      }
    }
    setResult(next);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setResult(null), COPIED_MS);
  }

  return (
    <>
      <span className={`copy-result hint ${result && !result.ok ? 'warning' : ''}`} role="status">
        {result?.text}
      </span>
      <button
        type="button"
        className="quiet icon-button group-copy"
        aria-label={texts.copy(group.number)}
        title={texts.copy(group.number)}
        onClick={copy}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d={result?.ok ? DONE_ICON : COPY_ICON} />
        </svg>
      </button>
    </>
  );
}

/** Saves shortly after typing, and at once when leaving the box or pressing Enter. */
function PriceInput({ label, value, onSave }) {
  const { groups: texts } = useTexts();
  const [draft, setDraft] = useState(null); // what is being typed
  const timer = useRef(null);
  const wrong = draft !== null && readPrice(draft) === undefined;

  useEffect(() => () => clearTimeout(timer.current), []);

  async function save(text) {
    clearTimeout(timer.current);
    const price = readPrice(text);
    if (price !== undefined && price !== value) await onSave(price);
    return price !== undefined;
  }

  async function finish() {
    if (draft === null) return;
    // Something newer may have been typed in the meantime.
    if (await save(draft)) setDraft((current) => (current === draft ? null : current));
  }

  return (
    <input
      className="price"
      inputMode="decimal"
      autoComplete="off"
      placeholder="0,00"
      aria-label={label}
      aria-invalid={wrong}
      title={wrong ? texts.wrongPrice : undefined}
      value={draft ?? writePrice(value)}
      onChange={(event) => {
        const text = event.target.value;
        setDraft(text);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => save(text), SAVE_DELAY_MS);
      }}
      onBlur={finish}
      onKeyDown={(event) => event.key === 'Enter' && finish()}
    />
  );
}
