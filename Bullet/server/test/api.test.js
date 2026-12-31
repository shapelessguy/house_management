import assert from 'node:assert/strict';
import { pbkdf2Sync } from 'node:crypto';
import { mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { after, before, beforeEach, test } from 'node:test';
import { createApp } from '../src/app.js';
import { App2DoMethodBlockedError, createApp2DoClient } from '../src/app2do.js';
import { createApp2DoConnection } from '../src/connection.js';
import { createDeclarationsTable } from '../src/declarationsTable.js';
import { createDeclarationsDownloader, toCsv } from '../src/declarationsDownload.js';
import { createInvoicing } from '../src/invoicing.js';
import { openapi } from '../src/openapi.js';
import { createSessionStore } from '../src/sessions.js';
import { createSync } from '../src/sync.js';
import { createCyanHouseUsers, createDevelopmentUsers } from '../src/users.js';

// Stands in for App2Do, so the tests never touch the real service.
let calls = [];
let otherData; // the fake's mode flag: 1 = real
let ignoreModeChange;
let declarations; // the fake's list, instead of five fixed ones
let listsDown; // the fake's lists answer with an error
let openCountOff; // the fake counts every declaration as not released
let duplicateRow; // the fake repeats a declaration, as when a save shifts the pages
let layout; // the form's layout
let form; // the fake's single declaration
let user; // overrides for the fake's user info
const fakeApp2Do = createServer(async (req, res) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  const body = JSON.parse(raw);
  const method = req.url.replace('/LimesWS/Autenticazione/', '');
  calls.push({ method, body, headers: req.headers });

  const json = (data) => res.setHeader('Content-Type', 'application/json').end(JSON.stringify(data));
  if (method === 'Login') {
    if (body.userName === 'down') return res.writeHead(500).end();
    if (body.password !== 'service-password') return json({ check: false });
    res.setHeader('Set-Cookie', ['APP2DOCookie=abc==; path=/', 'REMEMBERAPP2DO=; path=/']);
    if (body.userName === 'otp-account') return json({ check: true, tkn: 'provisional', secontAuth: 'S' });
    return json({ check: true, tkn: 'full-token' });
  }
  if (method === 'VerifyOTP') {
    return json(body.otp === '123456' ? { check: true, tkn: 'otp-token' } : { check: false });
  }
  if (method === 'GetUserCredentialSingleWin') {
    if (!req.headers.authorization || otherData === 'expired') return res.writeHead(204).end();
    const all = { 'DAU/BolletteRiepilogo.html': { filter: 'X=1' } };
    return json({ un: 'account', cr: { otherData, socID: 7, sedeID: '3' }, all, ...user });
  }
  if (method === '/LimesWS/common/updateAmbiente') {
    if (!ignoreModeChange) otherData = Number(body.flgAmbienteReale);
    return json(true);
  }
  if (method === '/LimesWS/dau/getBolletta') {
    if (!req.headers.authorization) return res.writeHead(500).end();
    return form ? json(form) : res.writeHead(204).end();
  }
  if (method === '/LimesWS/dau/GetJQGridRowsRiepilogoBollette') {
    const [, listType] = /FNT_RiepilogoBolle\('(\w+)'/.exec(body.strJSON);
    if (!req.headers.referer?.includes(`/App2Do/DAU/BolletteRiepilogo.html?f=${listType}&`)) {
      return res.writeHead(500).end();
    }
    const { iPageIndex: page, iPageSize: size } = body;
    const query = JSON.parse(body.strJSON);
    const all = Array.from({ length: 5 }, (_, i) => ({ BT_ID: 5 - i, NAME: `à;"${i}` }));
    if (duplicateRow) all[2] = all[1];
    if (listsDown) return res.writeHead(500).end();
    const list = (declarations ?? all).filter(toFilter(query.strSearchFilter));
    const rows = list.slice((page - 1) * size, page * size);
    // The real list is Windows-1252 too.
    return res.end(Buffer.from(JSON.stringify({ page, total: 3, records: list.length, rows }), 'latin1'));
  }
  return json(true);
});

/** The three searches Bullet may make. */
function toFilter(search) {
  if (!search) return () => true;
  if (search === "(_Svincolo is null or _Svincolo not like '%SVINCOLAT%')") {
    return (row) => openCountOff || !row._Svincolo?.includes('SVINCOLAT');
  }
  const [, operator, y, m, d, time] = /^BT_DT_AGG (>=?) '(\d{4})(\d\d)(\d\d) ([\d:.]+)'$/.exec(search);
  const from = `${y}-${m}-${d} ${time}`;
  return (row) => (operator === '>' ? row.BT_DT_AGG > from : row.BT_DT_AGG >= from);
}

let app2do;
let dataDirectory;
const servers = [fakeApp2Do];
const listen = (s) =>
  new Promise((done) => s.listen(0, '127.0.0.1', () => done(`http://127.0.0.1:${s.address().port}`)));

before(async () => {
  dataDirectory = await mkdtemp(path.join(tmpdir(), 'bullet-test-'));
  app2do = createApp2DoClient({ baseUrl: await listen(fakeApp2Do) });
});
after(async () => {
  servers.forEach((s) => s.close());
  await rm(dataDirectory, { recursive: true });
});
beforeEach(() => {
  calls = [];
  otherData = 1;
  ignoreModeChange = false;
  declarations = null;
  listsDown = false;
  openCountOff = false;
  duplicateRow = false;
  form = null;
  layout = { pages: null };
  user = {};
});

const testUsers = createDevelopmentUsers('anna:anna-password,bruno:bruno-password');

/** Starts Bullet with the given App2Do account and returns a request function for it. */
async function startBullet({ username = 'account', password = 'service-password', directory = dataDirectory, authenticate = testUsers, basePath } = {}) {
  const connection = createApp2DoConnection({ app2do, username, password });
  const downloads = createDeclarationsDownloader({
    connection,
    directory,
    pageSize: 2,
    updateSize: 3,
  });
  const sync = createSync({ connection, downloads, intervalMs: 20, idleMs: 300, idleIntervalMs: 600 });
  const declarationsTable = createDeclarationsTable({ directory });
  const app = createApp({
    connection,
    downloadDeclarations: downloads.download,
    sync,
    declarations: declarationsTable,
    formLayout: { get: async () => layout },
    invoicing: createInvoicing({ file: path.join(directory, 'invoicing-groups.json'), declarations: declarationsTable }),
    authenticate,
    basePath,
    sessions: createSessionStore(),
  });
  const server = createServer(app);
  servers.push(server);
  const base = await listen(server);

  async function request(path, { method = 'POST', body, cookie, headers } = {}) {
    const res = await fetch(base + path, {
      method: body ? method : 'GET',
      headers: { 'Content-Type': 'application/json', ...(cookie && { Cookie: cookie }), ...headers },
      body: body && JSON.stringify(body),
    });
    const setCookie = res.headers.get('set-cookie');
    return { status: res.status, data: await res.json(), setCookie, cookie: setCookie?.split(';')[0] };
  }
  const signIn = async () =>
    (await request('/api/login', { body: { username: 'anna', password: 'anna-password' } })).cookie;
  return { app, base, request, signIn, sync };
}

test('signs Bullet users in and out without contacting App2Do', async () => {
  const { request } = await startBullet();
  for (const username of ['anna', 'bruno']) {
    const login = await request('/api/login', { body: { username, password: `${username}-password` } });
    assert.deepEqual(login.data, { status: 'authenticated', username });
    assert.match(login.setCookie, /HttpOnly/);
    assert.match(login.setCookie, /SameSite=Strict/);

    const { cookie } = login;
    assert.deepEqual((await request('/api/session', { cookie })).data, login.data);
    await request('/api/logout', { body: {}, cookie });
    assert.equal((await request('/api/session', { cookie })).data.status, 'anonymous');
  }
  assert.equal(calls.length, 0);
});

test('rejects anyone not on the Bullet list, including the App2Do account', async () => {
  const { request } = await startBullet();
  const attempts = [
    ['anna', 'wrong'],
    ['nobody', '123'],
    ['constructor', '123'],
    ['account', 'service-password'],
  ];
  for (const [username, password] of attempts) {
    const res = await request('/api/login', { body: { username, password } });
    assert.equal(res.status, 401);
    assert.equal(res.setCookie, null);
  }
  for (const body of [{}, { username: 'anna', password: '' }, { username: { a: 1 }, password: '123' }]) {
    assert.equal((await request('/api/login', { body })).status, 400);
  }
});

test("signs in CyanHouse's users who have the Bullet permission", async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-users-'));
  t.after(() => rm(directory, { recursive: true }));
  const file = path.join(directory, 'users.db');
  const hash = (password) =>
    `pbkdf2_sha256$1000$abcd$${pbkdf2Sync(password, Buffer.from('abcd', 'hex'), 1000, 32, 'sha256').toString('hex')}`;
  const db = new DatabaseSync(file);
  db.exec(`CREATE TABLE users (name TEXT PRIMARY KEY, token TEXT NOT NULL, password TEXT);
    CREATE TABLE user_permissions (user TEXT, name TEXT, value REAL);`);
  const add = (name, permission, value = 1) => {
    db.prepare('INSERT INTO users VALUES (?, ?, ?)').run(name, `${name}-token`, hash('Password1'));
    db.prepare('INSERT INTO user_permissions VALUES (?, ?, ?)').run(name, permission, value);
  };
  add('allowed', 'Bullet');
  add('off', 'Bullet', 0);
  add('other', 'Lansi');
  db.prepare("INSERT INTO users VALUES ('tokenonly', 'tokenonly-token', NULL)").run();
  db.prepare("INSERT INTO user_permissions VALUES ('tokenonly', 'Bullet', 1)").run();

  let time = 0;
  const authenticate = createCyanHouseUsers({ file, now: () => time });
  const { request } = await startBullet({ authenticate, basePath: '/bullet' });
  const login = (username, password) => request('/api/login', { body: { username, password } });

  const ok = await login('allowed', 'Password1');
  assert.equal(ok.status, 200);
  assert.match(ok.setCookie, /Path=\/bullet;/);
  assert.equal((await login('allowed', 'allowed-token')).status, 200);
  assert.equal((await login('tokenonly', 'tokenonly-token')).status, 200);
  for (const [name, password] of [['off', 'Password1'], ['other', 'other-token'], ['nobody', 'x'], ['tokenonly', 'null']]) {
    assert.equal((await login(name, password)).status, 401, name);
  }

  // Five wrong passwords, also at once: then only the token works, for 15 minutes.
  await Promise.all(Array.from({ length: 8 }, () => login('allowed', 'wrong')));
  assert.equal((await login('allowed', 'Password1')).status, 401);
  assert.equal((await login('allowed', 'allowed-token')).status, 200);
  time += 15 * 60 * 1000;
  assert.equal((await login('allowed', 'Password1')).status, 200);

  // Taking the permission away works at once.
  db.exec("DELETE FROM user_permissions WHERE user = 'allowed'");
  assert.equal((await login('allowed', 'Password1')).status, 401);
  db.close();
});

