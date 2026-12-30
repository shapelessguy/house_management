import { useEffect, useRef, useState } from 'react';
import { connect, disconnect, getConnection, getMode, sendOtp, setMode } from './api.js';

const CONNECTION_LABELS = {
  not_configured: 'No account in .env',
  disconnected: 'Not connected',
  otp_required: 'Waiting for code',
  connected: 'Connected',
};
const MODE_LABELS = {
  virtual: 'Virtual',
  real: 'REAL',
  unknown: 'Unknown: treat as real',
};

export default function TopBar({ username, onLogout, onSessionEnded, connectionChange }) {
  const [connection, setConnection] = useState(null);
  // null until App2Do has answered; never assumed from what we asked for.
  const [mode, setModeState] = useState(null);
  const [checkedAt, setCheckedAt] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const realDialog = useRef(null);

  function showMode(next) {
    setModeState(next);
    setCheckedAt(new Date());
  }

  async function run(action) {
    setPending(true);
    setError('');
    try {
      await action();
    } catch (err) {
      if (err.code === 'login_required') return onSessionEnded(err.message);
      setError(err.message);
      setModeState(null);
      // Show where things really stand after the failure.
      await getConnection().then(setConnection, () => setConnection(null));
    } finally {
      setPending(false);
    }
  }

  async function refresh(getStatus = getConnection) {
    const status = await getStatus();
    setConnection(status);
    if (status === 'connected') showMode(await getMode());
    else setModeState(null);
  }

  useEffect(() => {
    run(refresh);
  }, [connectionChange]);

  function submitOtp(event) {
    event.preventDefault();
    const otp = new FormData(event.currentTarget).get('otp');
    run(() => refresh(() => sendOtp(otp)));
  }

  const switchTo = (next) => run(async () => showMode(await setMode(next)));
  const connected = connection === 'connected';
  const modeKind = connected ? (mode ?? 'unknown') : 'off';

  return (
    <header className="topbar">
      <div className="topbar-row">
        <strong className="brand">
          <img className="brand-icon" src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" />
          Bullet
        </strong>

        <div className="group" role="group" aria-label="App2Do connection">
          <span className={`state ${connected ? 'state-on' : 'state-off'}`} role="status">
            App2Do: {CONNECTION_LABELS[connection] ?? (pending ? 'Checking…' : 'Unknown')}
          </span>
          {connection === 'disconnected' && (
            <button type="button" disabled={pending} onClick={() => run(() => refresh(connect))}>
              Connect
            </button>
          )}
          {connection === 'otp_required' && (
            <form className="group" onSubmit={submitOtp}>
              <input name="otp" aria-label="Code from App2Do" placeholder="Code" autoComplete="one-time-code" required />
              <button disabled={pending}>Confirm</button>
            </form>
          )}
          {(connected || connection === 'otp_required') && (
            <button
              type="button"
              className="quiet"
              disabled={pending}
              onClick={() => run(() => refresh(disconnect))}
            >
              Disconnect
            </button>
          )}
        </div>

        {connected && (
          <div className="group" role="group" aria-label="App2Do mode">
            <span className={`state state-${modeKind}`} role="status">
              Mode: {mode ? MODE_LABELS[mode] : pending ? 'Checking…' : 'Not known: treat as real'}
            </span>
            <button
              type="button"
              className="quiet"
              disabled={pending || mode === 'virtual'}
              onClick={() => switchTo('virtual')}
            >
              Set virtual
            </button>
            <button
              type="button"
              className="quiet"
              disabled={pending || mode === 'real'}
              onClick={() => realDialog.current.showModal()}
            >
              Set real…
            </button>
          </div>
        )}

        <div className="group">
          <button type="button" className="quiet" disabled={pending} onClick={() => run(refresh)}>
            Check now
          </button>
          {connected && mode && checkedAt && (
            <span className="hint">Checked {checkedAt.toLocaleTimeString()}</span>
          )}
        </div>

        <div className="group account">
          <span>{username}</span>
          <button type="button" className="quiet" onClick={onLogout}>
            Log out
          </button>
        </div>
      </div>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      <dialog ref={realDialog} aria-labelledby="real-title">
        <h2 id="real-title">Switch App2Do to real mode?</h2>
        <p>
          Real mode is production customs data. The setting changes in App2Do itself, so it can also
          affect others using this account.
        </p>
        <form method="dialog" className="group">
          <button autoFocus>Cancel</button>
          <button type="submit" className="danger" onClick={() => switchTo('real')}>
            Switch to real
          </button>
        </form>
      </dialog>
    </header>
  );
}
