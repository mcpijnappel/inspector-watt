// Scratch, the built-in project for a board that isn't part of any project (api: projects.py), and its dialog "Put a
// board on the bench in Scratch" (ScratchBench.svelte, shown by App.svelte). The welcome page, Scratch's Live and
// Hardware tabs and the bench menu open it.
import { projects } from './projectlist.svelte';

class ScratchDialog {
  open = $state(false);

  show() {
    this.open = true;
  }

  close() {
    this.open = false;
  }
}

export const scratchDialog = new ScratchDialog();

/** Scratch in the project list (undefined until it's loaded). */
export function scratchProject() {
  return projects.list.find((p) => p.scratch);
}

/** The projects people made (not Scratch): none means the welcome page. */
export function ownProjects() {
  return projects.list.filter((p) => !p.scratch);
}
