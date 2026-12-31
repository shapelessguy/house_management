// Client for the App2Do web service. The contract below mirrors what App2Do's
// own login page does (Autenticazione/Login.html -> Authentication.js):
// every call is a JSON POST, authenticated with "Authorization: Bearer <tkn>".

const DEFAULT_BASE_URL = 'https://www.app2do.it';
const REQUEST_TIMEOUT_MS = 15_000;
// App2Do's names for its declaration lists. ET_XML is "Esportazione/Transito".
const LIST_TYPES = { import: 'IMP_XML', export: 'ET_XML' };
const LIST_TIMEOUT_MS = 120_000;
// Value App2Do's own login page sends as "TimeOut".
const LOGIN_TIMEOUT_PARAM = 300;

// SAFETY: the only App2Do methods this server may ever call. App2Do handles real
// customs declarations, so anything not listed here is refused before a request
// is made. Only add a method once you know it cannot submit declarations.
const ALLOWED_METHODS = new Set([
  'Autenticazione/Login',
  'Autenticazione/VerifyOTP',
  'Autenticazione/Logout',
  'Autenticazione/GetUserCredentialSingleWin', // reads user info, including the mode
  'common/updateAmbiente', // switches the virtual/real mode, nothing else
  // Reads the declarations list. The 'dau' service also holds the methods that SEND
  // declarations (sendBolletta, sendDi, sendFlusso, ...): never add those.
  'dau/GetJQGridRowsRiepilogoBollette',
  // Reads one declaration. App2Do's page also calls insertSessioneBolletta when it opens one, which
  // records that somebody is working on it: we only read, so that one stays out.
  'dau/getBolletta',
]);

/** Our own code tried to call an App2Do method that is not allowed. */
export class App2DoMethodBlockedError extends Error {}

/** The App2Do account may not open this list. */
export class App2DoNoAccessError extends Error {}

/** App2Do could not be reached, or answered with something unexpected. */
export class App2DoUnavailableError extends Error {}

/** The same test as the "open" count, for a row we have. */
export const isOpen = (row) => !/SVINCOLAT/i.test(row._Svincolo ?? '');

