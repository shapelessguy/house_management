import { createContext, useContext, useEffect, useState } from 'react';
import Popover from './Popover.jsx';
import { recall, remember } from './remember.js';
import { translations } from './translations.js';

const DEFAULT_LANGUAGE = 'it';
const STORAGE_KEY = 'bullet-language';

// Drawn here, because Windows has no flag emoji.
const LANGUAGES = [
  {
    value: 'it',
    label: 'Italiano',
    flag: (
      <>
        <path fill="#009246" d="M0 0h20v40H0z" />
        <path fill="#fff" d="M20 0h20v40H20z" />
        <path fill="#ce2b37" d="M40 0h20v40H40z" />
      </>
    ),
  },
  {
    value: 'en',
    label: 'English',
    flag: (
      <>
        <path fill="#012169" d="M0 0h60v40H0z" />
        <path stroke="#fff" strokeWidth="8" d="M0 0l60 40M60 0L0 40" />
        <path stroke="#c8102e" strokeWidth="3" d="M0 0l60 40M60 0L0 40" />
        <path stroke="#fff" strokeWidth="13" d="M30 0v40M0 20h60" />
        <path stroke="#c8102e" strokeWidth="8" d="M30 0v40M0 20h60" />
      </>
    ),
  },
];

const LanguageContext = createContext(null);

function rememberedLanguage() {
  const remembered = recall(STORAGE_KEY);
  return LANGUAGES.some(({ value }) => value === remembered) ? remembered : DEFAULT_LANGUAGE;
}

export function LanguageProvider({ children }) {
  const [language, setLanguage] = useState(rememberedLanguage);

  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);

  function chooseLanguage(next) {
    setLanguage(next);
    remember(STORAGE_KEY, next);
  }

  return (
    <LanguageContext value={{ language, chooseLanguage, t: translations[language] }}>{children}</LanguageContext>
  );
}

/** The texts of the chosen language. */
export const useTexts = () => useContext(LanguageContext).t;

/** Shows the server's error `code` in the chosen language; nothing without one. */
export function ErrorMessage({ code }) {
  const { errors } = useTexts();
  return code ? (
    <p className="error" role="alert">
      {errors[code] ?? errors.unknown}
    </p>
  ) : null;
}

/** The chosen language's flag, which opens the list of languages. */
export function LanguageChoice() {
  const { language, chooseLanguage, t } = useContext(LanguageContext);
  const chosen = LANGUAGES.find(({ value }) => value === language);

  return (
    <Popover
      className="menu language"
      label={t.language}
      button={{ 'aria-label': `${t.language}: ${chosen.label}`, title: t.language }}
      icon={<Flag>{chosen.flag}</Flag>}
    >
      {(close) =>
        LANGUAGES.map(({ value, label, flag }) => (
          <button
            key={value}
            type="button"
            className="quiet"
            lang={value}
            aria-pressed={value === language}
            onClick={() => {
              chooseLanguage(value);
              close();
            }}
          >
            <Flag>{flag}</Flag>
            {label}
          </button>
        ))
      }
    </Popover>
  );
}

function Flag({ children }) {
  return (
    <svg className="flag" viewBox="0 0 60 40" fill="none" aria-hidden="true">
      {children}
    </svg>
  );
}
