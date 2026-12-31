/** Joined buttons of which exactly one is chosen. */
export default function Switch({ label, options, names, shortNames, value, onChange }) {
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
          {option.icon && (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d={option.icon} />
            </svg>
          )}
          {shortNames[option.value]}
        </button>
      ))}
    </div>
  );
}
