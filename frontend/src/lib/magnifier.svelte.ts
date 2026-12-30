// The magnifier's switch: on until someone switches it off, kept in the browser. By touch it only shows while a finger
// rests on the chart, so it can be on there too.

const PREF = 'magnifier';

class Magnifier {
  on = $state(load());

  toggle() {
    this.on = !this.on;
    try {
      localStorage.setItem(PREF, this.on ? '1' : '0');
    } catch {
      /* storage blocked */
    }
  }
}

function load(): boolean {
  try {
    return localStorage.getItem(PREF) !== '0';
  } catch {
    return true;
  }
}

export const magnifier = new Magnifier();
