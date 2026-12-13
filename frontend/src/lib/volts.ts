// Voltages in words, for the libraries' pages and forms (#102). Everything is stored in millivolts; people read and
// type volts ("1.8", "3.3").
import type { Converter, HighFrom, IoVoltage, PinsMax, Rail, VRange } from './api';

/** 3300 -> "3.3 V", 1980 -> "1.98 V", 1260 -> "1.26 V". */
export function volts(mv: number, unit = true): string {
  const t = (mv / 1000).toFixed(mv % 100 === 0 ? 1 : mv % 10 === 0 ? 2 : 3);
  return unit ? `${t} V` : t;
}

/** {1700, 1980} -> "1.7–1.98 V"; one voltage when both ends are the same. */
export function range(r: VRange): string {
  return r.min_mv === r.max_mv ? volts(r.min_mv) : `${volts(r.min_mv, false)}–${volts(r.max_mv)}`;
}

/** "supply" or "I/O supply": what the pin limits are measured against. */
export const against = (io: boolean) => (io ? 'I/O supply' : 'supply');

/** "up to supply + 0.3 V", "up to I/O supply + 0.3 V (never above 4.8 V)", "up to 3.6 V", "up to 6.0 V (5 V tolerant)". */
export function pinsText(p: PinsMax, io = false): string {
  if (p.kind === 'fixed') return `up to ${volts(p.mv)}${p.mv >= 5000 ? ' (5 V tolerant)' : ''}`;
  return `up to ${against(io && !p.of_supply)} + ${volts(p.mv)}${p.cap_mv ? ` (never above ${volts(p.cap_mv)})` : ''}`;
}

/** "0.7 × supply", "0.8 × I/O supply", "1.26 V". */
export function highText(h: HighFrom, io = false): string {
  return h.kind === 'fixed' ? volts(h.mv) : `${h.ratio} × ${against(io)}`;
}

export const CONVERTER_NAMES: Record<Converter['kind'], string> = { ldo: 'LDO', buck: 'Buck', boost: 'Boost', buck_boost: 'Buck-boost' };

/** "1.8 V, 3.3 V" and/or "adjustable 0.8–5.5 V". */
export function outputsText(c: Converter): string {
  const fixed = (c.outputs_mv ?? []).map((m) => volts(m)).join(', ');
  const adj = c.adjustable ? `adjustable ${range(c.adjustable)}` : '';
  return [fixed, adj].filter(Boolean).join(' · ');
}

/** "1.8", "1,8", "1.8 V" -> 1800; "" -> null; anything else -> NaN. */
export function parseV(text: string): number | null {
  const t = text.trim().replace(/\s*v$/i, '').replace(',', '.');
  if (!t) return null;
  if (!/^\d+(\.\d+)?$/.test(t)) return NaN;
  return Math.round(Number(t) * 1000);
}

/** mV -> the text a form field shows ("1.8"); "" for nothing. */
export const vField = (mv: number | null | undefined) => (mv == null ? '' : volts(mv, false));

/** An MCU's GPIOs in one line: "own supply 1.62–3.63 V · take up to I/O supply + 0.3 V · read high from 0.7 × I/O supply". */
export function ioText(io: IoVoltage): string {
  const own = !!io.io_supply;
  return [own && io.io_supply ? `own supply ${range(io.io_supply)}` : '',
    io.pins_max ? `take ${pinsText(io.pins_max, own)}` : '',
    io.high_from ? `read high from ${highText(io.high_from, own)}` : ''].filter(Boolean).join(' · ') || 'not given';
}

/** A board's output in one line: "3V3 pin: 3.3 V, up to 500 mA · TLV75733P · from 5V, BAT". */
export function railText(r: Rail): string {
  const head = `${r.pin || r.name}: ${volts(r.mv)}${r.max_ma != null ? `, up to ${r.max_ma} mA` : ''}`;
  return [head, r.part ?? '', r.fed_by?.length ? `from ${r.fed_by.join(', ')}` : ''].filter(Boolean).join(' · ');
}
