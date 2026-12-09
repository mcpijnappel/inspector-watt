<script lang="ts">
  // Settings → Health → This computer: what the computer the tracker runs on says about its power (a Raspberry Pi),
  // CPU, temperature, memory and disk, with what to do where something needs you. Rows it can't read say so.
  import { computer } from '../../lib/computer.svelte';
  import { hhmm, hhmmss, roughly } from '../../lib/computerwords';
  import { healthLine } from '../../lib/backupwords';
  import { hostPower } from '../../lib/hostpower.svelte';

  $effect(() => computer.ensure());

  const c = $derived(computer.now);
  type State = 'ok' | 'warn' | 'bad' | 'off' | '';
  type Row = { k: string; v: string; state: State; hint?: string };
  const GB = 1e9;
  const gb = (b: number) => (b / GB).toFixed(b < 100 * GB ? 1 : 0);
  const NOT = 'not readable on this computer';
  const todo = (id: string) => c?.warnings.find((w) => w.id === id)?.todo;

  const head = $derived.by(() => {
    if (!c) return '';
    const m = c.machine, mem = m.mem_total ? `${Math.round(m.mem_total / GB)} GB` : '';
    const parts = m.kind === 'pi' ? [m.model, mem] : m.kind === 'x86' ? ['x86 PC', m.model, m.cores ? `${m.cores} cores` : '', mem] : [m.model, mem];
    return parts.filter(Boolean).join(' · ');
  });

  /** Boot time -> "19:32", or "3 Dec 19:32" when that wasn't today. */
  function upSince(unix: number): string {
    const d = new Date(unix * 1000);
    return d.toDateString() === new Date().toDateString() ? hhmm(unix) : `${d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })} ${hhmm(unix)}`;
  }

  /** Hours of detail recording -> "about 5 h", "about 3 days", "weeks". */
  function hoursText(h: number): string {
    if (h < 1) return 'less than an hour';
    if (h < 48) return `about ${Math.round(h)} h`;
    if (h < 24 * 14) return `about ${Math.round(h / 24)} days`;
    return 'weeks';
  }

  const rows = $derived.by((): Row[] => {
    if (!c) return [];
    const since = hhmm(c.watching_since);
    const out: Row[] = [];
    const power: Row[] = [];
    if (c.power) {
      const p = c.power;
      power.push(p.dips
        ? { k: 'Power', v: `dropped too low ${p.dips === 1 ? 'once' : `${p.dips} times`} since ${since}${!p.last ? '' : p.now ? `, the last since ${hhmmss(p.last.at)}, still going` : `, the last at ${hhmmss(p.last.at)} for ${roughly(p.last.s)}`}`,
            state: 'warn', hint: todo('undervoltage_seen') ?? todo('undervoltage') }
        : { k: 'Power', v: `never too low since ${since}`, state: 'ok' });
      power.push(p.now ? { k: 'Power now', v: 'too low (below 4.63 V)', state: 'bad', hint: todo('undervoltage') } : { k: 'Power now', v: 'fine', state: 'ok' });
    }
    if (c.pi) out.push(...power);
    const busy = c.cpu.busy != null ? `${Math.round(c.cpu.busy * 100)} % busy` : '';
    const slowTodo = c.cpu.slowed ? todo('slowed') : undefined;
    if (c.cpu.check === 'clock' && c.cpu.clock) {
      const k = c.cpu.clock;
      out.push({ k: 'CPU', v: [`${k.mhz} of ${k.max_mhz} MHz`, busy].filter(Boolean).join(' · '), state: c.cpu.slowed ? 'warn' : 'ok',
                 hint: slowTodo ?? (k.mhz < k.max_mhz ? 'a CPU that isn\'t busy clocks down on purpose' : undefined) });
    } else if (c.cpu.check === 'throttle_count') {
      const n = c.cpu.throttle_count ?? 0;
      out.push({ k: 'CPU', v: [busy, `slowed by heat ${n} ${n === 1 ? 'time' : 'times'}`].filter(Boolean).join(' · '), state: c.cpu.slowed ? 'warn' : 'ok',
                 hint: slowTodo ?? 'since the computer started' });
    } else {
      out.push({ k: 'CPU', v: busy ? `${busy} · slowing down ${NOT}` : NOT, state: busy ? '' : 'off' });
    }
    const t = c.temperature;
    out.push(t
      ? { k: 'Temperature', v: `${Math.round(t.c)} °C`, state: t.level === 'urgent' ? 'bad' : t.level === 'warning' ? 'warn' : '',
          hint: [t.level ? todo('hot') : '', c.pi ? `slows down from ${t.urgent_c} °C` : `${t.source} · warns from ${t.warn_c} °C`].filter(Boolean).join(' · ') }
      : { k: 'Temperature', v: NOT, state: 'off' });
    out.push(c.memory ? { k: 'Memory', v: `${gb(c.memory.used)} of ${gb(c.memory.total)} GB`, state: '' } : { k: 'Memory', v: NOT, state: 'off' });
    const d = c.disk;
    if (d) {
      const margin = d.min_free != null ? `${(d.min_free / 2 ** 30).toLocaleString()} GB margin` : 'margin';
      const left = d.hours_left == null ? '' : d.hours_left <= 0 ? ` · below the ${margin}: capture stops writing raw data` : ` · ${hoursText(d.hours_left)} of detail recording above the ${margin}`;
      const state: State = d.hours_left == null ? '' : d.hours_left <= 0 ? 'bad' : d.hours_left < 5 ? 'warn' : '';
      out.push({ k: 'Disk', v: `${gb(d.free)} GB free${left}`, state,
                 hint: state ? todo(state === 'bad' ? 'disk_full' : 'disk_low') : `at about ${(d.rate_bph / GB).toFixed(2)} GB per hour of detail recording${d.measured ? '' : ' (estimated)'}` });
    } else {
      out.push({ k: 'Disk', v: NOT, state: 'off' });
    }
    if (!c.pi) out.push(...(power.length ? power : [{ k: 'Power', v: NOT, state: 'off' as State }]));
    // the one Health line for backups: the warnings themselves are chips in the top bar
    const b = healthLine(c.backup);
    const bw = c.warnings.find((w) => w.id.startsWith('backup_'));
    out.push({ k: 'Backups', v: bw ? `${bw.title.toLowerCase()}` : b.text, state: bw ? 'warn' : b.state,
               hint: bw ? `${bw.todo}` : b.state === 'off' ? 'switch them on in Settings → Backups' : undefined });
    return out;
  });
