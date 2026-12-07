import assert from 'node:assert/strict';
import { test } from 'node:test';

import { markBanner, roughly, warningDetail, warningTitle } from '../src/lib/computerwords.ts';

process.env.TZ = 'UTC';
const at = (hms) => Date.parse(`2026-12-06T${hms}Z`) / 1000;
const mark = (what, t, end_t, wall, data = {}) => ({ t, end_t, wall: `2026-12-06T${wall}+00:00`, data: { what, ...data } });

test('roughly', () => {
  assert.equal(roughly(0.4), '1 s');
  assert.equal(roughly(2.2), '2 s');
  assert.equal(roughly(40), '40 s');
  assert.equal(roughly(200), '3 min');
  assert.equal(roughly(3600), '1 h');
  assert.equal(roughly(3900), '1 h 5 min');
});

test('warning titles get their time', () => {
  const w = { id: 'undervoltage_seen', level: 'warning', chip: 'Power dropped', title: "The Pi's power dropped too low at least once",
    detail: '2 times. It clears when the tracker restarts.', todo: '', banner: null, since: at('14:02:00'), last: at('14:03:12') };
  assert.equal(warningTitle(w), "The Pi's power dropped too low at least once since 14:02");
  assert.equal(warningDetail(w), '2 times, the last at 14:03:12. It clears when the tracker restarts.');
  assert.equal(warningTitle({ ...w, since: null }), w.title);
  assert.equal(warningDetail({ ...w, last: undefined }), w.detail);
});

test('a recording keeps a mark of power, a slowed CPU and heat', () => {
  assert.equal(markBanner([], () => null), null);
  const b = markBanner([mark('undervoltage', 10, 12.1, '14:03:12'), mark('slowed', 11, 51, '14:03:13')], () => null);
  assert.equal(b.head, 'Power dropped during this recording:');
  assert.equal(b.text, 'under-voltage at 14:03:12 for about 2 s and the CPU slowed down at 14:03:13 for 40 s. Current, timing and logs from those moments may be off.');
  const hot = markBanner([mark('hot', 0, 60, '15:00:00', { peak_c: 81.4 }), mark('hot', 100, 160, '15:01:40', { peak_c: 83 })], () => null);
  assert.equal(hot.head, 'The computer got too hot during this recording:');
  assert.equal(hot.text.split('.')[0], 'the CPU was too hot (up to 83 °C) 2 times from 15:00:00, 2 min in all');
  const going = markBanner([mark('slowed', 5, null, '16:00:05')], () => null);
  assert.equal(going.head, 'The computer slowed down during this recording:');
  assert.match(going.text, /^the CPU slowed down since 16:00:05, still going\./);
  const cut = markBanner([mark('undervoltage', 5, 6, '16:00:05', { cut: true })], () => null);
  assert.match(cut.text, /for about 1 s \(until the tracker restarted\)/);
});
