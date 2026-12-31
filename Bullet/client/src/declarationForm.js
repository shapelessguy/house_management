// How App2Do's form behaves, for one declaration. The layout itself comes from App2Do's files
// (server/src/formLayout.js), which also tells when App2Do changes the code this follows.

const isTrue = (value) => value === '1' || value === 1 || value === true || value === 'true';
const isEdi = (type) => !type || type === 'EDI';

/** What decides which fields show. `type` is App2Do's "tracciato", such as H1 or H2-V6. */
const readContext = (declaration) => ({
  type: declaration.BT_COD_TRACCIATO ?? '',
  operation: declaration.BT_TIPO_OPERAZIONE,
  complete: declaration.BT_INVIO_COMPLETO,
  pairing: declaration.BT_TIPO_ABBINAMENTO,
});

/** The same steps, in the same order, as common_refreshTracciatiVisibilita() of App2Do: later ones win. */
export function isShown(when, { type, operation, complete, pairing }) {
  if (!when) return true;
  const names = new Set(when.split(' '));
  if (isEdi(type)) return names.has('EDI') || !['XML', 'RETTIFICA'].some((name) => names.has(name));
  let shown = !names.has('EDI');
  const group = /^[HI]/.test(type) ? 'IM' : /^[BC]/.test(type) ? 'ET' : /^D/.test(type) ? 'TR' : '';
  if (['IM', 'ET', 'TR'].some((name) => names.has(name))) shown = names.has(group);
  if (names.has('partial')) shown = false;
  if (names.has(`excluded_${type}`)) shown = false;
  if (names.has(type)) shown = true;
  if (pairing && pairing !== '0000' && (names.has('TR') || names.has(pairing.slice(2, 4)))) shown = true;
  if (names.has('TR_only')) shown = group === 'TR';
  if (names.has('InvParziale')) shown = complete === 'N';
  if (names.has('RETTIFICA')) shown = operation === 'R';
  return shown;
}

/** Whether App2Do's own form has this page for the declaration. */
export function hasPage(page, kind, declaration) {
  if (page === 'values') return kind === 'import';
  if (page === 'security') return isEdi(declaration.BT_COD_TRACCIATO) && isTrue(declaration.BT_TS00);
  return true;
}

const partsWithin = (part) => part.parts ?? part.rows?.flatMap(({ cells }) => cells.flatMap((cell) => cell.parts)) ?? [];
const findFields = (part) => (part.field ? [part] : partsWithin(part).flatMap(findFields));

/**
 * A page of the layout with the values in it: without what App2Do hides for this declaration, and
 * without rows that have nothing left.
 */
