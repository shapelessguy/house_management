import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { createSessionStore } from '../src/sessions.js';

test('keeps logins over a restart, until they end', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-sessions-'));
  t.after(() => rm(directory, { recursive: true }));
  const file = path.join(directory, 'sessions.json');
  t.mock.timers.enable({ apis: ['Date'], now: 1000 });

  const before = createSessionStore({ file });
  const id = before.create({ username: 'anna' });
  const other = before.create({ username: 'bruno' });
  before.delete(other);
  const saved = await readFile(file, 'utf8');
  assert.ok(!saved.includes(id));
  assert.equal((await stat(file)).mode & 0o777, 0o600);

  const after = createSessionStore({ file });
  assert.equal(after.get(id).username, 'anna');
  assert.equal(after.get(other), null);
  const [[key]] = JSON.parse(saved);
  assert.equal(after.get(key), null); // what is saved is no way in

  t.mock.timers.tick(5 * 60 * 60 * 1000 - 1);
  assert.equal(createSessionStore({ file }).get(id).username, 'anna');
  t.mock.timers.tick(1);
  assert.equal(createSessionStore({ file }).get(id), null);

  await writeFile(file, '{broken');
  assert.equal(createSessionStore({ file }).get(id), null);
});
