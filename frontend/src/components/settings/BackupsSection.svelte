<script lang="ts">
  // Settings → Backups: where backups and the archive go (#29). This part is the share: a network share the app speaks
  // SMB to, or a folder on this computer (an NFS share or USB disk mounted by setup.sh share), this install's name
  // (its folder there), and Test. Above it: how the last backup went and Back up now (BackupStatus); below it: restore
  // and import (RestoreSection), the backup switch and its ticks, and the last runs (BackupPlan); then the archive
  // (ArchivePlan).
  import { api, type BackupShare, type ShareKind, type ShareTest, type SmbFields } from '../../lib/api';
  import { NAME_RE, otherInstalls, stepLines, testNotes, wherePreview } from '../../lib/sharewords';
  import Command from '../instruments/Command.svelte';
  import ArchivePlan from './ArchivePlan.svelte';
  import BackupPlan from './BackupPlan.svelte';
  import BackupStatus from './BackupStatus.svelte';
  import RestoreSection from './RestoreSection.svelte';
  import SectionHead from './SectionHead.svelte';

  let saved = $state<BackupShare | null>(null);
  let error = $state('');
  let note = $state('');
  let busy = $state<'' | 'save' | 'test' | 'forget'>('');
  let result = $state<ShareTest | null>(null);

  // the form
  let kind = $state<ShareKind>('none');
  let smb = $state<SmbFields>({ server: '', share: '', folder: '', user: '', port: 445 });
  let port = $state('445');
  let password = $state('');
  let name = $state('');

  function fill(s: BackupShare) {
    saved = s;
    kind = s.kind;
    smb = { server: s.smb.server, share: s.smb.share, folder: s.smb.folder, user: s.smb.user, port: s.smb.port };
    port = String(s.smb.port);
    password = '';
    name = s.install.name;
  }
  async function load() {
    try {
      fill(await api.backupShare());
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => void load());

  const portN = $derived(Number(port));
  const fields = $derived<SmbFields>({ ...smb, port: portN });
  const nameOk = $derived(NAME_RE.test(name.trim().toLowerCase()));
  const portOk = $derived(Number.isInteger(portN) && portN >= 1 && portN <= 65535);
  const smbReady = $derived(kind !== 'smb' || (smb.server.trim() !== '' && smb.share.trim() !== '' && portOk));
  const changed = $derived.by(() => {
    if (!saved) return false;
    const s = saved.smb;
    return kind !== saved.kind || name.trim().toLowerCase() !== saved.install.name || password !== '' ||
      (kind === 'smb' && (smb.server !== s.server || smb.share !== s.share || smb.folder !== s.folder || smb.user !== s.user || portN !== s.port));
  });
  // the saved password only goes with the login it was saved for (the api checks that too)
  const sameLogin = $derived(!!saved && saved.kind === 'smb' && smb.server.trim().toLowerCase() === saved.smb.server.toLowerCase() &&
    smb.user.trim() === saved.smb.user && portN === saved.smb.port);
  const pwSaved = $derived(!!saved?.smb.password_saved && sameLogin);
  const where = $derived(wherePreview(kind, fields, name.trim().toLowerCase(), saved?.folder.host_path ?? null, saved?.base));
  const lines = $derived(result ? stepLines(result) : []);
  const notes = $derived(result ? testNotes(result) : []);
  const others = $derived(result ? otherInstalls(result) : []);

  function body() {
    return { kind, smb: fields, password: password || null, install_name: name.trim().toLowerCase() };
  }
  function check(): boolean {
    if (!nameOk) return void (error = "This install's name: 1 to 40 of a-z, 0-9, - and _, starting with a letter or digit."), false;
    if (!smbReady) return void (error = portOk ? 'Give the server and the share.' : 'Port: 1 to 65535 (445 for SMB).'), false;
    return true;
  }

  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (!check()) return;
    error = note = '';
    busy = 'save';
    const wasName = saved?.install.name;
    try {
      const s = await api.saveBackupShare(body());
      fill(s);
      note = s.renamed ? `Saved. This install's folder on the share is now ${s.base}/${s.install.name}.` :
        wasName && wasName !== s.install.name ? 'Saved. The share gets the new folder name at the next Test or backup.' : 'Saved.';
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = '';
    }
  }

  async function test() {
    if (!check()) return;
    error = note = '';
    busy = 'test';
    result = null;
    try {
      // the form as it is: Test before Save works; with a new name, Save first (the api says so)
      result = await api.testBackupShare(changed ? body() : undefined);
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = '';
    }
  }

  async function forget() {
    error = note = '';
    busy = 'forget';
    try {
      const s = await api.forgetSharePassword();
      saved = s;
      note = 'The saved password is gone.';
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = '';
    }
  }

  function pick(k: ShareKind) {
    kind = k;
    result = null;
    note = '';
  }
  const KINDS: [ShareKind, string, string][] = [['smb', 'Network share (SMB)', 'SMB'], ['folder', 'Folder on this computer', 'Folder'], ['none', 'None', 'None']];
