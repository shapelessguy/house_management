import { readFile, rename, writeFile } from 'node:fs/promises';

export const UNITS = ['declaration', 'item', 'container'];
export const MAX_PRICE_CENTS = 999_999_999;

/** A change that cannot be made; `code` is what the page gets. */
export class InvoicingError extends Error {
  constructor(code, status) {
    super(code);
    this.code = code;
    this.status = status;
  }
}

/**
 * Groups of declarations with one price per unit, for all Bullet users, kept in one JSON file.
 * A group belongs to a selection: { kind, role, party, month }. A declaration is in one group at
 * most, whichever selection that belongs to, so that nothing is invoiced twice.
 */
export function createInvoicing({ file, declarations }) {
  let saved = null; // a promise of { nextId, groups }, read once
  let queue = Promise.resolve();

  async function read() {
    try {
      return JSON.parse(await readFile(file, 'utf8'));
    } catch (err) {
      // An unreadable file is an error: starting afresh would overwrite it.
      if (err.code !== 'ENOENT') throw err;
      return { nextId: 1, groups: [] };
    }
  }

  function load() {
    if (!saved) {
      saved = read();
      saved.catch(() => {
        saved = null; // tries again next time
      });
    }
    return saved;
  }

  /** One change after the other. Nothing counts until it is on the disk. */
  function change(edit) {
    const done = queue.then(async () => {
      const next = structuredClone(await load());
      const result = await edit(next);
      await writeFile(`${file}.new`, JSON.stringify(next, null, 1), { mode: 0o600, flush: true });
      await rename(`${file}.new`, file);
      saved = Promise.resolve(next);
      return result;
    });
    queue = done.catch(() => {});
    return done;
  }

  function findGroup({ groups }, id) {
    const group = groups.find((one) => one.id === id);
    if (!group) throw new InvoicingError('group_not_found', 404);
    return group;
  }

  /** The groups of a selection. The company may have been saved under another of its spellings. */
  const groupsOf = ({ groups }, { kind, role, month }, spellings) =>
    groups.filter(
      (group) => group.kind === kind && group.role === role && group.month === month && spellings.includes(group.party),
    );

  return {
    /** `taken`: declarations of the selection that are in a group of another one, by id. */
    async getGroups(selection) {
      const { rows, spellings } = await declarations.findByParty(selection);
      const state = await load();
      const groups = groupsOf(state, selection, spellings);
      const shown = new Set(rows.map(({ id }) => id));
      const taken = {};
      for (const group of state.groups) {
        if (groups.includes(group)) continue;
        const { number, role, party, month } = group;
        for (const id of group.entries) if (shown.has(id)) taken[id] = { number, role, party, month };
      }
      return { groups: groups.map(({ id, number, priceCents, unit, entries }) => ({ id, number, priceCents, unit, entries })), taken };
    },

    async addGroup({ kind, role, party, month }) {
      const { spellings } = await declarations.findByParty({ kind, role, party, month });
      return change((state) => {
        const numbers = groupsOf(state, { kind, role, month }, spellings).map(({ number }) => number);
        const group = {
          id: state.nextId,
          number: Math.max(0, ...numbers) + 1,
          kind,
          role,
          party,
          month,
          priceCents: null,
          unit: UNITS[0],
          entries: [],
        };
        state.nextId += 1;
        state.groups.push(group);
        return { id: group.id };
      });
    },

    /** `values`: { priceCents, unit }, or one of them. */
    updateGroup: (id, values) =>
      change((state) => {
        Object.assign(findGroup(state, id), values);
      }),

    removeGroup: (id) =>
      change((state) => {
        const group = findGroup(state, id);
        state.groups = state.groups.filter((one) => one !== group);
      }),

    addEntry: (id, entry) =>
      change(async (state) => {
        const group = findGroup(state, id);
        const owner = state.groups.find(({ entries }) => entries.includes(entry));
        if (owner === group) return;
        if (owner) throw new InvoicingError('entry_taken', 409);
        const { rows } = await declarations.findByParty(group);
        if (!rows.some((row) => row.id === entry)) throw new InvoicingError('entry_not_in_selection', 400);
        group.entries.push(entry);
      }),

    removeEntry: (id, entry) =>
      change((state) => {
        const group = findGroup(state, id);
        group.entries = group.entries.filter((one) => one !== entry);
      }),
  };
}
