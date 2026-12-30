import { randomBytes } from 'node:crypto';

export const SESSION_TTL_MS = 5 * 60 * 60 * 1000;

/**
 * In-memory sessions: the browser only holds a random id, while the App2Do
 * token stays here. Restarting the server logs everybody out.
 */
export function createSessionStore({ ttlMs = SESSION_TTL_MS } = {}) {
  const sessions = new Map();

  function removeExpired() {
    const now = Date.now();
    for (const [id, session] of sessions) {
      if (session.expiresAt <= now) sessions.delete(id);
    }
  }

  return {
    create(data) {
      removeExpired();
      const id = randomBytes(32).toString('base64url');
      sessions.set(id, { ...data, expiresAt: Date.now() + ttlMs });
      return id;
    },
    get(id) {
      const session = sessions.get(id);
      if (!session) return null;
      if (session.expiresAt <= Date.now()) {
        sessions.delete(id);
        return null;
      }
      return session;
    },
    delete(id) {
      sessions.delete(id);
    },
  };
}
