// What the kinds of events are called on screen. The stored kinds keep their names: agents and older sessions use them.
const WORDS: Record<string, string> = {
  dut_restore: 'board power restored',
  dut_not_restored: 'board power not restored',
  dut_kept: 'board power unchanged',
};

export const eventWords = (kind: string): string => WORDS[kind] ?? kind.replace(/^dut_/, 'board_').replaceAll('_', ' ');
