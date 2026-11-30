// App-wide preferences stored in the database (same on every device). The saved battery sizes (Library › Batteries): a
// project's "Add a battery" and a session's what-if offer them.
import { api, type Batteries } from './api';

const DEFAULT_BATTERIES: Batteries = { sizes_mah: [1000], selected_mah: 1000 };

class Settings {
  batteries = $state<Batteries>(DEFAULT_BATTERIES);
  private loaded = false;

  async load() {
    if (this.loaded) return;
    this.loaded = true;
    const b = await api.getSetting<Batteries>('batteries').catch(() => null);
    if (b?.sizes_mah?.length) this.batteries = b;
  }

  private async save(b: Batteries) {
    await api.putSetting('batteries', b);
    this.batteries = b;
  }

  /** The size offered first. */
  selectBattery(mah: number) {
    return this.save({ ...this.batteries, selected_mah: mah });
  }

  addBattery(mah: number) {
    return this.save({ ...this.batteries, sizes_mah: [...new Set([...this.batteries.sizes_mah, mah])].sort((a, b) => a - b) });
  }

  removeBattery(mah: number) {
    const sizes = this.batteries.sizes_mah.filter((s) => s !== mah);
    return this.save({ sizes_mah: sizes, selected_mah: this.batteries.selected_mah === mah ? sizes[0] : this.batteries.selected_mah });
  }
}

export const settings = new Settings();
