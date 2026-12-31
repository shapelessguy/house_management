import { createContext, Fragment, useContext, useId, useState } from 'react';
import {
  calculateItem,
  calculateValues,
  fillPage,
  findLists,
  FOOT_LISTS,
  hasPage,
} from './declarationForm.js';
import { useTexts } from './language.jsx';

export const PAGES = ['head', 'security', 'values', 'items', 'foot'];

/** One page of a declaration, laid out as in App2Do. It only shows: nothing here can be changed. */
export default function DeclarationForm({ page, kind, declaration, layout }) {
  const { form: texts } = useTexts();
  const [position, setPosition] = useState(0);
  const { pages } = layout;
  const items = [...(declaration.tblArticoli ?? [])].sort((a, b) => a.BA_S32A - b.BA_S32A);
  const amounts = calculateValues(declaration);
  const values = { ...declaration, ...(kind === 'import' && amounts) };
  const head = { ...declaration, C22_EURO: amounts.BT_VALORE || undefined };

  const filled = Object.fromEntries(
    ['head', 'security', 'values', 'foot']
      .filter((name) => hasPage(name, kind, declaration))
      .map((name) => [name, fillPage(pages[name], { head, values }[name] ?? declaration, declaration, kind)]),
  );
  const lists = findLists(declaration);

  if (page === 'items') {
    const item = items[position];
    if (!item) return <p>{texts.noItems}</p>;
    const parts = fillPage(pages.item, { ...item, ...calculateItem(item, declaration) }, declaration, kind);
    return (
      <>
        {items.length > 1 && (
          <div className="form-items">
            <button type="button" className="quiet" aria-label={texts.previousItem} title={texts.previousItem} disabled={position === 0} onClick={() => setPosition(position - 1)}>
              ‹
            </button>
            <select aria-label={texts.item} value={position} onChange={(event) => setPosition(Number(event.target.value))}>
              {items.map((other, at) => (
                <option key={other.BA_ID ?? at} value={at}>
                  {[`${texts.item} ${at + 1} / ${items.length}`, other.BA_S33A].filter(Boolean).join(' · ')}
                </option>
              ))}
            </select>
            <button type="button" className="quiet" aria-label={texts.nextItem} title={texts.nextItem} disabled={position === items.length - 1} onClick={() => setPosition(position + 1)}>
              ›
            </button>
          </div>
        )}
        <Parts key={position} parts={parts} />
        <Lists lists={findLists(item)} />
      </>
    );
  }

  const isFoot = ({ name }) => FOOT_LISTS.includes(name);
  return (
    <>
      <Parts parts={filled[page]} />
      {page === 'values' && <p className="form-warning form-computed">{texts.computed}</p>}
      {page === 'foot' && <Lists lists={lists.filter(isFoot)} />}
      {page === 'head' && <Lists lists={lists.filter((list) => !isFoot(list))} />}
    </>
  );
}

const Choices = createContext(null);
const listId = (name) => `form-list-${name}`;

function Parts({ parts }) {
  const name = useId();
  // The second companies that are chosen instead of the first, such as "tbl_C2_ALTRO".
  const [others, setOthers] = useState([]);
  const isChosen = (tab) => (tab.endsWith('_ALTRO') ? others.includes(tab) : !others.includes(`${tab}_ALTRO`));
  const choose = (tab) => {
    const other = `${tab.replace(/_ALTRO$/, '')}_ALTRO`;
    setOthers([...others.filter((chosen) => chosen !== other), ...(tab === other ? [other] : [])]);
  };
  return (
    <Choices.Provider value={{ name, isChosen, choose }}>
      <div className="form-page">
        <All parts={parts} />
      </div>
    </Choices.Provider>
  );
}

const All = ({ parts }) => parts.map((part, at) => <Part key={at} part={part} />);

/**
 * A single row with all its widths given keeps to them, so that the rows of the three companies line
 * up. Empty cells at its end, where App2Do has buttons, leave their room to the one before.
 */
function fixWidths(rows) {
  const [{ cells }] = rows;
  const total = cells.reduce((sum, { width }) => sum + (width ?? Infinity), 0);
  if (rows.length > 1 || cells.length < 3 || total > 100) return null;
  const last = cells.findLastIndex(({ parts }) => parts.length > 0);
  const before = cells.slice(0, last);
  const width = 100 - before.reduce((sum, cell) => sum + cell.width, 0);
  return [{ cells: [...before, { ...cells[last], width }] }];
}

