# Recording bundle, format v1

A bundle is one recording with everything needed to open it again on another Inspector Watt: its full-rate files,
its rows from the database, and the names of the project, revision and board it was recorded with.

- **Export** (under **More** on the Session page, or the download icon in the Sessions list) downloads it as one `.zip` file.
- **Import** (Sessions list header) uploads such a file into this install as a new recording.

Backups to a share store each recording as the same bundle, as a folder (`docs/backups.md`). The code is
`api/src/api/bundle.py`.

## Layout

A bundle is a folder:

```
manifest.json                      what this is, and every file's size and checksum
rows/<table>.parquet               the recording's rows of each table, one file per table
raw/<kind>/<start>.parquet         the full-rate files, at most one minute each
```

It's a folder so that one minute of full-rate data can be read without reading the rest.

Through the browser the folder travels as **one zip file**:

- The files are *stored*, not compressed: Parquet is compressed already.
- `manifest.json` is the last file in the zip. The export streams in one pass: the raw files go out first, read
  straight from where capture keeps them, then the rows, then the manifest with the checksums of everything before
  it. The zip uses data descriptors (sizes after each file), as Python's `zipfile` writes to a stream.
- Any unzip tool opens it: `unzip soak-24-h-12.zip -d soak` gives the folder.

## manifest.json

```json
{
 "format": "inspector-watt-recording",
 "version": 1,
 "app": {"version": "1.2.3", "git": "5514de5...", "schema": "025_pins"},
 "install": {"id": "3f0c…", "name": "pi"},
 "written_at": "2026-12-07T21:04:11+00:00",
 "session": {"id": 12, "name": "Soak 24 h", "started_at": "2026-12-03T14:02:00.5+00:00", "...": "..."},
 "board": {"project": "Weather node", "scratch": false, "revision": "Rev B", "controller": "XIAO 1"},
 "tables": {"events": {"path": "rows/events.parquet", "rows": 312}, "...": "..."},
 "raw_missing": 0,
 "bytes": 512345678,
 "files": [{"path": "raw/detail/0000000000000.parquet", "bytes": 11534336, "sha256": "9f2c..."}, "..."]
}
```

| Field | Meaning |
|---|---|
| `format` | Always `inspector-watt-recording`. |
| `version` | The format version, an integer. This document is version 1. |
| `app` | The Inspector Watt that wrote it: its version and commit (set when CI builds the image; `dev` and `null` for local builds) and its newest database migration. |
| `install` | The install that wrote it: its id and name (its folder on a backup share, Settings → Backups). `null` when that install never opened Settings → Backups, and in bundles from before it. |
| `session` | The recording's row of `sessions`, as Postgres turns it into JSON (`to_jsonb`). `id` is its number there. `project_id`, `revision_id` and `controller_id` are left out: ids mean nothing on another install. |
| `board` | The names of its project, revision and controller, or `null` when it has none. `scratch` is true for the built-in Scratch project, whatever it's called. A name is `null` when the recording has no revision or controller. |
| `tables` | For each table: its file and how many rows it has. |
| `raw_missing` | Full-rate files the recording lists but that weren't on the disk when it was exported. They are left out, with their rows. |
| `bytes` | The total size of `files`. |
| `files` | Every file of the bundle except `manifest.json`: path, size in bytes, SHA-256 in hex. |
| `updated_at` | Only in a backup on a share whose small part was written again (the recording was renamed or moved, or got new events or findings): when. `written_at` stays when the bundle was first written. |

## rows/

One Parquet file (zstd) per table that holds a recording's rows. In version 1 these are:

| Table | What |
|---|---|
| `events` | Wakes, gaps, resets, phases found, bus windows, and other things that happened |
| `event_counts` | How many events and bus messages of each kind |
| `findings` | What people wrote about a piece of the session, and which of the app's own findings they hid in it (`hides`). What the app finds itself is worked out again. An older bundle doesn't have this table; an older install leaves it out |
| `raw_segments` | Which full-rate file covers which samples |
| `log_lines` | Serial log lines from every source |
| `bus_messages` | Decoded I²C, SPI and UART messages |
| `rollup_10ms` | The 10 ms summary of the current |

The columns are the table's own, by name, with these changes:

- `session_id` is left out: the whole file is one recording.
- `events.id`, `findings.id` and `raw_segments.id` are left out: an import numbers them again. The rows keep their order.
- `raw_segments.path` is the file's path in the bundle (`raw/detail/0000000000000.parquet`), not on the disk.

Types: `bigint` is int64, `integer` int32, `smallint` int16, `real` float32, `double precision` float64, `text`
string, `boolean` bool, `timestamp with time zone` timestamp (microseconds, UTC). A `jsonb` column is a string holding
its JSON. Each field's metadata has `pg_type` with the Postgres type.

The 1 s, 1 min and 1 h summaries aren't in a bundle: TimescaleDB makes them from the 10 ms summary, and an import
asks it to.

## raw/

The full-rate files exactly as capture writes them (`capture/src/capture/rawstore.py`): Parquet with the columns
`idx` (int64, the sample number in the recording), `current_a` (float32) and `logic` (uint8, the digital inputs), row
groups of one second. `<kind>` is `detail`, `event` or `buffer`, and `<start>` is the first sample's number, 13 digits.

A file covers at most one minute (6,000,000 samples at 100 kHz). Capture has always cut its files at a minute. A
longer file is split into minutes on export, so the promise holds for every bundle.

To look at one without the app, for example with DuckDB:

```sql
SELECT avg(current_a) FROM 'soak/raw/detail/*.parquet' WHERE idx BETWEEN 0 AND 6000000;
SELECT ts, source, text FROM 'soak/rows/log_lines.parquet' ORDER BY ts LIMIT 20;
```

## Import

- The recording always gets a **new session number**. Its original number is kept in `config.imported.session`.
  (A restore from a backup share is the one exception: it keeps the number, `docs/backups.md`, "Recording numbers".)
- **Where it goes:** to the project, revision and controller with the same names here (upper or lower case doesn't
  matter). When one of them isn't here, it goes under **Scratch** with no controller, and can be moved from its
  page. A recording from Scratch goes to Scratch.
- `config.imported` keeps where it came from: the original number, the install, the app version, the board's names,
  when, and where it was put (`placed`: `matched` or `scratch`, with `missing`: which name wasn't found).
- **Checks:** every file's size and SHA-256 against the manifest. A file that doesn't match stops the import, and
  nothing of it is kept. A path outside `rows/` and `raw/` is refused.
- **Versions:** a bundle with a higher `version` than this install reads is refused, with a message to update first.
  Fields, tables, columns and files this install doesn't know are left out. A column this install has and the
  bundle doesn't gets its default.
- **While a recording runs**, neither export nor import starts.
- **Disk:** the upload must leave the free space the app keeps (Settings → Storage), with room for the database rows.
  While it's unpacked, the zip is cut down from its end file by file, so the unpack needs hardly any room on top
  of the upload.
- All rows go in one transaction. If the import fails, nothing of it stays.

## When the format changes

- A change that an older reader would get wrong (a renamed column, a different meaning, a file it must not skip)
  raises `version`. Readers refuse a version higher than theirs.
- A new table, column or manifest field that older readers can safely leave out doesn't need a new version.
- A new table with a session's rows must be added to `bundle.TABLES`, or to `bundle.NOT_IN_BUNDLE` with the reason.
  `api/tests/test_bundle.py` fails until it is.
