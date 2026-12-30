const MESSAGES = {
  missing_credentials: 'Enter your user name and password.',
  invalid_credentials: 'Wrong user name or password.',
  login_required: 'Your session has ended. Please sign in again.',
  app2do_not_configured: 'The server has no App2Do account. Fill in .env first.',
  app2do_rejected: 'App2Do rejected the account in .env.',
  app2do_unavailable: 'App2Do is not responding. Try again in a moment.',
  app2do_not_connected: 'Bullet is not connected to App2Do. Press Connect at the top, then try again.',
  missing_otp: 'Enter the code you received.',
  invalid_otp: 'That code is wrong or has expired.',
  otp_not_expected: 'App2Do is not waiting for a code. Connect again.',
  no_download: 'This list has not been downloaded yet. Use the download button.',
  download_running: 'Another download is still running. Try again in a moment.',
  app2do_no_access: 'The App2Do account may not open this list.',
  mode_not_changed: 'App2Do did not switch the mode.',
};

/** `code` is the server's error code, or 'network' when it can't be reached. */
export class ApiError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

async function request(path, body, method = body ? 'POST' : 'GET') {
  let res;
  let data;
  try {
    res = await fetch(`${import.meta.env.BASE_URL}api${path}`, {
      method,
      headers: body && { 'Content-Type': 'application/json' },
      body: body && JSON.stringify(body),
    });
    data = await res.json();
  } catch {
    throw new ApiError('network', 'Cannot reach the server. Is it running?');
  }
  if (!res.ok) {
    throw new ApiError(data.error, MESSAGES[data.error] ?? 'Something went wrong. Please try again.');
  }
  return data;
}

// Each resolves to { status, username? }, where status is 'anonymous' or 'authenticated'.
export const getSession = () => request('/session');
export const login = (username, password) => request('/login', { username, password });
export const logout = () => request('/logout', {});

// Each resolves to 'not_configured', 'disconnected', 'otp_required' or 'connected'.
const connection = async (path, body) => (await request(`/app2do/${path}`, body)).status;
export const getConnection = () => connection('status');
export const connect = () => connection('connect', {});
export const sendOtp = (otp) => connection('otp', { otp });
export const disconnect = () => connection('disconnect', {});

// Each resolves to 'virtual', 'real' or 'unknown'.
export const getMode = async () => (await request('/app2do/mode')).mode;
export const setMode = async (mode) =>
  (await request('/app2do/mode', { mode, confirmReal: mode === 'real' }, 'PUT')).mode;

/** State of the real lists: { import, export }, each { state, reason, checkedAt, downloadedAt }. */
export const getSync = () => request('/sync');

/** Brings the server's copy of a list up to date: { full, changes: { added, changed, removed } | null }. */
export const downloadDeclarations = (kind, mode) => request('/app2do/declarations/download', { kind, mode });

/** Searches the last downloaded declarations: { mode, downloadedAt, total, matching, rows, ... }. */
export const findDeclarations = (query) => request(`/declarations?${new URLSearchParams(query)}`);
