// The bench chip and its menu, per bench (lib/instruments.ts): what isn't on the bench isn't shown as broken, red only
// for what's set up and not working. Run with `npm test` (node's own test runner; it strips the types itself).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { instruments, overall, powerWords, provided } from '../src/lib/instruments.ts';

const PPK2 = { id: 'ppk2', label: 'PPK2', module: null, on_bench: true, state: 'ok', detail: '100 kS/s', error: null, port: 'sim://',
  provides: [{ kind: 'current', id: 'current', label: 'Current' }, { kind: 'power', id: 'power', label: 'Power', can_switch: true, can_set: true }] };
const UART = { id: 'uart', label: 'UART adapter', module: null, on_bench: true, state: 'ok', detail: '115200', error: null, port: 'sim://',
  provides: [{ kind: 'serial', id: 'uart', label: 'UART' }] };
const USB = { id: 'usb', label: 'Board USB', module: null, on_bench: true, state: 'idle', detail: 'closed', error: null, port: 'sim://',
  provides: [{ kind: 'serial', id: 'usb', label: 'USB' }] };
const ANALYZER = { id: 'analyzer', label: 'Logic analyzer', module: 'analyzer', on_bench: true, state: 'ok', detail: 'UART on D2 · I2C', error: null,
  port: null, provides: [{ kind: 'bus', id: 'i2c', label: 'I2C' }] };
const gone = (i) => ({ ...i, on_bench: false, state: 'none', detail: 'not on this bench', port: null });

const power = (p) => ({ by: 'ppk2', can_switch: true, can_set: true, connected: true, on: true, changed: null, voltage_mv: 3700,
  voltage_from: 'set', max_mv: 4200, hard_max_mv: 4200, board: null, mode: 'source', ...p });
const OTHER = power({ by: 'other', can_switch: false, can_set: false, connected: false, on: null, voltage_mv: null, voltage_from: null, mode: null });
const status = (usb = {}, flash = null) => ({ sources: { usb: { present: true, wanted: false, use: 'off', menu: null, error: null, ...usb } }, flash });
const shown = (list, st = status(), consoleShown = false) => instruments({ list, status: st, consoleShown });

test('bench A: the PPK2 powers and measures', () => {
  const list = shown([PPK2, UART, USB, ANALYZER]);
  assert.deepEqual(list.map((i) => [i.id, i.tone, i.text]), [['ppk2', 'ok', '100 kS/s'], ['analyzer', 'ok', 'UART on D2 · I2C'],
    ['usb', 'idle', 'closed'], ['uart', 'ok', '115200']]);
  assert.equal(overall(list), 'ok');
  assert.ok(list.every((i) => !i.alert));
  assert.deepEqual([powerWords(power()), powerWords(power(), true)], ['on 3.70 V', '3.70 V']);
  assert.deepEqual([powerWords(power({ on: false })), powerWords(power({ on: null })), powerWords(power({ on: null }), true)], ['off', '?', '?']);
  assert.equal(powerWords(undefined), '?');
});

test('bench C: no PPK2, logs only', () => {
  const all = [gone(PPK2), gone(UART), USB, gone(ANALYZER)];
  const list = shown(all);
  assert.deepEqual(list.map((i) => i.id), ['usb']); // what isn't there isn't in the menu
  assert.equal(overall(list), 'ok');
  assert.deepEqual(provided(all, 'current'), []);
  assert.deepEqual([powerWords(OTHER), powerWords(OTHER, true)], ['on USB', 'USB']);
});

test('bench D: no PPK2, with the analyzer', () => {
  const list = shown([gone(PPK2), gone(UART), USB, ANALYZER]);
  assert.deepEqual(list.map((i) => i.id), ['analyzer', 'usb']);
  assert.ok(list.every((i) => i.tone !== 'bad' && !i.alert));
  assert.deepEqual(provided([gone(PPK2), ANALYZER], 'bus').map((p) => p.id), ['i2c']);
});

test('set up and not working: red, with a chip of its own', () => {
  const list = shown([{ ...PPK2, state: 'failing', detail: 'offline', error: 'no such device' },
    { ...UART, state: 'failing', detail: 'offline' }, { ...ANALYZER, state: 'failing', detail: 'not answering' }]);
  assert.equal(overall(list), 'bad');
  assert.deepEqual(list.map((i) => i.alert), ['PPK2 offline', 'Analyzer not answering', 'UART offline']);
  assert.equal(list[0].detail, 'no such device');
});

test('not measuring, asleep, switched off: grey, not red', () => {
  const list = shown([{ ...PPK2, state: 'idle', detail: 'not measuring' }, { ...USB, detail: 'asleep' }, { ...ANALYZER, state: 'idle', detail: 'switched off' }]);
  assert.deepEqual(list.map((i) => i.tone), ['idle', 'idle', 'idle']);
  assert.equal(overall(list), 'ok');
});

test('a bench with nothing', () => {
  assert.deepEqual(shown([gone(PPK2), gone(UART), gone(USB)]), []);
  assert.equal(overall([]), 'idle');
  assert.deepEqual(instruments({ list: [PPK2], status: null, consoleShown: false }), []);
});

test('the USB console and uploads keep their chips', () => {
  const usb = (u, flash, consoleShown) => shown([USB], status(u, flash), consoleShown)[0];
  assert.equal(usb({ wanted: true }).alert, 'USB console open');
  assert.equal(usb({ wanted: true, menu: {} }).alert, 'USB · menu waiting');
  assert.equal(usb({ wanted: true, menu: {} }, null, true).alert, 'USB console open');
  assert.equal(usb({}, { status: 'flashing', progress: 41.6 }).alert, 'USB · flashing 42 %');
  assert.equal(usb({}, { status: 'waiting_wake' }).alert, 'USB · waiting for wake');
  assert.equal(usb({}, { status: 'done' }).alert, undefined);
  assert.equal(usb({ use: 'main' }).tone, 'idle'); // a log, not a console that needs you
});
