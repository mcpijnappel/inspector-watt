// The pin drawing's data: a board's layout (from the api, footprints.py) joined with its library pins. Used by
// PinDrawing in the library and, later, the Hardware tab's Pins panel.
import type { CtlPin, PinLayout } from './api';

/** One place in the drawing: a pin of the board, or a name that isn't one (GND, NC), drawn without a GPIO. */
export type PinCell = { name: string; pin: CtlPin | null };
export type PinRows = {
  rows: { left: PinCell | null; right: PinCell | null }[];
  top: PinCell[];
  bottom: PinCell[];
  back: PinCell[];
  /** the board's pins that aren't on an edge: listed under the drawing, their place isn't known */
  other: PinCell[];
};

export function pinRows(layout: PinLayout, pins: CtlPin[]): PinRows {
  const byName = new Map(pins.map((p) => [p.pin, p]));
  const cell = (name: string): PinCell => ({ name, pin: byName.get(name) ?? null });
  const left = (layout.left ?? []).map(cell), right = (layout.right ?? []).map(cell);
  const n = Math.max(left.length, right.length);
  return {
    rows: Array.from({ length: n }, (_, i) => ({ left: left[i] ?? null, right: right[i] ?? null })),
    top: (layout.top ?? []).map(cell),
    bottom: (layout.bottom ?? []).map(cell),
    back: (layout.back ?? []).map(cell),
    other: (layout.other ?? []).map(cell),
  };
}

const FREE: Record<string, string> = { GND: 'ground', AGND: 'analog ground', NC: 'not connected' };

/** What the drawing writes next to a pin: the label printed on the board (when it says more than the GPIO's
 *  number, as "4" or "IO4" next to GPIO4 doesn't) and the GPIO; for a name that isn't a pin, what it is. */
export function pinWords(c: PinCell): { label: string; gpio: string } {
  if (!c.pin) return { label: FREE[c.name] ?? '', gpio: '' };
  const gpio = c.pin.gpio ?? '';
  let label = c.pin.label ?? '';
  const num = (s: string) => s.match(/^(?:GPIO|IO)?(\d+)$/i)?.[1];
  if (gpio && num(label) != null && num(label) === num(gpio)) label = '';
  if (label === c.name) label = '';
  return { label, gpio };
}

/** The pin a tap may pick: only the board's own pins, not GND or NC. */
export const pickable = (c: PinCell | null): c is PinCell & { pin: CtlPin } => !!c?.pin;
