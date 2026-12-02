// The category colours (--cat-1 … --cat-6 in app.css): phases, cycle types, bus lanes, chip lanes. Never orange, red or
// blue, so a category never looks like current, recording or a selection (docs/design.md).

import { theme } from './theme.svelte';

export const CAT_COUNT = 6;

/** Category colour i (0-based, wraps) as the current theme draws it, for canvases and inline styles.
 *  Reads theme.resolved so a $derived that calls it recomputes when the theme changes. */
export function catColor(i: number): string {
  void theme.resolved;
  const n = (((i % CAT_COUNT) + CAT_COUNT) % CAT_COUNT) + 1;
  return getComputedStyle(document.documentElement).getPropertyValue(`--cat-${n}`).trim() || SAVED_COLORS[n - 1];
}

/** Grey for "other" and for a phase with no colour. */
export const otherColor = () => catColor(CAT_COUNT - 1);

/** Colours that get saved with a rule (a phase's colour). They don't follow the theme, so these are the light theme's
 *  category colours: 4.5:1 on white and at least 3:1 on the dark panels. Colours saved before stay as they are. */
export const SAVED_COLORS = ['#067784', '#3f7d1a', '#b0398a', '#7a6a00', '#56708a', '#6b6b72'];
