import { showDate, showNumber } from './format.js';

// Headings as in App2Do, so both lists are easy to compare.
export const COLUMNS = [
  { name: 'id', label: 'Id pratica' },
  { name: 'status', label: 'Stato' },
  { name: 'outcome', label: 'Esito' },
  { name: 'acceptedOn', label: 'Data accettazione', show: showDate },
  { name: 'mrn', label: 'MRN' },
  { name: 'dossier', label: 'Dossier' },
  { name: 'name', label: 'Denominazione' },
  { name: 'sender', label: 'Speditore', wide: true },
  { name: 'recipient', label: 'Destinatario', wide: true },
  { name: 'originCountry', label: 'Paese sped.' },
  { name: 'destinationCountry', label: 'Paese dest.' },
  { name: 'procedure', label: 'Regime' },
  { name: 'items', label: 'Articoli', show: showNumber },
  { name: 'packages', label: 'Colli', show: showNumber },
  { name: 'grossMass', label: 'Massa lorda', show: showNumber },
  { name: 'currency', label: 'Valuta' },
  { name: 'invoiceAmount', label: 'Importo fattura', show: showNumber },
  { name: 'tariffCodes', label: 'Voci doganali', wide: true },
  { name: 'containers', label: 'Contenitori', wide: true },
  { name: 'updatedOn', label: 'Ultima modifica', show: showDate },
];

/** Only in the details of a declaration. */
export const DETAILS = [
  { name: 'netMass', label: 'Massa netta', show: showNumber },
  { name: 'release', label: 'Svincolo' },
  { name: 'documents', label: 'Documenti' },
  { name: 'createdOn', label: 'Inserita il', show: showDate },
  { name: 'createdBy', label: 'Inserita da' },
  { name: 'updatedBy', label: 'Modificata da' },
];

export function showValue({ name, show }, row) {
  const value = row[name];
  if (value === null || value === undefined || value === '') return '';
  return show ? show(value) : value;
}
