// The bench's instruments for the bench chip and its menu: the PPK2, the modules (the logic analyzer), the board's
// own USB and the UART adapter. Built from what capture and the api report (/status: ppk2 and sources; /api/modules),
// never from a fixed set: an instrument this bench doesn't have (UART_PORT empty, a module not installed) isn't in the
// list and isn't an error. Red ('bad') is only for one that is there but offline or failing.
import type { FlashJob, ModuleInfo, Status } from './api';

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
  status: Status | null;
  modules: ModuleInfo[];
  /** The Live page shows the USB console right now (then a waiting key menu doesn't need a chip). */
  consoleShown: boolean;
};

const FLASHING = ['preparing', 'waking', 'flashing'];

export function ppk2Instrument(s: Status): Instrument | null {
  const p = s.ppk2;
  if (!p || !p.port) return null; // no PPK2 on this bench
  if (!p.connected) return { id: 'ppk2', name: 'PPK2', tone: 'bad', text: 'offline', alert: 'PPK2 offline', detail: p.error ?? undefined };
  if (!p.streaming) return { id: 'ppk2', name: 'PPK2', tone: 'idle', text: 'not measuring' };
  return { id: 'ppk2', name: 'PPK2', tone: 'ok', text: `${Math.round((p.stream.rate_sps ?? 0) / 1000)} kS/s` };
}

export function moduleInstrument(m: ModuleInfo): Instrument | null {
  const name = m.title || m.name;
  const id = `module:${m.name}`;
  if (!m.installed) {
    // "not installed": its container isn't part of this stack, so it isn't on this bench. Anything else: it's there
    // but doesn't answer.
    if (!m.error || m.error === 'not installed') return null;
    return { id, name, tone: 'bad', text: 'not answering', alert: `${short(m)} not answering`, detail: m.error };
  }
  if (m.values.enabled === false) return { id, name, tone: 'idle', text: 'switched off' };
  const h = m.module?.health;
  if (!h?.ok) return { id, name, tone: 'bad', text: 'not streaming', alert: `${short(m)} offline`, detail: h?.detail ?? undefined };
  return { id, name, tone: 'ok', text: m.name === 'analyzer' ? analyzerText(m) : 'fine', detail: h.detail ?? undefined };
}

/** "Logic analyzer" is long for a chip of its own. */
const short = (m: ModuleInfo) => (m.name === 'analyzer' ? 'Analyzer' : m.title || m.name);

/** What the analyzer reads: its UART pin ("UART on D2"), and the buses it has wired. */
function analyzerText(m: ModuleInfo): string {
  const v = m.values;
  const pin = (k: string) => (v[k] && v[k] !== 'off' ? String(v[k]) : '');
  const parts = [pin('uart0_rx') ? `UART on ${pin('uart0_rx')}` : '', pin('i2c_sda') && pin('i2c_scl') ? 'I2C' : '', pin('spi_clk') ? 'SPI' : ''];
  return parts.filter(Boolean).join(' · ') || 'nothing wired';
}

export function usbInstrument(s: Status, consoleShown: boolean): Instrument | null {
  const u = s.sources.usb;
  if (!u) return null; // no USB_PORT on this bench
  const f: FlashJob | null | undefined = s.flash;
  const base = { id: 'usb', name: 'Board USB' };
  if (f && FLASHING.includes(f.status)) {
    const text = f.status === 'flashing' ? `flashing ${Math.round(f.progress)} %` : f.status === 'waking' ? 'waking the board' : 'flashing';
    return { ...base, tone: 'flash', text, alert: `USB · ${text}`, pulse: true, progress: f.status === 'flashing' ? f.progress : undefined };
  }
  if (f?.status === 'waiting_choice') return { ...base, tone: 'warn', text: 'upload waiting', alert: 'USB · upload waiting', pulse: true };
  if (f?.status === 'waiting_recording') return { ...base, tone: 'flash', text: 'upload queued', alert: 'USB · upload queued' };
  if (f?.status === 'waiting_wake') return { ...base, tone: 'flash', text: 'upload · waiting for wake', alert: 'USB · waiting for wake' };
  if (u.wanted && u.error) return { ...base, tone: 'bad', text: 'console failing', alert: 'USB console failing', detail: u.error };
  if (u.wanted && u.menu && !consoleShown) return { ...base, tone: 'warn', text: 'menu waiting', alert: 'USB · menu waiting', pulse: true };
  // An open console keeps the board from deep-sleeping: worth a chip while it's open.
  if (u.wanted) return { ...base, tone: 'warn', text: u.present ? 'console open' : 'console open · asleep', alert: 'USB console open' };
  // The port disappears while the board deep-sleeps: that's normal, not an error.
  return { ...base, tone: 'idle', text: u.present ? 'closed' : 'asleep' };
}

export function uartInstrument(s: Status): Instrument | null {
  const u = s.sources.uart;
  if (!u) return null; // UART_PORT empty: no adapter on this bench
  if (!u.connected) return { id: 'uart', name: 'UART adapter', tone: 'bad', text: 'offline', alert: 'UART offline', detail: u.error ?? undefined };
  return { id: 'uart', name: 'UART adapter', tone: 'ok', text: String(u.baud) };
}

/** The instruments this bench has, in the menu's order. */
export function instruments({ status, modules, consoleShown }: InstrumentInput): Instrument[] {
  if (!status) return [];
  return [
    ppk2Instrument(status),
    ...modules.map(moduleInstrument),
    usbInstrument(status, consoleShown),
    uartInstrument(status),
  ].filter((i): i is Instrument => i != null);
}

/** The bench chip's dot: red when any instrument is offline or failing, green when there are some and none is. */
export function overall(list: Instrument[]): 'ok' | 'bad' | 'idle' {
  if (list.some((i) => i.tone === 'bad')) return 'bad';
  return list.length ? 'ok' : 'idle';
}