test('refuses every App2Do route without a Bullet login', async () => {
  const { request } = await startBullet();
  assert.equal((await request('/api/app2do/status')).status, 401);
  assert.equal((await request('/api/app2do/mode')).status, 401);
  const setMode = await request('/api/app2do/mode', { method: 'PUT', body: { mode: 'virtual' } });
  assert.equal(setMode.status, 401);
  for (const action of ['connect', 'otp', 'disconnect', 'declarations/download']) {
    assert.equal((await request(`/api/app2do/${action}`, { body: { otp: '123456' } })).status, 401);
  }
  assert.equal(calls.length, 0);
});

test('connects with the .env account once, and disconnects', async () => {
  const { request, signIn } = await startBullet();
  const cookie = await signIn();
  assert.equal((await request('/api/app2do/status', { cookie })).data.status, 'disconnected');

  const connect = () => request('/api/app2do/connect', { body: {}, cookie });
  const results = await Promise.all([connect(), connect()]);
  results.push(await connect());
  for (const { data } of results) assert.deepEqual(data, { status: 'connected' });
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].body, {
    userName: 'account',
    password: 'service-password',
    createPersistentCookie: false,
    TimeOut: 300,
  });

  const { data } = await request('/api/app2do/disconnect', { body: {}, cookie });
  assert.equal(data.status, 'disconnected');
  assert.equal(calls.at(-1).method, 'Logout');
  assert.equal(calls.at(-1).headers.authorization, 'Bearer full-token');
  assert.equal(calls.at(-1).headers.cookie, 'APP2DOCookie=abc==');
});

test('asks for the one-time code before being connected', async () => {
  const { request, signIn } = await startBullet({ username: 'otp-account' });
  const cookie = await signIn();
  const sendOtp = (otp) => request('/api/app2do/otp', { body: { otp }, cookie });

  assert.equal((await sendOtp('123456')).status, 409);
  const connect = await request('/api/app2do/connect', { body: {}, cookie });
  assert.equal(connect.data.status, 'otp_required');
  assert.equal((await sendOtp('000000')).data.error, 'invalid_otp');
  assert.equal((await sendOtp('123456')).data.status, 'connected');
  assert.equal(calls.at(-1).headers.authorization, 'Bearer provisional');
});

test('explains why App2Do cannot be connected', async () => {
  const cases = [
    [{ username: '', password: '' }, 503, 'app2do_not_configured'],
    [{ password: 'wrong' }, 502, 'app2do_rejected'],
    [{ username: 'down' }, 502, 'app2do_unavailable'],
  ];
  for (const [account, status, error] of cases) {
    const { request, signIn } = await startBullet(account);
    const res = await request('/api/app2do/connect', { body: {}, cookie: await signIn() });
    assert.equal(res.status, status);
    assert.deepEqual(res.data, { error });
  }
});

async function startConnected() {
  const { request, signIn } = await startBullet();
  const cookie = await signIn();
  await request('/api/app2do/connect', { body: {}, cookie });
  calls = [];
  return {
    getMode: () => request('/api/app2do/mode', { cookie }),
    setMode: (body) => request('/api/app2do/mode', { method: 'PUT', body, cookie }),
    download: (body = { kind: 'import' }) =>
      request('/api/app2do/declarations/download', { body, cookie }),
    status: async () => (await request('/api/app2do/status', { cookie })).data.status,
  };
}

