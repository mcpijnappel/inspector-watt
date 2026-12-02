<script lang="ts">
  // The clip list for the board on the bench (the analyzer guide's "Wire it"): per channel the signal it reads, where
  // its clip goes on this board (an outside point of its revision, else the pin) and what the check of the wires says
  // it reads now; then ground and the bench checks. The channels are the analyzer's own settings, below it.
  import { clips } from '../lib/clips.svelte';
  import { goesOn, readsText } from '../lib/clipwords';
  import ClipMoves from './ClipMoves.svelte';

  $effect(() => clips.use());
  const w = $derived(clips.w);
  const hasMap = $derived(!!w && !w.checks.some((c) => c.code === 'no_map') && !!w.revision);
</script>

{#if w?.analyzer}
  <div class="cl">
    <h4>{w.board ? `Clips for ${w.board}${w.revision ? ` (${w.revision})` : ''}` : 'Clips'}</h4>
    <div class="s-tablewrap">
      <table class="s-table">
        <thead><tr><th scope="col">Channel</th><th scope="col">Signal</th><th scope="col">Goes on</th><th scope="col">Reads</th></tr></thead>
        <tbody>
          {#each w.clips as c (c.channel)}
            {@const r = readsText(c)}
            <tr>
              <td><span class="clip">{c.name}</span></td>
              <td>{c.label}{#if c.use && c.use.name.toLowerCase() !== c.short.toLowerCase()}<span class="sub">{c.use.name}</span>{/if}</td>
              <td class="mono" class:faint={!c.at}>{goesOn(c, hasMap)}{#if c.at && c.on === 'point' && c.use}<span class="sub">pin {c.use.pin}</span>{/if}{#if c.move}<span class="sub mv">was on {c.move.from}</span>{/if}</td>
              <td class:ok={r.tone === 'ok'} class:warn={r.tone === 'warn'}>{r.text}</td>
            </tr>
          {/each}
          <tr><td><span class="clip">GND</span></td><td>ground</td><td class="mono">{w.ground ?? 'GND'}</td><td></td></tr>
        </tbody>
      </table>
    </div>
    <ClipMoves />
    {#each w.checks as c (c.code + (c.channel ?? ''))}
      <p class="ck" class:warn={c.level === 'warn'}><span aria-hidden="true">{c.level === 'warn' ? '⚠' : 'i'}</span> {c.message}</p>
    {/each}
    {#if !w.board}<p class="faint small">No board on the bench: where each clip goes depends on its pin map.</p>{/if}
  </div>
{/if}

<style>
  .cl { display: flex; flex-direction: column; gap: 8px; max-width: 75ch; }
  h4 { margin: 0; font-size: var(--fs-body); font-weight: 600; }
  .clip { font: 600 var(--fs-caption) var(--mono); padding: 1px 6px; border-radius: var(--r-pill); border: 1px solid var(--text); white-space: nowrap; }
  .sub { display: block; font: var(--fs-caption) var(--font); color: var(--muted); }
  .sub.mv { color: var(--accent); }
  .mono { font-family: var(--mono); }
  .faint { color: var(--faint); }
  .small { font-size: var(--fs-small); }
  .ok { color: var(--ok); }
  .warn { color: var(--warn); }
  .ck { margin: 0; font-size: var(--fs-small); color: var(--muted); display: grid; grid-template-columns: 14px minmax(0, 1fr); gap: 4px; }
  .ck.warn { color: var(--warn); }
</style>