export function createApp2DoClient({ baseUrl = DEFAULT_BASE_URL, timeoutMs = REQUEST_TIMEOUT_MS } = {}) {
  /**
   * Calls an App2Do web service method.
   * `auth` is the { token, cookie } pair returned by login().
   */
  async function call(path, params = {}, auth = {}, { callTimeoutMs = timeoutMs, page } = {}) {
    if (!ALLOWED_METHODS.has(path)) {
      throw new App2DoMethodBlockedError(`Blocked App2Do call: ${path} is not an allowed method`);
    }

    const headers = { 'Content-Type': 'application/json; charset=utf-8' };
    if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
    if (auth.cookie) headers.Cookie = auth.cookie;
    // List calls answer HTTP 500 without the page a browser would name here.
    if (page) headers.Referer = `${baseUrl}/App2Do/${page}`;

    let status;
    let text;
    let setCookies;
    try {
      const res = await fetch(`${baseUrl}/LimesWS/${path}`, {
        method: 'POST',
        headers,
        body: JSON.stringify(params),
        redirect: 'error', // never forward credentials to another host
        signal: AbortSignal.timeout(callTimeoutMs),
      });
      status = res.status;
      setCookies = res.headers.getSetCookie();
      text = decode(await res.arrayBuffer());
    } catch (cause) {
      throw new App2DoUnavailableError(`App2Do ${path} request failed`, { cause });
    }

    if (status < 200 || status > 299) {
      // Login answers are left out: they could repeat credentials.
      const cause = path.startsWith('Autenticazione/') ? undefined : new Error(text.slice(0, 500));
      throw new App2DoUnavailableError(`App2Do ${path} answered HTTP ${status}`, { cause });
    }
    if (!text) return { data: null, setCookies };

    try {
      const body = JSON.parse(text);
      // Some methods wrap their result in a "d" property.
      return { data: body?.d === undefined ? body : body.d, setCookies };
    } catch (cause) {
      throw new App2DoUnavailableError(`App2Do ${path} did not answer with JSON`, { cause });
    }
  }

  async function queryDeclarations({ kind, mode, access, page, pageSize, search }, auth) {
    const listType = LIST_TYPES[kind];
    if (!listType) throw new TypeError(`Unknown declarations list: ${kind}`);
    const environment = { virtual: 0, real: 1 }[mode];
    if (environment === undefined) throw new App2DoUnavailableError('App2Do mode is unclear');
    // Arguments: list type, templates (no), environment, status (all), location,
    // period (all), custom filter (none), search text (none).
    const source = `dbo.FNT_RiepilogoBolle('${listType}',0,${environment},0,${access.locationId},0,0,'') `;
    const query = {
      strTableName: source,
      strKeyFieldName: 'BT_ID',
      strOrderFields: 'BTR_KEY desc,BT_STATO  asc', // the page's own order; others may fail
      strFilter: access.filter,
      strSearchFilter: search,
      ForeignKeyName: null,
      ForeignKeyValue: null,
      GetOnlyDistinctRows: false,
      InsertDateTimeFieldName: null,
      UpdateDateTimeFieldName: null,
      InsertUserFieldName: null,
      UpdateUserFieldName: null,
      UserName: access.username,
      DBID: access.companyId,
    };
    const { data } = await call(
      'dau/GetJQGridRowsRiepilogoBollette',
      { strJSON: JSON.stringify(query), iPageIndex: page, iPageSize: pageSize },
      auth,
      { callTimeoutMs: pageSize === 1 ? timeoutMs : LIST_TIMEOUT_MS, page: `DAU/BolletteRiepilogo.html?f=${listType}&tracciato=X` },
    );
    const total = Number(data?.records);
    if (!Array.isArray(data?.rows) || !Number.isInteger(total)) {
      throw new App2DoUnavailableError('App2Do sent the declarations list in an unexpected format');
    }
    return { rows: data.rows, total };
  }

  return {
    call,

    /** Returns null when App2Do rejects the credentials. */
    async login(username, password) {
      const { data, setCookies } = await call('Autenticazione/Login', {
        userName: username,
        password,
        createPersistentCookie: false,
        TimeOut: LOGIN_TIMEOUT_PARAM,
      });
      if (data?.check !== true) return null;
      return {
        token: data.tkn || null,
        cookie: toCookieHeader(setCookies),
        otpRequired: Boolean(data.secontAuth), // sic: App2Do's spelling
      };
    },

    /** Returns the upgraded auth, or null when the code is wrong or expired. */
    async verifyOtp(otp, auth) {
      const { data, setCookies } = await call('Autenticazione/VerifyOTP', { otp }, auth);
      if (!data?.check || !data.tkn) return null;
      return { token: data.tkn, cookie: toCookieHeader(setCookies) || auth.cookie };
    },

    async logout(auth) {
      await call('Autenticazione/Logout', {}, auth);
    },

    /**
     * Returns 'virtual', 'real' or 'unknown', or null when App2Do no longer
     * recognises the login. App2Do's own page shows anything but 1 as test; we
     * don't, so that an unclear answer is never mistaken for virtual.
     */
    async getMode(auth) {
      const { data } = await call(
        'Autenticazione/GetUserCredentialSingleWin',
        { strPath: 'MasterPage.html' },
        auth,
      );
      return data?.cr ? toMode(data.cr.otherData) : null;
    },

    /**
     * Who the login is, as needed to read a list page: the same company, location and
     * row filter App2Do's own page uses, so we never read more than it would show.
     * Returns null when App2Do no longer recognises the login.
     */
    async getListAccess(page, auth) {
      const { data } = await call('Autenticazione/GetUserCredentialSingleWin', { strPath: '' }, auth);
      if (!data?.cr) return null;
      const pageAccess = data.all?.[page];
      if (!pageAccess) throw new App2DoNoAccessError(`The App2Do account has no access to ${page}`);
      return {
        mode: toMode(data.cr.otherData),
        username: data.un,
        companyId: toId(data.cr.socID, 'socID').replace(/^0$/, ''), // as App2Do's page does
        locationId: toId(data.cr.sedeID, 'sedeID'),
        filter: pageAccess.filter || '',
      };
    },

    /**
     * One page of the import or export declarations, newest first: { rows, total }.
     * `mode` picks the environment to read, like the filter on App2Do's own page;
     * it does not change the mode App2Do is in. `changedSince` ('2026-12-29 16:37:41')
     * leaves out declarations App2Do last changed before then.
     */
    getDeclarations({ kind, mode, access, page, pageSize, changedSince }, auth) {
      const search = changedSince ? `BT_DT_AGG >= '${toQueryTime(changedSince)}'` : '';
      return queryDeclarations({ kind, mode, access, page, pageSize, search }, auth);
    },

    /**
     * The number of declarations, of all or only of those changed after a moment
     * ('2026-12-29 16:37:41.537') or not released yet. Cheap: App2Do sends it with any page,
     * so this asks for a single row.
     */
    async countDeclarations({ kind, mode, access, changedAfter, open }, auth) {
      let search = '';
      if (changedAfter) search = `BT_DT_AGG > '${toQueryTime(changedAfter)}'`;
      else if (open) search = "(_Svincolo is null or _Svincolo not like '%SVINCOLAT%')"; // see isOpen()
      return (await queryDeclarations({ kind, mode, access, page: 1, pageSize: 1, search }, auth)).total;
    },

    /**
     * All of one declaration, as App2Do's own form gets it, with its items in `tblArticoli`.
     * Returns null when App2Do has none with this id.
     */
    async getDeclaration({ kind, mode, id }, auth) {
      const { data } = await call(
        'dau/getBolletta',
        { IdBolletta: toId(id, 'declaration id'), tipoProceduraSerialize: '' },
        auth,
        { page: `DAU/BollettaNuova.html?f=${LIST_TYPES[kind]}&tracciato=X` },
      );
      if (!data?.BT_ID) return null;
      const flag = String(data.BT_FLG_AMBIENTE_REALE ?? '');
      const otherMode = flag !== '' && toMode(flag) !== mode;
      if (String(data.BT_ID) !== String(id) || otherMode || !Array.isArray(data.tblArticoli ?? [])) {
        throw new App2DoUnavailableError('App2Do sent another declaration than asked for');
      }
      return withoutEmpty(data);
    },

    /** Returns whether App2Do accepted the change. Check with getMode() afterwards. */
    async setMode(mode, auth) {
      const flag = { virtual: '0', real: '1' }[mode];
      if (!flag) throw new TypeError(`Unknown mode: ${mode}`);
      const { data } = await call('common/updateAmbiente', { flgAmbienteReale: flag }, auth);
      return data === true || data === 'true';
    },
  };
}