test('reads the mode, and never takes an unclear answer for virtual', async () => {
  const { getMode, status } = await startConnected();
  const cases = [[1, 'real'], ['1', 'real'], [0, 'virtual'], ['0', 'virtual']];
  for (const unclear of [undefined, null, '', 2, true, false]) cases.push([unclear, 'unknown']);
  for (const [flag, mode] of cases) {
    otherData = flag;
    assert.deepEqual((await getMode()).data, { mode });
  }

  otherData = 'expired';
  const expired = await getMode();
  assert.equal(expired.status, 409);
  assert.equal(expired.data.error, 'app2do_not_connected');
  assert.equal(await status(), 'disconnected');
});

test('switches the mode with only the flag App2Do expects', async () => {
  const { getMode, setMode } = await startConnected();
  assert.deepEqual((await setMode({ mode: 'virtual' })).data, { mode: 'virtual' });
  const change = calls.find((call) => call.method.endsWith('updateAmbiente'));
  assert.deepEqual(change.body, { flgAmbienteReale: '0' });
  assert.equal(change.headers.authorization, 'Bearer full-token');
  assert.equal((await getMode()).data.mode, 'virtual');

  assert.deepEqual((await setMode({ mode: 'real', confirmReal: true })).data, { mode: 'real' });
});

test('the regular check follows the mode App2Do is in, without extra requests', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-mode-'));
  const { request, signIn, sync } = await startBullet({ directory });
  t.after(async () => {
    await sync.stop();
    await rm(directory, { recursive: true, force: true, maxRetries: 5 });
  });
  const cookie = await signIn();
  const state = async () => (await request('/api/sync', { cookie })).data.app2do;
  const reaches = async (wanted) => {
    let last;
    for (let i = 0; i < 300; i += 1) {
      last = await state();
      if (last.mode === wanted) return last;
      await new Promise((done) => setTimeout(done, 5));
    }
    return assert.fail(`${JSON.stringify(last)} instead of ${wanted}`);
  };
  assert.deepEqual(await state(), { status: 'disconnected', mode: null, checkedAt: null });

  declarations = [{ BT_ID: 1, BT_DT_AGG: '2026-02-01 08:00:00.123' }];
  sync.start();
  const real = await reaches('real');
  assert.equal(real.status, 'connected');
  assert.ok(Date.now() - Date.parse(real.checkedAt) < 5000);

  // Somebody switches it on App2Do's own page.
  otherData = 0;
  await reaches('virtual');
  otherData = 'odd';
  await reaches('unknown');
  otherData = 1;
  await reaches('real');
  // Only the sign-in, the user info and the lists: the mode has no request of its own.
  assert.ok(calls.every(({ method, body }) => method !== 'GetUserCredentialSingleWin' || body.strPath === ''));

  // Switched in Bullet: known at once.
  await request('/api/app2do/mode', { method: 'PUT', body: { mode: 'virtual' }, cookie });
  assert.equal((await state()).mode, 'virtual');

  // Without fresh checks the last answer does not count for long.
  await sync.stop();
  await new Promise((done) => setTimeout(done, 100));
  assert.equal((await state()).mode, null);

  await request('/api/app2do/disconnect', { body: {}, cookie });
  assert.deepEqual(await state(), { status: 'disconnected', mode: null, checkedAt: null });
});

test('a mode that cannot be read is unknown, and an old answer never replaces a newer one', async () => {
  const answers = [];
  const fake = {
    login: async () => ({ token: 't', cookie: '', otpRequired: false }),
    getMode: () => new Promise((resolve, reject) => answers.push({ resolve, reject })),
  };
  const connection = createApp2DoConnection({ app2do: fake, username: 'a', password: 'b' });
  await connection.connect();
  const older = connection.getMode();
  const newer = connection.getMode();
  answers[1].resolve('real');
  await newer;
  answers[0].resolve('virtual');
  await older;
  assert.equal(connection.lastMode(1000).mode, 'real');

  const failing = connection.getMode();
  answers[2].reject(new Error('down'));
  await assert.rejects(failing);
  assert.equal(connection.lastMode(1000).mode, 'unknown');
});

test('refuses real mode without confirmation, and invalid modes', async () => {
  const { setMode } = await startConnected();
  for (const body of [{ mode: 'real' }, { mode: 'real', confirmReal: 'true' }]) {
    assert.equal((await setMode(body)).data.error, 'real_mode_not_confirmed');
  }
  for (const body of [{}, { mode: 'toString' }, { mode: 0 }]) {
    assert.equal((await setMode(body)).data.error, 'invalid_mode');
  }
  assert.equal(calls.length, 0);
});

test('reports when App2Do says yes but does not switch', async () => {
  const { setMode } = await startConnected();
  ignoreModeChange = true;
  const res = await setMode({ mode: 'virtual' });
  assert.equal(res.status, 502);
  assert.equal(res.data.error, 'mode_not_changed');
});

test('needs an App2Do connection to read or switch the mode', async () => {
  const { request, signIn } = await startBullet();
  const cookie = await signIn();
  assert.equal((await request('/api/app2do/mode', { cookie })).status, 409);
  const res = await request('/api/app2do/mode', { method: 'PUT', body: { mode: 'virtual' }, cookie });
  assert.equal(res.status, 409);
  assert.equal(calls.length, 0);
});

test('downloads every page of the import declarations, only reading', async () => {
  const { download } = await startConnected();
  const [res, second] = await Promise.all([download(), download()]);
  const done = res.status === 200 ? res : second;
  const refused = res.status === 200 ? second : res;
  assert.equal(refused.data.error, 'download_running');
  assert.equal(done.data.mode, 'real');
  assert.deepEqual([done.data.rows, done.data.full, done.data.changes], [5, true, null]);
  assert.equal(calls.filter((call) => call.body.iPageSize).length, 3);

  const [json, csv] = await Promise.all(
    done.data.files.map((file) => readFile(path.join(dataDirectory, file), 'utf8')),
  );
  assert.deepEqual(JSON.parse(json).map((row) => row.BT_ID), [5, 4, 3, 2, 1]);
  assert.equal(csv.split('\r\n')[1], '5;"à;""0"');

  assert.deepEqual(
    [...new Set(calls.map((call) => call.method))],
    ['GetUserCredentialSingleWin', '/LimesWS/dau/GetJQGridRowsRiepilogoBollette'],
  );
  const query = JSON.parse(calls.at(-1).body.strJSON);
  assert.equal(query.strTableName, "dbo.FNT_RiepilogoBolle('IMP_XML',0,1,0,3,0,0,'') ");
  assert.equal(query.strFilter, 'X=1');
  assert.equal(query.DBID, '7');
});

test('downloads the export list, and another environment without switching App2Do', async () => {
  const { download } = await startConnected();
  const source = () => JSON.parse(calls.at(-1).body.strJSON).strTableName;

  const real = await download({ kind: 'export' });
  assert.deepEqual([real.data.kind, real.data.mode, real.data.rows], ['export', 'real', 5]);
  assert.match(real.data.files[0], /^export-declarations_real_/);
  assert.equal(source(), "dbo.FNT_RiepilogoBolle('ET_XML',0,1,0,3,0,0,'') ");

  const virtual = await download({ kind: 'export', mode: 'virtual' });
  assert.equal(virtual.data.mode, 'virtual');
  assert.equal(source(), "dbo.FNT_RiepilogoBolle('ET_XML',0,0,0,3,0,0,'') ");
  assert.equal(otherData, 1);
  assert.ok(!calls.some((call) => call.method.endsWith('updateAmbiente')));

  calls = [];
  for (const body of [{}, { kind: 'toString' }, { kind: 'export', mode: 'other' }, { kind: ['export'] }, { kind: 'export', full: 'yes' }]) {
    assert.equal((await download(body)).data.error, 'invalid_list');
  }
  assert.equal(calls.length, 0);
});

