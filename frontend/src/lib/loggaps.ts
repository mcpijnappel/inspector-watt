// Stretches of a serial log that are lost (its source was away): a row of their own in the log, and hatching on the
// timeline. Live gets them among the lines (capture's LogLine.gap), a session as log_gap events.

/** A log line as the panels show it; gap: it isn't a line but a lost stretch, up to `end` (x). */
export type MaybeGap = { x: number | null; gap?: { end: number; reason: string } };
export type GapSpan = { a: number; b: number };

/** Lines with the lost stretches among them, by where they begin (both in order). A stretch that begins at a line's
 *  time goes before it. */
export function withGaps<T extends MaybeGap>(lines: T[], gaps: T[]): T[] {
  const out: T[] = [];
  let g = 0;
  for (const l of lines) {
    while (g < gaps.length && l.x != null && (gaps[g].x ?? 0) <= l.x) out.push(gaps[g++]);
    out.push(l);
  }
  return [...out, ...gaps.slice(g)];
}

/** The lost stretches among lines, as spans on the x axis. */
export const gapSpans = (lines: MaybeGap[]): GapSpan[] =>
  lines.flatMap((l) => (l.gap && l.x != null ? [{ a: l.x, b: l.gap.end }] : []));

/** "6.41 s of the log are missing." and why, as a sentence. */
export function gapText(l: MaybeGap): { what: string; why: string } {
  const s = (l.gap?.end ?? 0) - (l.x ?? 0);
  const r = l.gap?.reason ?? '';
  const n = s < 120 ? `${s.toFixed(2)} s` : `${(s / 60).toFixed(1)} min`;
  return { what: `${n} of the log are missing.`, why: r ? `${r[0].toUpperCase()}${r.slice(1)}${/[.!?]$/.test(r) ? '' : '.'}` : '' };
}
