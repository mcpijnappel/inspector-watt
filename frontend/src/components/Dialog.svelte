<script lang="ts">
  // A small popup: a title, a body and buttons. Closes on Escape, on × and on a click outside (not while busy).
  import type { Snippet } from 'svelte';

  type Props = { title: string; busy?: boolean; onclose: () => void; children: Snippet; foot: Snippet };
  let { title, busy = false, onclose, children, foot }: Props = $props();
  const id = $props.id();

  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape' && !busy) {
      e.preventDefault();
      onclose();
    }
  }
</script>

<svelte:window onkeydown={onkey} />

<div class="backdrop" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && !busy && onclose()}>
  <div class="dialog panel" role="dialog" aria-modal="true" aria-labelledby="{id}-t">
    <div class="panel-head">
      <h2 id="{id}-t">{title}</h2>
      <span class="spacer"></span>
      <button class="btn small ghost icon" type="button" aria-label="Close" disabled={busy} onclick={onclose}>×</button>
    </div>
    <div class="body">{@render children()}</div>
    <div class="foot">{@render foot()}</div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; background: var(--backdrop); display: flex; align-items: flex-start; justify-content: center; padding: 12vh 12px; overflow: auto; }
  .dialog { width: min(520px, 100%); display: flex; flex-direction: column; box-shadow: var(--shadow); }
  .panel-head h2 { font-family: var(--display); font-size: var(--fs-title); }
  .body { padding: 12px 16px; display: flex; flex-direction: column; gap: 12px; font-size: var(--fs-body); }
  .foot { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; padding: 12px 16px; border-top: 1px solid var(--line); }
  @media (max-width: 720px) { .backdrop { padding: 12px; align-items: center; } }
</style>