export function fillPage(parts, values, declaration, kind) {
  const context = readContext(declaration);
  const [hide = '', show = ''] = (declaration.BT_HF_CAMPI_NASCOSTI ?? '').split('|');
  const toNames = (list) => list.split(',').map((name) => name.trim());
  const hidden = new Set(toNames(hide));
  for (const name of toNames(show)) hidden.delete(name);

  const tabs = {}; // { tbl_C2: { title } }: the switches seen so far, always before their tables
  const holds = (name) => (values[name] ?? '') !== '';
  const isFilled = (part) => {
    if (typeof part.filled === 'string') return holds(part.filled) && !['0', 'false'].includes(String(values[part.filled]));
    if (part.list) return values[part.list]?.length > 0;
    if (part.field) return part.check ? isTrue(values[part.field]) : holds(part.field);
    return (part.cells?.flatMap((cell) => cell.parts) ?? partsWithin(part)).some((inner) => isFilled({ ...inner, filled: undefined }));
  };
  const isThere = (part) => isShown(part.when, context) && (!part.filled || isFilled(part));

  const fillField = (part) => {
    // Fields Bullet can't fill: App2Do's page works them out itself, or uses them while typing.
    const missing = /^tb/.test(part.field) && values[part.field] === undefined;
    if (missing || hidden.has(part.field) || /_(UNDEFINED|OLD)$/.test(part.field)) return [];
    return [{ ...part, value: describe(part.field, values) ?? showValue(part, values[part.field]) }];
  };
  const fillRows = (part) => {
    const rows = part.rows.map((row) => {
      if (!isThere(row)) return null;
      const cells = row.cells.filter(isThere).map((cell) => {
        if (cell.tab) tabs[cell.tab] = { title: '' };
        const span = isEdi(context.type) ? cell.span : cell.newSpan ?? cell.span;
        return { ...cell, ...(span && { span }), parts: fill(cell.parts), ...(cell.tab && { company: tabs[cell.tab] }) };
      });
      // A row without anything may still set the widths of the columns.
      const setsWidths = row.cells.every((cell) => cell.parts.length === 0) && row.cells.some((cell) => cell.width);
      return setsWidths || cells.some((cell) => cell.parts.length > 0) ? { cells } : null;
    });
    // Cells reach over fewer rows when some of those are gone.
    rows.forEach((row, at) => {
      for (const cell of row?.cells ?? []) {
        if (cell.down) cell.down = rows.slice(at, at + cell.down).filter(Boolean).length;
      }
    });
    const kept = rows.filter(Boolean);
    return kept.some(({ cells }) => cells.some((cell) => cell.parts.length > 0)) ? [{ rows: kept }] : [];
  };
  const fill = (list) =>
    list.filter(isThere).flatMap((part) => {
      if (part.list) return [{ list: part.list, label: part.label, count: values[part.list]?.length ?? 0 }];
      if (part.label) return [{ label: part[kind] ?? part.label }];
      if (part.field) return fillField(part);
      if (part.parts) {
        const inside = fill(part.parts);
        return part.frame === undefined || inside.length === 0 ? inside : [{ parts: inside, frame: part.frame }];
      }
      if (!part.choice) return fillRows(part);
      const tab = tabs[part.choice];
      // Without its switch the second company shows below the first, when there is one.
      if (!tab) return part.choice.endsWith('_ALTRO') && !isFilled(part) ? [] : fillRows(part);
      tab.title = nameCompany(findFields(part), values);
      return fillRows(part).map((table) => ({ ...table, choice: part.choice }));
    });
  return fill(parts);
}

const firstOf = (values, names) => names.map((name) => values[name]).find((value) => (value ?? '') !== '') ?? '';

/** As App2Do names a company on its switch: "IT01234567890-AZIENDA SRL". */
function nameCompany(fields, values) {
  const names = fields.map(({ field }) => field);
  const eori = firstOf(values, names.filter((name) => name.endsWith('EORI')));
  const name = firstOf(values, names.filter((field) => /RAG_?SOC$|C\d+A$/.test(field)));
  return `${eori}-${name}`;
}

/** What App2Do's lists show for a code, where the declaration itself holds it: a company, a country. */
function describe(field, values) {
  const company = /^(\w+)_AT_ID$/.exec(field)?.[1];
  if (company) {
    const read = (...ends) => firstOf(values, ends.map((end) => company + end));
    const name = read('A', 'RAGSOC', '_RAG_SOC');
    if (!name) return undefined;
    const code = read('N1', 'N', 'PIVA', '_EORI', 'EORI');
    const address = [name, read('B', 'INDIRI', '_INDIR'), read('CAP', '_CAP'), read('CITTA', '_CITTA')];
    return [code, address.filter(Boolean).join(' ')].filter(Boolean).join('-');
  }
  const country = /^(BT_C1[567])A$/.exec(field)?.[1];
  return country && values[field] && values[country] ? `${values[field]}-${values[country]}` : undefined;
}

const formats = new Map();
function showNumber(value, decimals) {
  if (!formats.has(decimals)) {
    const digits = decimals < 0 ? { maximumFractionDigits: 6 } : { minimumFractionDigits: decimals, maximumFractionDigits: decimals };
    formats.set(decimals, new Intl.NumberFormat('it-IT', { useGrouping: 'always', ...digits }));
  }
  return formats.get(decimals).format(value);
}

/** As App2Do's form writes it: 02/12/2026 and 4.500,00. A value that is no text is an amount we worked out. */
export function showValue({ number, check } = {}, value) {
  if (check) return isTrue(value);
  if (value === null || value === undefined) return '';
  const text = String(value);
  const date = /^(\d{4})-(\d\d)-(\d\d)(?: (\d\d:\d\d)(?::\d\d(?:\.\d+)?)?)?$/.exec(text);
  if (date) return `${date[3]}/${date[2]}/${date[1]}${date[4] && date[4] !== '00:00' ? ` ${date[4]}` : ''}`;
  if (number !== undefined && text.trim() !== '' && Number.isFinite(Number(text))) return showNumber(Number(text), number < 0 && typeof value === 'number' ? 2 : number);
  return text;
}

