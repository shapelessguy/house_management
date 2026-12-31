import { createHash, randomBytes } from 'node:crypto';
import { readFileSync, renameSync, writeFileSync } from 'node:fs';

export const SESSION_TTL_MS = 5 * 60 * 60 * 1000;

const hash = (id) => createHash('sha256').update(id).digest('base64url');

/**
 * The browser holds a random id, the server only its hash. With a `file` the sessions outlive a
 * restart of the server; what is in there can't be used to sign in.
 */
export function createSessionStore({ ttlMs = SESSION_TTL_MS, file } = {}) {
  const sessions = new Map(file ? read(file) : []); // hash of the id: { username, expiresAt }

  function save() {
    if (!file) return;
    try {
      writeFileSync(`${file}.new`, JSON.stringify([...sessions]), { mode: 0o600 });
      renameSync(`${file}.new`, file);
    } catch (err) {
      console.error('Cannot save the sessions:', err.message); // they still work until a restart
    }
  }

  function removeExpired() {
    const now = Date.now();
    for (const [key, session] of sessions) {
      if (session.expiresAt <= now) sessions.delete(key);
    }
  }

  return {
    create(data) {
      removeExpired();
      const id = randomBytes(32).toString('base64url');
      sessions.set(hash(id), { ...data, expiresAt: Date.now() + ttlMs });
      save();
      return id;
    },
    get(id) {
      const session = sessions.get(hash(id));
      return session && session.expiresAt > Date.now() ? session : null;
    },
    delete(id) {
      if (sessions.delete(hash(id))) save();
    },
  };
}

function read(file) {
  try {
    return JSON.parse(readFileSync(file, 'utf8'));
  } catch (err) {
    if (err.code !== 'ENOENT') console.error('Cannot read the saved sessions:', err.message);
    return [];
  }
}
