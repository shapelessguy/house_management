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

/** For invoicing, `role` is 'sender' or 'recipient': { parties: [{ name, months: { '2026-12': 5 } }] }. */
export const getParties = (query) => request(`/invoicing/parties?${new URLSearchParams(query)}`);

/** A selection { kind, role, parties, month } in an address: `party` once for each company. */
const inAddress = ({ parties, ...rest }) =>
  new URLSearchParams([...Object.entries(rest), ...parties.map((name) => ['party', name])]);

/** All declarations of a selection: { parties, month, rows }. */
export const findByParties = (selection) => request(`/invoicing/declarations?${inAddress(selection)}`);

/** Groups of a selection: { groups, others, taken }, see the API docs. */
export const getGroups = (selection) => request(`/invoicing/groups?${inAddress(selection)}`);
export const addGroup = (selection) => request('/invoicing/groups', selection);
/** `values`: { priceCents, unit }, or one of them. */
export const updateGroup = (id, values) => request(`/invoicing/groups/${id}`, values, 'PATCH');
export const removeGroup = (id) => request(`/invoicing/groups/${id}`, undefined, 'DELETE');
export const addEntry = (id, entry) => request(`/invoicing/groups/${id}/entries/${entry}`, undefined, 'PUT');
export const removeEntry = (id, entry) => request(`/invoicing/groups/${id}/entries/${entry}`, undefined, 'DELETE');

/** Everything about one declaration: { row, raw }, where `raw` has App2Do's own fields. */
export const getDeclaration = (id, query) => request(`/declarations/${id}?${new URLSearchParams(query)}`);

/** All of one declaration, read from App2Do now, with App2Do's own field names. */
export const readDeclaration = async (id, query) =>
  (await request(`/declarations/${id}/form?${new URLSearchParams(query)}`)).declaration;

let layout = null;
/** App2Do's form: { pages, checkedAt, warnings }. Asked once an hour, as it rarely changes. */
export function getFormLayout() {
  if (layout && Date.now() - layout.askedAt < 60 * 60 * 1000) return layout.answer;
  const asked = { askedAt: Date.now(), answer: request('/form-layout') };
  layout = asked;
  asked.answer.catch(() => {
    if (layout === asked) layout = null;
  });
  return asked.answer;
}

/** Searches the last downloaded declarations: { mode, downloadedAt, total, matching, rows, ... }. */
export const findDeclarations = (query) => request(`/declarations?${new URLSearchParams(query)}`);
