// Drawing or table for a board's pins: one choice for the whole app, remembered per browser. Opens on the drawing.

export type PinViewMode = 'drawing' | 'table';
const KEY = 'pst.pins.view';

function load(): PinViewMode {
  try {
    return localStorage.getItem(KEY) === 'table' ? 'table' : 'drawing';
  } catch {
    return 'drawing'; // storage blocked
  }
}

class PinView {
  mode = $state<PinViewMode>(load());

  set(m: PinViewMode) {
    this.mode = m;
    try {
      localStorage.setItem(KEY, m);
    } catch {
      /* storage blocked */
    }
  }
}

export const pinView = new PinView();
