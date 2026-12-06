// Words for the computer warnings (api computer.py): the times the api leaves out of its texts, and the banner on a
// recording that under-voltage, a slowed CPU or urgent heat happened during (its "computer" events).

import type { ComputerWarning } from './api';

/** Unix time -> local "14:02". */
export function hhmm(unix: number): string {
  const d = new Date(unix * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** Unix time -> local "14:02:07". */
export function hhmmss(unix: number): string {
  const d = new Date(unix * 1000);
  return `${hhmm(unix)}:${String(d.getSeconds()).padStart(2, '0')}`;
}

/** The warning's title with its time: "The Pi's power dropped too low at least once since 14:02". */
export function warningTitle(w: ComputerWarning): string {
  return w.since != null ? `${w.title} since ${hhmm(w.since)}` : w.title;
}

/** The warning's detail, with when the last one was where that's known: "2 times, the last at 14:03:12. It clears …". */
export function warningDetail(w: ComputerWarning): string {
  if (w.last == null) return w.detail;
  const i = w.detail.indexOf('. ');
  const at = `, the last at ${hhmmss(w.last)}.`;
  return i < 0 ? `${w.detail.replace(/\.$/, '')}${at}` : `${w.detail.slice(0, i)}${at}${w.detail.slice(i + 1)}`;
}

/** Seconds -> "2 s", "40 s", "3 min", "1 h 5 min": how long, roughly. */
export function roughly(s: number): string {
  if (s < 1.5) return '1 s';
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** A "computer" event as GET /api/sessions/{id}/events gives it. */
export type ComputerMark = { t: number; end_t: number | null; wall?: string | number | null; data: Record<string, unknown> };

const unix = (w: string | number | null | undefined) => (w == null ? null : typeof w === 'number' ? w : Date.parse(w) / 1000 || null);

const WHAT = ['undervoltage', 'slowed', 'hot'] as const;

/** The session page's banner: {head, text}, or null when nothing happened. `wallOf` gives the clock time of a session
 *  time where the event has none. */
export function markBanner(marks: ComputerMark[], wallOf: (t: number) => number | null): { head: string; text: string } | null {
  if (!marks.length) return null;
  const by = (w: string) => marks.filter((m) => m.data.what === w);
  const parts: string[] = [];
  for (const what of WHAT) {
    const ms = by(what);
    if (!ms.length) continue;
    const first = ms[0];
    const wall = unix(first.wall) ?? wallOf(first.t);
    const at = wall != null ? ` at ${hhmmss(wall)}` : '';
    const going = ms.some((m) => m.end_t == null);
    const total = ms.reduce((a, m) => a + (m.end_t != null ? m.end_t - m.t : 0), 0);
    const cut = ms.some((m) => m.data.cut);
    const long = going ? (wall != null ? ` since ${hhmmss(wall)}, still going` : ', still going')
      : ms.length === 1 ? `${at} for ${total < 3 ? 'about ' : ''}${roughly(total)}${cut ? ' (until the tracker restarted)' : ''}`
      : ` ${ms.length} times from ${wall != null ? hhmmss(wall) : 'the start'}, ${roughly(total)} in all`;
    const name = what === 'undervoltage' ? 'under-voltage'
      : what === 'slowed' ? 'the CPU slowed down'
      : `the CPU was too hot (up to ${Math.max(...ms.map((m) => Number(m.data.peak_c) || 0)).toFixed(0)} °C)`;
    parts.push(`${name}${going && ms.length > 1 ? ` ${ms.length} times` : ''}${long}`);
  }
  if (!parts.length) return null;
  const head = by('undervoltage').length ? 'Power dropped during this recording:'
    : by('hot').length ? 'The computer got too hot during this recording:'
    : 'The computer slowed down during this recording:';
  const list = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
  return { head, text: `${list}. Current, timing and logs from those moments may be off.` };
}
