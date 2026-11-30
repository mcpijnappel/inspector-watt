// App-wide preferences stored in the database (same on every device). The saved battery sizes: a project's "Add a
// battery" and a session's what-if offer them (their page is Library › Batteries, a later branch).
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
}

export const settings = new Settings();