/** The rate of the invoice's currency. App2Do takes 1 for euros, whatever the declaration holds. */
const readRate = (declaration) => (declaration.BT_C22A === 'EUR' ? 1 : Number(declaration.BT_C23) || 0);

/** The amounts App2Do works out when it shows Valori: refreshTabValori(), refreshAbilitazioneCampi() and refreshCalcoli(). */
export function calculateValues(declaration) {
  const read = (name) => Number(declaration[name]) || 0;
  const round = (value) => Math.round((value + Number.EPSILON * Math.sign(value)) * 100) / 100;
  const terms = declaration.BT_C20A ?? ''; // Incoterms, such as CIF
  const isBlank = (name) => (declaration[name] ?? '') === '';
  const rate = readRate(declaration);
  const shownRate = rate ? String(rate) : '';
  const result = {};

  // What the terms of delivery rule out counts as nothing.
  const ignored = new Set();
  if (terms === 'EXW') for (const name of ['FNX', 'FAX']) ignored.add(name);
  if (/^[EF]/.test(terms)) for (const name of ['FNC', 'FAC', 'FNI', 'FAI']) ignored.add(name);
  if (terms === 'DDP') for (const name of ['TNX', 'TAX', 'TNC', 'TAC', 'TNI', 'TAI']) ignored.add(name);

  const euros = {};
  const costs = ['FNX', 'FAX', 'FNC', 'FAC', 'FNI', 'FAI'];
  const separate = ['TNX', 'TAX', 'TNC', 'TAC', 'TNI', 'TAI'];
  for (const name of [...costs, ...separate, 'NIX', 'NIC']) {
    // Without a rate of its own it takes the invoice's.
    const itsRate = isBlank(`BT_TC_${name}`) ? rate : read(`BT_TC_${name}`);
    euros[name] = itsRate && !ignored.has(name) ? round(read(`BT_${name}`) / itsRate) : 0;
    if (ignored.has(name)) result[`BT_${name}`] = 0;
  }
  for (const name of [...costs, ...separate]) result[`BT_${name}E`] = euros[name];
  const sum = (...names) => round(names.reduce((total, name) => total + euros[name], 0));

  const invoice = rate ? round(read('BT_C22B') / rate) : 0;
  const factory = round(invoice - sum(...costs));
  const duty = round(factory + sum('FNX', 'FAX', 'TNX', 'TAX', 'NIX'));
  const statistical = round(factory + sum('FNX', 'FAX', 'TNX', 'TAX', 'NIC', 'FAC', 'TNC', 'TAC', 'FNC'));
  const currency = declaration.BT_C22A ?? '';
  const oneCurrency = costs.every((name) => [undefined, '', currency].includes(declaration[`BT_VAL_${name}`]));
  const inCurrency = read('BT_C22B') - costs.reduce((total, name) => total + (ignored.has(name) ? 0 : read(`BT_${name}`)), 0);

  return {
    ...result,
    tbC22B: read('BT_C22B'),
    tbMoneta1: currency,
    tbCambio1: shownRate,
    BT_VALORE: invoice,
    tbTot3: sum('FNX', 'FAX'),
    tbTot5: sum('FNC', 'FAC'),
    tbTot7: sum('FNI', 'FAI'),
    tbFFOB: oneCurrency ? round(inCurrency) : 0,
    tbMoneta8: currency,
    tbCambio8: shownRate,
    BT_FFOBE: factory,
    tbValNix: euros.NIX,
    tbTotNix: euros.NIX,
    tbValNic: euros.NIC,
    tbTotNic: euros.NIC,
    tbTot13: sum('TNX', 'TAX'),
    tbTot15: sum('TNC', 'TAC'),
    tbTot17: sum('TNI', 'TAI'),
    BT_CONTRE: sum(...separate),
    BT_CIFCEE: duty,
    BT_CIFita: statistical,
    BT_IMPIVA: round(statistical + sum('FNI', 'TNI')),
  };
}