</script>

<section class="panel pc" aria-label="This computer">
  <div class="panel-head">
    <h3>This computer</h3>
    {#if head}<span class="faint small">{head}</span>{/if}
  </div>
  {#if computer.error && !c}
    <p class="note bad">{computer.error}</p>
  {:else if !c}
    <p class="note">Reading…</p>
  {:else}
    <dl>
      {#each rows as r (r.k)}
        <dt>{r.k}</dt>
        <dd class:ok={r.state === 'ok'} class:warn={r.state === 'warn'} class:bad={r.state === 'bad'} class:off={r.state === 'off'}>
          {#if r.state === 'warn' || r.state === 'bad'}<span class="lvl">{r.state === 'bad' ? 'urgent' : 'warning'}</span>{/if}<span class="v">{r.v}</span>
          {#if r.hint}<span class="hint">{r.hint}</span>{/if}
        </dd>
      {/each}
    </dl>
    <!-- restart and shut down: the same confirmation as the top bar's ⋯ menu (PowerDialog) -->
    <div class="actions">
      {#if c.booted_at}<span class="since">Up since {upSince(c.booted_at)}</span>{/if}
      <span class="spacer"></span>
      <button class="btn small" type="button" aria-haspopup="dialog" onclick={() => hostPower.open('reboot')}>Restart…</button>
      <button class="btn small" type="button" aria-haspopup="dialog" onclick={() => hostPower.open('poweroff')}>Shut down…</button>
    </div>
  {/if}
</section>

<style>
  .pc { display: flex; flex-direction: column; min-width: 0; }
  .panel-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; padding: 12px 16px; border-bottom: 1px solid var(--line); }
  h3 { margin: 0; font-size: var(--fs-heading); }
  .small { font-size: var(--fs-small); }
  .note { margin: 0; padding: 10px 16px; font-size: var(--fs-small); color: var(--muted); }
  .note.bad { color: var(--rec); }
  dl { display: grid; grid-template-columns: minmax(90px, max-content) minmax(0, 1fr); gap: 0 16px; margin: 0; padding: 4px 16px 8px; }
  dt, dd { margin: 0; padding: 7px 0; border-top: 1px solid var(--line); font-size: var(--fs-small); }
  dt:first-of-type, dt:first-of-type + dd { border-top: 0; }
  dt { color: var(--muted); }
  dd { font-family: var(--mono); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
  dd.ok .v { color: var(--ok); }
  dd.warn .v { color: var(--warn); }
  dd.bad .v { color: var(--rec); }
  dd.off .v { color: var(--faint); font-family: var(--font); }
  .lvl { display: inline-block; margin-right: 6px; padding: 0 6px; border-radius: var(--r-pill); font-family: var(--font); font-size: var(--fs-caption); font-weight: 600; }
  dd.warn .lvl { background: var(--warn-bg); color: var(--warn); }
  dd.bad .lvl { background: var(--rec-bg); color: var(--rec); }
  .hint { display: block; margin-top: 2px; font-family: var(--font); }
  .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 0 16px; padding: 10px 0 12px; border-top: 1px solid var(--line); }
  .since { font-size: var(--fs-small); color: var(--muted); }
</style>
