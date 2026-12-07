// Words for restarting and shutting down the computer the tracker runs on (api hostpower.py): the menu entries, the
// confirmation and the full screen after it. "the Pi" on a Raspberry Pi, else "this computer".

// No runtime imports: the tests run this file in node as it is.

export type PowerAction = 'poweroff' | 'reboot';

/** The machine as the app names it. */
export function machineName(kind: string | null | undefined): string {
  return kind === 'pi' ? 'the Pi' : 'this computer';
}

/** Seconds -> "40 s", "3 min", "2 h 14 min": how long a recording has run. */
function howLong(s: number): string {
  if (s < 90) return `${Math.max(1, Math.round(s))} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const verb = (a: PowerAction) => (a === 'reboot' ? 'Restart' : 'Shut down');

/** "Restart the Pi…", "Shut down this computer…": the ⋯ menu. */
export function menuLabel(action: PowerAction, name: string): string {
  return `${verb(action)} ${name}…`;
}

export type DialogIn = {
  action: PowerAction;
  name: string;
  /** null: the helper isn't set up on the computer. */
  ready: boolean;
  recording: { id: number; name: string; duration_s: number | null } | null;
  /** A flash job's status while firmware is being flashed. */
  flashing: string | null;
  /** The PPK2 powers the board and it's on: it goes off first. */
  boardOn: boolean;
};

export type DialogWords = { title: string; body: string; note: string | null; button: string | null };

/** The confirmation: a title, what happens, the note about the board, and the button (null: nothing to confirm). */
export function dialogWords(d: DialogIn): DialogWords {
  const what = d.action === 'reboot' ? 'restart' : 'shut down';
  if (!d.ready) {
    return { title: `${verb(d.action)} ${d.name}`, button: null, note: null,
      body: `The app can't ${what} ${d.name} yet: it needs a small helper on ${d.name}, set up once. Run this there, in the folder with setup.sh:` };
  }
  if (d.flashing) {
    return { title: `${verb(d.action)} ${d.name}`, button: null, note: null,
      body: `Firmware is being flashed to the board. Wait until it's done, or cancel the upload, then ${what} ${d.name}.` };
  }
  const note = d.boardOn || d.recording ? "The board's power from the PPK2 goes off first." : null;
  if (d.recording) {
    const r = d.recording;
    const long = r.duration_s != null ? ` has been recording for ${howLong(r.duration_s)}` : ' is recording';
    return { title: 'A recording is running', note,
      body: `"#${r.id} ${r.name}"${long}. ${d.action === 'reboot' ? 'Restarting' : 'Shutting down'} stops it first and saves it as it is.`,
      button: `Stop recording and ${what}` };
  }
  return d.action === 'reboot'
    ? { title: `Restart ${d.name}?`, note, button: 'Restart',
        body: `The tracker stops, ${d.name} restarts and the tracker starts again by itself. Back in about a minute.` }
    : { title: `Shut down ${d.name}?`, note, button: 'Shut down',
        body: `The tracker stops and ${d.name} switches off. To start it again, unplug the power and plug it back in.` };
}

/** The full screen after the request. gone: the api no longer answers. */
export function afterWords(action: PowerAction, name: string, pi: boolean, gone: boolean): { title: string; body: string; foot: string } {
  if (action === 'reboot') {
    return { title: 'Restarting…', body: 'Back in about a minute. This page reconnects by itself.', foot: '' };
  }
  return {
    title: 'Shutting down…',
    body: pi
      ? "Saved and stopped. It's safe to unplug when the Pi's green light stops flickering, in about 10 seconds."
      : "Saved and stopped. It's safe to unplug when it has switched off, in about 10 seconds.",
    foot: gone ? `This page can't reach ${name} any more.` : `${cap(name)} is still shutting down…`,
  };
}

/** Seconds since the request, for "waiting · 34 s" / "waiting · 2 min 5 s". */
export function waited(s: number): string {
  const t = Math.max(0, Math.floor(s));
  return t < 60 ? `${t} s` : `${Math.floor(t / 60)} min ${t % 60} s`;
}
