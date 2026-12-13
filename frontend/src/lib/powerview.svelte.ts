// Power or I2C tree on the Power panel: one choice for the whole app, remembered per browser. Opens on the power tree.

export type PowerViewMode = 'power' | 'i2c';
const KEY = 'pst.power.view';

function load(): PowerViewMode {
  try {
    return localStorage.getItem(KEY) === 'i2c' ? 'i2c' : 'power';
  } catch {
    return 'power'; // storage blocked
  }
}

class PowerView {
  mode = $state<PowerViewMode>(load());

  set(m: PowerViewMode) {
    this.mode = m;
    try {
      localStorage.setItem(KEY, m);
    } catch {
      /* storage blocked */
    }
  }
}

export const powerView = new PowerView();
