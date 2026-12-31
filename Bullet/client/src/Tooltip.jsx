import { useId } from 'react';

/** Shows `text` while the mouse or the keyboard focus is on its children. `end`: opens to the left. */
export default function Tooltip({ text, end = false, children }) {
  const id = useId();
  return (
    <span className="tooltip" tabIndex={0} aria-describedby={id}>
      {children}
      <span className={`tooltip-text ${end ? 'tooltip-end' : ''}`} role="tooltip" id={id}>
        {text}
      </span>
    </span>
  );
}
