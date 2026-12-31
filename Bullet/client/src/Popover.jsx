import { useEffect, useRef, useState } from 'react';

/**
 * A button that opens a small panel, closed by Escape or by going elsewhere.
 * `children` is a function that gets `close`; `button` are the button's own properties.
 */
export default function Popover({ className, icon, button, label, children }) {
  const [open, setOpen] = useState(false);
  const root = useRef(null);
  const opener = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const closeOutside = (event) => !root.current.contains(event.target) && setOpen(false);
    document.addEventListener('pointerdown', closeOutside);
    return () => document.removeEventListener('pointerdown', closeOutside);
  }, [open]);

  function close() {
    setOpen(false);
    opener.current.focus();
  }

  return (
    <div
      className={`popover ${className}`}
      ref={root}
      onKeyDown={(event) => event.key === 'Escape' && open && close()}
      onBlur={(event) => event.relatedTarget && !root.current.contains(event.relatedTarget) && setOpen(false)}
    >
      <button
        type="button"
        className="quiet"
        ref={opener}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        {...button}
      >
        {icon}
      </button>
      {open && (
        <div className="popover-panel" role="group" aria-label={label}>
          {children(close)}
        </div>
      )}
    </div>
  );
}
