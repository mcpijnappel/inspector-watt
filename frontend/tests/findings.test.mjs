// The findings' sentences and where they stand on the line (lib/findings.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { detail, findingText, inView, nothing, othersWords, pinAt, placeOf, sentence, spread, viewOf } from '../src/lib/findings.ts';
import { found } from '../src/lib/frame.ts';

const own = { kind: 'own', key: 'own:1', rule: 1, t: 60, end_t: 62.5, text: 'The radio stays on', mean_a: 0.02, charge_c: 0.05 };
const resets = (groups) => ({ kind: 'resets', key: 'resets:x', rule: null, t: 9, end_t: null, times: [9, 70], count: groups.reduce((n, g) => n + g[1], 0),
  groups: groups.map(([label, count, explanation = null, panic = null]) => ({ label, count, explanation, panic })) });
const phase = { kind: 'phase', key: 'phase:Upload', rule: 1, share: 0.617, charge_c: 0.148, duration_s: 3.1, mean_a: 0.05, in_wakes: 12, wakes: 12, t: 1, end_t: 4 };
const warning = { kind: 'warning', key: 'warning:1', rule: 1, level: 'E', message: 'no answer from 0x44', count: 128, in_wakes: 40, wakes: 41, t: 2, end_t: null, times: [2, 62, 122] };
const sleep = { kind: 'sleep', key: 'sleep:1', rule: 2, sleep_a: 8e-6, other_a: 12e-6, change: -1 / 3, voltage_mv: 3300, t: 4, end_t: 60,
  other: { id: 7, name: 'Night one', started_at: '2026-12-30T12:00:00Z', voltage_mv: 3300 } };
const NOW = new Date('2027-01-02T12:00:00Z');

test('what a finding says', () => {
  const words = [[own, 'The radio stays on'], [phase, 'Upload takes 62 % of the charge'], [warning, '“no answer from 0x44” came 128 times'],
    [{ ...warning, count: 2 }, '“no answer from 0x44” came twice'], [sleep, 'Sleep uses 8.00 µA, 33 % less than in #7'], [{ ...sleep, change: 2.1 }, 'Sleep uses 8.00 µA, 210 % more than in #7'],
    [resets([['brownout', 1]]), '1 unexpected reset: brownout'], [resets([['software reset', 24], ['software reset', 2]]), '26 unexpected resets, all software'],
    [resets([['software reset', 4], ['brownout', 2], ['software reset', 1]]), '7 unexpected resets: 5 software, 2 brownout'], [null, '']];
  for (const [f, w] of words) assert.equal(findingText(f), w);
  assert.deepEqual(sentence(phase).filter((p) => p.strong), [{ text: '62 %', strong: true }]);
});

test('the line under it', () => {
  assert.equal(detail(own, 'Upload'), '1:00.00, 2.500 s · 20.0 mA on average, 50.0 mC · in Upload');
  assert.equal(detail({ ...own, mean_a: null, charge_c: null }, undefined, false), '1:00.00, 2.500 s');
  assert.equal(detail(phase, 'Upload'), '148 mC per wake, 3.10 s · over 12 wakes');
  assert.equal(detail({ ...phase, in_wakes: 3 }, 'Upload'), '148 mC per wake, 3.10 s · in 3 of 12 wakes');
  assert.equal(detail(warning, 'Upload'), 'Error · in 40 of 41 wakes · in Upload');
  assert.equal(detail({ ...warning, level: 'W', wakes: null, in_wakes: null }, undefined), 'Warning');
  assert.equal(detail(resets([['software reset', 3, 'Rebooting']]), undefined), 'After “Rebooting”');
  // not all of them: it says for how many
  assert.equal(detail(resets([['brownout', 2], ['software reset', 1, 'Rebooting']]), undefined), '1 of 3 after “Rebooting”');
  assert.equal(detail(resets([['software reset', 14, 'WiFi on'], ['software reset', 9], ['software reset', 3, 'Connected']]), 'Boot'), '14 of 26 after “WiFi on” · in Boot');
  assert.equal(detail(resets([['brownout', 2]]), undefined), '');
  assert.match(detail(sleep, 'Sleep', true, NOW), /^12\.0 µA in “Night one”, .*[^V]$/);
  assert.match(detail({ ...sleep, voltage_mv: 4200 }, 'Sleep', true, NOW), / · at 4\.2 V, that one at 3\.3 V$/);
});

test('nothing found says what it looked at', () => {
  const r = { findings: [], hidden: [], others: { messages: 0, times: 0 }, wakes: 3, rules: true };
  const s = { running: false, current: true, lines: 10 };
  assert.match(nothing(r, { ...s, running: true }), /keeps looking/);
  assert.match(nothing({ ...r, rules: false }, s), /no phase rules/);
  assert.match(nothing({ ...r, wakes: 0 }, s), /no complete wake/);
  assert.match(nothing(r, { ...s, current: false }), /no current/);
  assert.match(nothing(r, { ...s, lines: 0 }), /no log/);
  assert.equal(othersWords(r.others), '');
  assert.equal(othersWords({ messages: 1, times: 5 }), '1 other message came three times or more, 5 times together.');
});

test('where it is, and what to show for it', () => {
  assert.deepEqual(placeOf(phase), { a: 1, b: 4 });
  assert.deepEqual(placeOf(warning, 2), { a: 122, b: 122 });
  assert.deepEqual(placeOf({ ...warning, times: undefined }), { a: 2, b: 2 });
  assert.deepEqual(viewOf({ a: 2, b: 2 }, 300), { a: 0, b: 3 }); // what came before it, from the start on
  assert.deepEqual(viewOf({ a: 100, b: 200 }, 210), { a: 85, b: 210 });
  const view = { a: 0, b: 1000 };
  assert.equal(inView({ a: 1, b: 4 }, view), false); // a hair
  assert.equal(inView({ a: 1, b: 40 }, view), true);
  assert.equal(inView({ a: 990, b: 1040 }, view), false);
  assert.equal(inView({ a: 5, b: 5 }, view), false);
  assert.equal(inView({ a: 5, b: 5 }, { a: 2, b: 8 }), true);
  assert.equal(pinAt(phase, { a: 2, b: 9 }), 2); // it began before the view
  assert.equal(pinAt(phase, { a: 5, b: 9 }), null);
  assert.equal(pinAt(warning, { a: 50, b: 200 }), 62);
  assert.equal(pinAt(warning, { a: 63, b: 100 }), null);
});

test('pins stand next to each other', () => {
  assert.deepEqual(spread([100, 300], 400, 28), [100, 300]);
  assert.deepEqual(spread([100, 100, 90], 400, 28), [118, 146, 90]); // in the order of the line
  assert.deepEqual(spread([0, 400], 400, 28), [14, 386]);
  assert.deepEqual(spread([395, 398], 400, 28), [358, 386]);
  assert.deepEqual(spread([], 400, 28), []);
  const many = spread(Array(8).fill(50), 100, 28); // no room: still inside
  assert.ok(many.every((x) => x >= 0 && x <= 100));
});

test('the sessions list finds a finding', () => {
  const all = [{ id: 1, name: 'a', notes: '', project_id: 1, finding: own }, { id: 2, name: 'b', notes: '', project_id: 1, finding: null }, { id: 3, name: 'c', notes: '', project_id: 1 }];
  assert.deepEqual(found(all, 1, 'RADIO').map((s) => s.id), [1]);
  assert.equal(found(all, 1, 'b').length, 1);
});
