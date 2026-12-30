// Value of App2Do's own login "TimeOut" (300), taken as minutes.
const CONNECTION_TTL_MS = 300 * 60 * 1000;

/** APP2DO_USERNAME / APP2DO_PASSWORD are not set. */
export class App2DoNotConfiguredError extends Error {}

/** App2Do refused the account in .env. */
export class App2DoRejectedError extends Error {}

/** App2Do waits for the one-time code of the last login. */
export class App2DoOtpRequiredError extends Error {}

/** There is no usable App2Do login: call connect() first. */
export class App2DoNotConnectedError extends Error {}

/** App2Do did not switch to the requested mode. */
export class App2DoModeNotChangedError extends Error {}

/**
 * The one App2Do login shared by all Bullet users, made with the account in .env.
 * ensureConnected() signs in by itself, but not again after App2Do refused the account
 * (repeated tries could get it locked) or asked for a code, or after disconnect().
 * From then on only a person can, with connect().
 */
export function createApp2DoConnection({ app2do, username, password }) {
  let current = null; // { auth, otpRequired, expiresAt }
  let connecting = null;
  let stopped = null; // why ensureConnected() may not sign in: the error to report

  function store(auth, otpRequired) {
    current = { auth, otpRequired, expiresAt: Date.now() + CONNECTION_TTL_MS };
  }

  function status() {
    if (!username || !password) return 'not_configured';
    if (current && current.expiresAt <= Date.now()) current = null;
    if (!current) return 'disconnected';
    return current.otpRequired ? 'otp_required' : 'connected';
  }

  async function getMode() {
    if (status() !== 'connected') throw new App2DoNotConnectedError('Not connected to App2Do');
    const { auth } = current;
    const mode = await app2do.getMode(auth);
    if (mode === null) {
      if (current?.auth === auth) current = null;
      throw new App2DoNotConnectedError('App2Do no longer recognises the login');
    }
    return mode;
  }

  /**
   * Opens the 'import' and 'export' lists. Without a `mode` it reads the one App2Do is in
   * now. All pages come from that same environment.
   */
  async function openLists({ mode } = {}) {
    if (status() !== 'connected') throw new App2DoNotConnectedError('Not connected to App2Do');
    const { auth } = current;
    const access = await app2do.getListAccess('DAU/BolletteRiepilogo.html', auth);
    if (!access) {
      if (current?.auth === auth) current = null;
      throw new App2DoNotConnectedError('App2Do no longer recognises the login');
    }
    const listMode = mode ?? access.mode;
    return {
      mode: listMode,
      getPage: (kind, page, pageSize, changedSince) =>
        app2do.getDeclarations({ kind, mode: listMode, access, page, pageSize, changedSince }, auth),
      count: (kind, filter) => app2do.countDeclarations({ ...filter, kind, mode: listMode, access }, auth),
    };
  }

  async function signIn() {
    const result = await app2do.login(username, password);
    if (!result) {
      stopped = new App2DoRejectedError('App2Do rejected the account in .env');
      throw stopped;
    }
    const { otpRequired, ...auth } = result;
    store(auth, otpRequired);
    stopped = otpRequired ? new App2DoOtpRequiredError('App2Do asks for a one-time code') : null;
  }

  async function connect() {
    if (status() === 'not_configured') {
      throw new App2DoNotConfiguredError('APP2DO_USERNAME and APP2DO_PASSWORD are not set');
    }
    if (status() === 'connected') return status();
    // Simultaneous requests share one login.
    connecting ??= signIn().finally(() => {
      connecting = null;
    });
    await connecting;
    return status();
  }

  return {
    status,
    connect,

    /** Whether ensureConnected() would contact App2Do. */
    canSignIn: () => !stopped && status() === 'disconnected',

    /** Signs in when needed and allowed; throws the reason when it is not connected. */
    async ensureConnected() {
      if (status() === 'connected') return;
      if (stopped) throw stopped;
      await connect();
      if (stopped) throw stopped;
    },

    /** Returns false when the code is wrong or expired. */
    async verifyOtp(otp) {
      const auth = await app2do.verifyOtp(otp, current.auth);
      if (!auth) return false;
      store(auth, false);
      stopped = null;
      return true;
    },

    /** Always asks App2Do: somebody may have switched it on their page. */
    getMode,

    /** Switches the mode and returns it as read back from App2Do. */
    async setMode(mode) {
      await getMode(); // fails early when the login is gone
      const accepted = await app2do.setMode(mode, current.auth);
      const actual = await getMode();
      if (!accepted || actual !== mode) {
        throw new App2DoModeNotChangedError(`Asked App2Do for ${mode} mode, but it is ${actual}`);
      }
      return actual;
    },

    openLists,

    async disconnect() {
      const auth = current?.auth;
      current = null;
      stopped = new App2DoNotConnectedError('Disconnected by a user');
      if (auth) await app2do.logout(auth);
    },
  };
}
