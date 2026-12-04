// A revision's pin map on the client (Hardware › Pins): words and colours for the kinds of use, the table's order, a
// pin's uses and checks, and a first map from what the board prints next to its pins. The data and the checks come
// from /api/revisions/{id}/pins (api pins.py).
import type { PinBoard, PinCheck, PinKind, PinMapView, PinPoint, PinPointView, PinUse, PinUseView } from './api';

export const KIND_NAMES: Record<PinKind, string> = {
  i2c_sda: 'I2C data', i2c_scl: 'I2C clock', spi_clk: 'SPI clock', spi_mosi: 'SPI MOSI', spi_miso: 'SPI MISO', spi_cs: 'SPI chip select',
  uart_tx: 'UART out (TX)', uart_rx: 'UART in (RX)', output: 'output', input: 'input', interrupt: 'interrupt', analog: 'analog in', other: 'other',
  pwm_out: 'PWM out', pulse_in: 'pulse in / counter', i2s_clk: 'I2S clock', i2s_ws: 'I2S word select', i2s_din: 'I2S data in',
  i2s_dout: 'I2S data out', can_tx: 'CAN TX', can_rx: 'CAN RX',
};

/** The kinds as the editor's picker groups them (the design's table: buses, plain pins, timing, audio, CAN). */
export const KIND_GROUPS: [string, PinKind[]][] = [
  ['I2C', ['i2c_sda', 'i2c_scl']], ['SPI', ['spi_clk', 'spi_mosi', 'spi_miso', 'spi_cs']], ['UART', ['uart_tx', 'uart_rx']],
  ['Plain pins', ['output', 'input', 'interrupt', 'analog', 'other']], ['Timing', ['pwm_out', 'pulse_in']],
  ['Audio', ['i2s_clk', 'i2s_ws', 'i2s_din', 'i2s_dout']], ['CAN', ['can_tx', 'can_rx']],
];

/** The kinds with a bus number (1 when there's only one bus), and the bus each belongs to. */
export const BUS_OF: Partial<Record<PinKind, 'i2c' | 'spi' | 'uart'>> = {
  i2c_sda: 'i2c', i2c_scl: 'i2c', spi_clk: 'spi', spi_mosi: 'spi', spi_miso: 'spi', spi_cs: 'spi', uart_tx: 'uart', uart_rx: 'uart',
};
/** A use's bus number (1 when not stored), or null for a kind without one. */
export const busNo = (u: Pick<PinUse, 'kind' | 'bus_no'>) => (BUS_OF[u.kind] ? (u.bus_no ?? 1) : null);
/** The buses that have more than bus 1 (then "bus 2" is worth saying). */
export function manyBuses(uses: Pick<PinUse, 'kind' | 'bus_no'>[]): Set<string> {
  return new Set(uses.filter((u) => (busNo(u) ?? 1) !== 1).map((u) => BUS_OF[u.kind]!));
}

/** The kinds in the order the table sorts by, grouped: each group one category colour (never alone: the name is next
 *  to it). Six colours for more groups: a newer kind takes the colour of its closest group (CAN with UART, I2S with
 *  SPI, PWM out with output, pulse in with input). */
const GROUPS: [PinKind[], number][] = [
  [['i2c_sda', 'i2c_scl'], 1], [['uart_tx', 'uart_rx'], 2], [['can_tx', 'can_rx'], 2], [['spi_clk', 'spi_mosi', 'spi_miso', 'spi_cs'], 3],
  [['i2s_clk', 'i2s_ws', 'i2s_din', 'i2s_dout'], 3], [['output', 'pwm_out'], 4], [['interrupt', 'input', 'pulse_in'], 5], [['analog', 'other'], 6],
];
const ORDER = GROUPS.flatMap(([ks]) => ks);

/** The category colour token of a kind: `var(--cat-n)`. */
export function kindColor(k: PinKind): string {
  const g = GROUPS.find(([ks]) => ks.includes(k));
  return `var(--cat-${g ? g[1] : 6})`;
}

/** The table's rows: by kind of use, bus 1 before bus 2, then by pin name (D2 before D10). */
export function byKind<T extends { kind: PinKind; pin: string; bus_no?: number }>(uses: T[]): T[] {
  const num = (p: string) => Number(p.match(/(\d+)$/)?.[1] ?? NaN);
  const grp = (k: PinKind) => GROUPS.findIndex(([ks]) => ks.includes(k));
  return [...uses].sort((a, b) => grp(a.kind) - grp(b.kind) || (busNo(a) ?? 0) - (busNo(b) ?? 0) || ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind) || a.pin.replace(/\d+$/, '').localeCompare(b.pin.replace(/\d+$/, ''))
    || (num(a.pin) - num(b.pin) || a.pin.localeCompare(b.pin)));
}

/** What a use's kind says, with whether an interrupt wakes the board, and its bus when its kind has more than one
 *  (`many`: manyBuses() of the map; "I2C data · bus 2"). */
