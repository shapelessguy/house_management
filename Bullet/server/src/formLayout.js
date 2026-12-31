import { createHash } from 'node:crypto';
import { readFile, rename, writeFile } from 'node:fs/promises';
import { parse } from 'parse5';

// App2Do's declaration form, taken from the public files of its own pages, so that Bullet follows
// it when App2Do changes: which fields there are, where they stand, their labels, and for which
// types of declaration they show. The files are only read as text; none of their code is run.

const DAY_MS = 24 * 60 * 60 * 1000;
const FILE_TIMEOUT_MS = 30_000;
const LABELS = 'Locale/LimesDau-it.js';
const VERSION = 4; // of the parts below: a layout saved with another one is read again
// key: [the page, its labels' name in LABELS, its code]
const PAGES = {
  head: ['DAU/BollaTesta.html', 'BollettaTesta', ['DAU/js/BollaTesta.js', 'DAU/js/BollaTestaExt.js']],
  security: ['DAU/BollaSicurezzaTesta.html', 'BollaSicurezzaTesta', []],
  values: ['DAU/BollaValoriExt.html', 'BollettaValori', ['DAU/js/BollaValoriExt.js']],
  item: ['DAU/BollaSingoloExt.html', 'BollaSingolo', ['DAU/js/BollaSingoloExt.js']],
  foot: ['DAU/BollaPiede.html', 'BollettaTesta', ['DAU/js/BollaPiede.js']],
};

// What Bullet has its own version of. The fingerprint is that of App2Do's code when it was compared
// with ours; with another one the page warns. After comparing again, put the new one here (it is in
// the server's log).
const REVIEWED = {
  // client/src/declarationForm.js: isShown()
  rules: ['DAU/js/BolletteCommonXML.js', ['common_refreshTracciatiVisibilita'], '0567be584d0ad224'],
  // client/src/declarationForm.js: calculateValues()
  values: ['DAU/js/BollaValoriExt.js', ['refreshCalcoli', 'refreshAbilitazioneCampi'], 'afb11f69d4c36be7'],
  // app2do.js: getDeclaration()
  call: ['DAU/js/BollettaNuova.js', ['LoadDataBolletta'], '3fe72cea9f9dd5b5'],
};

// App2Do's page fills these in by code.
const OTHER_LABELS = {
  lblVend: 'Venditore',
  lblConsegnatario: 'Consegnatario',
  lblBT_FLG_GROUPAGE: 'Groupage',
  lblProfiloXML: 'Profilo XML',
  lblLanguage: 'Lingua',
  lblNumSingolo: '',
  lblNumSingoloPrefix: '',
};

/** The files of the form can't be read as we know them. */
export class FormUnreadableError extends Error {}

/**
 * Keeps the layout in `file` and compares it with App2Do once a day. When App2Do can't be reached or
 * its files can't be understood, the last good layout stays.
 */
