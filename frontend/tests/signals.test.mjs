// What a recording stores, and what the pages do without current (lib/signals.ts, lib/cycletypes.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addCharge, asCycleRow, cycleRows, typeViews, typicalByDuration, typicalIndex } from '../src/lib/cycletypes.ts';
import { fmtSpanMs } from '../src/lib/format.ts';
import { hasCurrent, lateMeter, nothingComesIn, recordMode, recordsNoCurrent, recordsText, showsStrip } from '../src/lib/signals.ts';

const CUR = { kind: 'current', id: 'ppk2', label: 'PPK2' };
const LOG = { kind: 'serial', id: 'uart', label: 'UART' };
const status = (meter, signals) => ({ meter, session: signals ? { active: true, session: { signals } } : { active: false } });
const ON = { label: 'PPK2', connected: true, streaming: true };
const OFF = { label: 'PPK2', connected: true, streaming: false };
const GONE = { label: 'PPK2', connected: false, streaming: false };

test('a session that doesn’t say what it recorded is from before: with current', () => {
  assert.equal(hasCurrent({ signals: [CUR, LOG] }), true);
  assert.equal(hasCurrent({ signals: [LOG] }), false);
  assert.equal(hasCurrent({ signals: [] }), false);
  assert.ok(hasCurrent({}) && hasCurrent(null) && hasCurrent(undefined));
});

test('what it records, in words', () => {
  assert.equal(recordsText(['log']), 'the log');
  assert.equal(recordsText(['log', 'I2C']), 'the log and I2C');
  assert.equal(recordsText(['current', '2 logs', 'I2C']), 'the current, 2 logs and I2C');
  assert.equal(recordsText([]), '');
});

test('bench A keeps its chart, also while the PPK2 is gone', () => {
  for (const m of [ON, OFF, GONE]) {
    assert.equal(showsStrip(status(m)), false);
    assert.equal(showsStrip(status(m, [CUR, LOG])), false);
    assert.equal(lateMeter(status(m, [CUR, LOG])), null);
  }
  assert.deepEqual([ON, OFF, GONE].map((m) => recordMode(status(m))), ['current', 'current', 'offline']);
  assert.equal(recordMode(null), 'current'); // not known yet: as it was
  assert.equal(showsStrip(null), false);
});

test('nothing comes in: the board or measuring is off, or the meter is away', () => {
  const on = (m, power, signals) => ({ ...status(m, signals), power: { on: power } });
  assert.equal(nothingComesIn(on(ON, true)), false);
  assert.equal(nothingComesIn(on(ON, null)), false); // not known: it may be on
  for (const st of [on(ON, false), on(OFF, true), on(GONE, true)]) assert.equal(nothingComesIn(st), true);
  // the log keeps coming: no meter on this bench, or a recording without current
  for (const st of [on(null, false), on(GONE, false, [LOG]), null, undefined]) assert.equal(nothingComesIn(st), false);
});

test('benches C and D, and a recording without current', () => {
  assert.equal(showsStrip(status(null)), true);
  assert.equal(recordMode(status(null)), 'none');
  assert.equal(showsStrip(status(GONE, [LOG])), true);
  assert.equal(showsStrip(status(ON, [LOG])), false); // it measures again: the chart, with a word that it isn't recorded
  assert.equal(lateMeter(status(ON, [LOG])), ON);
  assert.equal(lateMeter(status(GONE, [LOG])), null);
  assert.equal(lateMeter(status(null, [LOG])), null);
  assert.ok(recordsNoCurrent(status(null, [LOG])) && !recordsNoCurrent(status(null)));
});

// cycles of 10, 30, 20 s: a phase 0 of 2 s and a phase 1 of the rest
const result = (charge) => {
  let t = 0;
  const cycles = [10, 30, 20].map((d, i) => {
    const c = { i, t, end_t: t + d, closed: true, complete: true, charge_c: charge, mean_a: null,
      phases: [[0, t, t + 2, charge, null, null, 1], [1, t + 2, t + d, charge, null, null, 1]] };
    t += d;
    return c;
  });
  return { cycles, types: [], stats: [{ typical_index: 1, phases: [] }], sleep_rule: -1 };
};

test('cycles without charge: empty, never 0', () => {
  const [all] = typeViews(result(null));
  assert.deepEqual(all.instances.map((x) => [x.dur, x.charge]), [[10, null], [30, null], [20, null]]);
  const rows = cycleRows(all.instances[0], 3);
  assert.deepEqual(rows.map((r) => [r.dur, r.charge, r.mean]), [[2, null, null], [8, null, null], [null, null, null]]);
  const row = asCycleRow(all.instances[1]);
  assert.deepEqual([row.charge_c, row.mean_a], [null, null]);
  assert.equal(typicalByDuration(all), 2); // the middle one, 20 s
  assert.equal(addCharge([{ charge: 1 }, { charge: null }]), null);
  assert.equal(addCharge([]), 0);
});

test('with charge it’s what it was', () => {
  const [all] = typeViews(result(0.5));
  assert.equal(all.instances[0].charge, 1);
  assert.equal(asCycleRow(all.instances[0]).mean_a, 0.1);
  assert.deepEqual(cycleRows(all.instances[0], 3).map((r) => r.charge), [0.5, 0.5, 0]);
  assert.equal(typicalIndex(all, { typical_index: 1 }), 1); // the api's, by charge
});

test('the PC’s clock: no finer than a millisecond', () => {
  assert.deepEqual([0.00004, 0.0123, 0.9996, 18.2].map(fmtSpanMs), ['0 ms', '12 ms', '1000 ms', '18.2 s']);
});
