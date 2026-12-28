// The words of the guided setup (#104): each step's title and what it's for, and what a new revision may change.
import type { GuideChange, GuideStepId } from './api';

export const STEP_TITLES: Record<GuideStepId, string> = {
  project: 'Project',
  board: 'Board',
  sensors: 'Sensors',
  power: 'Power rails and level shifters',
  pins: 'Pins',
  logs: 'Logs and buses',
  phases: 'Phases',
  upload: 'Firmware upload',
  bench: 'On the bench',
};

/** One or two sentences at the top of an open step. */
export const STEP_INTROS: Record<GuideStepId, string> = {
  project: 'Its name, notes and the current above which the board counts as awake.',
  board: 'The board it runs on, from the controller library, and how it is powered. On a battery, pick it: the battery life comes from it.',
  sensors: 'The chips on your PCB, from the library, with address, bus and switch port. Two parts at one address show as a clash.',
  power: "Your PCB's own rails (an LDO, a boost) and where each I2C bus is pulled up. Level shifters are parts, in Sensors. Each part is checked against its supply and I/O voltage.",
  pins: 'What each pin does. The clip list for the logic analyzer follows from it, with the check for swapped wires.',
  logs: 'The log speed, and what each bench input is used for: the main log, an extra one, or a bus.',
  phases: 'Phase rules turn log lines into phases with their time and charge. Start from a preset or from another project; the full editor is on the Phases tab.',
  upload: 'Firmware uploads from PlatformIO, ESP-IDF or a script go through the tracker with each board’s own token.',
  bench: 'Put the board on the bench and record a short session: the Overview then has its first numbers.',
};

/** "What changed?" in a new revision, and the steps each one walks through (api guide.py CHANGE_STEPS). */
export const CHANGE_WORDS: Record<GuideChange, { label: string; hint?: string }> = {
  board: { label: 'Another board or chip', hint: 'and the pins that follow' },
  sensors: { label: 'Sensors added, removed or moved', hint: 'and their voltages' },
  pins: { label: 'Pins moved', hint: 'and the clip list' },
  power: { label: 'Power: battery, regulator or supply voltage' },
  firmware: { label: 'Firmware or logs', hint: 'log speed, streams, uploads' },
};

/** A bench input as people name it (as api guide.py source_text): uart → UART adapter, analyzer:uart0 → analyzer UART0. */
export function sourceText(id: string): string {
  const [kind, ch] = id.split(':');
  return { uart: 'UART adapter', usb: "the board's USB" }[kind] ?? `${kind} ${(ch ?? '').toUpperCase()}`.trim();
}