test('a new download replaces the previous one of that list, unless it is incomplete', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-replace-'));
  t.after(() => rm(directory, { recursive: true }));
  const kept = 'import-declarations_real_2026-01-01T10-00-00.json';
  await writeFile(path.join(directory, kept), '[]');
  t.mock.timers.enable({ apis: ['Date'], now: Date.parse('2026-02-01T10:00:00Z') });
  const { request, signIn } = await startBullet({ directory });
  const cookie = await signIn();
  await request('/api/app2do/connect', { body: {}, cookie });
  const download = (kind) => request('/api/app2do/declarations/download', { body: { kind }, cookie });

  const first = await download('import');
  const other = await download('export');
  t.mock.timers.tick(5000);
  const second = await download('import');
  assert.notDeepEqual(first.data.files, second.data.files);
  const expected = [kept, 'downloads.json', ...other.data.files, ...second.data.files].sort();
  assert.deepEqual((await readdir(directory)).sort(), expected);

  t.mock.timers.tick(5000);
  duplicateRow = true;
  const incomplete = await download('import');
  assert.deepEqual([incomplete.status, incomplete.data.error], [502, 'app2do_unavailable']);
  assert.deepEqual((await readdir(directory)).sort(), expected);
});

test('updates an earlier copy from the newest rows, or reads all when that does not add up', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-update-'));
  t.after(() => rm(directory, { recursive: true }));
  t.mock.timers.enable({ apis: ['Date'], now: Date.parse('2026-02-01T10:00:00Z') });
  const { request, signIn } = await startBullet({ directory });
  const cookie = await signIn();
  await request('/api/app2do/connect', { body: {}, cookie });
  // Returns the outcome, the saved ids with their status, and the page sizes asked for.
  const update = async (options) => {
    t.mock.timers.tick(5000);
    calls = [];
    const { data } = await request('/api/app2do/declarations/download', { body: { kind: 'import', ...options }, cookie });
    const saved = JSON.parse(await readFile(path.join(directory, data.files[0]), 'utf8'));
    return {
      full: data.full,
      changes: data.changes && Object.values(data.changes),
      saved: saved.map((row) => row.BT_ID + row.S).join(' '),
      sizes: calls.filter((call) => call.body.iPageSize).map((call) => call.body.iPageSize),
    };
  };
  const row = (id, S, time = '07:00:00.1') => ({ BT_ID: id, S, BT_DT_AGG: `2026-02-01 ${time}` });

  // Not in the order of the ids, as in App2Do: 3 comes last.
  declarations = [row(7, 'a', '08:00:00.5'), row(6, 'a'), row(5, 'a'), row(4, 'a'), row(2, 'a'), row(3, 'a')];
  assert.equal((await update()).full, true);

  // One new, one changed without a new date, and an old one changed with a new date.
  declarations = [row(8, 'a', '09:00:00.1'), row(7, 'b', '08:00:00.5'), row(6, 'a'), row(5, 'a'), row(4, 'a'), row(2, 'a'), row(3, 'b', '09:00:00.2')];
  assert.deepEqual(await update(), { full: false, changes: [1, 2, 0], saved: '8a 7b 6a 5a 4a 2a 3b', sizes: [3, 3] });
  const filters = calls.filter((call) => call.body.strJSON).map((call) => JSON.parse(call.body.strJSON).strSearchFilter);
  assert.deepEqual(filters.sort(), ['', "BT_DT_AGG >= '20260201 08:00:00'"]);

  assert.deepEqual((await update()).changes, [0, 0, 0]);

  // Deleted among the newest.
  declarations = declarations.filter(({ BT_ID }) => BT_ID !== 7);
  assert.deepEqual(await update(), { full: false, changes: [0, 0, 1], saved: '8a 6a 5a 4a 2a 3b', sizes: [3, 3] });

  // Deleted further back: only the total gives it away.
  declarations = declarations.filter(({ BT_ID }) => BT_ID !== 2);
  assert.deepEqual(await update(), { full: true, changes: [0, 0, 1], saved: '8a 6a 5a 4a 3b', sizes: [3, 3, 2, 2, 2] });

  // More new ones than an update reads.
  declarations = [row(12, 'a'), row(11, 'a'), row(10, 'a'), row(9, 'a'), ...declarations];
  assert.deepEqual((await update()).changes, [4, 0, 0]);

  assert.equal((await update({ full: true })).full, true);
});

test('keeps the real lists in sync, less often while no page is open', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-sync-'));
  t.after(() => rm(directory, { recursive: true, force: true, maxRetries: 5 }));
  const { request, signIn, sync: checks } = await startBullet({ directory });
  t.after(() => checks.stop());
  assert.equal((await request('/api/sync')).status, 401);
  const cookie = await signIn();
  const sync = async () => (await request('/api/sync', { cookie })).data;
  const until = async (test, what) => {
    for (let i = 0; i < 300; i += 1) {
      const state = await sync();
      if (await test(state)) return state;
      await new Promise((done) => setTimeout(done, 10));
    }
    return assert.fail(`never ${what}`);
  };
  const inSync = ({ import: a, export: b }) => a.state === 'in_sync' && b.state === 'in_sync';
  const table = async () => {
    const { data } = await request('/api/declarations?mode=real', { cookie });
    return data.rows?.map((row) => `${row.id} ${row.outcomeKey}`).join(', ');
  };
  const shows = (rows) => until(async (state) => inSync(state) && (await table()) === rows, rows);
  const listCalls = () => calls.filter((call) => call.body.iPageSize);
  const row = (id, release, time) => ({ BT_ID: id, _STATO_BOLLETTA: 'T', _Svincolo: release, BT_DT_AGG: time });

  declarations = [5, 4, 3, 2, 1].map((id) => row(id, 'X1 SVINCOLATA', '2026-02-01 08:00:00.123'));
  declarations[0]._Svincolo = ' ';
  checks.start(); // signs in by itself
  await shows('5 accepted, 4 released, 3 released, 2 released, 1 released');

  // Nothing changed: only counts, of one row each.
  await new Promise((done) => setTimeout(done, 100)); // lets the last download's checks settle
  calls = [];
  await until(() => listCalls().length >= 12, 'checked again');
  assert.ok(listCalls().every((call) => call.body.iPageSize === 1));

  // A release that does not move the date, and then a new declaration.
  declarations = declarations.with(0, row(5, 'X2 SVINCOLATA', '2026-02-01 08:00:00.123'));
  await shows('5 released, 4 released, 3 released, 2 released, 1 released');
  declarations = [row(6, ' ', '2026-02-01 09:00:00.5'), ...declarations];
  await shows('6 accepted, 5 released, 4 released, 3 released, 2 released, 1 released');
  // A deletion.
  declarations = declarations.filter(({ BT_ID }) => BT_ID !== 2);
  await shows('6 accepted, 5 released, 4 released, 3 released, 1 released');

  // App2Do fails, and comes back.
  listsDown = true;
  const down = await until((state) => state.import.state === 'not_in_sync', 'not in sync');
  assert.equal(down.import.reason, 'app2do_unavailable');
  listsDown = false;
  await until(inSync, 'back in sync');

  // Counts that no download can settle must not cause downloads forever.
  openCountOff = true;
  await new Promise((done) => setTimeout(done, 400));
  await until(inSync, 'settled');
  calls = [];
  for (let i = 0; i < 10; i += 1) {
    await sync();
    await new Promise((done) => setTimeout(done, 20));
  }
  assert.ok(listCalls().length > 0 && listCalls().every((call) => call.body.iPageSize === 1));
  openCountOff = false;
  await until(inSync, 'in sync');

  // A new day: the whole list, once.
  const recordFile = path.join(directory, 'downloads.json');
  const record = JSON.parse(await readFile(recordFile, 'utf8'));
  record['import real'].fullOn = '2020-01-01';
  await new Promise((done) => setTimeout(done, 100));
  calls = [];
  await writeFile(recordFile, JSON.stringify(record));
  await until(async (state) => inSync(state) && !(await readFile(recordFile, 'utf8')).includes('2020-01-01'), 'daily');
  assert.equal(listCalls().filter((call) => call.body.iPageSize === 2).length, 3);

  // Nobody has the page open: rare checks (6 counts each), which still pick up changes.
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  await wait(400);
  calls = [];
  declarations = [row(7, ' ', '2026-02-01 10:00:00.5'), ...declarations];
  await wait(1300);
  const counts = listCalls().filter((call) => call.body.iPageSize === 1).length;
  assert.ok(counts >= 6 && counts <= 18, `${counts} counts`);
  assert.match(await table(), /^7 accepted, 6 accepted/);

  // A page opens: checked at once, not at the next slow check.
  await until(() => listCalls().length > 0, 'checked');
  await wait(400);
  while (true) {
    calls = [];
    await wait(610);
    if (listCalls().length) break; // a slow check has just been made
  }
  calls = [];
  await sync();
  await wait(100);
  assert.ok(listCalls().length >= 6);
  assert.ok(!Object.keys(record).some((list) => list.includes('virtual')));
});

