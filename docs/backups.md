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
    recordings/<id>/                     a recording's bundle (a backup: this computer has it too)
    archive/<id>/                        an archived recording's bundle (the only copy of its full-rate files)
    bin/<id>-<time>/                     a recording deleted on this computer, at <time> (kept a day)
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
  events or findings, only its small part is written again: `manifest.json` and, in `rows/`, `events.parquet`,
  `event_counts.parquet` and `findings.parquet`.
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
project again. It's there to undo a delete, for example one an agent made (Import… → Deleted, below), so it stays a
day: **Keep a deleted recording on the share for a day** in Settings → Backups, on by default. Off, the share only
mirrors this computer: a delete here deletes its copy there at the next backup. The bin is the only thing the app ever
empties. (Before this, the bin kept them 30 days or a number of days you set; that setting is now 1 day or off.)

## Warnings

Chips on every page, and the Backups line in Settings → Health:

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

# The archive

The archive makes room on this computer: a recording's full-rate files leave it, and the share keeps them. It's its
own switch in Settings → Backups, and works with backup on or off. The code is `api/src/api/archive.py`.

## What stays on this computer

The recording's row, its events, phases, logs, bus messages and its 10 ms, 1 s, 1 min and 1 h summaries. So the
overview, zooming to 10 ms, finding phases again and Compare keep working. Only the full-rate files go (about 99 % of a
detail recording).

- **Zooming below 10 ms** reads the minutes in view straight from the share (a bundle's files are a minute each, and
  only their 1 s row groups in view are read): a second or two per view, nothing kept here. While the share is away
  the chart says so and shows the 10 ms summary; the rest of the page works as ever.
- Phase edges that snap to the current use the full-rate files: on an archived recording they stay where the log put
  them. Exact statistics over a short range use the summaries.
- **Export** waits until it's fetched back.

## When

- **By itself,** only when the free disk drops below a set amount (default: the free space to keep in Settings →
  Storage, plus 2 GB). The oldest recordings go first, until the disk is 1 GB above that amount again.
- **By hand:** Archive on a recording's page, Archive for the recordings ticked in the Sessions list, and "Archive the
  oldest N recordings" next to the disk warning. With the switch off these say so and point to Settings → Backups.
- **Never** the running recording, Scratch (it never goes to the share), or one marked **Keep on this computer** (the
  pin in the Sessions list).

The disk warning's hours left count what can still be archived.

## How

- **Backup on,** recording backed up: its bundle moves from `recordings/` to `archive/` (a rename), after a check that
  every file is there at its size.
- **Otherwise** its bundle is written into `archive/`, then every file is read back and checked against its SHA-256,
  and only then are the files here deleted.
- An archived recording carries `archived` in its session's `config` (when, how much, and whether it kept only its
  1 s summary). Its `raw_segments` rows stay: they say which files it had.
- **Never slows a recording:** a rename on the share and deleting files here may run while one records. Writing a
  bundle waits until it has ended (the automatic pass leaves those for then), and so does Fetch back.

## Still low with everything archived

With the tick on (default), the oldest archived recordings that ended more than a day ago drop their 10 ms summary and
keep the 1 s one (about 4.3 MB an hour less each). Their 10 ms rows are replaced an hour at a time by one row a second
holding the same minimum, maximum, sum, count and logic: exactly what the 1 s summary is made of. So whenever the 1 s
summary is refreshed (TimescaleDB's policy covers only the last 6 hours, but an import or a refresh by hand covers
more), it comes out the same, and so do the 1 min and 1 h ones. Such a recording's chart starts at 1 s buckets.

The database keeps the room it freed for its own new rows instead of giving it back to the disk, so after a step-down
the next one waits until the free disk has dropped further.

## Fetch back all

Copies the recording's full-rate files back from the share, checking each against its SHA-256, and its 10 ms summary
when it had dropped it. It needs that much free above the space to keep, and waits while a recording runs. With backup
on its bundle moves back to `recordings/`; with backup off it stays in `archive/`, so archiving it again only deletes
the files here.