</script>

<div class="s-section">
  <SectionHead title="Backups" intro="Where backups and the archive go, a network share or a folder on this computer, and when backups run." />
  {#if error}<div class="s-banner" role="alert">{error}</div>{/if}
  {#if saved}
    <BackupStatus shareSet={saved.kind !== 'none'} />
    <form class="panel s-card" onsubmit={save}>
      <h3 class="s-label">Share</h3>
      <div class="seg" role="group" aria-label="Where backups go">
        {#each KINDS as [k, long, short] (k)}
          <button type="button" aria-pressed={kind === k} onclick={() => pick(k)}><span class="long">{long}</span><span class="short">{short}</span></button>
        {/each}
      </div>

      {#if kind === 'smb'}
        <div class="fields">
          <label class="field">Server<input class="input mono" bind:value={smb.server} placeholder="nas.local" autocomplete="off" spellcheck="false" /></label>
          <label class="field">Share<input class="input mono" bind:value={smb.share} placeholder="backups" autocomplete="off" spellcheck="false" /></label>
          <label class="field">Folder on the share<input class="input mono" bind:value={smb.folder} placeholder="(the top of the share)" autocomplete="off" spellcheck="false" /></label>
          <label class="field">User<input class="input mono" bind:value={smb.user} autocomplete="off" spellcheck="false" /></label>
          <label class="field">Password
            <input class="input" type="password" bind:value={password} autocomplete="new-password"
                   placeholder={pwSaved ? 'Saved · not shown' : saved.smb.password_saved && !sameLogin ? 'For this server and user: type it' : ''} />
          </label>
          <label class="field">Port<input class="input mono" bind:value={port} inputmode="numeric" size="5" /></label>
        </div>
        <p class="muted small">The app speaks SMB to the NAS itself: nothing is mounted on this computer. It needs SMB3, and encrypts
          when the NAS offers it. The password stays on this computer, in a file only the app can read, and is never shown again.
          {#if pwSaved}<button class="linkbtn small" type="button" onclick={forget} disabled={busy !== ''}>Forget the saved password</button>{/if}</p>
      {:else if kind === 'folder'}
        <p>The app writes in the folder compose gives it (<code>BACKUP_DIR</code> in .env){#if saved.folder.host_path}, on this computer <code class="mono">{saved.folder.host_path}</code>{/if}.
          Mount an NFS share or a USB disk there once, on the computer:</p>
        <Command text={'sudo sh setup.sh share nfs SERVER:/PATH'} />
        <Command text={'sudo sh setup.sh share usb LABEL=NAME'} />
        <p class="muted small">It prints its steps and asks first. <code>sh setup.sh print share nfs …</code> shows what it writes;
          <code>sudo sh setup.sh share remove</code> undoes it.</p>
      {:else}
        <p class="muted">No backups or archive. Pick a network share or a folder on this computer to set them up.</p>
      {/if}

      {#if kind !== 'none'}
        <div class="name">
          <label class="field">This install's name
            <input class="input mono" bind:value={name} autocomplete="off" spellcheck="false" aria-describedby="share-where" aria-invalid={!nameOk} />
          </label>
          <p class="hint" id="share-where">Its folder there{where ? ':' : ''} {#if where}<code class="path">{where}</code>{:else}(give the server and the share){/if}. Every install
            writes only in its own folder.</p>
        </div>
      {/if}

      <div class="actions">
        <button class="btn primary" type="submit" disabled={!changed || busy !== ''}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
        {#if kind !== 'none'}
          <button class="btn" type="button" onclick={test} disabled={busy !== '' || !smbReady}>{busy === 'test' ? 'Testing…' : 'Test'}</button>
          <span class="hint">Test writes, reads and deletes an 8 MB file in this install's folder.</span>
        {/if}
        {#if note}<span class="small ok-text" role="status">{note}</span>{/if}
      </div>

      {#if busy === 'test'}<p class="muted small" role="status">Testing{kind === 'smb' ? ' the share' : ' the folder'}…</p>{/if}
      {#if result}
        <div class="result" aria-live="polite">
          <ul class="steps" aria-label="Test result">
            {#each lines as l (l.text)}
              <li class={l.state}>
                {#if l.state === 'ok'}
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-label="done"><path d="M5 12l5 5 9-10" /></svg>
                {:else if l.state === 'bad'}
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-label="failed"><path d="M6 6l12 12M18 6L6 18" /></svg>
                {:else}
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-label="not tried"><path d="M7 12h10" /></svg>
                {/if}
                <span>{l.text}</span><span class="v mono">{l.value}</span>
              </li>
            {/each}
          </ul>
          {#if result.error}<div class="s-banner" role="alert"><strong>{result.ok ? '' : 'Test failed.'}</strong> {result.error.message}</div>{/if}
          {#if result.ok}<p class="small"><span class="dot ok" aria-hidden="true"></span> {notes.length ? 'Writing and reading there work, but:' : 'It works for backups.'}</p>{/if}
          {#each notes as n (n)}<div class="s-banner warn">{n}</div>{/each}
          {#if others.length}<p class="muted small">Also on this share: {others.join(', ')}. Other installs' folders can be read, never written.</p>{/if}
        </div>
      {/if}

      {#if kind === 'smb'}
        <details class="s-fold">
          <summary>A NAS user just for this</summary>
          <div class="inner small">
            <p>Make a user on the NAS for Inspector Watt alone, give it read and write on this one share (or folder) and nothing
              else, and use it here. Anyone who can open this app can make it write to that share, so it shouldn't reach
              anything more.</p>
            <p>Turn on SMB3 on the NAS (most have it on), and SMB encryption if it offers it: the app uses it then.</p>
          </div>
        </details>
      {:else if kind === 'folder'}
        <details class="s-fold">
          <summary>NFS: let the app write</summary>
          <div class="inner small">
            <p>The app writes as user id 1000 (<code>UID</code> in .env). Export the folder read-write to this computer only, and
              map every write to one user who owns the folder: <code>all_squash,anonuid=1000,anongid=1000</code> (or let a NAS
              user with id 1000 own it). The share is mounted when the app uses it, and again after the NAS was away.</p>
            <p>A USB disk: FAT and exFAT are mounted as the app's user; on ext4 setup.sh makes a folder <code>inspector-watt</code>
              for it. On a Raspberry Pi, a disk without its own power supply adds to the Pi's power draw.</p>
          </div>
        </details>
      {/if}
    </form>
    <RestoreSection shareSet={saved.kind !== 'none'} />
    <BackupPlan shareSet={saved.kind !== 'none'} />
    <h3 class="s-sub">Archive</h3>
    <ArchivePlan shareSet={saved.kind !== 'none'} />
  {:else if !error}<p class="faint">Loading…</p>{/if}
</div>

<style>
  h3.s-label { margin: 0; }
  .fields { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(190px, 100%), 1fr)); gap: 12px; }
  .name { display: flex; flex-direction: column; gap: 6px; max-width: 420px; }
  .name .hint { font-size: var(--fs-small); }
  .path { font-family: var(--mono); overflow-wrap: anywhere; color: var(--muted); }
  code { font-family: var(--mono); font-size: var(--fs-small); }
  .actions { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; }
  .actions .hint { font-size: var(--fs-small); }
  .ok-text { color: var(--ok); }
  .seg { align-self: flex-start; flex-wrap: wrap; }
  .seg .short { display: none; }
  .result { display: flex; flex-direction: column; gap: 10px; padding-top: 10px; border-top: 1px solid var(--line); }
  .steps { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .steps li { display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; gap: 8px; align-items: center; font-size: var(--fs-body); }
  .steps svg { width: 14px; height: 14px; }
  .steps li.ok svg { color: var(--ok); }
  .steps li.bad svg { color: var(--rec); }
  .steps li.todo { color: var(--faint); }
  .steps .v { font-size: var(--fs-small); color: var(--muted); white-space: nowrap; }
  .steps li.bad .v { color: var(--rec); }
  .result .dot { display: inline-block; vertical-align: middle; margin-right: 4px; }
  .linkbtn.small { font-size: var(--fs-small); margin-left: 4px; }
  @media (max-width: 560px) {
    .seg .long { display: none; }
    .seg .short { display: inline; }
    .steps li { grid-template-columns: 16px minmax(0, 1fr); }
    .steps .v { grid-column: 2; white-space: normal; }
  }
</style>
