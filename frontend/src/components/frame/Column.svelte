<script lang="ts">
  // The second column (docs/design.md, Layout): the project's name, REC with Stop, the session list, and the bench with
  // its warnings at the bottom; on Live the bench controls with the bench under them. Next to the page on a wide window; else it slides over the page (over).
  import { onMount } from 'svelte';
  import { frame } from '../../lib/frame.svelte';
  import ProjectSwitcher from '../ProjectSwitcher.svelte';
  import BenchChips from './BenchChips.svelte';
  import Icon from './Icon.svelte';
  import RecNow from './RecNow.svelte';
  import ControlStrip from '../ControlStrip.svelte';
  import SessionList from './SessionList.svelte';

  let { over = false, onclose }: { over?: boolean; onclose: () => void } = $props();

  const label = $derived(over ? 'Close the session list' : frame.kind === 'bench' ? 'Fold: the controls go above the chart' : 'Fold the session list');
  let root: HTMLElement;
  onMount(() => {
    if (over) root.querySelector<HTMLElement>('input[type="search"]')?.focus();
  });
  /** Over the page it's a dialog: Escape closes it, unless that closes a menu inside it, and Tab stays in it. */
  function onkeydown(e: KeyboardEvent) {
    if (!over) return;
    if (e.key === 'Escape' && !root.querySelector('.popover')) onclose();
    if (e.key !== 'Tab') return;
    const all = [...root.querySelectorAll<HTMLElement>('a[href], button:not(:disabled), input')].filter((x) => x.offsetParent);
    const [first, last] = [all[0], all[all.length - 1]];
    if (e.shiftKey ? document.activeElement === first : document.activeElement === last) {
      e.preventDefault();
      (e.shiftKey ? last : first)?.focus();
    }
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section class="column" class:over bind:this={root} {onkeydown} role={over ? 'dialog' : undefined} aria-modal={over ? 'true' : undefined} aria-label={over ? 'Sessions' : frame.kind === 'bench' ? 'Project and its bench' : 'Project and its sessions'}>
  <div class="head">
    <div class="sw"><ProjectSwitcher /></div>
    <button class="btn ghost icon" type="button" data-fold aria-label={label} title={label} onclick={onclose}><Icon name={over ? 'close' : 'fold'} size={16} /></button>
  </div>
  {#if frame.kind === 'bench'}
    <div class="controls">
      <ControlStrip column />
      <div class="bench" role="group" aria-label="Bench"><div class="label">Bench</div><BenchChips align="left" all /></div>
    </div>
  {:else}
    <div class="rec"><RecNow /></div>
    <SessionList />
    <div class="foot"><BenchChips align="left" /></div>
  {/if}
</section>

<style>
  .column { display: flex; flex-direction: column; position: sticky; top: 0; z-index: 30; width: var(--col-w); height: 100vh; height: 100dvh; background: var(--panel); border-right: 1px solid var(--line); }
  .over { position: fixed; left: var(--rail-w); z-index: 46; width: 300px; box-shadow: var(--shadow); animation: slide 0.14s ease-out; }
  @keyframes slide { from { margin-left: -40px; opacity: 0; } }
  @media (prefers-reduced-motion: reduce) { .over { animation: none; } }
  .head { flex: none; display: flex; align-items: flex-start; gap: 4px; padding: 10px 8px 8px 6px; }
  .sw { flex: 1; min-width: 0; }
  .head .btn { flex: none; border-color: transparent; color: var(--muted); margin-top: 4px; }
  .rec { flex: none; padding: 0 14px 12px; }
  .rec:not(:has(*)) { padding-bottom: 4px; }
  .controls { flex: 1 1 0; min-height: 0; overflow-y: auto; scrollbar-width: thin; scrollbar-color: var(--line) transparent; }
  .bench { display: flex; flex-direction: column; gap: 10px; padding: 14px; }
  .label { font-size: var(--fs-small); color: var(--muted); }
  .foot { flex: none; max-height: 40%; overflow-y: auto; padding: 12px 14px; border-top: 1px solid var(--line); }
</style>