export function createFormLayout({ baseUrl = 'https://www.app2do.it', file, now = Date.now, reviewed = REVIEWED }) {
  let loading = null;
  let checking = null;
  let timer = null;

  const empty = { version: VERSION, pages: null, checkedAt: null, changedAt: null, warnings: [] };
  const load = () =>
    (loading ??= readFile(file, 'utf8')
      .then(JSON.parse)
      .then((state) => (state.version === VERSION ? state : empty))
      .catch((err) => {
        if (err.code !== 'ENOENT') console.error('Cannot read the saved form layout:', err.message);
        return empty;
      }));

  async function save(state) {
    await writeFile(`${file}.new`, JSON.stringify(state));
    await rename(`${file}.new`, file);
    loading = Promise.resolve(state);
    return state;
  }

  async function download(name) {
    const res = await fetch(`${baseUrl}/App2Do/${name}`, { signal: AbortSignal.timeout(FILE_TIMEOUT_MS) });
    if (res.status === 404) throw new FormUnreadableError(`App2Do no longer has ${name}`);
    if (!res.ok) throw new Error(`App2Do answered HTTP ${res.status} for ${name}`);
    return (await res.text()).replace(/^\uFEFF/, '');
  }

  /** Code that is gone tells nothing; the fingerprints below warn about it. */
  const downloadCode = (name) =>
    download(name).catch((err) => {
      if (err instanceof FormUnreadableError) return '';
      throw err;
    });

  async function readForm(before) {
    const labelFile = await download(LABELS);
    const pages = {};
    for (const [key, [name, labels, code]] of Object.entries(PAGES)) {
      const hints = readHints((await Promise.all(code.map(downloadCode))).join('\n'));
      pages[key] = readPage(await download(name), readLabels(labelFile, labels), hints);
      const count = fieldNames(pages[key]).length;
      const known = before?.[key] ? fieldNames(before[key]).length : 0;
      if (count < Math.max(10, known * 0.6)) {
        throw new FormUnreadableError(`Only ${count} fields found in ${name}, ${known} before`);
      }
    }
    return pages;
  }

  async function findWarnings() {
    const warnings = [];
    for (const [key, [name, functions, print]] of Object.entries(reviewed)) {
      const found = fingerprint(await downloadCode(name), functions);
      if (found === print) continue;
      warnings.push(key);
      console.warn(`App2Do changed ${functions.join(', ')} in ${name}: compare it with Bullet's version (${found})`);
    }
    return warnings;
  }

  async function runCheck() {
    const before = await load();
    try {
      const [pages, warnings] = await Promise.all([readForm(before.pages), findWarnings()]);
      const checkedAt = new Date(now()).toISOString();
      const same = JSON.stringify(pages) === JSON.stringify(before.pages);
      if (!same && before.pages) logChanges(before.pages, pages);
      return await save({ version: VERSION, pages, checkedAt, changedAt: same ? before.changedAt : checkedAt, warnings });
    } catch (err) {
      console.error('Cannot check the form of App2Do:', err.message);
      if (!(err instanceof FormUnreadableError)) return before; // tried again in an hour
      return save({ ...before, warnings: [...new Set([...before.warnings, 'unreadable'])] });
    }
  }

  const check = () =>
    (checking ??= runCheck().finally(() => {
      checking = null;
    }));

  async function checkWhenOld() {
    const { checkedAt } = await load();
    if (!checkedAt || now() - Date.parse(checkedAt) >= DAY_MS) await check();
  }

  return {
    check,
    /** { pages, checkedAt, changedAt, warnings }; `pages` is null until App2Do's files were read once. */
    async get() {
      const state = await load();
      return state.pages ? state : check();
    },
    start() {
      const run = () => checkWhenOld().catch((err) => console.error(err));
      run();
      timer = setInterval(run, 60 * 60 * 1000);
      timer.unref();
    },
    stop: () => clearInterval(timer),
  };
}

function logChanges(before, after) {
  for (const key of Object.keys(after)) {
    const [old, current] = [before[key], after[key]].map((page) => new Set(page ? fieldNames(page) : []));
    const added = [...current].filter((name) => !old.has(name));
    const removed = [...old].filter((name) => !current.has(name));
    console.log(`App2Do's form changed (${key}): new ${added.join(', ') || 'none'}; gone ${removed.join(', ') || 'none'}`);
  }
}

// --- Reading a page ---
//
// A page becomes a list of parts:
//   { label, import?, export? }  a text, and what it is instead for one kind
//   { field, combo?, number?, check?, lines?, width?, chars? }   the place of a value; `combo` when
//                                it is chosen from App2Do's list; `number` is its count
//                                of decimals, or -1; `width` is in percent, `chars` in characters
//   { list, label }              App2Do's button for one of the lists of a declaration
//   { rows: [{ cells: [{ parts, span?, newSpan?, down?, width?, boxed?, top?, align?, tab? }] }], choice? }
//                                `down` counts rows, `newSpan` is for all types but EDI; a table with a `choice` shows while the cell
//                                with that `tab` is chosen, such as the seller instead of the sender
//   { parts, frame? }            parts that show or hide together, in a frame with that title
// Any part, row or cell may have `when`, the names of App2Do's rules for the types of declaration
// (see isShown() in the client), and `filled`: only there when it, or the field named, holds a value.

const attribute = (node, name) => node.attrs?.find((attr) => attr.name === name)?.value ?? '';
const clean = (text) => text.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
const SKIPPED = new Set(['script', 'style', 'head', 'button', 'select', 'img', 'legend', '#comment']);
// App2Do's buttons that are not named after their list.
const BUTTON_LISTS = { btnDocsTestata: 'tblDocAllegati', btnM2: 'tblM2NB', btnM2New: 'tblM2NB' };

