import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { calculateValues, fillPage, findLists, hasPage, isShown, showValue } from '../../client/src/declarationForm.js';
import { createFormLayout, fieldNames, fingerprint, readHints, readLabels, readPage } from '../src/formLayout.js';

const manyFields = Array.from({ length: 12 }, (_, i) => `<input type="text" id="BT_F${i}"/>`).join('');
const manyLabels = Array.from({ length: 6 }, (_, i) => `lbl${i}: "${i}"`).join(', ');

test("reads a page of App2Do's form without running it", () => {
  const labels = { lblC2: '2 <b>Speditore</b>', lblC2I: 'Import', lblNew: 'Nuovo', btnInfo: 'Info' };
  const hints = readHints('$("#trOff").hide(); $("#lblC2").html($.LimesDau.B.Etichette["lblC2I"]); $("#tdA").attr("colspan","1"); $("#BT_Y").OptiSelect(g_Y); x = $("#BT_N").OptiSelect("value");');
  const page = readPage(
    `<body><script>throw 1</script><input type="hidden" id="BT_ID"/><table class="x"><tr class="tracciatiXML tracciatiXML_IM">
      <td class="perc20 a"><span id="lblC2"> </span> *<div id="lblWarningX">Attenzione</div></td>
      <td colspan="2" rowspan="3" id="tdA" class="tblBGD-TD-left topalign"><div controltype="OptiSelect" class="perc90" id="BT_C2"></div><input type="button" id="BT_GO" value="Vai"/></td>
      <td class="tracciatiEDI"><input controltype="Number" decplaces="2" id="BT_N" type="text"/></td></tr>
      <tr><td prp-comanda2="tbl_ALTRO"><table><tr><td><input type="radio" id="rb"/></td><td id="lblNew"></td></tr></table></td></tr>
      <tr id="trOff"><td><table prp-associa2="tbl_ALTRO"><tr><td><input id="BT_X" type="checkbox"/></td></tr></table></td></tr>
      <tr class="hidden"><td><input id="BT_NEVER" type="text"/></td></tr>
      <tr><td><fieldset><legend id="lblC2"></legend><input id="BT_Y" type="text" size="8"/></fieldset></td>
      <td><button id="btnInfo" class="buttonDauXML"><table><tr><td></td></tr></table></button></td></tr></table>
      <table><tr><td><span id="lblNew"></span></td></tr></table></body>`,
    Object.fromEntries(Object.entries(labels).map(([name, text]) => [name, text.replace(/<[^>]+>/g, '')])),
    hints,
  );
  assert.deepEqual(page, [
    {
      rows: [
        {
          when: 'XML IM',
          cells: [
            { parts: [{ label: '2 Speditore', import: 'Import' }], width: 20 },
            { parts: [{ field: 'BT_C2', combo: true, width: 90 }], span: 2, newSpan: 1, down: 3, width: 48, boxed: true, top: true },
            { parts: [{ field: 'BT_N', number: 2, chars: 20 }], when: 'EDI' },
          ],
        },
        { cells: [{ parts: [{ label: 'Nuovo' }], tab: 'tbl_ALTRO' }] },
        { cells: [{ parts: [{ rows: [{ cells: [{ parts: [{ field: 'BT_X', check: true }] }] }], choice: 'tbl_ALTRO' }] }], filled: true },
        { cells: [{ parts: [{ parts: [{ field: 'BT_Y', combo: true, chars: 8 }], frame: '2 Speditore' }] }, { parts: [{ list: 'tblInfo', label: 'Info' }] }] },
      ],
    },
  ]);
});

test("reads App2Do's labels from its code as text", () => {
  const code = `x = { Altro: { lblA: "no" }, Bolla: { t: "}", /* } */ n: { lblA: "s\\u00ec <br/> \\"x\\"", lblA: "2" }, lblB: 'b', ${manyLabels} }, Dopo: { lblC: "no" } }`;
  const labels = readLabels(code, 'Bolla');
  assert.equal(labels.lblA, 'sì "x"');
  assert.equal(labels.lblB, 'b');
  assert.equal(labels.lblC, undefined);
  assert.throws(() => readLabels(code, 'Manca'));
});