test('signs in to App2Do by itself, but not again after a refusal, a code or a disconnect', async (t) => {
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  const logins = () => calls.filter((call) => call.method === 'Login').length;
  const start = async (account) => {
    const directory = await mkdtemp(path.join(tmpdir(), 'bullet-signin-'));
    const { request, signIn, sync } = await startBullet({ directory, ...account });
    const cookie = await signIn();
    calls = [];
    sync.start();
    const post = (action, body = {}) => request(`/api/app2do/${action}`, { body, cookie });
    const reaches = async (wanted) => {
      let last;
      for (let i = 0; i < 200; i += 1) {
        last = (await request('/api/sync', { cookie })).data.import;
        if ((last.reason ?? last.state) === wanted) return;
        await wait(10);
      }
      assert.fail(`${JSON.stringify(last)} instead of ${wanted}`);
    };
    const end = async () => {
      await sync.stop();
      await rm(directory, { recursive: true, force: true, maxRetries: 5 });
    };
    return { post, reaches, end };
  };

  declarations = [{ BT_ID: 1, BT_DT_AGG: '2026-02-01 08:00:00.123' }];

  const normal = await start();
  t.after(normal.end);
  await normal.reaches('in_sync');
  assert.equal(logins(), 1);
  // App2Do forgets the login once.
  otherData = 'expired';
  await normal.reaches('app2do_not_connected');
  otherData = 1;
  await normal.reaches('in_sync');
  assert.ok(logins() >= 2);
  // Somebody disconnects: stays so until somebody connects.
  await normal.post('disconnect');
  await normal.reaches('app2do_not_connected');
  let before = logins();
  await wait(200);
  assert.equal(logins(), before);
  await normal.post('connect');
  await normal.reaches('in_sync');
  await normal.end();

  // Refused: one try, and one more for each press of Connect.
  const refused = await start({ password: 'wrong' });
  t.after(refused.end);
  await refused.reaches('app2do_rejected');
  await wait(300);
  assert.equal(logins(), 1);
  assert.equal((await refused.post('connect')).data.error, 'app2do_rejected');
  await wait(200);
  assert.equal(logins(), 2);
  await refused.end();

  const otp = await start({ username: 'otp-account' });
  t.after(otp.end);
  await otp.reaches('app2do_otp_required');
  await wait(200);
  assert.equal(logins(), 1);
  await otp.post('otp', { otp: '123456' });
  await otp.reaches('in_sync');
  await otp.end();

  // App2Do down is not a refusal: tries again, less and less often.
  const down = await start({ username: 'down' });
  t.after(down.end);
  await down.reaches('app2do_unavailable');
  await wait(400);
  before = logins();
  assert.ok(before >= 2 && before <= 8, `${before} logins`);
  await down.end();
});

test('does not read the list without clear access or mode', async () => {
  const { download } = await startConnected();
  const cases = [
    [{ all: {} }, 403, 'app2do_no_access'],
    [{ cr: { otherData: 1, socID: 7, sedeID: "3); DROP" } }, 502, 'app2do_unavailable'],
    [{ cr: { otherData: null, socID: 7, sedeID: 3 } }, 502, 'app2do_unavailable'],
    [{ cr: null }, 409, 'app2do_not_connected'],
  ];
  for (const [override, status, error] of cases) {
    user = override;
    const res = await download();
    assert.equal(res.status, status);
    assert.equal(res.data.error, error);
  }
  assert.ok(calls.every((call) => call.method === 'GetUserCredentialSingleWin'));
});

test('writes CSV that keeps every column and empty values', () => {
  assert.equal(toCsv([{ a: 1, b: null }, { a: 'x\ny', c: 0 }]), '\uFEFFa;b;c\r\n1;;\r\n"x\ny";;0\r\n');
});