/** Most of the hundreds of fields are empty: leaves those out, also in the tables within. */
function withoutEmpty(value) {
  if (Array.isArray(value)) return value.map(withoutEmpty);
  if (value === null || typeof value !== 'object') return value;
  return Object.fromEntries(
    Object.entries(value)
      .filter(([, part]) => part !== null && part !== '' && !(Array.isArray(part) && part.length === 0))
      .map(([name, part]) => [name, withoutEmpty(part)]),
  );
}

/** App2Do answers partly in UTF-8 and partly (the lists) in Windows-1252. */
function decode(bytes) {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder('windows-1252').decode(bytes);
  }
}

/** As App2Do's own search writes it: 20261229 16:37:41. It ends up inside a query. */
function toQueryTime(time) {
  if (!/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d{1,3})?$/.test(time)) throw new TypeError(`Invalid time: ${time}`);
  return time.replaceAll('-', '');
}

function toMode(flag) {
  if (flag === 1 || flag === '1') return 'real';
  if (flag === 0 || flag === '0') return 'virtual';
  console.warn('App2Do sent an unexpected mode flag:', JSON.stringify(flag));
  return 'unknown';
}

/** Ids end up inside a query, so nothing but digits may pass. */
function toId(value, name) {
  if (!/^\d+$/.test(String(value))) {
    throw new App2DoUnavailableError(`App2Do sent an unexpected ${name}`);
  }
  return String(value);
}

function toCookieHeader(setCookies) {
  return setCookies
    .map((cookie) => cookie.split(';')[0].trim())
    .filter((pair) => pair.indexOf('=') !== pair.length - 1) // cleared cookies; values may end in '='
    .join('; ');
}
