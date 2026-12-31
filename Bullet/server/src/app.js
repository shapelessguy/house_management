import express from 'express';
import swaggerUi from 'swagger-ui-express';
import { App2DoNoAccessError, App2DoUnavailableError } from './app2do.js';
import {
  App2DoModeNotChangedError,
  App2DoNotConfiguredError,
  App2DoNotConnectedError,
  App2DoRejectedError,
} from './connection.js';
import { COLUMN_NAMES, NoDownloadError, PARTY_ROLES } from './declarationsTable.js';
import { DownloadRunningError } from './declarationsDownload.js';
import { InvoicingError, MAX_PARTIES, MAX_PRICE_CENTS, UNITS } from './invoicing.js';
import { openapi } from './openapi.js';
import { SESSION_TTL_MS } from './sessions.js';

const COOKIE_NAME = 'bullet_session';
const KINDS = ['import', 'export'];
const MODES = ['virtual', 'real'];

export function createApp({
  connection,
  downloadDeclarations,
  declarations,
  formLayout,
  invoicing,
  sync,
  authenticate,
  sessions,
  secureCookies = false,
  basePath = '', // where the proxy serves Bullet, such as /bullet; it takes this off
}) {
  const app = express();
  const cookieOptions = (req) => ({
    httpOnly: true,
    sameSite: 'strict',
    secure: secureCookies || req.secure,
    path: basePath || '/',
  });

  app.disable('x-powered-by');
  app.set('trust proxy', 'loopback'); // the frontend's proxy reports HTTPS via X-Forwarded-Proto
  app.use(express.json({ limit: '10kb' }));

  app.use('/api', (req, res, next) => {
    res.set('Cache-Control', 'no-store');
    req.sessionId = readCookie(req, COOKIE_NAME);
    req.session = req.sessionId ? sessions.get(req.sessionId) : null;
    next();
  });

  // --- Bullet users ---

  app.post('/api/login', async (req, res) => {
    const { username, password } = req.body ?? {};
    if (!isFilled(username) || !isFilled(password)) {
      return res.status(400).json({ error: 'missing_credentials' });
    }
    if (!(await authenticate(username, password))) {
      return res.status(401).json({ error: 'invalid_credentials' });
    }

    // Always issues a fresh id, so an id from before login is never reused.
    if (req.sessionId) sessions.delete(req.sessionId);
    res.cookie(COOKIE_NAME, sessions.create({ username }), {
      ...cookieOptions(req),
      maxAge: SESSION_TTL_MS,
    });
    res.json({ status: 'authenticated', username });
  });

  app.get('/api/session', (req, res) => {
    if (!req.session) return res.json({ status: 'anonymous' });
    res.json({ status: 'authenticated', username: req.session.username });
  });

  app.post('/api/logout', (req, res) => {
    if (req.sessionId) sessions.delete(req.sessionId);
    res.clearCookie(COOKIE_NAME, cookieOptions(req));
    res.json({ status: 'anonymous' });
  });

  // --- The server's shared App2Do connection, for signed-in Bullet users only ---

  app.use('/api/app2do', (req, res, next) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    next();
  });

  app.get('/api/app2do/status', (req, res) => res.json({ status: connection.status() }));

  app.post('/api/app2do/connect', async (req, res) => {
    res.json({ status: await connection.connect() });
  });

  app.post('/api/app2do/otp', async (req, res) => {
    if (connection.status() !== 'otp_required') {
      return res.status(409).json({ error: 'otp_not_expected' });
    }
    const otp = req.body?.otp;
    if (!isFilled(otp)) return res.status(400).json({ error: 'missing_otp' });
    if (!(await connection.verifyOtp(otp.trim()))) {
      return res.status(400).json({ error: 'invalid_otp' });
    }
    res.json({ status: connection.status() });
  });

  app.post('/api/app2do/disconnect', async (req, res) => {
    // Our side is dropped first; App2Do being down must not block it.
    await connection.disconnect().catch((err) => console.warn(err.message));
    res.json({ status: connection.status() });
  });

  app.get('/api/app2do/mode', async (req, res) => {
    res.json({ mode: await connection.getMode() });
  });

  app.put('/api/app2do/mode', async (req, res) => {
    const { mode, confirmReal } = req.body ?? {};
    if (mode !== 'virtual' && mode !== 'real') {
      return res.status(400).json({ error: 'invalid_mode' });
    }
    // Real mode is production customs data, so it can't be chosen by accident.
    if (mode === 'real' && confirmReal !== true) {
      return res.status(400).json({ error: 'real_mode_not_confirmed' });
    }
    const actual = await connection.setMode(mode);
    console.log(`App2Do mode set to ${actual} by ${req.session.username}`);
    res.json({ mode: actual });
  });

  app.post('/api/app2do/declarations/download', async (req, res) => {
    const { kind, mode, full = false } = req.body ?? {};
    if (
      !KINDS.includes(kind) ||
      (mode !== undefined && !MODES.includes(mode)) ||
      typeof full !== 'boolean'
    ) {
      return res.status(400).json({ error: 'invalid_list' });
    }
    res.json(await downloadDeclarations({ kind, mode, full }));
  });

  // --- Downloaded data, without contacting App2Do ---

  app.get('/api/declarations', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const { kind = 'import', mode = 'real', search = '', sort = 'id', direction = 'desc', page = '1', pageSize = '100' } =
      req.query;
    // Any column name is also a parameter that searches only that column.
    const filters = Object.fromEntries(
      COLUMN_NAMES.filter((name) => name in req.query).map((name) => [name, req.query[name]]),
    );
    const valid =
      KINDS.includes(kind) &&
      MODES.includes(mode) &&
      [search, ...Object.values(filters)].every((value) => typeof value === 'string' && value.length <= 200) &&
      COLUMN_NAMES.includes(sort) &&
      ['asc', 'desc'].includes(direction) &&
      /^[1-9]\d{0,5}$/.test(page) &&
      /^[1-9]\d{0,2}$/.test(pageSize);
    if (!valid) return res.status(400).json({ error: 'invalid_query' });
    res.json(
      await declarations.findDeclarations({
        kind,
        mode,
        search,
        filters,
        sort,
        direction,
        page: Number(page),
        pageSize: Number(pageSize),
      }),
    );
  });

  app.get('/api/declarations/:id', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const { kind = 'import', mode = 'real' } = req.query;
    if (!KINDS.includes(kind) || !MODES.includes(mode)) return res.status(400).json({ error: 'invalid_query' });
    const found = await declarations.getDeclaration({ kind, mode, id: Number(req.params.id) });
    if (!found) return res.status(404).json({ error: 'declaration_not_found' });
    res.json(found);
  });

  app.get('/api/form-layout', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const layout = await formLayout.get();
    if (!layout.pages) return res.status(502).json({ error: 'no_form_layout' });
    res.json(layout);
  });

  // Asks App2Do, and only for a declaration that is in our copy of the list.
  app.get('/api/declarations/:id/form', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const { kind = 'import', mode = 'real' } = req.query;
    if (!KINDS.includes(kind) || !MODES.includes(mode)) return res.status(400).json({ error: 'invalid_query' });
    const id = Number(req.params.id);
    const listed = await declarations.getDeclaration({ kind, mode, id });
    const declaration = listed && (await connection.readDeclaration({ kind, mode, id }));
    if (!declaration) return res.status(404).json({ error: 'declaration_not_found' });
    res.json({ declaration });
  });

  app.get('/api/invoicing/parties', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const { kind, role } = req.query;
    if (!KINDS.includes(kind) || !PARTY_ROLES.includes(role)) return res.status(400).json({ error: 'invalid_query' });
    res.json(await declarations.getParties({ kind, role }));
  });

  /** The list, companies and month being invoiced, or null when it is not valid. */
  function readSelection({ kind, role, parties, month } = {}) {
    const valid =
      KINDS.includes(kind) &&
      PARTY_ROLES.includes(role) &&
      Array.isArray(parties) &&
      parties.length >= 1 &&
      parties.length <= MAX_PARTIES &&
      parties.every((name) => typeof name === 'string' && name.length <= 500) &&
      typeof month === 'string' &&
      /^\d{4}-(0[1-9]|1[0-2])$/.test(month);
    return valid ? { kind, role, parties, month } : null;
  }
  // In an address, `party` is there once for each company.
  const readSelectionQuery = ({ party = [], ...query }) => readSelection({ ...query, parties: [party].flat() });

  app.get('/api/invoicing/declarations', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const selection = readSelectionQuery(req.query);
    if (!selection) return res.status(400).json({ error: 'invalid_query' });
    res.json(await declarations.findByParties(selection));
  });

  app.get('/api/invoicing/groups', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const selection = readSelectionQuery(req.query);
    if (!selection) return res.status(400).json({ error: 'invalid_query' });
    res.json(await invoicing.getGroups(selection));
  });

  app.post('/api/invoicing/groups', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const selection = readSelection(req.body);
    if (!selection) return res.status(400).json({ error: 'invalid_query' });
    res.json(await invoicing.addGroup(selection));
  });

  app.patch('/api/invoicing/groups/:id', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    const { priceCents, unit } = req.body ?? {};
    const validPrice =
      priceCents === undefined ||
      priceCents === null ||
      (Number.isInteger(priceCents) && priceCents >= 0 && priceCents <= MAX_PRICE_CENTS);
    if (!validPrice || (unit !== undefined && !UNITS.includes(unit))) {
      return res.status(400).json({ error: 'invalid_group' });
    }
    await invoicing.updateGroup(Number(req.params.id), {
      ...(priceCents !== undefined && { priceCents }),
      ...(unit !== undefined && { unit }),
    });
    res.json({ ok: true });
  });

  app.delete('/api/invoicing/groups/:id', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    await invoicing.removeGroup(Number(req.params.id));
    res.json({ ok: true });
  });

  app.put('/api/invoicing/groups/:id/entries/:entry', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    await invoicing.addEntry(Number(req.params.id), Number(req.params.entry));
    res.json({ ok: true });
  });

  app.delete('/api/invoicing/groups/:id/entries/:entry', async (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    await invoicing.removeEntry(Number(req.params.id), Number(req.params.entry));
    res.json({ ok: true });
  });

  // Open pages ask this every few seconds, which also keeps the checks frequent.
  app.get('/api/sync', (req, res) => {
    if (!req.session) return res.status(401).json({ error: 'login_required' });
    res.json(sync.getState());
  });

  // --- Docs ---

  const servers = [{ url: basePath || '/' }];

  app.get('/api/openapi.json', (req, res) => res.json({ ...openapi, servers }));
  app.use('/api/docs', swaggerUi.serve, swaggerUi.setup({ ...openapi, servers }, { customSiteTitle: 'Bullet API' }));

  app.use('/api', (req, res) => res.status(404).json({ error: 'not_found' }));

  app.use((err, req, res, next) => {
    if (res.headersSent) return next(err);
    if (err instanceof App2DoNotConfiguredError) {
      return res.status(503).json({ error: 'app2do_not_configured' });
    }
    if (err instanceof App2DoNotConnectedError) {
      return res.status(409).json({ error: 'app2do_not_connected' });
    }
    if (err instanceof App2DoModeNotChangedError) {
      console.error(err.message);
      return res.status(502).json({ error: 'mode_not_changed' });
    }
    if (err instanceof InvoicingError) {
      return res.status(err.status).json({ error: err.code });
    }
    if (err instanceof NoDownloadError) {
      return res.status(404).json({ error: 'no_download' });
    }
    if (err instanceof DownloadRunningError) {
      return res.status(409).json({ error: 'download_running' });
    }
    if (err instanceof App2DoNoAccessError) {
      console.error(err.message);
      return res.status(403).json({ error: 'app2do_no_access' });
    }
    if (err instanceof App2DoRejectedError) {
      return res.status(502).json({ error: 'app2do_rejected' });
    }
    if (err instanceof App2DoUnavailableError) {
      console.error(err.message, err.cause?.message ?? '');
      return res.status(502).json({ error: 'app2do_unavailable' });
    }
    // Body-parser errors carry the raw body (which may hold a password): don't log them.
    if (err.status >= 400 && err.status < 500) {
      return res.status(err.status).json({ error: 'bad_request' });
    }
    console.error(err);
    res.status(500).json({ error: 'internal_error' });
  });

  return app;
}

function isFilled(value) {
  return typeof value === 'string' && value.trim() !== '';
}

function readCookie(req, name) {
  for (const part of (req.headers.cookie ?? '').split(';')) {
    const [key, value] = part.trim().split('=');
    if (key === name) return value;
  }
  return null;
}
