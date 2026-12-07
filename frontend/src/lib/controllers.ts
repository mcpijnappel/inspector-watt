// The controller library on the client: names for what a pin can do, and the words the Controllers tab and its form
// use for power inputs, USB ports and flashing. The data itself comes from /api/controllers.
import type { CtlBody, CtlCan, CtlDefault, CtlFeature, CtlFeatureKind, CtlGpio, CtlPin, CtlPower, CtlSummary, CtlUsb } from './api';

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

/** A chip's features as words: the kind first, for the "Any GPIO also does" line and the editor. */
export const FEATURE_KIND_NAMES: Record<CtlFeatureKind, string> = {
  pwm: 'PWM', motor_pwm: 'motor PWM', pulse_counter: 'pulse counter', capture: 'capture', timer: 'timer', rtc: 'RTC',
  i2c: 'I2C', spi: 'SPI', uart: 'UART', i2s: 'I2S', pdm: 'PDM', can: 'CAN', usb: 'USB', rmt: 'RMT', pio: 'PIO',
  adc: 'ADC', dac: 'DAC', touch: 'touch', comparator: 'comparator', wake: 'wake', sdio: 'SDIO', ethernet: 'Ethernet',
  other: 'other',
};
/** A "per-gpio" feature: the GPIO flag that says which pins can (a comparator's inputs are the analog pins). */
const PER_GPIO: Partial<Record<CtlFeatureKind, CtlCan>> = { adc: 'adc', dac: 'dac', touch: 'touch', wake: 'wake', comparator: 'adc' };
/** Outputs only: an input-only GPIO can't do them, even on a chip where they go on any pin. */
const OUTPUTS: ReadonlySet<CtlFeatureKind> = new Set(['pwm', 'motor_pwm']);

/** What the pin rows need to know about their chip: its GPIOs by name, its features, the flags every GPIO has (said
 *  once, above the table) and whether PWM is in the feature list (then the per-pin PWM flag says nothing more). */
export type ChipInfo = { gpios: Map<string, CtlGpio>; list: CtlGpio[]; features: CtlFeature[]; common: Set<CtlCan>; pwmListed: boolean };

export function chipInfo(gpios: CtlGpio[] | null | undefined, features: CtlFeature[] | null | undefined): ChipInfo {
  const list = gpios ?? [];
  const fs = features ?? [];
  const common = new Set<CtlCan>(list.length > 1 ? (list[0].can ?? []).filter((c) => !CAUTION.has(c) && list.every((g) => g.can?.includes(c) || g.can?.includes('input_only'))) : []);
  return { gpios: new Map(list.map((g) => [g.name, g])), list, features: fs, common, pwmListed: fs.some((f) => f.kind === 'pwm') };
}

/** The line above a pin table: features that go on any GPIO, and flags every GPIO has. */
export function anyGpio(chip: ChipInfo): string[] {
  const out = chip.features.filter((f) => f.pins === 'any').map((f) => (f.kind === 'other' ? f.name : FEATURE_KIND_NAMES[f.kind]));
  for (const c of chip.common) if (!(c === 'pwm' && chip.pwmListed)) out.push(CAN_NAMES[c]);
  return [...new Set(out)];
}

/** What's fixed to a pin: its default bus first, then its GPIO's ADC channel and flags. PWM is left out when the
 *  chip's feature list has it, and so are flags every GPIO has (anyGpio() says those once). */
export function pinCan(p: CtlPin, chip: ChipInfo): { text: string; caution: boolean }[] {
  const g = p.gpio ? chip.gpios.get(p.gpio) : undefined;
  const out = (p.default ?? []).map((d) => ({ text: `default ${DEFAULT_NAMES[d]}`, caution: false }));
  if (g?.adc) out.push({ text: g.adc, caution: false });
  for (const c of g?.can ?? []) {
    if (c === 'adc' && g?.adc) continue;
    if ((c === 'pwm' && chip.pwmListed) || chip.common.has(c)) continue;
    out.push({ text: CAN_NAMES[c], caution: CAUTION.has(c) });
  }
  return out;
}

/** The GPIOs that can do a feature, each with the signals it can be ([] for any GPIO or a per-pin flag). `inst`
 *  narrows a per-signal feature to one instance (I2C1 of I2C0 and I2C1). */
export function featurePins(f: CtlFeature, chip: ChipInfo, inst: string | null = null): Map<string, string[]> {
  const out = new Map<string, string[]>();
  if (f.pins === 'any') {
    for (const g of chip.list) if (!(OUTPUTS.has(f.kind) && g.can?.includes('input_only'))) out.set(g.name, []);
  } else if (f.pins === 'per-gpio') {
    const flag = PER_GPIO[f.kind];
    if (flag) for (const g of chip.list) if (g.can?.includes(flag)) out.set(g.name, []);
  } else if (f.pins !== 'none') {
    for (const [sig, gs] of Object.entries(f.pins)) {
      if (inst && instanceOf(sig) !== inst) continue;
      for (const g of gs) out.set(g, [...(out.get(g) ?? []), sig]);
    }
  }
  return out;
}

/** The feature picked in a Features panel (its index in the chip's list) and, for one with instances, which one. */
export type FeaturePick = { i: number; inst: string | null };

/** The GPIOs that light up for a pick (null: nothing picked, no pin dimmed). */
export function litPins(chip: ChipInfo, pick: FeaturePick | null): Map<string, string[]> | null {
  const f = pick ? chip.features[pick.i] : undefined;
  return f && pick ? featurePins(f, chip, pick.inst) : null;
}

const INSTANCE = /^(\S+?\d+)[ _]/;
const instanceOf = (sig: string) => INSTANCE.exec(sig)?.[1] ?? null;

/** The instances of a per-signal feature ("I2C0", "I2C1"), when it has more than one and every signal names one. */
export function instances(f: CtlFeature): string[] {
  if (typeof f.pins !== 'object') return [];
  const keys = Object.keys(f.pins).map(instanceOf);
  if (keys.some((k) => k == null)) return [];
  const out = [...new Set(keys as string[])];
  return out.length > 1 ? out.sort((a, b) => a.localeCompare(b, undefined, { numeric: true })) : [];
}

/** Where a feature goes, in a few words for the Features panel. */
export function featureWhere(f: CtlFeature, chip: ChipInfo): string {
  if (f.pins === 'any') return 'any GPIO';
  if (f.pins === 'none') return 'no pins';
  const n = featurePins(f, chip).size;
  if (f.pins === 'per-gpio') return n && n === chip.list.length ? 'every GPIO' : n ? `${n} pin${n === 1 ? '' : 's'}, fixed` : 'per pin';
  const sigs = Object.entries(f.pins);
  if (sigs.every(([, gs]) => gs.length === 1) && sigs.length <= 4) return sigs.map(([s, gs]) => `${s} ${gs[0]}`).join(' · ');
  if (sigs.every(([, gs]) => gs.length === 1)) return `${n} pins, fixed`;
  return `${n} pins to pick from`;
}

/** An option string matches a signal: "SPI1_SCK/I2S1_CK (AF5)" is I2S1_CK, "SERCOM2 PAD0 (alt)" is SERCOM2 PAD0. */
export function optionIs(option: string, signals: string[]): boolean {
  const parts = (x: string) => x.replace(/\s*\((alt|AF\d+)\)$/, '').split('/').map((t) => t.trim()).filter(Boolean);
  const want = new Set(signals.flatMap(parts));
  return parts(option).some((t) => want.has(t));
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
