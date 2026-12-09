<script lang="ts">
  // Settings → Backups, the card on top: how the last backup went, what one is doing now, when the next is, and Back up
  // now (always there). The share, the switch and its ticks, and the last runs are the cards below.
  import { backups } from '../../lib/backups.svelte';
  import { nextWords, pendingWords, progress, runResult, size, statusLine, took, when } from '../../lib/backupwords';
  import { fmtSpace } from '../../lib/sharewords';

  let { shareSet }: { shareSet: boolean } = $props();

  $effect(() => backups.watch());

  let busy = $state(false);
  let error = $state('');
  const r = $derived(backups.now);
  const last = $derived(r?.runs[0] ?? null);
  const res = $derived(last ? runResult(last) : null);
  const doing = $derived(r ? statusLine(r) : null);
  const frac = $derived(r ? progress(r) : null);
  const next = $derived(r?.settings.enabled ? nextWords(r) : null);
  const waiting = $derived(r ? pendingWords(r) : null);

  async function now() {
    busy = true;
    error = '';
    try {
      await backups.runNow();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<section class="panel s-card" aria-label="Last backup">
  <div class="head">
    <h3 class="s-label">Last backup</h3>
    <span class="spacer"></span>
    <button class="btn primary" type="button" onclick={now} disabled={!shareSet || busy || !r || r.phase !== 'idle'}
      title={shareSet ? 'Settings and every recording not on the share yet' : 'Set up a share first'}>
      {r && r.phase !== 'idle' ? 'Backing up…' : 'Back up now'}
    </button>
  </div>
  {#if error}<div class="s-banner" role="alert">{error}</div>{/if}
  {#if backups.error && !r}
    <div class="s-banner" role="alert">{backups.error}</div>
  {:else if !shareSet}
    <p class="muted">No share yet: pick one below and Save it, then backups can run.</p>
  {:else if r}
    {#if doing}
      <p role="status">{doing}</p>
      {#if frac != null}
        <div class="bar" role="progressbar" aria-label="Backed up" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(frac * 100)}>
          <i style:width="{frac * 100}%"></i>
        </div>
      {/if}
    {/if}
    {#if last && res}
      <div class="summary">
        <span><span class="dot {res.state === 'bad' ? 'bad' : res.state}" aria-hidden="true"></span><b>{res.text}</b> {when(last.started)}</span>
        {#if last.result !== 'failed'}<span><b class="mono">{size(last.bytes)}</b> in <b class="mono">{took(last)}</b></span>{/if}
        {#if r.last_good && last.result !== 'ok'}<span>Last good: <b>{when(r.last_good)}</b></span>{/if}
        {#if r.share}<span>Share: <b class="mono">{fmtSpace(r.share.free)}</b> free</span>{/if}
        {#if next}<span>{next}</span>{/if}
      </div>
      {#if last.result !== 'ok' && last.result}<p class="small muted">The reason is under Last runs, below.</p>{/if}
    {:else if !doing}
      <p class="muted">No backup yet.{#if next} {next}.{/if}</p>
    {/if}
    {#if waiting}<p class="hint">{waiting}. Scratch recordings never go to the share.</p>{/if}
    {#if !r.settings.enabled}<p class="hint">Backups are off: switch them on below, or press Back up now for one run.</p>{/if}
  {:else}
    <p class="faint">Loading…</p>
  {/if}
</section>

<style>
  .head { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; }
  .spacer { flex: 1; }
  .summary { display: flex; flex-wrap: wrap; gap: 6px 16px; color: var(--muted); }
  .summary b { color: var(--text); font-weight: 500; }
  .summary .dot { display: inline-block; vertical-align: middle; margin-right: 6px; }
  .hint { font-size: var(--fs-small); color: var(--muted); }
  .bar { height: 6px; border-radius: 999px; background: var(--raised); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--accent); }
  @media (prefers-reduced-motion: no-preference) { .bar i { transition: width 0.4s; } }
</style>
