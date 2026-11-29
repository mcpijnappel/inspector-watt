// What the tracker flashed on a board, as the controller cards, the Overview and the Sessions list show it, and the
// platformio.ini a board's upload token goes in.
import type { Firmware, FlashBoard } from './api';

/** "0.3.1 · a1b2c3d" (with the firmware project in front when asked: "garden-node 0.3.1 · a1b2c3d"). */
export function fwText(fw: Firmware | null | undefined, withProject = false): string {
  if (!fw) return '';
  const what = [withProject ? fw.project : null, fw.version].filter(Boolean).join(' ');
  return [what || (withProject ? null : fw.project), fw.git].filter(Boolean).join(' · ') || 'version unknown';
}

/** A session's config.firmware, if the tracker had flashed its board. */
export function sessionFirmware(config: Record<string, unknown> | null | undefined): Firmware | null {
  const fw = config?.firmware;
  return fw && typeof fw === 'object' ? (fw as Firmware) : null;
}

/** A PlatformIO environment name from a board's name: "C6 #1" -> "c6_1". */
export function envName(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'board';
}

/** The token as the page shows it until "Show". */
export const maskToken = (t: string) => `${t.slice(0, 4)}${'•'.repeat(8)}${t.slice(-4)}`;

/** The boards of one revision (or one board) that the tracker can flash, sorted as the project lists them. */
export function flashable(boards: FlashBoard[]): FlashBoard[] {
  return boards.filter((b) => b.flash_family && !b.retired);
}
