// The Overview's numbers in words, and its blocks: how long a charge lasts, how often a board wakes, when something
// was measured, and a block per phase as big as the charge it uses. Pure, tested in tests/days.test.mjs.
import type { Finding } from './findings';
import type { CountedSession, Overview, OverviewRow, ProjectController, SessionSummary } from './api';
import { fmtAmps } from './format.ts';

export type Words = { value: string; unit: string };

const MAX_YEARS = 10;
const YEAR = 365.25;
/** 1 decimal under 10 ("4.6", but "5"), whole above. */
const short = (v: number) => (v < 9.95 ? String(+v.toFixed(1)) : v.toFixed(0));
const unit = (value: string, word: string) => ({ value, unit: value === '1' ? word : `${word}s` });

/** Days on a charge -> "103 days", "18 hours", "3.1 years", at most "10+ years" (no battery holds out that long). */
export function lifeWords(days: number | null | undefined): Words {
  if (days == null || !(days > 0)) return { value: '–', unit: '' };
  if (days < 1 / 24) return unit(String(Math.max(1, Math.round(days * 1440))), 'minute');
  if (days < 2) return unit(short(days * 24), 'hour');
  if (days < 999.5) return unit(short(days), 'day');
  if (days < MAX_YEARS * YEAR) return unit(short(days / YEAR), 'year');
  return { value: `${MAX_YEARS}+`, unit: 'years' };
}

/** A life as a length for a bar: everything past the cap is the same. */
export const barDays = (days: number) => Math.min(days, MAX_YEARS * YEAR);

/** "808 µA" as a number and its unit. */
export function ampWords(a: number | null | undefined): Words {
  const [value, u = ''] = fmtAmps(a).split(' ');
  return { value, unit: u };
}

/** How often it wakes -> "12 s", "5 min", "1 hour", "2 days". */
export function everyWords(s: number): string {
  if (s < 59.5) return `${short(s)} s`;
  if (s < 3570) return `${short(s / 60)} min`;
  const { value, unit: u } = s < 86400 * 0.995 ? unit(short(s / 3600), 'hour') : unit(short(s / 86400), 'day');
  return `${value} ${u}`;
}

/** The day something was measured: "today", "yesterday", "30 Dec", "30 Dec 2025" in another year. */
export function dayWords(iso: string, now = new Date()): string {
  const d = new Date(iso);
  const day = (x: Date) => Date.UTC(x.getFullYear(), x.getMonth(), x.getDate()) / 864e5;
  const ago = day(now) - day(d);
  if (ago === 0) return 'today';
  if (ago === 1) return 'yesterday';
  const mon = d.toLocaleString('en-GB', { month: 'short' });
  return `${d.getDate()} ${mon}${d.getFullYear() !== now.getFullYear() ? ` ${d.getFullYear()}` : ''}`;
}

/** A share of the charge -> "89", "5.4", "<0.1". */
export function pct(share: number): string {
  const p = share * 100;
  return p < 0.05 ? '<0.1' : p < 9.95 ? p.toFixed(1) : p.toFixed(0);
}

/** How much a board slept in a session that counts as one without sleep: "never slept", "slept in only 1 of 20 wakes". */
export const sleptWords = (slept: number | null | undefined, wakes: number | null | undefined) =>
  slept ? `slept in only ${slept} of ${wakes} wakes` : 'never slept';

export type Newer = { why: 'running' | 'no_current' | 'pinned' | 'no_wake' | 'no_sleep'; wakes?: number; sleep_wakes?: number };

/** Why a newer session isn't the one that counts, after its number: in a sentence, … */
export function newerWords(n: Newer): string {
  if (n.why === 'running') return 'is recording now.';
  if (n.why === 'no_current') return 'is newer, but has no current.';
  if (n.why === 'no_wake') return 'is newer, but has no complete wake.';
  if (n.why === 'no_sleep') return `is newer, but the board ${sleptWords(n.sleep_wakes, n.wakes)} in it.`;
  return 'is newer.';
}

/** … and short, in the list of controllers. */
export function newerShort(n: Newer): string {
  if (n.why === 'running') return 'recording now';
  if (n.why === 'no_current') return 'without current';
  if (n.why === 'no_wake') return 'without a complete wake';
  return n.why === 'no_sleep' ? sleptWords(n.sleep_wakes, n.wakes) : '';
}

/** What to know about a session without sleep before you read its number; null: nothing. */
export function awakeNote(s: { slept: boolean | null; sleep_wakes: number | null; wakes: number | null }): string | null {
  if (s.slept !== false) return null;
  return `The board ${sleptWords(s.sleep_wakes, s.wakes)} in this session, so this is for a board that's ${s.sleep_wakes ? 'mostly ' : ''}awake.`;
}