function Part({ part }) {
  const { isChosen } = useContext(Choices);
  if (part.list) return <ListButton {...part} />;
  if (part.label) {
    if (/^[-/=×]$/.test(part.label)) return <span className="form-sign">{part.label}</span>;
    // "P.I./C.F." may go on after its slash.
    const pieces = part.label.split(/(?<=\/)/);
    return (
      <span className="form-label">
        {pieces.map((piece, at) => (
          <Fragment key={at}>
            {at > 0 && <wbr />}
            {piece}
          </Fragment>
        ))}{' '}
      </span>
    );
  }
  if (part.field) return <Value {...part} />;
  if (part.frame !== undefined) {
    return (
      <fieldset>
        {part.frame && <legend>{part.frame}</legend>}
        <All parts={part.parts} />
      </fieldset>
    );
  }
  if (part.choice && !isChosen(part.choice)) return null;
  // Labels before values, and no widths given: the values get most of the room.
  const isList = part.rows.every(
    ({ cells }) => cells.length === 2 && cells[0].parts.every(({ label }) => label) && !cells.some(({ width, span }) => width || span),
  );
  const fixed = fixWidths(part.rows);
  return (
    <table role="presentation" className={(isList && 'form-pairs') || (fixed && 'form-fixed') || undefined}>
      <tbody>
        {(fixed ?? part.rows).map(({ cells }, at) => (
          <tr key={at}>
            {cells.map((cell, index) => (
              <Cell key={index} {...cell} />
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Cell({ parts, span, down, width, boxed, top, align, tab, company }) {
  const { name, isChosen, choose } = useContext(Choices);
  const classes = [boxed && 'form-boxed', top && 'form-top', tab && 'form-tab'].filter(Boolean).join(' ');
  const inside = <All parts={parts} />;
  return (
    <td className={classes || undefined} colSpan={span} rowSpan={down} style={{ width: width && `${width}%`, textAlign: align }}>
      {tab ? (
        <label title={company.title}>
          <input type="radio" name={name + tab.replace(/_ALTRO$/, '')} checked={isChosen(tab)} onChange={() => choose(tab)} />
          <span>
            {inside}
            {!isChosen(tab) && `: ${company.title}`}
          </span>
        </label>
      ) : (
        inside
      )}
    </td>
  );
}

/**
 * A field as the control it is in App2Do, so that the same form can serve to fill in a declaration.
 * For now all of them are locked, and a combobox only knows the value it has.
 */
export function Value({ field, value, check, combo, number, lines, width, chars }) {
  if (check) return <input type="checkbox" className="form-check" checked={value} disabled aria-label={field} />;
  const classes = ['form-value', number !== undefined && 'form-number', lines && 'form-lines', !width && chars && 'form-sized'];
  const room = chars && `${Math.min(chars, 20) * 0.45 + 1}rem`;
  const control = {
    className: classes.filter(Boolean).join(' '),
    // A date is never cut.
    style: { width: width ? `${width}%` : room, minWidth: chars === 10 ? room : undefined },
    title: value || undefined,
    'aria-label': field,
    value,
  };
  if (combo) {
    return (
      <select {...control} disabled>
        <option value={value}>{value}</option>
      </select>
    );
  }
  if (lines) return <textarea {...control} rows={Math.max(lines, value.split('\n').length)} readOnly />;
  return <input type="text" {...control} readOnly />;
}

/** App2Do's button for a list, with its light on when the list holds something. It leads to our list. */
const ListButton = ({ list, label, count }) => (
  <button
    type="button"
    className="form-button"
    disabled={count === 0}
    onClick={() => document.getElementById(listId(list))?.scrollIntoView({ behavior: 'smooth' })}
  >
    {label} <span className={count > 0 ? 'form-light on' : 'form-light'}>{count || ''}</span>
  </button>
);

const Lists = ({ lists }) =>
  lists.map(({ name, title, columns, rows }) => (
    <section key={name} id={listId(name)} className="form-list">
      <h3>
        {title} ({rows.length})
      </h3>
      <div className="form-list-scroll">
        <table>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column.name} scope="col">
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, at) => (
              <tr key={at}>
                {columns.map((column) => (
                  <td key={column.name}>{String(row[column.name] ?? '')}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  ));
