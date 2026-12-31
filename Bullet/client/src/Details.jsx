import { useEffect, useRef, useState } from 'react';
import { getDeclaration } from './api.js';
import { COLUMNS, DETAILS, showValue } from './columns.js';
import { nameOf } from './format.js';
import { ErrorMessage, useTexts } from './language.jsx';

/** A window over the page with everything about one declaration. */
export default function Details({ kind, mode, id, onClose, onSessionEnded }) {
  const { details: texts, table } = useTexts();
  const dialog = useRef(null);
  const [found, setFound] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    dialog.current.showModal();
  }, []);

  useEffect(() => {
    let active = true;
    getDeclaration(id, { kind, mode })
      .then((data) => active && setFound(data))
      .catch((err) => {
        if (!active) return;
        if (err.code === 'login_required') onSessionEnded(err.code);
        else setError(err.code);
      });
    return () => {
      active = false;
    };
  }, [kind, mode, id]);

  const known = found
    ? [...COLUMNS, ...DETAILS].map((column) => [column.label, showValue(column, found.row)]).filter(([, value]) => value !== '')
    : [];
  const raw = found ? Object.entries(found.raw).sort(([a], [b]) => a.localeCompare(b)) : [];

  return (
    <dialog
      ref={dialog}
      className="details"
      aria-labelledby="details-title"
      onClose={onClose}
      // The rest of the dialog is covered by its content, so this is a click beside the window.
      onClick={(event) => event.target === dialog.current && dialog.current.close()}
    >
      <div className="details-content">
        <header>
          <h2 id="details-title">{found ? nameOf(found.row) : id}</h2>
          {found && <span className={`details-outcome outcome-${found.row.outcomeKey}`}>{found.row.outcome}</span>}
          <button type="button" className="quiet" aria-label={texts.close} title={texts.close} onClick={() => dialog.current.close()}>
            ×
          </button>
        </header>
        <div className="details-scroll" tabIndex={0} role="region" aria-labelledby="details-title">
          <ErrorMessage code={error} />
          {!found && !error && <p>{table.loading}</p>}
          <Fields fields={known} />
          {raw.length > 0 && (
            <details>
              <summary>{texts.raw(raw.length)}</summary>
              <Fields fields={raw} />
            </details>
          )}
        </div>
      </div>
    </dialog>
  );
}

const Fields = ({ fields }) => (
  <dl>
    {fields.map(([label, value]) => (
      <div key={label}>
        <dt>{label}</dt>
        <dd>{value}</dd>
      </div>
    ))}
  </dl>
);
