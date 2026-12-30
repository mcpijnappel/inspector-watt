// Compare draws two recordings on one time axis: their points joined onto one list of times. A line then has `undefined`
// where only the other one has a point (drawn on past it), and null where its own data is missing (the line breaks).

import uPlot from 'uplot';
import type { Series } from './types';

type Values = (number | null | undefined)[];

/** Both lines on one x axis. A hole in one's data is a single null: it's stretched over the other one's points up to
 *  its next value, or the line would run straight across the hole. */
export function joined(a: Series, b: Series): [x: number[], a: Values, b: Values] {
  const expand = [0, 2] as uPlot.JoinNullMode[]; // per column: x, then the line (2 = JoinNullMode.Expand)
  return uPlot.join([[a.x, a.y], [b.x, b.y]] as uPlot.AlignedData[], [expand, expand]) as unknown as [number[], Values, Values];
}

/** The line's value at point i, or the fewest points away when only the other line has a point there; null in a hole. */
export function nearest(ys: Values, i: number, reach = 40): number | null {
  if (ys[i] !== undefined) return ys[i] as number | null;
  let [left, right] = [true, true];
  for (let d = 1; d < reach && (left || right); d++) {
    const [l, r] = [ys[i - d], ys[i + d]];
    if (left && l != null) return l;
    if (right && r != null) return r;
    if (l === null) left = false; // not past a hole
    if (r === null) right = false;
  }
  return null;
}