test('searches the newest downloaded file without contacting App2Do', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-table-'));
  t.after(() => rm(directory, { recursive: true }));
  const { request, signIn } = await startBullet({ directory });
  const cookie = await signIn();
  const find = (query = '') => request(`/api/declarations${query}`, { cookie });
  const ids = async (query) => (await find(query)).data.rows.map((row) => row.id);

  assert.equal((await request('/api/declarations')).status, 401);
  assert.equal((await find()).data.error, 'no_download');

  const save = (name, rows) => writeFile(path.join(directory, name), JSON.stringify(rows));
  await save('import-declarations_virtual_2026-01-01T10-00-00.json', [{ BT_ID: 99 }]);
  await save('import-declarations_real_2026-01-02T10-00-00.json', [
    { BT_ID: 1, _STATO_BOLLETTA: 'T', BT_C2A: 'ACME Spa', BT_DAACC: '2026-03-05 00:00:00.0', BT_C22B: 1234.5 },
    { BT_ID: 10, _STATO_BOLLETTA: 'Z', BT_C2A: 'Beta', BT_C22B: '20.00' },
    { BT_ID: 2, _STATO_BOLLETTA: 'T', BT_C2A: 'acme gmbh', BT_C22B: 300, BT_USER_NAME: 'hidden' },
  ]);

  const { data } = await find();
  assert.equal(data.mode, 'real');
  assert.equal(data.downloadedAt, '2026-01-02T10:00:00Z');
  assert.deepEqual([data.total, data.matching], [3, 3]);
  assert.deepEqual(data.rows.map((row) => row.id), [10, 2, 1]);
  assert.equal(data.rows[2].status, 'Accettata');
  assert.equal(data.rows[2].acceptedOn, '2026-03-05');

  // Neither are imports and exports.
  assert.equal((await find('?kind=export')).data.error, 'no_download');
  await save('export-declarations_real_2026-01-04T10-00-00.json', [{ BT_ID: 50 }]);
  assert.deepEqual(await ids('?kind=export'), [50]);

  // Real and virtual are never mixed up, whichever file is newer.
  assert.deepEqual(await ids('?mode=virtual'), [99]);
  await save('import-declarations_virtual_2026-01-03T10-00-00.json', [{ BT_ID: 98 }]);
  assert.deepEqual(await ids('?mode=virtual'), [98]);
  assert.deepEqual(await ids('?mode=real'), [10, 2, 1]);
  assert.deepEqual(await ids(), [10, 2, 1]);

  assert.deepEqual(await ids('?search=ACME'), [2, 1]);
  assert.deepEqual(await ids('?search=acme%20spa'), [1]);
  assert.deepEqual(await ids('?search=05/03/2026'), [1]);
  assert.deepEqual(await ids('?search=1.234,5'), [1]);
  assert.deepEqual(await ids('?search=hidden'), []);
  assert.deepEqual(await ids('?sort=invoiceAmount&direction=asc'), [10, 2, 1]);
  assert.deepEqual(await ids('?sort=acceptedOn&direction=desc'), [1, 10, 2]); // empty last
  assert.deepEqual(await ids('?pageSize=2&page=2'), [1]);

  assert.deepEqual(await ids('?sender=acme'), [2, 1]);
  assert.deepEqual(await ids('?sender=spa%20ACME'), [1]);
  assert.deepEqual(await ids('?sender=accettata'), []); // that word is in another column
  assert.deepEqual(await ids('?sender=acme&invoiceAmount=300'), [2]);
  assert.deepEqual(await ids('?search=accettata&acceptedOn=03/2026'), [1]);

  for (const query of ['?kind=other', '?mode=other', '?sender=a&sender=b', `?sender=${'a'.repeat(201)}`, '?sort=BT_ID', '?page=0', '?pageSize=1000', '?direction=x', '?search=a&search=b']) {
    assert.equal((await find(query)).data.error, 'invalid_query', query);
  }
  assert.equal(calls.length, 0);
});

test('finds the declarations of a company and month for invoicing, whatever its spelling', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-invoicing-'));
  t.after(() => rm(directory, { recursive: true }));
  const { request, signIn } = await startBullet({ directory });
  const cookie = await signIn();
  const get = (what, query) => request(`/api/invoicing/${what}?${new URLSearchParams(query)}`, { cookie });
  const row = (id, name, partyId, day) => ({ BT_ID: id, BT_C8A: name, BT_C8_AT_ID: partyId, BT_C2A: 'Sender', BT_DAACC: `${day} 00:00:00.0` });
  await writeFile(
    path.join(directory, 'import-declarations_real_2026-01-02T10-00-00.json'),
    JSON.stringify([
      row(1, 'ACME SRL', 7, '2025-12-31'),
      row(2, 'ACME S.R.L.', 7, '2025-12-01'),
      row(3, 'ACME SRL', 7, '2026-01-01'),
      row(4, 'ACME SRL', 8, '2025-12-31'), // the same name under another id
      row(5, 'ACME SRL HOLDING', 9, '2025-12-05'),
      row(6, '', '', '2025-12-05'),
    ]),
  );
  await writeFile(path.join(directory, 'import-declarations_virtual_2026-01-03T10-00-00.json'), JSON.stringify([row(9, 'ACME SRL', 7, '2025-12-31')]));

  for (const what of ['parties', 'declarations']) {
    assert.equal((await request(`/api/invoicing/${what}`)).status, 401);
  }
  assert.deepEqual((await get('parties', { kind: 'import', role: 'recipient' })).data.parties, [
    { name: 'ACME SRL', months: { '2025-12': 3, '2026-01': 1 } },
    { name: 'ACME SRL HOLDING', months: { '2025-12': 1 } },
    { name: '', months: { '2025-12': 1 } },
  ]);
  const ids = async (query) =>
    (await get('declarations', { kind: 'import', role: 'recipient', month: '2025-12', ...query })).data.rows.map(({ id }) => id);
  assert.deepEqual(await ids({ party: 'ACME SRL' }), [4, 1, 2]);
  assert.deepEqual(await ids({ party: 'ACME S.R.L.' }), [4, 1, 2]);
  assert.deepEqual(await ids({ party: 'ACME SRL', month: '2026-01' }), [3]);
  assert.deepEqual(await ids({ party: '' }), [6]);
  assert.deepEqual(await ids({ party: 'acme' }), []);
  assert.deepEqual(await ids({ party: 'Sender', role: 'sender', month: '2026-01' }), [3]);

  assert.equal((await get('parties', { kind: 'export', role: 'sender' })).data.error, 'no_download');
  assert.equal((await get('parties', { kind: 'import', role: 'constructor' })).data.error, 'invalid_query');
  const valid = { kind: 'import', role: 'sender', party: 'Sender', month: '2026-01' };
  for (const wrong of [{ kind: 'x' }, { role: 'x' }, { month: '2026-13' }, { month: '2026' }, { party: 'a'.repeat(501) }]) {
    assert.equal((await get('declarations', { ...valid, ...wrong })).data.error, 'invalid_query');
  }
  assert.equal(calls.length, 0);
});

