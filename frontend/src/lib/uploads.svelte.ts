// Each board's upload token (and the firmware on it), shared by the controller cards and Settings → Firmware upload.
import { api, type FlashBoard } from './api';

class UploadStore {
  boards = $state<FlashBoard[]>([]);
  otaPort = $state<number | null>(null);
  loaded = $state(false);

  async load() {
    const f = await api.flashSettings();
    this.boards = f.boards;
    this.otaPort = f.ota_port;
    this.loaded = true;
  }

  refresh() {
    this.load().catch(() => {});
  }

  of(controllerId: number): FlashBoard | undefined {
    return this.boards.find((b) => b.controller_id === controllerId);
  }

  /** A new token for one board: the old one stops working at once. */
  async renew(controllerId: number): Promise<FlashBoard> {
    const b = await api.newFlashToken(controllerId);
    this.boards = this.boards.map((x) => (x.controller_id === controllerId ? b : x));
    return b;
  }
}

export const uploads = new UploadStore();
