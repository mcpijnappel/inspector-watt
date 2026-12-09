# Backups to a share

**Settings → Backups** copies this install to a network share (SMB) or a folder on this computer (an NFS share or a
USB disk, `sudo sh setup.sh share`). It's for a dead SD card or computer: with it on, the share holds the settings and
every recording, so a new install can get them back. The code is `api/src/api/backuprun.py` (the runner),
`snapshot.py` (the settings) and `bundle.py` (a recording, `docs/bundle.md`).

## On the share

Every install writes only in its own folder:

```
inspector-watt/
  <install name>/
    install.json                         id, name, version, last run
    settings/<time>/                     a settings snapshot (the last 10)
    settings/<time>-before-update/       one from before each update (all kept)
    recordings/<id>/                     a recording's bundle
    bin/<id>-<time>/                     a recording deleted on this computer, at <time>
```

`<time>` is UTC, `20261209T030000Z`. A folder that's still being written ends in `.part`; it's renamed when whole.

## What goes there

- **Settings:** every table that isn't a recording's, one file per table (`<table>.jsonl`, a row per line as
  Postgres's `to_jsonb` writes it), and `snapshot.json` with the app version, why it was made, and every file's rows,
  size and SHA-256. It's generic, so it also works right before migrations. A snapshot is only written when something
  changed since the last one (a row saved again with the same value doesn't count), except before an update.
  It includes the agents' MCP tokens and the boards' upload tokens, so a restore brings them back. The SMB password
  is never in it: it lives in `data/secrets/`, not in the database.
- **Recordings:** each one's bundle, written once. When a recording is renamed, moved to another project or gets new
  events, only its small part is written again: `manifest.json`, `rows/events.parquet` and `rows/event_counts.parquet`.
- **Never:** Scratch recordings, and the recording that's running (it goes once it has stopped).

A recording on the share is known by its id **and** its start time. A new database that numbers recordings from 1 again
never mixes them up: a bundle of another recording with the same id moves to the bin, and the new one is written.

## When

The ticks in Settings → Backups:

- **After each recording:** 5 minutes after it stops (unless another one has started by then).
- **On a schedule:** daily, weekly or every N hours, at a set time, in the time zone of the browser that saved it. A time
  missed while the computer was off runs once when it's back.
- **Before an update or a restart:** a settings snapshot only, a few seconds: when the api starts with migrations to
  run (before it runs them), and before Restart or Shut down in Settings → Health. It never holds those up for more than
  a minute.
- **Back up now**, always.

A run that failed (the share away, the login refused, full) is tried again every 15 minutes.

## Never slows a recording

- A backup that comes due while a recording runs waits for it to end. One that's writing stops within a few MB when a
  recording starts, and goes on once it has ended: the files already on the share are kept.
- Files are read at low priority: the backup has a thread of its own at nice 19 and the idle I/O class.

## The bin

Deleting a recording on this computer moves its bundle from `recordings/` to `bin/`: a rename, so it's instant, also
while recording. A recording moved into Scratch goes there too, and comes back out (by rename) when it's moved to a
project again. After the bin's days (Settings → Backups, 30 by default; 0 = the share only mirrors this computer) it's
deleted. The bin is the only thing the app ever empties.

## Warnings

Chips in the top bar, and the Backups line in Settings → Health:

| Chip | When | What to do |
|---|---|---|
| Backup overdue | no good backup for 2 days (a setting) | Back up now; if it fails, Last runs says why |
| Share unreachable / Share: login refused | the last run couldn't reach the share or log in | check the NAS or the user and password, then Test |
| Share nearly full | less free on the share than the next backup needs | make room on the share |
| Backup failed | the last run failed for another reason | the reason is under Last runs |

## On this computer

`data/backup-state.json` holds what's on the share, the last 20 runs and when the schedule last ran. Lose it and the
next run checks the share's own listing: bundles that are there are kept (their small part is written again).

The manual `pg_dump` before a database change (README, Backup) stays as it is.
