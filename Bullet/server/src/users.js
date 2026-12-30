import { pbkdf2, timingSafeEqual } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { promisify } from 'node:util';

// The permission a CyanHouse user needs, given in its Settings → Users.
const PERMISSION = 'Bullet';
// Wrong passwords per user before only the token works for a while, as in CyanHouse.
const MAX_FAILURES = 5;
const FAILURE_WINDOW_MS = 15 * 60 * 1000;

const derive = promisify(pbkdf2);

/**
 * Who may sign in to Bullet: CyanHouse's users (its users.db, only read here, at every
 * sign-in) with the permission above, by their token or the password they set there.
 */
export function createCyanHouseUsers({ file, now = Date.now }) {
  const failures = new Map(); // name -> times of wrong passwords

  function find(name) {
    const db = new DatabaseSync(file, { readOnly: true, timeout: 5000 });
    try {
      return db
        .prepare(
          `SELECT u.token, u.password FROM users u JOIN user_permissions p
           ON p.user = u.name AND p.name = ? AND p.value <> 0 WHERE u.name = ?`,
        )
        .get(PERMISSION, name);
    } finally {
      db.close();
    }
  }

  return async function authenticate(name, password) {
    const user = find(name);
    if (!user) return false;
    if (user.token && isSame(Buffer.from(password), Buffer.from(user.token))) return true;
    if (!user.password) return false;

    const recent = (failures.get(name) ?? []).filter((time) => now() - time < FAILURE_WINDOW_MS);
    // Counted before the slow check, so that many tries at once don't slip through.
    failures.set(name, [...recent, now()]);
    if (recent.length >= MAX_FAILURES) {
      failures.set(name, recent);
      return false;
    }
    if (!(await matchesHash(password, user.password))) return false;
    failures.delete(name);
    return true;
  };
}

/** For development without CyanHouse: 'name:password,name:password'. */
export function createDevelopmentUsers(list) {
  const users = new Map(
    list.split(',').filter(Boolean).map((entry) => {
      const [name, ...password] = entry.split(':');
      return [name.trim(), password.join(':')];
    }),
  );
  return (name, password) => Boolean(password) && users.get(name) === password;
}

/** CyanHouse's api/passwords.py: "pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>". */
async function matchesHash(password, stored) {
  const [method, iterations, salt, hash] = stored.split('$');
  if (method !== 'pbkdf2_sha256' || !/^\d+$/.test(iterations) || !/^[0-9a-f]{64}$/.test(hash)) return false;
  const made = await derive(password, Buffer.from(salt, 'hex'), Number(iterations), 32, 'sha256');
  return timingSafeEqual(made, Buffer.from(hash, 'hex'));
}

const isSame = (a, b) => a.length === b.length && timingSafeEqual(a, b);
