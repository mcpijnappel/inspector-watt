-- Decoded bus messages (kinds i2c, spi, uart) get a table of their own, compressed: a busy bus gives 2 million an hour.
-- As rows in events (377 bytes each) ten million took 3.8 GB; here about 70 MB, because few messages differ.
--
-- Chunks of an hour: the worst bus seen (2.3 million an hour) is about 0.8 GB until its hour is over and compressed.
-- Segmented by session (a chunk can hold many), in the order they are read. ts is started_at + start_idx * 10 us, exactly
-- as everywhere: queries give both, ts to pick the chunks and start_idx to pick the rows.
-- The messages of older sessions stay in events until they're moved (by hand, once); nothing reads them there.
CREATE TABLE bus_messages (
    session_id BIGINT NOT NULL,
    ts         TIMESTAMPTZ NOT NULL,
    module     TEXT NOT NULL,          -- the module instance ("analyzer:1")
    kind       TEXT NOT NULL,          -- i2c, spi, uart
    start_idx  BIGINT NOT NULL,
    end_idx    BIGINT,
    data       JSONB NOT NULL DEFAULT '{}'
);
SELECT create_hypertable('bus_messages', by_range('ts', INTERVAL '1 hour'), create_default_indexes => false);
CREATE INDEX bus_messages_session ON bus_messages (session_id, start_idx);
ALTER TABLE bus_messages SET (timescaledb.compress, timescaledb.compress_segmentby = 'session_id',
                              timescaledb.compress_orderby = 'start_idx');
-- Compressing a chunk makes whoever writes into it wait (up to a minute), so not before its hour is well over.
SELECT add_compression_policy('bus_messages', INTERVAL '10 minutes', schedule_interval => INTERVAL '10 minutes');

-- How many events and bus messages a session has, kept by what writes them (capture's store.py, in the same
-- transaction): counting them takes seconds with millions of them.
CREATE TABLE event_counts (
    session_id BIGINT NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    module     TEXT NOT NULL DEFAULT '',  -- the module ("analyzer"), not its instance; '': the recorder's own
    kind       TEXT NOT NULL,
    n          BIGINT NOT NULL,
    missed     BIGINT NOT NULL DEFAULT 0, -- of them, stretches that weren't decoded or stored (bus_window)
    PRIMARY KEY (session_id, module, kind)
);
INSERT INTO event_counts (session_id, module, kind, n, missed)
SELECT session_id, coalesce(split_part(module, ':', 1), ''), kind, count(*),
       count(*) FILTER (WHERE kind = 'bus_window' AND data ? 'missed')
FROM events GROUP BY 1, 2, 3;

-- Deleting a session takes its row out of sessions right away, so no list shows it any more. The rest (these rows say
-- whose) is removed in the background, which can take minutes: api/removal.py. Nothing else deletes a session's events.
ALTER TABLE events DROP CONSTRAINT events_session_id_fkey;
CREATE TABLE removed_sessions (
    session_id BIGINT PRIMARY KEY,
    name       TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at   TIMESTAMPTZ NOT NULL,
    removed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
