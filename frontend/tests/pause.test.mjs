// Clearing a selection on Live, and which Escape does it (lib/pause.ts).
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { afterClear, afterLook, escapesSelection, takesText } from '../src/lib/pause.ts';

const esc = (more = {}) => ({ key: 'Escape', repeat: false, isComposing: false, defaultPrevented: false, ...more });
const BODY = { tagName: 'BODY' };

test('only a pause that came from dragging ends with the selection', () => {
  assert.equal(afterClear('select', false), null);
  assert.equal(afterClear('user', false), 'user');
  assert.equal(afterClear('off', false), 'off');
});

test('dragged, and then the board went off: it stays paused until the power is back', () => {
  assert.equal(afterClear('select', true), 'off');
  assert.equal(afterClear('user', true), 'user');
});

test('zoomed in: a next selection’s × doesn’t throw the view away', () => {
  assert.equal(afterClear(afterLook('select'), false), 'user');
  assert.equal(afterLook('off'), 'off'); // still goes on when the power is back
  assert.equal(afterLook(null), null);
});

test('Escape is for the topmost thing only', () => {
  assert.equal(escapesSelection(esc(), BODY, false), true);
  assert.equal(escapesSelection(esc(), BODY, true), false); // a popover or dialog is open
  assert.equal(escapesSelection(esc({ repeat: true }), BODY, false), false); // still held from closing it
  assert.equal(escapesSelection(esc({ defaultPrevented: true }), BODY, false), false);
  assert.equal(escapesSelection(esc({ isComposing: true }), BODY, false), false);
  assert.equal(escapesSelection(esc({ key: 'Enter' }), BODY, false), false);
  assert.equal(escapesSelection(esc(), null, false), true);
});

test('Escape in a text field is that field’s', () => {
  for (const t of [{ tagName: 'INPUT', type: 'text' }, { tagName: 'INPUT', type: 'search' }, { tagName: 'INPUT' },
    { tagName: 'TEXTAREA' }, { tagName: 'SELECT' }, { tagName: 'DIV', isContentEditable: true }]) {
    assert.equal(takesText(t), true);
    assert.equal(escapesSelection(esc(), t, false), false);
  }
  for (const t of [{ tagName: 'INPUT', type: 'checkbox' }, { tagName: 'BUTTON', type: 'button' }, BODY, null]) assert.equal(takesText(t), false);
});

test('whatever closes on Escape can be seen to be open (OVERLAYS)', () => {
  const root = new URL('../src/components/', import.meta.url);
  const files = readdirSync(root, { recursive: true }).filter((f) => f.endsWith('.svelte'));
  let seen = 0;
  for (const f of files) {
    const text = readFileSync(new URL(f, root), 'utf8');
    if (!/'Escape'|use:outside/.test(text)) continue;
    // no popup: a form in the page, whose text field takes Escape itself (takesText). If it gets one, it's checked again
    if (f === 'FindingsPanel.svelte' && /<textarea[^>]*onkeydown=\{keys\}/.test(text) && !/use:outside/.test(text)) continue;
    seen++;
    assert.match(text, /class="popover|role=("|\{\w+ \? ')(alert)?dialog|role="listbox"/, f);
  }
  assert.ok(seen > 5);
});
