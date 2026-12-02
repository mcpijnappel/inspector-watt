// The clip list for the board on the bench in words (GET /api/bench/wiring, api pins.py clip_list): what each channel
// reads now, and which clips to move. Channels are "ch 0" to "ch 7" (stored D0-D7: D0 is also a pin of a board).
import type { Clip, ClipMove } from './api';

/** What the check of the wires says a channel reads now ('' when nothing checks it). */
export function readsText(c: Pick<Clip, 'signal' | 'reads'>): { text: string; tone: 'ok' | 'warn' | '' } {
  const what = c.signal === 'i2c_sda' ? 'data' : c.signal === 'i2c_scl' ? 'clock' : 'text';
  switch (c.reads) {
    case 'ok': return { text: `✓ ${what}`, tone: 'ok' };
    case 'swapped': return { text: 'looks swapped', tone: 'warn' };
    case 'nonsense': return { text: 'nothing sensible', tone: 'warn' };
    case 'unreadable': return { text: 'not readable', tone: 'warn' };
    case 'quiet': return { text: 'quiet', tone: '' };
    case 'checking': return { text: 'checking…', tone: '' };
    case 'off': return { text: 'not read', tone: '' };
    default: return { text: '', tone: '' };
  }
}

/** "Move 1 clip:" and the moves, "ch 1 (SDA) from D4 to J1-3". */
export function movesText(moves: ClipMove[]): { head: string; list: string[] } {
  return { head: `Move ${moves.length} clip${moves.length === 1 ? '' : 's'}:`, list: moves.map((m) => `${m.name} from ${m.from} to ${m.to}`) };
}

/** Where a clip goes, said for a person: the place, or why it isn't known. */
export function goesOn(c: Pick<Clip, 'at' | 'use'>, hasMap: boolean): string {
  if (c.at) return c.at;
  return hasMap ? 'not used here' : '–';
}