/** The versions with a bar: the ones that slept, as only those compare. Without any, all of them. */
export function comparable<T extends { slept: boolean | null }>(versions: T[]): T[] {
  return versions.some((v) => v.slept) ? versions.filter((v) => v.slept) : versions;
}

export type Share = { key: string; share: number };
export type Rect = { key: string; x: number; y: number; w: number; h: number };

export const GAP = 4;
/** Narrower or lower than this (px) is a line, not a block. */
const MIN_PX = 6;

/** A block per share, each as big as its share: the biggest takes a side of the box over its full length, the next one
 *  a side of what's left, and so on. `first` is how the first cut goes: the biggest at the left ("x") or on top ("y").
 *  Shares too small for a block are left out. */
export function blocks(shares: Share[], w: number, h: number, first: 'x' | 'y' = 'x'): Rect[] {
  const list = shares.filter((s) => s.share > 0).sort((a, b) => b.share - a.share);
  const out: Rect[] = [];
  let [x, y] = [0, 0];
  let left = list.reduce((a, s) => a + s.share, 0);
  for (let i = 0; i < list.length; i++) {
    const along = i === 0 ? first : w >= h ? 'x' : 'y';
    const room = along === 'x' ? w : h;
    const f = list[i].share / left;
    const last = i === list.length - 1;
    const size = last ? room : Math.round((room - GAP) * f);
    const rest = room - size - GAP;
    // what comes after this one is too thin to see: this one takes its place
    const all = last || rest < MIN_PX;
    const r = along === 'x' ? { x, y, w: all ? w : size, h } : { x, y, w, h: all ? h : size };
    if (r.w < MIN_PX || r.h < MIN_PX) break;
    out.push({ key: list[i].key, ...r });
    if (all) break;
    if (along === 'x') [x, w] = [x + size + GAP, rest];
    else [y, h] = [y + size + GAP, rest];
    left -= list[i].share;
  }
  return out;
}

/** What fits in a block: the name large with the charge under it, small above its percentage, on one line, or nothing. */
export type Fit = 'big' | 'small' | 'row' | 'none';

/** `px`: the letter size of a large name. Widths are estimates (0.56 of the size per letter). */
export function fit(name: string, r: { w: number; h: number }, px = 52): Fit {
  const wide = (size: number, letters: number) => size * 0.56 * letters;
  if (r.h >= px * 3 && r.w >= wide(px, name.length + 4) + 72) return 'big';
  if (r.h >= 54 && r.w >= Math.max(64, wide(14, name.length) + 18)) return 'small';
  if (r.h >= 24 && r.w >= wide(14, name.length + 5) + 18) return 'row';
  return 'none';
}

/** What stands in for the headline and the blocks while they load, hidden: the same layout with text of the usual length, so
 *  the page already has its height. null: no session to count on, so there won't be a headline. */
export function standIn(controllers: ProjectController[], capacityMah: number | null): { overview: Overview; row: OverviewRow; sessions: SessionSummary[]; names: { id: number; name: string }[] } | null {
  const measured = controllers.filter((c) => c.measured > 0);
  if (!measured.length) return null;
  const at = '2026-12-28T12:00:00Z';
  const option = { every_s: 300, mean_a: 888e-6, days: 88, shares: {} };
  const several = measured.some((c) => c.sessions > 1);
  const session: CountedSession = {
    id: 888, name: '', started_at: at, duration_s: 1, avg_a: 888e-6, status: 'stopped', voltage_mv: null, profile: '', how: 'wakes', pinned: false, version: null,
    slept: true, sleep_wakes: 88, looked: null, sleep_a: null, sleep_phase: null, wake_c: null, wakes: 88, every_s: 300, battery_days: 88, blocks: [], findings: ['a', 'b', 'c'].map((key, i) => ({ kind: 'own', n: i + 1, key, rule: 0, text: 'Upload takes 62 % of the charge', t: 0, end_t: 1 }) as Finding),
    options: capacityMah == null ? [option] : [option, option, option],
  };
  const row: OverviewRow = { id: -1, name: '', type: '', on_bench: false, sessions: 1, firmware: null, session, newer: several ? { id: 888, name: '', started_at: at, why: 'no_wake' } : null };
  // two to choose from: then "Use another session…" is there
  const choice = { id: 888, controller_id: -1, charge_c: 1, status: 'stopped' } as SessionSummary;
  return { overview: { capacity_mah: capacityMah, controllers: [row] } as unknown as Overview, row, sessions: measured.some((c) => c.measured > 1) ? [choice, choice] : [], names: measured.map((c) => ({ id: c.id, name: c.name })) };
}

/** The controllers as the project knows them, until the overview says what they use. */
export const waitingRows = (controllers: ProjectController[]): OverviewRow[] =>
  controllers.map((c) => ({ id: c.id, name: c.name, type: c.type.name, on_bench: c.on_bench, sessions: c.sessions, firmware: c.firmware, session: null, newer: null }));
