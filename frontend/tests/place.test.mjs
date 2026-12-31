// Popups stay inside the window (lib/place.ts), and every popup in the app uses it.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { MARGIN, placed } from '../src/lib/place.ts';

const WIN = { w: 1000, h: 700 };
const at = (left, top, w = 36, h = 36) => ({ left, right: left + w, top, bottom: top + h });

test('room enough: under the anchor, on the side asked for', () => {
  assert.deepEqual(placed(at(500, 10), { w: 220, h: 200 }, WIN), { left: 316, top: 52, width: 220, height: 200 });
  assert.deepEqual(placed(at(500, 10), { w: 220, h: 200 }, WIN, 'left'), { left: 500, top: 52, width: 220, height: 200 });
});

test('the ⋯ menu wrapped to the left edge opens inside the window', () => {
  assert.equal(placed(at(24, 40), { w: 220, h: 200 }, WIN).left, 24); // no room to line up right: left, at its button
});

test('low in the window: above the anchor, and it scrolls when neither side has the room', () => {
  assert.equal(placed(at(500, 640), { w: 220, h: 200 }, WIN).top, 434);
  const tall = placed(at(500, 300), { w: 220, h: 900 }, WIN);
  assert.equal(tall.top, 342);
  assert.equal(tall.height, 346);
});

test('no anchor, size or window puts a popup past an edge', () => {
  for (const win of [WIN, { w: 360, h: 640 }, { w: 640, h: 300 }])
    for (const w of [120, 380, 900])
      for (const h of [40, 300, 1200])
        for (let x = -200; x <= win.w + 200; x += 40)
          for (let y = -200; y <= win.h + 200; y += 40)
            for (const side of ['left', 'right']) {
              const r = placed(at(x, y), { w, h }, win, side);
              const where = JSON.stringify({ win, w, h, x, y, side, r });
              assert.ok(r.left >= MARGIN && r.left + r.width <= win.w - MARGIN, where);
              assert.ok(r.top >= MARGIN && r.top + r.height <= win.h - MARGIN, where);
            }
});

test('every popover uses it', () => {
  const src = new URL('../src/', import.meta.url);
  let found = 0;
  for (const f of readdirSync(src, { recursive: true }).filter((n) => n.endsWith('.svelte'))) {
    const text = readFileSync(new URL(f, src), 'utf8');
    for (const m of text.matchAll(/<\w+\s[^>]*class="[^"]*\bpopover\b[^"]*"[^\n]*/g)) {
      found++;
      assert.match(m[0], /\buse:place\b/, `${f}: this popover can open outside the window, add use:place (lib/place.ts)`);
    }
  }
  assert.ok(found >= 11, `only ${found} popovers found: does the search still match them?`);
});

test('no room to line up right (the menu is in the way): it lines up left', () => {
  const chip = { left: 94, right: 210, top: 50, bottom: 84 };
  assert.equal(placed(chip, { w: 400, h: 300 }, { w: 1000, h: 800 }, 'right', 6, 82).left, 94);
  assert.equal(placed({ ...chip, left: 500, right: 616 }, { w: 400, h: 300 }, { w: 1000, h: 800 }, 'right', 6, 82).left, 216);
  assert.equal(placed(chip, { w: 340, h: 300 }, { w: 360, h: 800 }).left, 12); // a phone: from edge to edge
});
