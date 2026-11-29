// The board on the bench (a project's controller) and the bench menu's choices. Shared by the top bar, Live, Record,
// the Bus panel and the Projects pages.
import { api, type Bench, type BenchChoice } from './api';

class BenchStore {
  now = $state<Bench | null>(null);
  choices = $state<BenchChoice[]>([]);
  loaded = $state(false);
  /** The controller on the bench, its revision and project (ids), for quick checks. */
  controllerId = $derived(this.now?.controller.id ?? null);
  revisionId = $derived(this.now?.revision.id ?? null);
  projectId = $derived(this.now?.project.id ?? null);

  async load() {
    const [now, choices] = await Promise.all([api.bench(), api.benchChoices()]);
    this.now = now;
    this.choices = choices;
    this.loaded = true;
  }

  /** Load once (the top bar does this at start); errors are left to whoever shows them. */
  ensure() {
    if (!this.loaded) this.load().catch(() => {});
  }

  /** After a project, revision or controller changed: the menu's hints and the bench's limit may have too. */
  refresh() {
    this.load().catch(() => {});
  }

  async put(controllerId: number | null) {
    this.now = await api.setBench(controllerId);
    await this.load();
  }
}

export const bench = new BenchStore();