/** What App2Do's page of an item takes from the rest of the declaration. */
export function calculateItem(item, declaration) {
  const rate = readRate(declaration);
  const price = Number(item.BA_PREZZO_ART_V) || 0;
  return {
    tbMoneta1: declaration.BT_C22A ?? '',
    tbCambio1: rate ? String(rate) : '',
    ...(rate && { tbValoreE: Math.round((price / rate) * 100) / 100 }),
    ...(declaration.BT_DIRITTI !== undefined && { tbTG: declaration.BT_DIRITTI }),
  };
}

// The lists of a declaration and its items. App2Do opens them in windows of their own; anything
// not named here shows under App2Do's own name.
const LISTS = {
  tblDocumenti: ['Documenti', { BDA_DOCTIPO: 'Tipo', BDA_EMISPAE: 'Paese', BDA_EMISANN: 'Anno', BDA_IDOCPRE: 'Identificativo', BDA_DATA_DOC: 'Data', BDA_NUM_ARTICOLO: 'Articolo', BDA_DOCQTA: 'Quantità', BDA_DOCUM: 'Unità', BDA_IMPORTO: 'Importo', BDA_VALUTA: 'Valuta', BDA_EORI_INTESTATARIO_CDU: 'EORI intestatario', BDA_AUTORITA_EMITT: 'Autorità emittente', BDA_INFO_COMPLEMENTARI: 'Informazioni complementari' }],
  tblContainer: ['Contenitori', { BC_CONTENIT: 'Contenitore', BC_TIPO: 'Tipo', BC_NUM_COLLI: 'Colli', BC_QTA: 'Quantità', BC_SIGILLI: 'Sigilli', BC_SCARICO: 'Scarico' }],
  tblImballaggi: ['Imballaggi', { BI_31_Colli: 'Colli', BI_TipoImballaggio: 'Tipo', BI_MarcheNumeri: 'Marche e numeri', BI_31_Pezzi: 'Pezzi' }],
  tblCodiciAdd: ['Codici addizionali', { BCA_Campo1: 'Codice', BCA_Campo2: 'Codice 2' }],
  tblInfoSuppl: ['Informazioni supplementari', { BIS_CODICE: 'Codice', BIS_DESC: 'Descrizione' }],
  tblCodAggNaz: ['Codici addizionali nazionali', {}],
  tblMerciPericolose: ['Merci pericolose', {}],
  tblAggDetrazioni: ['Aggiunte e detrazioni', {}],
  tblAttApprovvig: ['Attori della catena di approvvigionamento', {}],
  tblTitAut: ['Titolari di autorizzazioni', {}],
  tblDocTrasp: ['Documenti di trasporto', {}],
  tblRifFisc: ['Riferimenti fiscali', {}],
  tblAltriRif: ['Altri riferimenti', {}],
  tblProcAgg: ['Procedure aggiuntive', {}],
  tblGaranzie: ['Garanzie', {}],
  tblSigilli: ['Sigilli', {}],
  tblUffDog: ['Uffici doganali', {}],
  tblUffUscita: ['Uffici di uscita', {}],
  tblProprietari: ['Proprietari', {}],
  tblProvviste: ['Provviste', {}],
  tblDocAllegati: ['Documenti allegati', {}],
  tblTestataExt: ['Altri dati di testata', {}],
};
export const FOOT_LISTS = ['tblGaranzie', 'tblSigilli', 'tblUffDog', 'tblUffUscita'];
/** App2Do's bookkeeping: ids, who and when, positions. */
const BOOKKEEPING = /(^|_)(ID|PROGR|PROGRESS|BYPASS_CHECK|DT_INSERT|DT_AGG)$|USER_NAME_(INS|AGG)$/;

/** The lists that hold something: [{ name, title, columns: [{ name, label }], rows }]. */
export function findLists(record) {
  return Object.entries(record)
    .filter(([name, rows]) => name !== 'tblArticoli' && Array.isArray(rows))
    .map(([name, rows]) => {
      const [title, labels] = LISTS[name] ?? [name, {}];
      const present = new Set(rows.flatMap((row) => Object.keys(row)));
      const hasContent = (column) => rows.some((row) => !['', '0', 0].includes(row[column] ?? ''));
      const others = [...present].filter((column) => !labels[column] && !BOOKKEEPING.test(column) && hasContent(column));
      const columns = [...Object.keys(labels).filter((column) => present.has(column)), ...others];
      return { name, title, rows, columns: columns.map((column) => ({ name: column, label: labels[column] ?? column })) };
    })
    .filter(({ columns }) => columns.length > 0);
}
