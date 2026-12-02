// The check of the analyzer's wires (GET /api/modules/analyzer/check) in words, and its channels: stored D0-D7, shown "ch 0"
// to "ch 7" as on the analyzer's case ("D0" is also a pin of a board).

export type I2cCheck = {
  state: 'ok' | 'swapped' | 'nonsense' | 'quiet' | 'checking' | 'off';
  /** The channels in the settings (D0-D7). */
  sda: string;
  scl: string;
  /** What the verdict goes by: so many of so many messages fit. */
  fits: number | null;
  messages: number | null;
  /** Counted towards the next verdict, and how many it needs. */
  seen: number;
  need: number;
  /** Since the wires last changed. */
  idle_s: number | null;
};
export type TextCheck = {
  state: 'ok' | 'unreadable' | 'quiet' | 'checking' | 'off';
  pin: string;
  use: string;
  baud: number;
  recent_bytes: number;
  readable: number | null;
};
export type WiringCheck = { i2c?: I2cCheck; uart0?: TextCheck };
export type Channel = { channel: string; signal: string; label: string };
/** What a session keeps of the bench's wiring (config.bench.wiring): at the start, and what changed while it ran. */
export type SessionWiring = { channels: Channel[]; check: WiringCheck; changes?: { t: number; channels: Channel[] }[] };

export const chName = (v: unknown): string => String(v).replace(/^D([0-7])$/, 'ch $1');
const chNumber = (v: string): string => v.replace(/^D/, '');
const percent = (v: number) => `${Math.round(v * 100)} %`;

export type Result = { label: string; channels: string; text: string; tone: 'ok' | 'warn' | '' };

/** Every result, for the analyzer's guide. */
export function results(c: WiringCheck | null): Result[] {
  const out: Result[] = [];
  if (c?.i2c) {
    const i = c.i2c;
    const of = `${i.fits} of ${i.messages} messages`;
    out.push({ label: 'I2C', channels: `${chName(i.sda)} (SDA), ${chName(i.scl)} (SCL)`, tone: i.state === 'ok' ? 'ok' : i.state === 'swapped' || i.state === 'nonsense' ? 'warn' : '',
      text: {
        ok: `✓ ${of} fit`,
        swapped: `SDA and SCL look swapped: ${of} fit the other order`,
        nonsense: 'Nothing sensible: the messages fit neither order. Is each clip on its signal, and ground connected?',
        quiet: 'Quiet: nothing changes on these wires',
        checking: `Checking: ${i.seen} of ${i.need} messages so far`,
        off: 'Not read now',
      }[i.state] });
  }
  if (c?.uart0) {
    const u = c.uart0;
    out.push({ label: 'UART', channels: chName(u.pin), tone: u.state === 'ok' ? 'ok' : u.state === 'unreadable' ? 'warn' : '',
      text: {
        ok: `✓ Readable text${u.readable != null ? `, ${percent(u.readable)}` : ''}`,
        unreadable: u.readable != null ? `Not readable: ${percent(u.readable)} of it is text, at ${u.baud} baud` : `Wasn't readable text when it last talked, at ${u.baud} baud`,
        quiet: 'Quiet: nothing came in yet',
        checking: 'Checking: not enough came in yet',
        off: u.use === 'bus' ? 'Used as a bus: its text isn’t checked' : u.use === 'off' ? 'Not used as a log (Hardware › Logs & buses)' : 'Not read now',
      }[u.state] });
  }
  return out;
}

/** What Live, the Record menu and the guide warn about. */
export function warnings(c: WiringCheck | null): { swapped: I2cCheck | null; unreadable: TextCheck | null } {
  return { swapped: c?.i2c?.state === 'swapped' ? c.i2c : null, unreadable: c?.uart0?.state === 'unreadable' ? c.uart0 : null };
}

export const swappedText = (i: I2cCheck) => `Channel ${chNumber(i.sda)} behaves like the clock and channel ${chNumber(i.scl)} like the data.`;
/** The settings with the two wires the other way round: both named, so pressing Swap twice is the same as once. */
export const swapped = (i: I2cCheck) => ({ i2c_sda: i.scl, i2c_scl: i.sda });

/** What a session page says of the wiring it was recorded with: only when something looked wrong at its start. */
export function sessionWarnings(w: SessionWiring | null | undefined, clock: (t: number) => string): string[] {
  const out: string[] = [];
  const i = w?.check?.i2c, u = w?.check?.uart0;
  if (i?.state === 'swapped') {
    const at = w!.changes?.find((c) => c.channels.some((x) => x.signal === 'i2c_sda' && x.channel === i.scl));
    out.push(at ? `I2C SDA and SCL looked swapped when this was started, and were changed in the settings at ${clock(at.t)}: its bus messages from before that are not reliable.`
      : 'When this was recorded, I2C SDA and SCL looked swapped: its bus messages are not reliable.');
  }
  if (u?.state === 'unreadable') out.push(`When this was recorded, the log on ${chName(u.pin)} wasn't readable text (at ${u.baud} baud).`);
  return out;
}
