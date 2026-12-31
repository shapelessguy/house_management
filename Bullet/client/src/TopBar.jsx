import { useRef, useState } from 'react';
import { connect, disconnect, sendOtp, setMode } from './api.js';
import { ErrorMessage, LanguageChoice, useTexts } from './language.jsx';
import Popover from './Popover.jsx';
import Tooltip from './Tooltip.jsx';

const APP2DO_PAGE = 'https://www.app2do.it/App2Do/';
const MODES = ['real', 'virtual'];

// Icon: a power switch.
const DISCONNECT_ICON = 'M12 3v9M6.3 7.3a8 8 0 1 0 11.4 0';

const DOTS = { connected: 'dot-ok', disconnected: 'dot-bad', not_configured: 'dot-bad' };

/** `app2do` is the server's last regular check of it: undefined at first, null without an answer. */
export default function TopBar({ username, app2do, askAgain, onLogout, onSessionEnded }) {
  const t = useTexts();
  const texts = t.topBar;
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const realDialog = useRef(null);
  const disconnectDialog = useRef(null);
  const { status: connection, mode, checkedAt } = app2do ?? {};

  async function run(action) {
    setPending(true);
    setError('');
    try {
      await action();
    } catch (err) {
      if (err.code === 'login_required') return onSessionEnded(err.code);
      setError(err.code);
    }
    // Shows where things really stand, also after a failure.
    await askAgain();
    setPending(false);
  }

  function submitOtp(event) {
    event.preventDefault();
    const otp = new FormData(event.currentTarget).get('otp');
    run(() => sendOtp(otp));
  }

  const switchTo = (next) => run(() => setMode(next));
  // Real mode only after a confirmation.
  const choose = (next) => (next === 'real' ? realDialog.current.showModal() : switchTo(next));
  const connected = connection === 'connected';
  const connectionText = `App2Do: ${texts.connection[connection] ?? (app2do === undefined ? t.checking : texts.connection.unknown)}`;

  return (
    <header className="topbar">
      <div className="topbar-row">
        <strong className="brand">
          <img className="brand-icon" src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" />
          Bullet
        </strong>

        <div className="connection" role="group" aria-label={texts.connectionGroup}>
          <a
            className="connection-state"
            href={APP2DO_PAGE}
            target="_blank"
            rel="noopener noreferrer"
            title={`${connectionText}. ${texts.openApp2Do}`}
          >
            <span className={`dot ${DOTS[connection] ?? 'dot-wait'}`} aria-hidden="true" />
            <span role="status">
              {connected ? 'App2Do' : connectionText}
              {connected && <span className="visually-hidden">: {texts.connection.connected}</span>}
            </span>
          </a>
          {connection === 'disconnected' && (
            <button type="button" disabled={pending} onClick={() => run(connect)}>
              {texts.connect}
            </button>
          )}
          {connection === 'otp_required' && (
            <form onSubmit={submitOtp}>
              <input name="otp" aria-label={texts.otpLabel} placeholder={texts.otpPlaceholder} autoComplete="one-time-code" required />
              <button disabled={pending}>{texts.otpConfirm}</button>
            </form>
          )}
          {(connected || connection === 'otp_required') && (
            <button
              type="button"
              className="quiet icon-button"
              aria-label={texts.disconnect}
              title={texts.disconnect}
              disabled={pending}
              onClick={() => disconnectDialog.current.showModal()}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d={DISCONNECT_ICON} />
              </svg>
            </button>
          )}
        </div>

        {connected && (
          <Popover
            className="menu environment"
            label={texts.modeGroup}
            button={{
              className: mode === 'virtual' ? 'quiet environment-test' : 'danger',
              title: texts.modeGroup,
              disabled: pending,
            }}
            icon={
              <>
                {texts.mode}: {mode ? texts.modes[mode] : t.checking}
                <svg className="chevron" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M6 9l6 6 6-6" />
                </svg>
              </>
            }
          >
            {(close) =>
              MODES.map((option) => (
                <button
                  key={option}
                  type="button"
                  className="quiet"
                  aria-pressed={option === mode}
                  onClick={() => {
                    close();
                    if (option !== mode) choose(option);
                  }}
                >
                  <span className={`dot ${option === 'real' ? 'dot-bad' : 'dot-ok'}`} aria-hidden="true" />
                  {texts.modes[option]}
                </button>
              ))
            }
          </Popover>
        )}

        <div className="group account">
          {checkedAt && (
            <Tooltip text={texts.lastCheck} end>
              <time className="checked-at" dateTime={checkedAt}>
                {new Date(checkedAt).toLocaleTimeString('it-IT')}
              </time>
            </Tooltip>
          )}
          <span>{username}</span>
          <button type="button" className="quiet" onClick={onLogout}>
            {texts.logout}
          </button>
          <LanguageChoice />
        </div>
      </div>

      <ErrorMessage code={error} />

      <dialog ref={disconnectDialog} aria-labelledby="disconnect-title">
        <h2 id="disconnect-title">{texts.disconnectTitle}</h2>
        <p>{texts.disconnectText}</p>
        <form method="dialog" className="group">
          <button autoFocus>{texts.cancel}</button>
          <button type="submit" className="danger" onClick={() => run(disconnect)}>
            {texts.disconnectConfirm}
          </button>
        </form>
      </dialog>

      <dialog ref={realDialog} aria-labelledby="real-title">
        <h2 id="real-title">{texts.realTitle}</h2>
        <p>{texts.realText}</p>
        <form method="dialog" className="group">
          <button autoFocus>{texts.cancel}</button>
          <button type="submit" className="danger" onClick={() => switchTo('real')}>
            {texts.realConfirm}
          </button>
        </form>
      </dialog>
    </header>
  );
}
