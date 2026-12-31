import { useEffect, useRef, useState } from 'react';
import { getDeclaration, getFormLayout, readDeclaration } from './api.js';
import { hasPage, showValue } from './declarationForm.js';
import DeclarationForm, { PAGES, Value } from './DeclarationForm.jsx';
import { nameOf } from './format.js';
import { ErrorMessage, useTexts } from './language.jsx';
import Tabs from './Tabs.jsx';

/**
 * A window over the page with one declaration: the pages of App2Do's form, read from App2Do now.
 */
export default function Details({ kind, mode, id, onClose, onSessionEnded }) {
  const { details: texts, form: formTexts } = useTexts();
  const dialog = useRef(null);
  const [found, setFound] = useState(null);
  const [form, setForm] = useState(null); // { declaration, layout }
  const [formError, setFormError] = useState('');
  const [page, setPage] = useState('head');

  useEffect(() => {
    dialog.current.showModal();
  }, []);

  useEffect(() => {
    let active = true;
    getDeclaration(id, { kind, mode })
      .then((data) => active && setFound(data))
      // Without it only the title is missing; the form below has its own message.
      .catch((err) => active && err.code === 'login_required' && onSessionEnded(err.code));
    Promise.all([readDeclaration(id, { kind, mode }), getFormLayout()])
      .then(([declaration, layout]) => active && setForm({ declaration, layout }))
      .catch((err) => active && err.code !== 'login_required' && setFormError(err.code));
    return () => {
      active = false;
    };
  }, [kind, mode, id]);

  // The browser reports a closed dialog a moment later, and by then the list may be another one.
  const close = () => {
    dialog.current.close();
    onClose();
  };

  return (
    <dialog
      ref={dialog}
      className="details"
      aria-labelledby="details-title"
      onClose={onClose}
      // The rest of the dialog is covered by its content, so this is a click beside the window.
      onClick={(event) => event.target === dialog.current && close()}
    >
      <div className="details-content">
        <header>
          <h2 id="details-title">{found ? nameOf(found.row) : id}</h2>
          {found && <span className={`details-outcome outcome-${found.row.outcomeKey}`}>{found.row.outcome}</span>}
          <button type="button" className="quiet" aria-label={texts.close} title={texts.close} onClick={close}>
            ×
          </button>
        </header>
        <Tabs
          label={formTexts.pagesLabel}
          // Only the pages this declaration uses, such as Valori for imports.
          tabs={PAGES.filter((name) => hasPage(name, kind, form?.declaration ?? {})).map((value) => ({ value, label: formTexts.pages[value] }))}
          value={page}
          onChange={setPage}
        />
        <div key={page} className="details-scroll" tabIndex={0} role="tabpanel" id={`panel-${page}`} aria-labelledby={`tab-${page}`}>
          <ErrorMessage code={formError} />
          {!form && !formError && <p>{formTexts.loading}</p>}
          {form?.layout.warnings.map((warning) => (
            <p key={warning} className="form-warning">
              {formTexts.warnings[warning] ?? formTexts.warnings.unreadable}
            </p>
          ))}
          {form && <Title declaration={form.declaration} texts={formTexts} />}
          {form && <DeclarationForm page={page} kind={kind} {...form} />}
        </div>
      </div>
    </dialog>
  );
}

/** What stands above every page of App2Do's form. */
function Title({ declaration, texts }) {
  const date = showValue({}, declaration.BT_DAACC);
  const lists = [
    [texts.type, 'BT_COD_TRACCIATO', 12],
    [texts.complete, 'BT_INVIO_COMPLETO', 5],
    [texts.last, 'BT_ULTIMO_INVIO', 5],
    [texts.operation, 'BT_TIPO_OPERAZIONE', 5],
  ];
  return (
    <div className="form-title">
      <strong>{[`${texts.declaration} ${declaration.BT_ID}`, date].filter(Boolean).join(' - ')}</strong>
      <span className="form-reference">
        <Value field="BT_TAG_NAME" value={declaration.BT_TAG_NAME ?? ''} width={100} />
      </span>
      {lists.map(([label, field, chars]) => (
        <span key={field}>
          {label} <Value field={field} value={declaration[field] ?? ''} combo chars={chars} />
        </span>
      ))}
    </div>
  );
}
