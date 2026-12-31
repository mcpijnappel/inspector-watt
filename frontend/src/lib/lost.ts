// The lost count (Live's Data tile, Settings › Health, the PPK2's guide): capture counts since measuring started, or
// since someone reset it, and says which (lost_since), so every browser says the same.
import { fmtStarted } from './format.ts';

type Lost = { lost: number; lost_since?: number | null };

/** "since 22:40", "since 30 Dec 22:40" on another day; '' while it counts from when measuring started. */
export function sinceText(s: Lost | null | undefined, now = new Date()): string {
  if (s?.lost_since == null) return '';
  const d = new Date(s.lost_since * 1000);
  const text = fmtStarted(d.toISOString());
  return `since ${d.toDateString() === now.toDateString() ? text.slice(text.lastIndexOf(' ') + 1) : text}`;
}

/** Samples lost between two looks: after a reset in between, the ones since it. */
export const lostBetween = (a: Lost, b: Lost): number => (a.lost_since ?? null) === (b.lost_since ?? null) ? b.lost - a.lost : b.lost;
