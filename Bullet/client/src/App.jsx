import { useEffect, useState } from 'react';
import { getSession, login, logout } from './api.js';
import DeclarationsTable from './DeclarationsTable.jsx';
import Invoicing from './Invoicing.jsx';
import { ErrorMessage, LanguageChoice, useTexts } from './language.jsx';
import Tabs from './Tabs.jsx';
import TopBar from './TopBar.jsx';
import { useSync } from './useSync.js';

export default function App() {
  const [session, setSession] = useState(null);
  const [notice, setNotice] = useState(''); // an error code

  useEffect(() => {
    let active = true;
    getSession()
      .then((current) => active && setSession(current))
      .catch((err) => {
        if (!active) return;
        setNotice(err.code);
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
      setNotice(err.code);
    }
  }

  function handleSession(next) {
    setNotice('');
    setSession(next);
  }

  if (!session) return <main className="page" aria-busy="true" />;

  if (session.status === 'authenticated') {
    const endSession = (code) => {
      setNotice(code);
      setSession({ status: 'anonymous' });
    };
    return <SignedIn username={session.username} notice={notice} onLogout={handleLogout} onSessionEnded={endSession} />;
  }

  return (
    <main className="page">
      <LanguageChoice />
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

function SignedIn({ username, notice, onLogout, onSessionEnded }) {
  const t = useTexts();
  const [tab, setTab] = useState('declarations');
  const { sync, askAgain } = useSync(onSessionEnded);

  return (
    <div className="app">
      <TopBar
        username={username}
        app2do={sync?.app2do}
        askAgain={askAgain}
        onLogout={onLogout}
        onSessionEnded={onSessionEnded}
      />
      <Tabs
        label={t.tabs.label}
        tabs={[
          { value: 'declarations', label: t.tabs.declarations },
          { value: 'invoicing', label: t.tabs.invoicing },
        ]}
        value={tab}
        onChange={setTab}
      />
      <main className="content">
        <ErrorMessage code={notice} />
        {/* Hidden rather than removed, so it keeps its search and page. */}
        <TabPanel name="declarations" shown={tab}>
          <DeclarationsTable allSync={sync} onSessionEnded={onSessionEnded} />
        </TabPanel>
        <TabPanel name="invoicing" shown={tab}>
          <Invoicing shown={tab === 'invoicing'} allSync={sync} onSessionEnded={onSessionEnded} />
        </TabPanel>
      </main>
    </div>
  );
}

function TabPanel({ name, shown, children }) {
  return (
    <div className="panel" role="tabpanel" id={`panel-${name}`} aria-labelledby={`tab-${name}`} hidden={name !== shown}>
      {children}
    </div>
  );
}

function LoginForm({ onSession, notice }) {
  const { login: texts } = useTexts();
  const { error, pending, submit } = useSubmit(onSession);

  function handleSubmit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    submit(() => login(form.get('username'), form.get('password')));
  }

  return (
    <form onSubmit={handleSubmit}>
      <p>{texts.intro}</p>
      <label>
        {texts.username}
        <input name="username" autoComplete="username" autoCapitalize="none" required autoFocus />
      </label>
      <label>
        {texts.password}
        <input name="password" type="password" autoComplete="current-password" required />
      </label>
      <ErrorMessage code={error || notice} />
      <button disabled={pending}>{pending ? texts.pending : texts.submit}</button>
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
      setError(err.code);
    } finally {
      setPending(false);
    }
  }

  return { error, pending, submit };
}
