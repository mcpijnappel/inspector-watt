// The projects (summaries) for the switcher, the landing page and the strip. Loaded once; refreshed after a project
// is added, renamed or deleted, or a revision or controller changes.
import { api, type ProjectSummary } from './api';

class ProjectList {
  list = $state<ProjectSummary[]>([]);
  loaded = $state(false);

  async load() {
    this.list = await api.projects();
    this.loaded = true;
  }

  ensure() {
    if (!this.loaded) this.load().catch(() => {});
  }

  refresh() {
    this.load().catch(() => {});
  }

  byId(id: number | null | undefined): ProjectSummary | undefined {
    return id == null ? undefined : this.list.find((p) => p.id === id);
  }
}

export const projects = new ProjectList();
