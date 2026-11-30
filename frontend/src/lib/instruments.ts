// The bench's instruments for the bench chip and its menu. The api says what there is and how each is doing
// (GET /api/instruments: capture's and the modules'), never a fixed set here: an instrument this bench doesn't have isn't
// in the list and isn't an error. Red ('bad') is only for one that is set up and not working. On top of that come an
// upload and the USB console, which need a chip of their own while they need you.
import type { FlashJob, InstrumentInfo, PowerStatus, Provided, Status } from './api';

/** ok: working · idle: there, nothing going on (grey) · warn / flash: needs you, not broken · bad: offline or failing. */
export type Tone = 'ok' | 'idle' | 'warn' | 'flash' | 'bad';

export type Instrument = {
  id: string;
  name: string;
  tone: Tone;
  /** Its state in a few words: "100 kS/s", "offline", "console open". */
  text: string;
  /** The longer story (an error), for a tooltip. */
  detail?: string;
  /** A chip of its own next to the bench chip while it needs attention ("PPK2 offline"); none while it's fine. */
  alert?: string;
  pulse?: boolean;
  /** 0–100 while flashing. */
  progress?: number;
};

export type InstrumentInput = {
  list: InstrumentInfo[];
  status: Status | null;
  /** The Live page shows the USB console right now (then a waiting key menu doesn't need a chip). */
  consoleShown: boolean;
};

const FLASHING = ['preparing', 'waking', 'flashing'];
/** For a chip of its own: shorter than the menu's name. */
const SHORT: Record<string, string> = { uart: 'UART', usb: 'USB', analyzer: 'Analyzer' };

function shown(i: InstrumentInfo): Instrument {
  const bad = i.state === 'failing';
  return { id: i.id, name: i.label, tone: bad ? 'bad' : i.state === 'ok' ? 'ok' : 'idle', text: i.detail,
    detail: i.error ?? undefined, alert: bad ? `${SHORT[i.id] ?? i.label} ${i.detail}` : undefined };
}

/** The board's USB: an upload, or a console that needs you, over what capture says of the port. */
function usbShown(i: InstrumentInfo, s: Status, consoleShown: boolean): Instrument {
  const base = shown(i);
  const u = s.sources.usb;
  const f: FlashJob | null | undefined = s.flash;
  if (f && FLASHING.includes(f.status)) {
    const text = f.status === 'flashing' ? `flashing ${Math.round(f.progress)} %` : f.status === 'waking' ? 'waking the board' : 'flashing';
    return { ...base, tone: 'flash', text, alert: `USB · ${text}`, pulse: true, progress: f.status === 'flashing' ? f.progress : undefined };
  }
  if (f?.status === 'waiting_choice') return { ...base, tone: 'warn', text: 'upload waiting', alert: 'USB · upload waiting', pulse: true };
  if (f?.status === 'waiting_recording') return { ...base, tone: 'flash', text: 'upload queued', alert: 'USB · upload queued' };
  if (f?.status === 'waiting_wake') return { ...base, tone: 'flash', text: 'upload · waiting for wake', alert: 'USB · waiting for wake' };
  if (base.tone === 'bad' || !u?.wanted) return base;
  if (u.menu && !consoleShown) return { ...base, tone: 'warn', text: 'menu waiting', alert: 'USB · menu waiting', pulse: true };
  // An open console keeps the board from deep-sleeping: worth a chip while it's open.
  return { ...base, tone: 'warn', alert: 'USB console open' };
}

/** The instruments this bench has, in the menu's order: what measures and powers, the modules, the ports. */
export function instruments({ list, status, consoleShown }: InstrumentInput): Instrument[] {
  if (!status) return [];
  const rank = (i: InstrumentInfo) => (i.provides.some((p) => p.kind === 'current' || p.kind === 'power') ? 0 : i.module ? 1 : i.id === 'usb' ? 2 : 3);
  return list.filter((i) => i.on_bench).sort((a, b) => rank(a) - rank(b))
    .map((i) => (i.id === 'usb' ? usbShown(i, status, consoleShown) : shown(i)));
}

/** The signals of a kind this bench's instruments provide. */
export const provided = (list: InstrumentInfo[], kind: Provided['kind']): Provided[] =>
  list.filter((i) => i.on_bench).flatMap((i) => i.provides.filter((p) => p.kind === kind));

/** The bench chip's dot: red when any instrument is offline or failing, green when there are some and none is. */
export function overall(list: Instrument[]): 'ok' | 'bad' | 'idle' {
  if (list.some((i) => i.tone === 'bad')) return 'bad';
  return list.length ? 'ok' : 'idle';
}

/** What feeds the board, as the bench chip says it: "on 3.70 V", "off" or "?" when it can be switched from here, else
 *  "on USB". Short (a phone): "3.70 V", "off", "?", "USB". */
export function powerWords(p: PowerStatus | undefined, short = false): string {
  if (!p) return '?';
  if (!p.can_switch) return short ? 'USB' : 'on USB';
  if (p.on == null) return '?';
  if (!p.on) return 'off';
  const v = `${((p.voltage_mv ?? 0) / 1000).toFixed(2)} V`;
  return short ? v : `on ${v}`;
}

/** What's to say about the board's power while the PPK2 is away during a recording, and after it when the board didn't
 *  get its power back (warn). */
export function powerNote(p: PowerStatus | undefined): { text: string; warn: boolean } | null {
  const a = p?.after_dropout;
  if (a) {
    const then = a.on == null ? `its power won't be set again: ${a.reason}` : a.on ? `the board gets ${((a.voltage_mv ?? 0) / 1000).toFixed(2)} V again` : 'the board stays off';
    return { text: `The PPK2 is away. When it's back, ${then}.`, warn: a.on == null };
  }
  const n = p?.not_restored;
  if (!n) return null;
  return { text: `${n.after === 'restart' ? 'The capture service restarted' : 'The PPK2 was away'} and the board's power wasn't restored: ${n.reason}.`, warn: true };
}

/** Switching off is possible: what powers it answers, or it's away and the board would get its power back. */
export const canSwitchOff = (p: PowerStatus | undefined) => !!p && (p.connected || p.after_dropout?.on === true);
