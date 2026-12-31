// Why Live is paused, and what clearing a selection (its × or Escape) does then: a pause that only came from dragging
// ends with the selection, any other stays.

/** user: they pressed Pause, or went looking (zoomed in). select: a selection froze the view. off: nothing comes in. */
export type PauseCause = 'user' | 'select' | 'off';

/** What the pause is after the selection is cleared; null: back to live. idle: nothing comes in now (the board is off). */
export function afterClear(cause: PauseCause | null, idle: boolean): PauseCause | null {
  if (cause !== 'select') return cause;
  return idle ? 'off' : null; // nothing to go back to yet: it goes on when the power is back
}

/** Zoomed in, or fitted to a cycle: they're looking around now, so clearing a selection doesn't throw the view away. */
export const afterLook = (cause: PauseCause | null): PauseCause | null => (cause === 'select' ? 'user' : cause);

/** Whatever closes on Escape itself, or waits for an answer. */
export const OVERLAYS = '.popover, dialog[open], [role="dialog"], [role="alertdialog"], [role="listbox"]';

type Key = Pick<KeyboardEvent, 'key' | 'repeat' | 'isComposing' | 'defaultPrevented'>;
type Target = { tagName?: string; type?: string; isContentEditable?: boolean } | null;
const NO_TEXT = ['button', 'checkbox', 'radio', 'range', 'color', 'file', 'submit', 'reset'];

/** Someone is typing (or choosing) there: Escape is that field's. */
export function takesText(t: Target): boolean {
  const tag = t?.tagName?.toUpperCase();
  if (tag === 'INPUT') return !NO_TEXT.includes(t?.type ?? 'text');
  return tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable === true;
}

/** This press of Escape is for the selection: nothing on top of it is open, and the key isn't still held from closing
 *  that. Ask before anything else handles the key: a popup is gone from the page once it has. */
export const escapesSelection = (e: Key, target: Target, open: boolean): boolean =>
  e.key === 'Escape' && !e.repeat && !e.isComposing && !e.defaultPrevented && !open && !takesText(target);
