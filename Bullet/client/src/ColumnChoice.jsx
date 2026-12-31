import { useTexts } from './language.jsx';
import Popover from './Popover.jsx';

// Icon: a gear.
const SETTINGS_ICON =
  'M12 5a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.2 2.2M16.9 16.9l2.2 2.2M4.9 19.1l2.2-2.2M16.9 7.1l2.2-2.2';

/** `hidden` are the names of the columns that are not shown. */
export default function ColumnChoice({ columns, hidden, onShow, onHide, onReset }) {
  const { table: texts } = useTexts();
  const lastOne = hidden.length === columns.length - 1;

  return (
    <Popover
      className="column-choice"
      label={texts.columns}
      button={{ 'aria-label': texts.columns, title: texts.columns }}
      icon={
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d={SETTINGS_ICON} />
        </svg>
      }
    >
      {() => (
        <>
          <strong>{texts.columns}</strong>
          <div className="column-list">
            {columns.map(({ name, label }) => {
              const shown = !hidden.includes(name);
              return (
                <label key={name}>
                  <input
                    type="checkbox"
                    checked={shown}
                    disabled={shown && lastOne}
                    onChange={() => (shown ? onHide(name) : onShow(name))}
                  />
                  {label}
                </label>
              );
            })}
          </div>
          <button type="button" className="quiet" onClick={onReset}>
            {texts.columnsReset}
          </button>
        </>
      )}
    </Popover>
  );
}