/** What the code of a page does to it: { hidden, variants, spans, combos }. */
export function readHints(code) {
  // Hidden at first, or for some declarations: App2Do shows these when they matter.
  const hidden = new Set([...code.matchAll(/\$\(["']([#.]\w+)["']\)\.hide\(\)/g)].map(([, name]) => name));
  for (const name of ['.classImport', '.classExport']) hidden.delete(name); // see readMarks()
  // Labels with another text for imports ("lblC12I") or exports ("lblC12E").
  const variants = {};
  for (const [, id, name] of code.matchAll(/\$\("#(lbl\w+)"\)\.html\(\$\.LimesDau\.\w+\.Etichette(?:\["|\.)(\w+)/g)) {
    if (name === `${id}I`) variants[id] = { ...variants[id], import: name };
    if (name === `${id}E`) variants[id] = { ...variants[id], export: name };
  }
  // Cells that reach over fewer columns, except in the oldest type of declaration.
  const spans = {};
  for (const [, id, span] of code.matchAll(/\$\("#(\w+)"\)\.attr\("colspan",\s*"?(\d+)/g)) {
    spans[id] = Math.min(spans[id] ?? Infinity, Number(span));
  }
  // Most comboboxes are marked in the page itself, some are only made by the code.
  const combos = new Set([...code.matchAll(/\$\(["']#(\w+)["']\)\.OptiSelect\(\s*(?:\$\.extend|g_|dsp_|dau_|_)/g)].map(([, id]) => id));
  return { hidden, variants, spans, combos };
}

export function readPage(html, labels, hints = readHints('')) {
  const page = { ...hints, labels };
  return readParts(parse(html), page).filter(hasField);
}

function readParts(node, page) {
  const parts = (node.childNodes ?? []).flatMap((child) => readPart(child, page));
  // The text of a box that App2Do hides stands after it.
  return parts.map((part, at) => (part.filled === '' ? { ...part, filled: parts[at - 1]?.field ?? true } : part));
}

/** What an element becomes: any number of parts. */
function readPart(node, page) {
  if (node.nodeName === '#text') return toLabel(clean(node.value));
  const id = attribute(node, 'id');
  if (node.nodeName === 'button') return readButton(node, id, page);
  if (SKIPPED.has(node.nodeName) || isHidden(node)) return [];
  if (/warning/i.test(id)) return []; // App2Do's code shows these only when they apply
  const marks = readMarks(node, page);

  if (/^((BT|BA)_\w+|C22_EURO)$/.test(id) || (/^tb[A-Z]/.test(id) && node.nodeName === 'input')) {
    return readField(node, id, marks, page);
  }
  if (node.nodeName === 'input') return [];
  if (node.nodeName === 'table') return readTable(node, page, marks);

  const inside = readParts(node, page);
  const known = page.labels[id] ?? (inside.length === 0 ? page.labels[`${id}Tab`] ?? OTHER_LABELS[id] : undefined);
  if (known !== undefined && !inside.some(hasField)) {
    return toLabel(known).map((part) => {
      const variants = Object.entries(page.variants[id] ?? {}).map(([kind, name]) => [kind, page.labels[name]]);
      const label = { ...part, ...Object.fromEntries(variants.filter(([, text]) => text)), ...marks };
      // "lblBT_X3" goes with BT_X3.
      if (/^lbl(BT|BA)_/.test(id) && page.hidden.has(`#${id.slice(3)}`)) label.filled = id.slice(3);
      else if (marks.filled) label.filled = '';
      return label;
    });
  }
  if (node.nodeName === 'fieldset') {
    const legend = node.childNodes.find(({ nodeName }) => nodeName === 'legend');
    const title = legend ? page.labels[attribute(legend, 'id')] ?? clean(textOf(legend)) : '';
    return inside.some(hasField) ? [{ parts: inside, frame: title, ...marks }] : [];
  }
  if (inside.length === 0) return [];
  return marks.when || marks.filled ? [{ parts: inside, ...marks }] : inside;
}

function readField(node, id, marks, page) {
  const type = attribute(node, 'type').toLowerCase();
  const control = attribute(node, 'controltype').toLowerCase();
  if (['hidden', 'button', 'image', 'radio'].includes(type)) return [];
  const field = { field: id, ...marks };
  if (type === 'checkbox') return [{ ...field, check: true }];
  if (control === 'number' || /(^|\s)currency(\s|$)/.test(attribute(node, 'class'))) {
    const decimals = Number.parseInt(attribute(node, 'decplaces'), 10);
    field.number = Number.isNaN(decimals) ? -1 : decimals;
  }
  if (control === 'optiselect' || page.combos.has(id)) field.combo = true;
  if (node.nodeName === 'textarea') field.lines = Number.parseInt(attribute(node, 'rows'), 10) || 2;
  const width = readWidth(node);
  if (width) field.width = width;
  const chars = control === 'date' ? 10 : readChars(node);
  if (chars > 0) field.chars = chars;
  else if (node.nodeName === 'input' && !width) field.chars = 20; // as wide as browsers make it
  return [field];
}

function readButton(node, id, page) {
  const label = clean((page.labels[id] ?? '').replace(/&nbsp;/g, ' '));
  if (!/(^|\s)buttonDauXML(\s|$)/.test(attribute(node, 'class')) || !label) return [];
  return [{ list: BUTTON_LISTS[id] ?? `tbl${id.slice(3)}`, label, ...readMarks(node, page) }];
}

function readTable(table, page, marks) {
  const rows = findRows(table)
    .filter((row) => !isHidden(row))
    .map((row) => ({
      cells: row.childNodes
        .filter((node) => (node.nodeName === 'td' || node.nodeName === 'th') && !isHidden(node))
        .map((cell) => readCell(cell, page)),
      ...readMarks(row, page),
    }));
  const choice = attributeLike(table, 'prp-associa');
  const part = { rows, ...(choice && { choice }), ...marks };
  if (hasField(part)) return [part];
  const texts = rows.flatMap(({ cells }) => cells.flatMap(({ parts }) => parts));
  return texts.length > 0 && (marks.when || marks.filled) ? [{ parts: texts, ...marks }] : texts;
}

const BOXED = /(^|\s)(tblBGD-TD-(left|right)|tdSinistra|tdDestra|tdUnico|tdCampo2|cssCell\d+)(\s|$)/;

function readCell(cell, page) {
  const id = attribute(cell, 'id');
  const inside = readParts(cell, page);
  const text = page.labels[`${id}Tab`] ?? page.labels[id];
  const classes = attribute(cell, 'class');
  const style = attribute(cell, 'style');
  const [span, down] = ['colspan', 'rowspan'].map((name) => Number.parseInt(attribute(cell, name), 10));
  const width = readWidth(cell);
  const tab = attributeLike(cell, 'prp-comanda');
  const top = /(^|\s)(topalign|tdRiquadro)(\s|$)/.test(classes) || /vertical-align\s*:\s*top/.test(style) || attribute(cell, 'valign') === 'top';
  const align = /(^|\s)(right|center)align(\s|$)/.exec(classes)?.[2];
  return {
    parts: text && !inside.some(hasField) ? toLabel(text) : inside,
    ...(span > 1 && { span }),
    ...(page.spans[id] && { newSpan: page.spans[id] }),
    ...(down > 1 && { down }),
    ...(width && width < 100 && { width }),
    ...(BOXED.test(classes) && { boxed: true }),
    ...(top && { top }),
    ...(align && { align }),
    ...(tab && { tab }),
    ...readMarks(cell, page),
  };
}

const findRows = (node) =>
  node.childNodes.flatMap((child) => {
    if (child.nodeName === 'tr') return [child];
    return ['tbody', 'thead', 'tfoot'].includes(child.nodeName) ? findRows(child) : [];
  });

/** From a size, or a width in pixels. */
function readChars(node) {
  const pixels = /(?:^|;)\s*width\s*:\s*(\d+)px/.exec(attribute(node, 'style'))?.[1];
  return pixels ? Math.max(1, Math.round((pixels - 16) / 7)) : Number.parseInt(attribute(node, 'size'), 10);
}

const attributeLike = (node, start) => node.attrs?.find(({ name }) => name.startsWith(start))?.value;
const textOf = (node) => node.value ?? (node.childNodes ?? []).map(textOf).join('');
const isHidden = (node) => /(^|\s)hidden(\s|$)/.test(attribute(node, 'class'));

/** Texts that say something: not the stars of required fields, or arrows. */
const toLabel = (text) => (/[\p{L}\p{N}/=×]|^-$/u.test(text) ? [{ label: text }] : []);

function readMarks(node, page) {
  const classes = attribute(node, 'class').split(/\s+/);
  const names = classes
    .map((name) => ({ rettifica: 'RETTIFICA', classImport: 'IM', classExport: 'ET' })[name] ?? /^tracciati(?:XML_)?(.+)$/.exec(name)?.[1])
    .filter((name) => name && name !== '_all' && !/^(disabled|onlyPrint)/.test(name));
  const hidden =
    /display\s*:\s*none/i.test(attribute(node, 'style')) ||
    classes.includes('hiddenButton') ||
    [`#${attribute(node, 'id')}`, ...classes.map((name) => `.${name}`)].some((name) => page.hidden.has(name));
  return { ...(names.length > 0 && { when: names.join(' ') }), ...(hidden && { filled: true }) };
}

// Widths App2Do's styles give without naming them.
const WIDTHS = { TextFull: 100, optiselect: 100, classDataAcc: 100, 'tblBGD-TD-left': 48, 'tblBGD-TD-right': 52, tdSinistra: 44, tdDestra: 48 };

/** Percent of the width, from "perc50", "stile50", "cssCell50", "tdNoWrap-20" or a style. */
function readWidth(node) {
  const named = /(?:^|\s)(?:perc|stile|cssCell|tdNoWrap-|tblBGD-TD-span-)(\d{1,3})(?=\s|$)/.exec(attribute(node, 'class'));
  const styled = /(?:^|;)\s*width\s*:\s*(\d{1,3})%/.exec(attribute(node, 'style'));
  const known = attribute(node, 'class').split(/\s+/).find((name) => Object.hasOwn(WIDTHS, name));
  const width = Number((named ?? styled)?.[1] ?? WIDTHS[known]);
  return width >= 1 && width <= 100 ? width : undefined;
}

const partsWithin = (part) => part.parts ?? part.rows?.flatMap(({ cells }) => cells.flatMap(({ parts }) => parts)) ?? [];
/** Whether a part shows more than texts. */
const hasField = (part) => Boolean(part.field || part.list) || partsWithin(part).some(hasField);
export const fieldNames = (parts) =>
  parts.flatMap((part) => (part.field ? [part.field] : fieldNames(partsWithin(part))));

// --- Reading code as text ---

/** { lblC2: '2 Speditore' }: the texts within one object of App2Do's language file. */
export function readLabels(code, section) {
  const start = new RegExp(`(?:^|[\\s,{])${section}\\s*:\\s*\\{`).exec(code);
  if (!start) throw new FormUnreadableError(`App2Do's labels have no ${section}`);
  const block = readBlock(code, start.index + start[0].length - 1);
  const labels = {};
  for (const [, name, quoted] of block.matchAll(/\b((?:lbl|btn)\w+)\s*:\s*("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')/g)) {
    const text = quoted.slice(1, -1).replace(/\\(u[\da-fA-F]{4}|.)/g, (_, escape) =>
      escape.length === 5 ? String.fromCharCode(Number.parseInt(escape.slice(1), 16)) : escape === 'n' ? ' ' : escape,
    );
    labels[name] ??= clean(text);
  }
  if (Object.keys(labels).length < 5) throw new FormUnreadableError(`App2Do's labels of ${section} can't be read`);
  return labels;
}

/** From the "{" at `start` to its "}", minding texts and comments. */
function readBlock(code, start) {
  const tokens = /\/\/[^\n]*|\/\*[\s\S]*?\*\/|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|[{}]/g;
  tokens.lastIndex = start;
  let depth = 0;
  for (let token; (token = tokens.exec(code)); ) {
    if (token[0] === '{') depth += 1;
    if (token[0] === '}') depth -= 1;
    if (depth === 0) return code.slice(start, tokens.lastIndex);
  }
  return code.slice(start);
}

/** Of the named functions, whatever their spacing and comments. */
export function fingerprint(code, functions) {
  const bodies = functions.map((name) => {
    const found = new RegExp(`function\\s+${name}\\s*\\([^)]*\\)\\s*\\{`).exec(code);
    if (!found) return '';
    const block = found[0] + readBlock(code, found.index + found[0].length - 1);
    return block.replace(/\/\*[\s\S]*?\*\/|(^|\s)\/\/[^\n]*/g, '').replace(/\s+/g, '');
  });
  return createHash('sha256').update(bodies.join('\n')).digest('hex').slice(0, 16);
}
