// The controller library on the client: names for what a pin can do, and the words the Controllers tab and its form
// use for power inputs, USB ports and flashing. The data itself comes from /api/controllers.
import type { CtlBody, CtlCan, CtlDefault, CtlGpio, CtlPin, CtlPower, CtlSummary, CtlUsb } from './api';

export const CAN_NAMES: Record<CtlCan, string> = {
  adc: 'ADC', dac: 'DAC', touch: 'touch', pwm: 'PWM', wake: 'wakes from deep sleep', strap: 'strapping', usb: 'USB',
  jtag: 'JTAG', swd: 'SWD', flash: 'flash / PSRAM', input_only: 'input only', nfc: 'NFC', xtal: '32 kHz crystal',
  reset: 'reset',
};
export const DEFAULT_NAMES: Record<CtlDefault, string> = {
  i2c_sda: 'I2C SDA', i2c_scl: 'I2C SCL', uart_tx: 'UART TX', uart_rx: 'UART RX', spi_sck: 'SPI SCK',
  spi_miso: 'SPI MISO', spi_mosi: 'SPI MOSI', spi_cs: 'SPI CS', usb_dp: 'USB D+', usb_dm: 'USB D−',
};
export const KIND_NAMES = { mcu: 'MCU', module: 'Module', board: 'Dev board' } as const;
/** Features worth a warning tint in a pinout: the pin is taken or changes how the chip starts. */
export const CAUTION: ReadonlySet<CtlCan> = new Set(['strap', 'flash', 'input_only', 'usb', 'xtal']);

export const volts = (mv: number | null | undefined) => (mv == null ? '' : `${(mv / 1000).toFixed(2)} V`);

export function range(p: { min_mv?: number | null; max_mv?: number | null }): string {
  if (p.min_mv != null && p.max_mv != null) return p.min_mv === p.max_mv ? volts(p.min_mv) : `${(p.min_mv / 1000).toFixed(1)}–${(p.max_mv / 1000).toFixed(1)} V`;
  if (p.max_mv != null) return `up to ${volts(p.max_mv)}`;
  if (p.min_mv != null) return `from ${volts(p.min_mv)}`;
  return '';
}

export function powerText(p: CtlPower): string {
  // the pin only when it says more than the name ("5V pin" on 5V says nothing new)
  const pin = p.pin && !p.name.toLowerCase().includes(p.pin.toLowerCase().replace(/\s*\(.*\)$/, '')) ? `on ${p.pin}` : '';
  return [[p.name, pin].filter(Boolean).join(' '), range(p), p.charger ? 'charger on the board' : ''].filter(Boolean).join(' · ');
}

export function usbText(u: CtlUsb): string {
  const how = u.kind === 'native' ? "the chip's own USB" : u.kind === 'bridge' ? `USB-to-UART bridge${u.bridge ? ` (${u.bridge})` : ''}` : 'not stated';
  const vbus = u.needs_vbus === true ? ', needs 5 V on the cable' : u.needs_vbus === false ? ', works without 5 V' : '';
  return `${u.connector}, ${how}${vbus}`;
}

export function flashText(family: string | null | undefined, power?: string | null): string {
  if (!family) return 'no flash yet';
  const tool = family === 'esp32' ? 'esptool' : family === 'rp2' ? 'picotool' : family;
  const by = power === 'usb' ? ', on USB power while flashing' : power === 'ppk2' ? ', powered by the PPK2 while flashing' : '';
  return `${family} (${tool})${by}`;
}

export function provenance(c: CtlSummary): string {
  if (c.source === 'built-in') return 'built in · checked';
  if (c.built_in) return 'built in, changed';
  if (c.source === 'agent') return c.checked ? 'by agent · checked' : 'by agent · not checked';
  return 'by you';
}

/** What a pin can do: its default bus first, then its GPIO's features (PWM left out when every GPIO has it). */
export function pinCan(p: CtlPin, gpios: Map<string, CtlGpio>, allPwm: boolean): { text: string; caution: boolean }[] {
  const g = p.gpio ? gpios.get(p.gpio) : undefined;
  const out = (p.default ?? []).map((d) => ({ text: `default ${DEFAULT_NAMES[d]}`, caution: false }));
  if (g?.adc) out.push({ text: g.adc, caution: false });
  for (const c of g?.can ?? []) {
    if (c === 'adc' && g?.adc) continue;
    if (c === 'pwm' && allPwm) continue;
    out.push({ text: CAN_NAMES[c], caution: CAUTION.has(c) });
  }
  return out;
}

/** A body ready to start a new entry from: the copy of a built-in under a new name. */
export function copyOf(b: CtlBody, name: string): CtlBody {
  return { ...(JSON.parse(JSON.stringify(b)) as CtlBody), name };
}

export function toJson(b: CtlBody): string {
  return JSON.stringify(b, (k, v) => (k === 'address' && typeof v === 'number' ? `0x${v.toString(16).toUpperCase().padStart(2, '0')}` : v), 2);
}

export function fromJson(text: string): CtlBody {
  let b: unknown;
  try {
    b = JSON.parse(text, (k, v) => (k === 'address' && typeof v === 'string' && /^0x[0-9a-f]+$/i.test(v) ? parseInt(v, 16) : v));
  } catch (e) {
    throw new Error(`Not valid JSON: ${(e as Error).message}`);
  }
  if (!b || typeof b !== 'object' || Array.isArray(b)) throw new Error('The JSON is an object: {"kind": "board", "name": …}');
  const o = b as CtlBody;
  if (!['mcu', 'module', 'board'].includes(o.kind)) throw new Error('"kind" is mcu, module or board');
  if (typeof o.name !== 'string' || !o.name.trim()) throw new Error('"name" is missing');
  return o;
}
