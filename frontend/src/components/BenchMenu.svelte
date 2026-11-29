<script lang="ts">
  // Pick the board on the bench: a project's controller, grouped by project and revision (retired ones aren't here).
  // Changing it while the board is powered switches the board off first (the next board may not take the same
  // voltage); not possible while a session records. The new board's voltage limit applies at once.
  import { api } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { volts } from '../lib/controllers';
  import { live } from '../lib/live.svelte';
  import { outside } from '../lib/outside';
  import { place } from '../lib/place';

  let { onclose }: { onclose: () => void } = $props();

  type Pick = { id: number; label: string };
  let confirm = $state<Pick | null>(null);
  let busy = $state(false);
  let error = $state('');

  $effect(() => bench.refresh());
  const recording = $derived(!!live.status?.session?.active);
  const powered = $derived(!!live.status?.ppk2.dut_power);
  // "Garden node" alone when it has one revision in the menu, else "Garden node · Rev B"
  const multi = $derived(new Set(bench.choices.filter((g, i, a) => a.findIndex((x) => x.project_id === g.project_id) !== i).map((g) => g.project_id)));

  async function pick(p: Pick, switchOff = false) {
    if (p.id === bench.controllerId) return onclose();
    if (powered && !switchOff) return void (confirm = p);
    busy = true;
    error = '';
    try {
      if (switchOff) await api.setDut(false);
      await bench.put(p.id);
      await live.pollStatus();
      onclose();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<div class="popover menu" use:outside={onclose} use:place role="dialog" aria-label="On the bench">
  <div class="title">On the bench</div>
  {#if confirm}
    <div class="confirm">
      <p>{bench.now?.controller.name ?? 'The board'} is powered. Switch it off and change to <strong>{confirm.label}</strong>?</p>
      <div class="row">
        <button class="btn small" type="button" disabled={busy} onclick={() => confirm && pick(confirm, true)}>Switch off and change</button>
        <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
      </div>
    </div>
  {:else}
    <div class="list" role="listbox" aria-label="Controllers">
      {#each bench.choices as g (g.revision_id)}
        {#if g.controllers.length}
          <div class="group">{g.project}{multi.has(g.project_id) || g.status !== 'current' ? ` · ${g.revision}` : ''}</div>
          {#each g.controllers as c (c.id)}
            {@const on = c.id === bench.controllerId}
            <button type="button" class="item" role="option" aria-selected={on} disabled={busy || (recording && !on)}
              onclick={() => pick({ id: c.id, label: `${g.project} · ${c.name}` })}>
              <span class="check" aria-hidden="true">{on ? '✓' : ''}</span>
              <span class="txt">
                <span class="name">{c.name}</span>
                <span class="hint">{[c.type, c.power_input, volts(c.voltage_mv), c.limit_mv ? `max ${volts(c.limit_mv)}` : ''].filter(Boolean).join(' · ')}</span>
              </span>
            </button>
          {/each}
        {/if}
      {/each}
      {#if bench.loaded && !bench.choices.some((g) => g.controllers.length)}
        <p class="hint pad">No controllers yet. Add a project and the boards it runs on.</p>
      {/if}
    </div>
    {#if recording}<p class="hint pad">A session is recording: stop it to change the board.</p>{/if}
  {/if}
  {#if error}<p class="error pad">{error}</p>{/if}
  <a class="manage" href="#/projects" onclick={onclose}>Manage projects…</a>
</div>

<style>
  .menu { right: 0; top: calc(100% + 8px); width: 320px; max-height: min(70vh, 560px); overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 4px; }
  .title { font-size: var(--fs-small); font-weight: 600; color: var(--muted); padding: 4px 8px; }
  .group { font-size: var(--fs-small); font-weight: 600; color: var(--faint); padding: 8px 8px 2px; }
  .list { display: flex; flex-direction: column; gap: 2px; }
  .item { display: flex; align-items: flex-start; gap: 8px; width: 100%; padding: 7px 8px; border: 0; border-radius: var(--r-control); background: transparent; color: var(--text); cursor: pointer; text-align: left; }
  .item:hover:not(:disabled), .item[aria-selected='true'] { background: var(--raised); }
  .item:disabled { opacity: 0.5; cursor: default; }
  .check { width: 14px; color: var(--accent); font-weight: 700; }
  .txt { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .confirm { padding: 4px 8px 8px; display: flex; flex-direction: column; gap: 8px; }
  .confirm p { margin: 0; font-size: var(--fs-body); }
  .row { display: flex; gap: 6px; flex-wrap: wrap; }
  .pad { padding: 4px 8px; margin: 0; }
  .manage { display: block; padding: 8px; border-top: 1px solid var(--line); margin-top: 4px; font-size: var(--fs-body); text-decoration: none; }
</style>
