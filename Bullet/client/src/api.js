/** `code` is the server's error code, or 'network' when it can't be reached; translations.js has the texts. */
export class ApiError extends Error {
  constructor(code) {
    super(code);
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
    throw new ApiError('network');
  }
  if (!res.ok) throw new ApiError(data.error ?? 'unknown');
  return data;
}

// Each resolves to { status, username? }, where status is 'anonymous' or 'authenticated'.
export const getSession = () => request('/session');
export const login = (username, password) => request('/login', { username, password });
export const logout = () => request('/logout', {});

// Each resolves to 'not_configured', 'disconnected', 'otp_required' or 'connected'.
const connection = async (path, body) => (await request(`/app2do/${path}`, body)).status;
export const connect = () => connection('connect', {});
export const sendOtp = (otp) => connection('otp', { otp });
export const disconnect = () => connection('disconnect', {});

/** Resolves to the mode App2Do is in afterwards. */
export const setMode = async (mode) =>
  (await request('/app2do/mode', { mode, confirmReal: mode === 'real' }, 'PUT')).mode;

/**
 * The server's last regular check: { import, export, app2do }. The lists are each
 * { state, reason, checkedAt, downloadedAt }. `app2do` is { status, mode, checkedAt }: the status
 * 'not_configured', 'disconnected', 'otp_required' or 'connected', and the mode 'virtual', 'real',
 * 'unknown' or null while it is being checked.
 */
export const getSync = () => request('/sync');

/** Brings the server's copy of a list up to date: { full, changes: { added, changed, removed } | null }. */
export const downloadDeclarations = (kind, mode) => request('/app2do/declarations/download', { kind, mode });

/** Searches the last downloaded declarations: { mode, downloadedAt, total, matching, rows, ... }. */
export const findDeclarations = (query) => request(`/declarations?${new URLSearchParams(query)}`);
