// A revision's pin map on the client (Hardware › Pins): words and colours for the kinds of use, the table's order, a
// pin's uses and checks, and a first map from what the board prints next to its pins. The data and the checks come
// from /api/revisions/{id}/pins (api pins.py).
import type { PinBoard, PinCheck, PinKind, PinMapView, PinUse, PinUseView } from './api';

export const KIND_NAMES: Record<PinKind, string> = {
  i2c_sda: 'I2C data', i2c_scl: 'I2C clock', spi_clk: 'SPI clock', spi_mosi: 'SPI MOSI', spi_miso: 'SPI MISO', spi_cs: 'SPI chip select',
  uart_tx: 'UART out (TX)', uart_rx: 'UART in (RX)', output: 'output', input: 'input', interrupt: 'interrupt', analog: 'analog in', other: 'other',
};

/** The kinds in the order the table sorts by, grouped: each group one category colour (never alone: the name is next to it). */
const GROUPS: [PinKind[], number][] = [
  [['i2c_sda', 'i2c_scl'], 1], [['uart_tx', 'uart_rx'], 2], [['spi_clk', 'spi_mosi', 'spi_miso', 'spi_cs'], 3], [['output'], 4],
  [['interrupt', 'input'], 5], [['analog', 'other'], 6],
];
const ORDER = GROUPS.flatMap(([ks]) => ks);

/** The category colour token of a kind: `var(--cat-n)`. */
export function kindColor(k: PinKind): string {
  const g = GROUPS.find(([ks]) => ks.includes(k));
  return `var(--cat-${g ? g[1] : 6})`;
}

/** The table's rows: by kind of use, then by pin name (D2 before D10). */
export function byKind<T extends { kind: PinKind; pin: string }>(uses: T[]): T[] {
  const num = (p: string) => Number(p.match(/(\d+)$/)?.[1] ?? NaN);
  return [...uses].sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind) || a.pin.replace(/\d+$/, '').localeCompare(b.pin.replace(/\d+$/, ''))
    || (num(a.pin) - num(b.pin) || a.pin.localeCompare(b.pin)));
}

/** What a use's kind says, with whether an interrupt wakes the board. */
export function kindText(u: Pick<PinUse, 'kind' | 'wake'>): string {
  return u.kind === 'interrupt' && u.wake ? 'interrupt, wakes' : KIND_NAMES[u.kind];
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
export const unchecked = (u: PinUse) => u.source === 'agent' && !u.checked;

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
