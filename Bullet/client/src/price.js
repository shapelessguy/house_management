/** Reads a price as typed in Italy ("1.234,50", also "12.5") as cents: null when empty, undefined when wrong. */
export function readPrice(typed) {
  let text = typed.replace(/[\s€]/g, '');
  if (!text) return null;
  if (/^\d{1,3}(\.\d{3})+(,\d{0,2})?$/.test(text)) text = text.replaceAll('.', '');
  if (!/^\d{1,7}([.,]\d{0,2})?$/.test(text)) return undefined;
  return Math.round(Number(text.replace(',', '.')) * 100);
}

const asTyped = new Intl.NumberFormat('it-IT', { minimumFractionDigits: 2, useGrouping: 'always' });
export const writePrice = (cents) => (cents === null ? '' : asTyped.format(cents / 100));

/** How many units of a price a declaration counts for. */
const COUNTS = {
  declaration: () => 1,
  item: (row) => row.items ?? 0,
  container: (row) => row.containers.split(/\s+/).filter(Boolean).length,
};
export const UNITS = Object.keys(COUNTS);
export const countUnits = (row, unit) => COUNTS[unit](row);
