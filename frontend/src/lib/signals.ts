// What a recording stores, fixed at its start (sessions.signals, api/signals.py): current, voltage, logs, buses. A session
// without current is one like any other with the parts it has; whatever is about current is empty (null), never 0.
import type { MeterStatus, Signal, Status } from './api';

export const hasCurrent = (s: { signals?: Signal[] | null } | null | undefined): boolean =>
  s?.signals == null || s.signals.some((x) => x.kind === 'current');

/** "the log and I2C", "2 logs", from the words the api gives (["log", "I2C"]). */
export function recordsText(words: string[]): string {
  const w = words.map((x) => (x === 'log' || x === 'current' || x === 'voltage' ? `the ${x}` : x));
  return w.length < 2 ? w.join('') : `${w.slice(0, -1).join(', ')} and ${w[w.length - 1]}`;
}

const running = (st: Status | null | undefined) => (st?.session?.active ? st.session.session : undefined);

/** The running recording is one without current. */
export const recordsNoCurrent = (st: Status | null | undefined): boolean => {
  const s = running(st);
  return s != null && !hasCurrent(s);
};

/** Live is the timeline strip: this bench has no current meter, or the running recording is without current and the
 *  meter isn't measuring. Any other bench keeps its chart, also while its meter is gone for a while. */
export const showsStrip = (st: Status | null | undefined): boolean =>
  st != null && (st.meter == null || (recordsNoCurrent(st) && !(st.meter.connected && st.meter.streaming)));

/** A meter that was plugged in while a recording without current runs: what that stores was fixed at its start. */
export const lateMeter = (st: Status | null | undefined): MeterStatus | null =>
  st?.meter?.connected && recordsNoCurrent(st) ? st.meter : null;

/** Nothing comes in: the meter is away or doesn't measure, or the board is off. Without a current meter, or in a
 *  recording without current, there's only the log, and it keeps coming. */
export const nothingComesIn = (st: Status | null | undefined): boolean =>
  st?.meter != null && !recordsNoCurrent(st) && (!st.meter.connected || !st.meter.streaming || st.power?.on === false);

/** What the Record menu can start: with current, without (no meter on this bench), or without after a warning. */
export const recordMode = (st: Status | null | undefined): 'current' | 'none' | 'offline' =>
  st == null || st.meter?.connected ? 'current' : st.meter == null ? 'none' : 'offline';
