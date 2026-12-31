import { readFile, rename, writeFile } from 'node:fs/promises';

export const UNITS = ['declaration', 'item', 'container'];
export const MAX_PRICE_CENTS = 999_999_999;
export const MAX_PARTIES = 30; // in one selection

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
 * A group belongs to a list and a month, and remembers for which companies it was made:
 * { kind, month, role, parties }. It may hold declarations of any company. A declaration is in one
 * group at most, so that nothing is invoiced twice.
 */
export function createInvoicing({ file, declarations }) {
  let saved = null; // a promise of { nextId, groups }, read once
  let queue = Promise.resolve();

  async function read() {
    try {
      const { nextId, groups } = JSON.parse(await readFile(file, 'utf8'));
      // At first a group was made for a single `party`, and had a `number` of its own.
      return {
        nextId,
        groups: groups.map(({ party, number, ...group }) => ({ ...group, parties: group.parties ?? [party] })),
      };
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

  return {
    /**
     * The groups of a selection { kind, role, parties, month }: those made for one of its companies,
     * and those that hold one of its declarations. Numbered from 1, as they are only told apart there.
     * `others`: the rows of their declarations that are not in the selection.
     * `taken`: declarations of the selection that are in a group of another month, by id.
     */
    async getGroups(selection) {
      const { kind, role, month } = selection;
      const { rows, spellings } = await declarations.findByParties(selection);
      const state = await load();
      const shown = new Set(rows.map(({ id }) => id));
      const groups = state.groups.filter(
        (group) =>
          group.kind === kind &&
          group.month === month &&
          ((group.role === role && group.parties.some((name) => spellings.includes(name))) ||
            group.entries.some((id) => shown.has(id))),
      );
      const taken = {};
      for (const group of state.groups) {
        if (groups.includes(group)) continue;
        for (const id of group.entries) if (shown.has(id)) taken[id] = { month: group.month };
      }
      const elsewhere = groups.flatMap(({ entries }) => entries).filter((id) => !shown.has(id));
      return {
        groups: groups.map(({ id, priceCents, unit, entries }, i) => ({ id, number: i + 1, priceCents, unit, entries })),
        others: await declarations.getRows(kind, elsewhere),
        taken,
      };
    },

    addGroup: ({ kind, role, parties, month }) =>
      change((state) => {
        const group = { id: state.nextId, kind, role, parties, month, priceCents: null, unit: UNITS[0], entries: [] };
        state.nextId += 1;
        state.groups.push(group);
        return { id: group.id };
      }),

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
        const [row] = await declarations.getRows(group.kind, [entry]);
        if (!row?.acceptedOn.startsWith(group.month)) throw new InvoicingError('entry_not_in_month', 400);
        group.entries.push(entry);
      }),

    removeEntry: (id, entry) =>
      change((state) => {
        const group = findGroup(state, id);
        group.entries = group.entries.filter((one) => one !== entry);
      }),
  };
}