test('keeps invoicing groups, with each declaration in one of them at most', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-groups-'));
  t.after(() => rm(directory, { recursive: true }));
  const { request, signIn } = await startBullet({ directory });
  const cookie = await signIn();
  const row = (id, name, day = '2025-12-10') => ({ BT_ID: id, BT_C8A: name, BT_C8_AT_ID: 7, BT_C2A: 'Sender', BT_C2_AT_ID: 1, BT_DAACC: `${day} 00:00:00.0` });
  await writeFile(
    path.join(directory, 'import-declarations_real_2026-01-02T10-00-00.json'),
    JSON.stringify([row(1, 'ACME SRL'), row(2, 'ACME SRL'), row(3, 'ACME S.R.L.'), row(4, 'ACME SRL', '2026-01-01'), { ...row(5, 'OTHER SPA'), BT_C8_AT_ID: 8 }]),
  );
  const url = '/api/invoicing/groups';
  const mine = { kind: 'import', role: 'recipient', parties: ['ACME SRL'], month: '2025-12' };
  const bySender = { ...mine, role: 'sender', parties: ['Sender'] };
  const send = (method, address, body = {}) => request(url + address, { method, body, cookie });
  const inAddress = ({ parties, ...rest }) => new URLSearchParams([...Object.entries(rest), ...parties.map((name) => ['party', name])]);
  const get = async (selection = mine) => (await request(`${url}?${inAddress(selection)}`, { cookie })).data;

  for (const [method, address] of [['POST', ''], ['PATCH', '/1'], ['DELETE', '/1'], ['PUT', '/1/entries/1'], ['DELETE', '/1/entries/1']]) {
    assert.equal((await request(url + address, { method, body: {} })).status, 401);
  }
  assert.equal((await request(url)).status, 401);
  assert.deepEqual(await get(), { groups: [], others: [], taken: {} });

  const first = (await send('POST', '', mine)).data.id;
  const second = (await send('POST', '', { ...mine, parties: ['ACME S.R.L.'] })).data.id; // the same company
  await send('PATCH', `/${first}`, { priceCents: 1250 });
  await send('PATCH', `/${first}`, { unit: 'item' });
  // At once from two groups: one of them gets it.
  const both = await Promise.all([send('PUT', `/${first}/entries/1`), send('PUT', `/${second}/entries/1`)]);
  assert.deepEqual(both.map(({ status }) => status), [200, 409]);
  assert.equal(both[1].data.error, 'entry_taken');
  await send('PUT', `/${first}/entries/1`); // again changes nothing
  await send('PUT', `/${second}/entries/3`);
  assert.deepEqual(await get(), {
    groups: [
      { id: first, number: 1, priceCents: 1250, unit: 'item', entries: [1] },
      { id: second, number: 2, priceCents: null, unit: 'declaration', entries: [3] },
    ],
    others: [],
    taken: {},
  });

  // The same declarations, reached by their sender.
  const other = (await send('POST', '', bySender)).data.id;
  assert.equal((await send('PUT', `/${other}/entries/1`)).data.error, 'entry_taken');
  await send('PUT', `/${other}/entries/2`);
  // Every group that holds one of the declarations is there, from either side.
  assert.deepEqual((await get()).groups.map(({ id, number }) => [id, number]), [[first, 1], [second, 2], [other, 3]]);
  assert.deepEqual((await get(bySender)).groups, (await get()).groups);

  // Several companies: a group may hold declarations of all of them, and is complete from each.
  const spa = { ...mine, parties: ['OTHER SPA'] };
  const both2 = { ...mine, parties: ['OTHER SPA', 'ACME S.R.L.', 'ACME SRL'] };
  const list = (await request(`/api/invoicing/declarations?${inAddress(both2)}`, { cookie })).data;
  assert.deepEqual(list.parties, ['OTHER SPA', 'ACME SRL']);
  assert.deepEqual(list.rows.map(({ id }) => id), [5, 3, 2, 1]);
  assert.deepEqual((await get(spa)).groups, []);
  await send('PUT', `/${first}/entries/5`);
  assert.deepEqual((await get(spa)).groups.map(({ number, entries }) => [number, entries]), [[1, [1, 5]]]);
  assert.deepEqual((await get(spa)).others.map(({ id }) => id), [1]);
  assert.deepEqual((await get(both2)).others, []);
  await send('DELETE', `/${first}/entries/5`);
  for (const parties of [[], Array(31).fill('A'), 'ACME SRL', [1]]) {
    assert.equal((await send('POST', '', { ...mine, parties })).data.error, 'invalid_query');
  }

  // Of another month, unknown, or no number.
  for (const entry of ['4', '99', 'x']) {
    assert.equal((await send('PUT', `/${first}/entries/${entry}`)).data.error, 'entry_not_in_month');
  }
  for (const wrong of [{ priceCents: -1 }, { priceCents: 1.5 }, { priceCents: '5' }, { priceCents: 1e9 }, { unit: 'kilo' }]) {
    assert.equal((await send('PATCH', `/${first}`, wrong)).data.error, 'invalid_group');
  }
  assert.equal((await send('PATCH', '/99', { unit: 'item' })).data.error, 'group_not_found');
  assert.equal((await send('POST', '', { ...mine, month: '2025' })).data.error, 'invalid_query');

  // Kept over a restart.
  const again = await startBullet({ directory });
  const kept = await again.request(`${url}?${inAddress(mine)}`, { cookie: await again.signIn() });
  assert.deepEqual(kept.data, await get());

  // Taken out, or its group removed: free again.
  await send('DELETE', `/${first}/entries/1`);
  assert.equal((await send('PUT', `/${second}/entries/1`)).status, 200);
  await send('DELETE', `/${second}`);
  assert.equal((await send('PUT', `/${first}/entries/3`)).status, 200);
  assert.deepEqual((await get()).groups.map(({ number, entries }) => [number, entries]), [[1, [3]], [2, [2]]]);
  assert.equal(calls.length, 0);
});

test('still reads the groups of a single company', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-groups-'));
  t.after(() => rm(directory, { recursive: true }));
  const file = path.join(directory, 'groups.json');
  const old = { id: 4, number: 3, kind: 'import', role: 'sender', party: 'A', month: '2025-12', priceCents: 5, unit: 'item', entries: [9] };
  await writeFile(file, JSON.stringify({ nextId: 5, groups: [old] }));
  const declarations = { findByParties: async () => ({ rows: [{ id: 9 }], spellings: ['A'] }), getRows: async () => [] };
  const invoicing = createInvoicing({ file, declarations });
  const selection = { kind: 'import', role: 'sender', parties: ['A'], month: '2025-12' };
  const expected = { id: 4, number: 1, priceCents: 5, unit: 'item', entries: [9] };
  assert.deepEqual((await invoicing.getGroups(selection)).groups, [expected]);
  assert.deepEqual(await invoicing.addGroup(selection), { id: 5 });
  const again = createInvoicing({ file, declarations });
  assert.deepEqual((await again.getGroups(selection)).groups[0], expected);
});

test('never overwrites a groups file it cannot read', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-groups-'));
  t.after(() => rm(directory, { recursive: true }));
  const file = path.join(directory, 'groups.json');
  await writeFile(file, '{ broken');
  const invoicing = createInvoicing({ file, declarations: { findByParties: async () => ({ rows: [], spellings: ['A'] }) } });
  await assert.rejects(invoicing.addGroup({ kind: 'import', role: 'sender', parties: ['A'], month: '2025-12' }));
  assert.equal(await readFile(file, 'utf8'), '{ broken');
});

test('gives everything about one declaration', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-details-'));
  t.after(() => rm(directory, { recursive: true }));
  const { request, signIn } = await startBullet({ directory });
  const cookie = await signIn();
  const source = { BT_ID: '7', BE_CODMRN: ' 26IT7 ', BT_MASSAN: '12.5', _Svincolo: 'SVINCOLATA', BT_DT_INSERT: '2026-01-02 03:04:05.0', EMPTY: '  ', NOTHING: null, OTHER: 0 };
  await writeFile(path.join(directory, 'import-declarations_real_2026-01-02T10-00-00.json'), JSON.stringify([source]));

  assert.equal((await request('/api/declarations/7')).status, 401);
  const { data } = await request('/api/declarations/7', { cookie });
  assert.equal(data.row.mrn, '26IT7');
  assert.equal(data.row.netMass, 12.5);
  assert.equal(data.row.release, 'SVINCOLATA');
  assert.equal(data.row.createdOn, '2026-01-02');
  assert.deepEqual(data.raw, { BT_ID: '7', BE_CODMRN: '26IT7', BT_MASSAN: '12.5', _Svincolo: 'SVINCOLATA', BT_DT_INSERT: '2026-01-02 03:04:05.0', OTHER: '0' });
  assert.equal((await request('/api/declarations/8', { cookie })).data.error, 'declaration_not_found');
  assert.equal((await request('/api/declarations/7?kind=other', { cookie })).data.error, 'invalid_query');
  assert.equal((await request('/api/declarations/7?kind=export', { cookie })).data.error, 'no_download');
  // The lists stay as small as they were.
  assert.equal('netMass' in (await request('/api/declarations', { cookie })).data.rows[0], false);
});