test('follows the form of App2Do, and keeps the last good one', async (t) => {
  const directory = await mkdtemp(path.join(tmpdir(), 'bullet-layout-'));
  let status = 200;
  let extra = '';
  let page = () => `<table><tr><td>${manyFields}${extra}</td></tr></table>`;
  let code = 'function f(a) { return "}"; } ';
  const server = createServer((req, res) => {
    res.writeHead(status);
    if (req.url.endsWith('.html')) return res.end(page());
    if (req.url.includes('Locale')) {
      return res.end(['BollettaTesta', 'BollaSicurezzaTesta', 'BollettaValori', 'BollaSingolo'].map((name) => `${name}: { ${manyLabels} }`).join());
    }
    res.end(code);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  t.after(() => {
    server.close();
    return rm(directory, { recursive: true });
  });
  let time = Date.parse('2026-01-01T10:00:00Z');
  const options = {
    baseUrl: `http://127.0.0.1:${server.address().port}`,
    file: path.join(directory, 'form.json'),
    now: () => time,
    reviewed: { rules: ['DAU/js/x.js', ['f'], fingerprint(code, ['f'])] },
  };
  const layout = createFormLayout(options);

  status = 500;
  assert.equal((await layout.get()).pages, null);
  status = 200;
  const first = await layout.get();
  assert.deepEqual([first.checkedAt, first.warnings], ['2026-01-01T10:00:00.000Z', []]);

  // Other spacing or comments are no change; a new field is, and other code too.
  time += 1000;
  code = 'function f(a)\n{ // x\n  return "}";\n}';
  assert.deepEqual([(await layout.check()).changedAt, (await layout.get()).warnings], [first.changedAt, []]);
  extra = '<input type="text" id="BT_NUOVO"/>';
  code = 'function f(a) { return 2; }';
  const second = await layout.check();
  assert.ok(fieldNames(second.pages.foot).includes('BT_NUOVO'));
  assert.deepEqual([second.changedAt, second.warnings], [second.checkedAt, ['rules']]);

  // Down, or changed beyond recognition: the last good one stays, also after a restart.
  status = 503;
  assert.deepEqual(await layout.check(), second);
  status = 200;
  page = () => '<div>App nuova</div>';
  await layout.check();
  const restarted = await createFormLayout(options).get();
  assert.deepEqual(restarted, { ...second, warnings: ['rules', 'unreadable'] });
});

test('shows the same fields as App2Do for each type of declaration', () => {
  const cases = [
    ['', { H1: true, '': true }],
    ['EDI', { H1: false, '': true }],
    ['XML', { H1: true, '': false, EDI: false }],
    ['XML IM', { H1: true, B1: false, D1: false }],
    ['XML ET TR', { H1: false, B1: true, D1: true }],
    ['XML IM excluded_H7', { H1: true, H7: false, 'H7-V6': true }],
    ['XML partial H1 H1-V6', { H1: true, 'H1-V6': true, H2: false }],
    ['XML TR_only', { H1: false, D1: true }],
  ];
  for (const [when, types] of cases) {
    for (const [type, shown] of Object.entries(types)) assert.equal(isShown(when, { type }), shown, `${when} for ${type}`);
  }
  assert.equal(isShown('XML partial D1', { type: 'B1', pairing: 'B1D1' }), true);
  assert.equal(isShown('XML RETTIFICA', { type: 'H1', operation: 'R' }), true);
  assert.equal(isShown('XML InvParziale H1', { type: 'H1', complete: 'S' }), false);
  assert.deepEqual(['import', 'export'].map((kind) => hasPage('values', kind, {})), [true, false]);
});

test('puts each value in its place, and lists what has none', () => {
  const cell = (...parts) => ({ rows: [{ cells: [{ parts }] }] });
  const page = [
    cell({ label: 'Speditore' }, { field: 'BT_C2A' }, { field: 'BT_C2_UNDEFINED' }),
    cell({ field: 'BT_HIDDEN' }),
    { ...cell({ label: 'Venditore' }, { field: 'BT_VEND' }), filled: true },
    cell({ field: 'BT_ET', when: 'XML ET' }),
    cell({ field: 'tbNuovo' }),
  ];
  const declaration = { BT_COD_TRACCIATO: 'H1', BT_C2A: 'A', BT_HIDDEN: 'x', BT_ET: 'y', BT_HF_CAMPI_NASCOSTI: 'BT_HIDDEN, BT_C2A|BT_C2A', tblSigilli: [{ BSI_ID: '1', BSI_SIGLA: 'S' }], tblVuota: [{ X_ID: '1' }] };
  assert.deepEqual(fillPage(page, declaration, declaration), [cell({ label: 'Speditore' }, { field: 'BT_C2A', value: 'A' })]);
  assert.deepEqual(findLists(declaration).map(({ title, columns }) => [title, columns]), [['Sigilli', [{ name: 'BSI_SIGLA', label: 'BSI_SIGLA' }]]]);
  assert.deepEqual(
    [[{}, '2026-12-02 00:00:00.0'], [{}, '2026-12-02 17:57:28.48'], [{ number: 2 }, '4500.0'], [{ number: -1 }, '7.3126'], [{ number: -1 }, 7500], [{ number: 2 }, 'x'], [{}, '0123'], [{ check: true }, '1'], [{}, undefined]].map(([part, value]) => showValue(part, value)),
    ['02/12/2026', '02/12/2026 17:57', '4.500,00', '7,3126', '7.500,00', 'x', '0123', true, ''],
  );
});

test('keeps the shape of the form when parts of it are hidden', () => {
  const cell = (part, more) => ({ parts: [part].flat(), ...more });
  const page = [
    {
      rows: [
        { cells: [cell([], { width: 25 }), cell([])] },
        { cells: [cell({ label: 'a', export: 'b' }), cell({ field: 'BT_A' }, { down: 3, span: 2, newSpan: 1 })] },
        { cells: [cell({ field: 'BT_OFF' })], filled: true },
        { cells: [cell({ list: 'tblInfo', label: 'Info' })] },
      ],
    },
    { rows: [{ cells: [cell({ label: 'Uno' }, { tab: 'tbl_C2' }), cell({ label: 'Due' }, { tab: 'tbl_C2_ALTRO' })] }] },
    { rows: [{ cells: [cell({ field: 'BT_C2_AT_ID' })] }], choice: 'tbl_C2' },
    { rows: [{ cells: [cell([{ field: 'BT_V_EORI' }, { field: 'BT_V_RAG_SOC' }])] }], choice: 'tbl_C2_ALTRO' },
  ];
  const declaration = { BT_COD_TRACCIATO: 'B1', BT_C2_AT_ID: '372', BT_C2N1: '0', BT_C2A: 'ROSSI', BT_C2B: 'VIA 1', BT_V_EORI: 'IT1', BT_V_RAG_SOC: 'BIANCHI', tblInfo: [{}, {}] };
  const [first, tabs, sender] = fillPage(page, declaration, declaration, 'export');
  assert.deepEqual(first.rows.map(({ cells }) => cells.length), [2, 2, 1]);
  assert.equal(first.rows[1].cells[0].parts[0].label, 'b');
  assert.deepEqual([first.rows[1].cells[1].down, first.rows[1].cells[1].span], [2, 1]);
  assert.equal(first.rows[2].cells[0].parts[0].count, 2);
  assert.equal(tabs.rows[0].cells[1].company.title, 'IT1-BIANCHI');
  assert.equal(sender.rows[0].cells[0].parts[0].value, '0-ROSSI VIA 1');
  // Without the switch, both companies show.
  assert.equal(fillPage(page.slice(2), declaration, declaration, 'export').length, 2);
});

test("works out the amounts of Valori with App2Do's formulas", () => {
  const amounts = { BT_C22A: 'USD', BT_C22B: '1000', BT_C23: '2', BT_FNX: '20', BT_TC_FNX: '2', BT_FAC: '10', BT_TC_FAC: '2', BT_FNI: '6', BT_TC_FNI: '2', BT_NIX: '4', BT_TC_NIX: '1', BT_NIC: '3', BT_TC_NIC: '1', BT_TNX: '50', BT_TC_TNX: '1', BT_TNI: '7', BT_TC_TNI: '1' };
  const pick = (terms) => {
    const { BT_VALORE, BT_FFOBE, BT_CONTRE, BT_CIFCEE, BT_CIFita, BT_IMPIVA } = calculateValues({ ...amounts, BT_C20A: terms });
    return [BT_VALORE, BT_FFOBE, BT_CONTRE, BT_CIFCEE, BT_CIFita, BT_IMPIVA];
  };
  assert.deepEqual(pick('CIF'), [500, 482, 57, 546, 550, 560]);
  assert.deepEqual(pick('FOB'), [500, 490, 57, 554, 553, 560]);
  assert.deepEqual(pick('EXW'), [500, 500, 57, 554, 553, 560]);
  assert.deepEqual(pick('DDP'), [500, 482, 0, 496, 500, 503]);
  assert.equal(calculateValues({ BT_C22B: '5' }).BT_VALORE, 0);
  // Euros need no rate, and a cost without one takes the invoice's.
  assert.equal(calculateValues({ BT_C22A: 'EUR', BT_C22B: '5' }).BT_VALORE, 5);
  assert.equal(calculateValues({ BT_C22A: 'USD', BT_C22B: '10', BT_C23: '2', BT_C20A: 'CIF', BT_FNX: '4', BT_TC_FNX: '' }).BT_FNXE, 2);
  // Costs in another currency than the invoice's leave App2Do without a total in that currency.
  assert.deepEqual([undefined, 'CNY'].map((other) => calculateValues({ BT_C22A: 'USD', BT_C22B: '10', BT_C23: '2', BT_VAL_FNX: other }).tbFFOB), [10, 0]);
});
