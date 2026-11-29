-- Projects replace devices (projects.py). A project is one sensor node across its life; it has hardware revisions
-- (Rev A on breakouts, Rev B on a carrier PCB, ...); a revision has its controllers (the real boards, each built on
-- a controller_types entry: a dev board, a module or a bare MCU) and its sensors. Settings resolve project →
-- revision → controller: the project sets them, revisions.overrides and controllers.overrides change what differs.
-- settings.bench = {"controller_id": ...} is the board on the bench. Sessions remember project, revision and
-- controller, and config.bench keeps what applied when they started.
--
-- Made for a fresh database: devices and sessions.device_id go, nothing is converted (old data is moved by hand).
ALTER TABLE sessions DROP COLUMN IF EXISTS device_id;
DROP TABLE IF EXISTS devices;
DELETE FROM settings WHERE key IN ('device', 'streams');

CREATE TABLE projects (
    id                BIGSERIAL PRIMARY KEY,
    name              TEXT NOT NULL,
    notes             TEXT NOT NULL DEFAULT '',
    profile_id        BIGINT REFERENCES profiles (id) ON DELETE SET NULL,  -- phase rules of new sessions
    wake_threshold_ua REAL NOT NULL DEFAULT 5000,
    log_baud          INT NOT NULL DEFAULT 115200,  -- the board's log UART speed
    streams           JSONB NOT NULL DEFAULT '{}',  -- {source id: {use, baud?}} (streams.py)
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX projects_name ON projects (lower(name));

-- status: current (at most one per project), old, retired (readable, off the bench menu). overrides:
-- {profile_id?, wake_threshold_ua?, log_baud?, streams?}. sensors: [{id, role, name, chip, bus, port, address, switch,
-- notes}]. power: for a revision on a bare chip or a module, its power input {name, min_mv, max_mv}.
CREATE TABLE revisions (
    id         BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'current' CHECK (status IN ('current', 'old', 'retired')),
    notes      TEXT NOT NULL DEFAULT '',
    overrides  JSONB NOT NULL DEFAULT '{}',
    sensors    JSONB NOT NULL DEFAULT '[]',
    power      JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX revisions_name ON revisions (project_id, lower(name));
CREATE UNIQUE INDEX revisions_one_current ON revisions (project_id) WHERE status = 'current';

-- One real board. type_id: what it is in the library (any kind). power_input: the board's power input it is fed
-- through (a dev board's power_inputs name). voltage_mv: what it gets by default; max_mv: its limit (at most the
-- input's highest voltage; NULL = that). overrides: {profile_id?, wake_threshold_ua?, log_baud?, streams?}.
CREATE TABLE controllers (
    id          BIGSERIAL PRIMARY KEY,
    revision_id BIGINT NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    type_id     INT NOT NULL REFERENCES controller_types (id) ON DELETE RESTRICT,
    power_input TEXT NOT NULL DEFAULT '',
    voltage_mv  INT NOT NULL DEFAULT 3700,
    max_mv      INT,
    notes       TEXT NOT NULL DEFAULT '',
    overrides   JSONB NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (max_mv IS NULL OR voltage_mv <= max_mv)
);
CREATE UNIQUE INDEX controllers_name ON controllers (revision_id, lower(name));
CREATE INDEX controllers_type ON controllers (type_id);

ALTER TABLE sessions ADD COLUMN project_id BIGINT REFERENCES projects (id) ON DELETE SET NULL;
ALTER TABLE sessions ADD COLUMN revision_id BIGINT REFERENCES revisions (id) ON DELETE SET NULL;
ALTER TABLE sessions ADD COLUMN controller_id BIGINT REFERENCES controllers (id) ON DELETE SET NULL;
CREATE INDEX sessions_controller ON sessions (controller_id, id DESC);
CREATE INDEX sessions_project ON sessions (project_id, id DESC);