test('gives each row the same outcome that decides its colour in App2Do', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-outcome-'));
  t.after(() => rm(directory, { recursive: true }));
  const cases = [
    [{ _STATO_BOLLETTA: 'D' }, 'draft'],
    [{ _STATO_BOLLETTA: 'V' }, 'verified'],
    [{ _STATO_BOLLETTA: 'Z', _Svincolo: 'SVINCOLATA' }, 'cancelled'],
    [{ _STATO_BOLLETTA: 'T' }, 'accepted'],
    [{ _STATO_BOLLETTA: 'T', _Svincolo: 'IN ATTESA DI ESITO' }, 'awaitingRelease'],
    [{ _STATO_BOLLETTA: 'T', _Svincolo: 'ABC123 SVINCOLATA' }, 'released'],
    [{ _STATO_BOLLETTA: 'T', _Svincolo: 'NON SV NON SVINCOLABILE' }, 'notReleasable'],
    [{ _STATO_BOLLETTA: 'T', _Svincolo: 'SVINCOLATA', FF_NOMEFILE: '5-1' }, 'notReleasable'],
    [{ _STATO_BOLLETTA: 'T', BT_FLG_RETTIFICA: '1' }, 'corrected'],
    [{ _STATO_BOLLETTA: 'T', BT_FLG_RETTIFICA: '1', BT_TIPO_OPERAZIONE: 'R' }, 'amendment'],
    [{ _STATO_BOLLETTA: 'T', BT_TIPO_OPERAZIONE: 'A' }, 'cancellation'],
    [{ _STATO_BOLLETTA: 'T', BT_TIPO_OPERAZIONE: 'R', RettificataDogana: '1' }, 'amendedAtCustoms'],
    [{ _STATO_BOLLETTA: 'T', RettificataDogana: '1', AnnullataDogana: '1' }, 'cancelledAtCustoms'],
    [{ _STATO_BOLLETTA: '?' }, 'other'],
  ];
  const rows = cases.map(([row], i) => ({ BT_ID: i, ...row }));
  await writeFile(path.join(directory, 'import-declarations_real_2026-01-02T10-00-00.json'), JSON.stringify(rows));
  const { request, signIn } = await startBullet({ directory });
  const { data } = await request('/api/declarations?direction=asc', { cookie: await signIn() });
  assert.deepEqual(data.rows.map((row) => row.outcomeKey), cases.map(([, outcome]) => outcome));
  assert.deepEqual(data.outcomes[0], { key: 'notReleasable', label: 'Non svincolabile', count: 2 });
});

test('reads all of one declaration from App2Do, and does nothing else there', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-form-'));
  t.after(() => rm(directory, { recursive: true }));
  for (const [kind, mode] of [['import', 'real'], ['export', 'virtual']]) {
    await writeFile(path.join(directory, `${kind}-declarations_${mode}_2026-01-02T10-00-00.json`), '[{"BT_ID":7}]');
  }
  const { request, signIn } = await startBullet({ directory });
  assert.equal((await request('/api/declarations/7/form')).status, 401);
  const cookie = await signIn();
  const read = async (address) => {
    const { status, data } = await request(address, { cookie });
    return data.error ? [status, data.error] : data.declaration;
  };
  assert.equal((await request('/api/form-layout')).status, 401);
  assert.deepEqual(await read('/api/form-layout'), [502, 'no_form_layout']);
  layout = { pages: {}, warnings: [] };
  assert.deepEqual((await request('/api/form-layout', { cookie })).data, layout);
  assert.deepEqual(await read('/api/declarations/7/form'), [409, 'app2do_not_connected']);
  await request('/api/app2do/connect', { body: {}, cookie });

  calls = [];
  form = { BT_ID: '7', BT_FLG_AMBIENTE_REALE: '1', BT_X5: '', BT_C2A: 'à', tblSigilli: [], tblArticoli: [{ BA_S32A: '1', BA_Y1: '', tblContainer: [{ BC_CONTENIT: 'C', BC_TIPO: null }] }] };
  assert.deepEqual(await read('/api/declarations/7/form?kind=import&mode=real'), {
    BT_ID: '7',
    BT_FLG_AMBIENTE_REALE: '1',
    BT_C2A: 'à',
    tblArticoli: [{ BA_S32A: '1', tblContainer: [{ BC_CONTENIT: 'C' }] }],
  });
  assert.deepEqual(calls.map(({ method }) => method), ['GetUserCredentialSingleWin', '/LimesWS/dau/getBolletta']);
  assert.deepEqual(calls[1].body, { IdBolletta: '7', tipoProceduraSerialize: '' });

  // Never shows a declaration of the other environment, or another one, as this one.
  assert.deepEqual(await read('/api/declarations/7/form?kind=export&mode=virtual'), [502, 'app2do_unavailable']);
  form = { BT_ID: '8', tblArticoli: [] };
  assert.deepEqual(await read('/api/declarations/7/form'), [502, 'app2do_unavailable']);
  form = null;
  assert.deepEqual(await read('/api/declarations/7/form'), [404, 'declaration_not_found']);

  // Outside our list App2Do is not even asked.
  calls = [];
  for (const id of ['8', 'x', "7'"]) assert.deepEqual(await read(`/api/declarations/${id}/form`), [404, 'declaration_not_found']);
  assert.deepEqual(await read('/api/declarations/7/form?mode=x'), [400, 'invalid_query']);
  assert.equal(calls.length, 0);
});

test('never sends App2Do methods outside the allowed list', async () => {
  const blocked = [
    'common/UpdateAmbiente',
    'TableAccess/Update',
    'dau/sendBolletta',
    'dau/insertSessioneBolletta',
    'dau/saveBolletta',
    'dau/GetBolletta',
    'TableAccess/GetRecByKey',
    'dau/sendDi',
    'dau/eliminaBolletta',
    'dau/GetJQGridRowsRiepilogoBollette/../sendBolletta',
    'Autenticazione/ChangePsw',
    'Autenticazione/login',
    'Autenticazione/Login/../ChangePsw',
    'Autenticazione/Login?x=1',
    '',
  ];
  for (const method of blocked) {
    await assert.rejects(app2do.call(method), App2DoMethodBlockedError);
  }
  assert.equal(calls.length, 0);
});

test('documents exactly the routes that exist', async () => {
  const { app, base, request } = await startBullet();
  const routes = app.router.stack
    .filter((layer) => layer.route)
    .flatMap(({ route }) => Object.keys(route.methods).map((method) => `${method} ${route.path}`));
  const documented = Object.entries(openapi.paths).flatMap(([path, methods]) =>
    Object.keys(methods).map((method) => `${method} ${path.replaceAll(/\{(\w+)\}/g, ':$1')}`),
  );
  assert.deepEqual(documented.sort(), routes.sort());

  assert.deepEqual((await request('/api/openapi.json')).data, { ...openapi, servers: [{ url: '/' }] });
  const page = await fetch(`${base}/api/docs/`);
  assert.equal(page.status, 200);
  assert.match(await page.text(), /swagger-ui/);
});

test('marks the session cookie Secure only when the browser used HTTPS', async () => {
  const { request } = await startBullet();
  for (const [proto, secure] of [['https', true], ['http', false]]) {
    const { setCookie } = await request('/api/login', {
      body: { username: 'anna', password: 'anna-password' },
      headers: { 'X-Forwarded-Proto': proto },
    });
    assert.equal(/; Secure/.test(setCookie), secure);
  }
});