## Deleting an archived recording

Its bundle moves to `bin/` like any other, also with backup off (the archive then empties the bin's old entries
itself). An archived recording moved to Scratch keeps its bundle in `archive/`: it's the only copy of its files.

# Restore and import

**Settings → Backups → Restore and import** brings an install back from the share, for example onto a new SD card, or
picks single recordings from any install's folder. The code is `api/src/api/restore.py`.

**Read the share** lists every install folder under `inspector-watt/`: its version and last run, its newest settings
snapshot, and how many recordings it has backed up, archived and deleted, with their size. It opens every recording's
`manifest.json` once (and keeps it an hour), so on a big share the first read takes a minute.

## Restore…

Three ways, for one install folder:

- **Everything:** the settings from a snapshot (the newest, or one picked from the list), then every recording.
  - Bundles in `recordings/` come back **whole**: rows, summaries and full-rate files.
  - Bundles in `archive/` come back **archived**: their rows and summaries only, as the archive leaves them. Zooming
    below 10 ms reads the share and **Fetch back all** works. They come in first: they're small.
  - Afterwards this install **takes over** the folder: it becomes that install (its id and name), and its backups go
    on in the same folder. The next backup writes nothing again. The folder this install had before is deleted when
    it held only its `install.json`.
- **Settings only:** a snapshot's tables replace this install's: projects, revisions, boards, the library, profiles,
  presets, settings and agent tokens. Recordings here stay, linked again to their project, revision and board by name;
  one whose project isn't in the snapshot goes to Scratch. To roll the settings back to before an update, pick the
  snapshot marked *before an update*.
- **Missing recordings:** every recording in the folder that isn't here. Nothing here changes.

"Here" means a recording here with the same start time, to the millisecond: the same recording, whatever its number.

**An install that isn't empty.** Empty means no recordings, no project but Scratch and no library entries of its own
(the built-in ones, the presets, profiles and settings come with every install). Everything on one that isn't empty
is replaced: the dialog says what it has, and the button only works after the folder's name is typed. All its
recordings, projects and settings are deleted first. Settings only and Missing recordings don't need that.

**An archive-only install** (it used the archive without backups) has no snapshots: only its archived recordings come
back, under Scratch.

**What a restore never replaces:** who this install is (its id and name come with the take over, nothing else) and
where its share is: the share it restores from is the one it carries on with. The SMB password stays in
`data/secrets/`. The table of database migrations is this database's own; a snapshot from a newer version is refused.

## Recording numbers

A restore keeps every recording's own number (session id). On the share a recording is known by its number and its
start time, and `archive/<id>` is where an archived recording's files are. With its own number back, the next backup
finds every bundle where it is and writes nothing, and archived recordings read and fetch back from `archive/<id>` as
before. New numbers would send every bundle to the bin and write it again.

Recordings from this install's own folder keep their number too when it's free here; when it isn't (a recording
here has it), they come in whole with a new one. Afterwards every sequence is set past the highest number, so a new
recording never gets a restored one's number.

## Import…

Single recordings from any install's folder, in three tabs: **Backed up** (a copy of one that install still has),
**Archived** (its full-rate files are only on the share) and **Deleted** (deleted there today, from `bin/`). Each comes
in whole with a new number, as an exported bundle would (`docs/bundle.md`): under its project when there's one of that
name here, else Scratch. One that's here already can't be picked. From this install's own `bin/` it keeps its number
when that's free, so the next backup moves its bundle back out of the bin.

## While it runs

- The card shows how far it is, and **Stop after this one** finishes the recording it's on. **Go on** brings the
  rest, also after one failed (a recording that can't be read is skipped and named; a share that's gone or a full disk
  stops it).
- It's a job in `data/restore-state.json`: after an api restart it goes on by itself. Each recording goes in as one
  transaction, so one cut off half way starts again.
- It needs room for the whole recordings above the free space to keep (Settings → Storage), and says so before it
  starts.
- It never starts while a recording runs, and no recording can start while it runs. Backups and the archive wait.
- Agents (MCP) can't restore or import.
