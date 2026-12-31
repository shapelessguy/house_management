// Dates and numbers are written the Italian way in every language, as in App2Do.
export const showDate = (value) => value.split('-').reverse().join('/');
const italianNumber = new Intl.NumberFormat('it-IT', { useGrouping: 'always' });
export const showNumber = (value) => italianNumber.format(value);
/** What a declaration is called when invoicing: its MRN, or its outcome and id while it has none. */
export const nameOf = (row) => row.mrn || `${row.outcome} ${row.id}`;
const euros = new Intl.NumberFormat('it-IT', { style: 'currency', currency: 'EUR', useGrouping: 'always' });
export const showCents = (cents) => euros.format(cents / 100);
