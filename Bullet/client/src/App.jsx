import { useEffect, useState } from 'react';
import { getSession, login, logout } from './api.js';
import DeclarationsTable from './DeclarationsTable.jsx';
import TopBar from './TopBar.jsx';

export default function App() {
  const [session, setSession] = useState(null);
  const [notice, setNotice] = useState('');
  // Changes when the App2Do connection came or went by itself, for the top bar to look again.
  const [connectionChange, setConnectionChange] = useState(0);

  useEffect(() => {
    let active = true;
    getSession()
      .then((current) => active && setSession(current))
      .catch((err) => {
        if (!active) return;
        setNotice(err.message);
        setSession({ status: 'anonymous' });
      });
    return () => {
      active = false;
    };
  }, []);

  async function handleLogout() {
    try {
      setSession(await logout());
      setNotice('');
    } catch (err) {
      setNotice(err.message);
    }
  }

  function handleSession(next) {
    setNotice('');
    setSession(next);
  }

  if (!session) return <main className="page" aria-busy="true" />;

  if (session.status === 'authenticated') {
    const endSession = (message) => {
      setNotice(message);
      setSession({ status: 'anonymous' });
    };
    return (
      <div className="app">
        <TopBar
          username={session.username}
          onLogout={handleLogout}
          onSessionEnded={endSession}
          connectionChange={connectionChange}
        />
        <main className="content">
          <ErrorMessage>{notice}</ErrorMessage>
          <DeclarationsTable
            onSessionEnded={endSession}
            onConnectionChange={() => setConnectionChange((times) => times + 1)}
          />
        </main>
      </div>
    );
  }

  return (
    <main className="page">
      <section className="card">
        <h1 className="brand">
          <img className="brand-icon" src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" />
          Bullet
        </h1>
        <LoginForm onSession={handleSession} notice={notice} />
      </section>
    </main>
  );
}

function LoginForm({ onSession, notice }) {
  const { error, pending, submit } = useSubmit(onSession);

  function handleSubmit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    submit(() => login(form.get('username'), form.get('password')));
  }

  return (
    <form onSubmit={handleSubmit}>
      <p>Sign in with your Bullet account.</p>
      <label>
        User name
        <input name="username" autoComplete="username" autoCapitalize="none" required autoFocus />
      </label>
      <label>
        Password
        <input name="password" type="password" autoComplete="current-password" required />
      </label>
      <ErrorMessage>{error || notice}</ErrorMessage>
      <button disabled={pending}>{pending ? 'Signing in…' : 'Sign in'}</button>
    </form>
  );
}

function useSubmit(onSession) {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  async function submit(action) {
    setError('');
    setPending(true);
    try {
      onSession(await action());
    } catch (err) {
      setError(err.message);
    } finally {
      setPending(false);
    }
  }

  return { error, pending, submit };
}

function ErrorMessage({ children }) {
  return children ? (
    <p className="error" role="alert">
      {children}
    </p>
  ) : null;
}
