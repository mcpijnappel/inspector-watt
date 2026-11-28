-- Serial logs from any source, not just the UART adapter: every line is tagged with the source it came from
-- ("uart", "usb", "analyzer:uart0"). The session's main log (phases, resets, wake reasons) is sessions.config.main_log.
--
-- Written for a fresh database: uart_lines is dropped, not converted (see the README: back up before upgrading).
DROP TABLE IF EXISTS uart_lines;

CREATE TABLE log_lines (
    session_id BIGINT NOT NULL,
    source     TEXT NOT NULL,          -- the source id
    ts         TIMESTAMPTZ NOT NULL,   -- on the session timeline
    sample_idx BIGINT,                 -- session sample index; NULL if the PPK2 wasn't streaming
    wall       TIMESTAMPTZ NOT NULL,   -- host clock when received
    text       TEXT NOT NULL
);
SELECT create_hypertable('log_lines', by_range('ts', INTERVAL '7 days'));
CREATE INDEX ON log_lines (session_id, source, ts);
