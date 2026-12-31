// The frame around the page: the window's width class, whether the second column is folded (remembered in this browser),
// and the session list when it slides over the page.
import { tick } from 'svelte';
import { bench } from './bench.svelte';
import { columnFor, PHONE, shownFor, WIDE } from './frame';
import { projects } from './projectlist.svelte';
import { router } from './router.svelte';

const FOLDED = 'iw.columnFolded';

class Frame {
  wide = $state(false);
  phone = $state(false);
  /** Folded by hand (only matters from WIDE on: below it's folded anyway). */
  folded = $state(false);
  /** The session list slides over the page. */
  drawer = $state(false);
  /** Live's Save menu is open: from its own button, or from a selection on the chart. */
  saveOpen = $state(false);
  /** The open session's name, for the top of the phone. */
  sessionName = $state('');
  /** The project the menu leads to: the open one, or on Library, Settings and All projects the one opened last, else the one on the bench. */
  projectId = $derived(router.inProject ? router.projectId : projects.byId(router.projectId)?.id ?? projects.byId(bench.projectId)?.id ?? null);
  kind = $derived(columnFor(router.route, bench.projectId != null && bench.projectId === router.projectId));
  shown = $derived(shownFor(this.kind, { wide: this.wide, phone: this.phone, folded: this.folded }));
  /** Where each project's session list was scrolled to. */
  scrolled = new Map<number | null, number>();

  constructor() {
    try {
      this.folded = localStorage.getItem(FOLDED) === '1';
    } catch { /* storage blocked */ }
    const watch = (q: string, set: (on: boolean) => void) => {
      const m = window.matchMedia(q);
      set(m.matches);
      m.addEventListener('change', () => set(m.matches));
    };
    watch(`(min-width: ${WIDE}px)`, (on) => { this.wide = on; if (on) this.drawer = false; });
    watch(`(max-width: ${PHONE}px)`, (on) => { this.phone = on; if (on) this.drawer = false; });
    window.addEventListener('hashchange', () => { // a session was picked
      if (!this.drawer) return;
      this.drawer = false;
      this.focusOn('main');
    });
  }

  /** Folding or closing the list takes its button away: focus goes to the one that does the opposite. */
  private focusOn(sel: string) {
    void tick().then(() => document.querySelector<HTMLElement>(sel)?.focus({ preventScroll: true }));
  }

  private fold(on: boolean) {
    this.folded = on;
    this.focusOn(on ? '[data-unfold]' : '[data-fold]');
    try {
      localStorage.setItem(FOLDED, on ? '1' : '0');
    } catch { /* storage blocked */ }
  }

  /** The top row's Sessions button: next to the page when there's room, else over it. */
  openList() {
    if (this.wide) this.fold(false);
    else this.drawer = true;
  }

  /** The list's own button: fold it, or close it when it's over the page. */
  closeList() {
    if (!this.drawer) return this.fold(true);
    this.drawer = false;
    this.focusOn('[data-unfold]');
  }
}

export const frame = new Frame();
