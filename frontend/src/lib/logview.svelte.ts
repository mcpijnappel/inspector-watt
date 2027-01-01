// Where the log is on Session and Live: under the line at its own moments, or as a list next to the chart. Kept in the
// browser. A phone always has the list.
import { frame } from './frame.svelte';

const PREF = 'iw.logView';
export type LogMode = 'rows' | 'list';

class LogView {
  mode = $state<LogMode>(load());
  /** What the page shows. */
  shown = $derived<LogMode>(frame.phone ? 'list' : this.mode);

  set(m: LogMode) {
    this.mode = m;
    try {
      localStorage.setItem(PREF, m);
    } catch { /* storage blocked */ }
  }
}

function load(): LogMode {
  try {
    return localStorage.getItem(PREF) === 'list' ? 'list' : 'rows';
  } catch {
    return 'rows';
  }
}

export const logview = new LogView();