export function kindText(u: Pick<PinUse, 'kind' | 'wake' | 'bus_no'>, many?: Set<string>): string {
  const bus = BUS_OF[u.kind];
  const k = u.kind === 'interrupt' && u.wake ? 'interrupt, wakes' : KIND_NAMES[u.kind];
  return bus && many?.has(bus) ? `${k} · bus ${u.bus_no ?? 1}` : k;
}

/** The uses on one pin (more than one is a check). */
export const usesOn = (uses: PinUseView[], pin: string) => uses.filter((u) => u.pin === pin);

/** The checks one board shows: its own and the map's, warnings first, the ones marked fine last (the api sorts). */
export function checksFor(m: PinMapView, b: PinBoard | null): PinCheck[] {
  const all = [...(b?.checks ?? []), ...m.checks];
  const rank = (c: PinCheck) => (c.fine != null ? 2 : c.level === 'warn' ? 0 : 1);
  return all.map((c, i) => [c, i] as const).sort((x, y) => rank(x[0]) - rank(y[0]) || x[1] - y[1]).map(([c]) => c);
}

/** A pin has a warning nobody marked fine. */
export const warned = (checks: PinCheck[], pin: string) => checks.some((c) => c.pin === pin && c.level === 'warn' && c.fine == null);

/** How a use changed against the revision before ('' for the first revision). */
export function sinceText(u: PinUseView, before: string | null, rev: string): string {
  if (!before || !u.status) return '';
  if (u.status === 'moved') return `moved from ${u.was}`;
  if (u.status === 'added') return `new in ${rev}`;
  return `same as ${before}`;
}

/** Who wrote a use, when it's worth saying: an agent's entry that no person has ticked yet. */
export const unchecked = (u: Pick<PinUse, 'source' | 'checked'>) => u.source === 'agent' && !u.checked;

const LABELLED: Partial<Record<string, [PinKind, string]>> = { i2c_sda: ['i2c_sda', 'SDA'], i2c_scl: ['i2c_scl', 'SCL'], uart_tx: ['uart_tx', 'TX'], uart_rx: ['uart_rx', 'RX'] };

/** A first map from what the board prints next to its pins: its I2C and UART pins (SDA on D4, TX on D6 on a XIAO).
 *  SPI labels are left out: those pins are often plain GPIOs in a design. */
export function fromLabels(b: PinBoard): PinUse[] {
  const out: PinUse[] = [];
  for (const p of b.pins) {
    for (const d of p.default ?? []) {
      const k = LABELLED[d];
      if (k) out.push({ pin: p.pin, name: k[1], kind: k[0], for: [], notes: '' });
    }
  }
  return byKind(out);
}

/** What the api takes back: a use without what the view adds (status, was). */
export function toSave(u: PinUseView | PinUse): PinUse {
  const { status: _s, was: _w, ...rest } = u as PinUseView;
  return rest;
}

/** The uses with one check on one use marked fine (reason) or not any more (null). */
export function markFine(uses: PinUseView[], c: PinCheck, reason: string | null): PinUse[] {
  return uses.map((u) => {
    if (u.id !== c.use) return toSave(u);
    const fine = (u.fine ?? []).filter((f) => f.check !== c.code);
    if (reason) fine.push({ check: c.code, reason, pin: u.pin });
    return { ...toSave(u), fine };
  });
}

// outside points (level 2) ------------------------------------------------------------------------------------------
/** The outside points that carry a use (J1-3 and TP3 may both carry SDA). */
export const pointsOf = (points: PinPointView[], use: string) => points.filter((p) => p.use === use);

/** Natural order of places on a PCB: J1-2 before J1-10, TP2 before TP10. */
export function byPlace<T extends { at: string }>(points: T[]): T[] {
  return [...points].sort((a, b) => a.at.localeCompare(b.at, undefined, { numeric: true, sensitivity: 'base' }));
}

export type LevelRow = { use: PinUseView | null; points: PinPointView[] };

/** The two-level picture, one row per signal: each use (by kind, as the table) with the points that carry it on the
 *  same row, then the points no use is behind (3V3, GND, a name) in their order on the PCB. */
export function levelRows(uses: PinUseView[], points: PinPointView[]): LevelRow[] {
  const rows: LevelRow[] = byKind(uses).map((u) => ({ use: u, points: byPlace(pointsOf(points, u.id)) }));
  const ids = new Set(uses.map((u) => u.id));
  for (const p of byPlace(points.filter((p) => !p.use || !ids.has(p.use)))) rows.push({ use: null, points: [p] });
  return rows;
}

/** A point's signal as the editor's picker has it: a use's id, '3v3', 'gnd', or '' for a typed name. */
export const POWER_SIGNALS: Record<string, string> = { '3v3': '3V3', gnd: 'GND' };
export function signalChoice(p: Pick<PinPoint, 'signal'>, uses: { id?: string }[]): string {
  return uses.some((u) => u.id && u.id === p.signal) || p.signal in POWER_SIGNALS ? p.signal : '';
}

/** What the api takes back: a point without what the view adds. */
export function pointToSave(p: PinPointView | PinPoint): PinPoint {
  const { label: _l, use: _u, pin: _p, kind: _k, ...rest } = p as PinPointView;
  return rest;
}
