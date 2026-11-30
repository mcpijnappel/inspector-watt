-- The timeline runs on without the PPK2, so a recording can have parts without current.
-- measured_s: seconds with current; averages divide by it (the duration also counts gaps). Old sessions get it from
-- their summaries.
-- clock_points: [[sample index, unix time], …]: which PC time belongs to which index (ts and the index are on the
-- PPK2's clock, up to 0.5 s a day off). A clock time between two points is on the line between them; an old session
-- has none (started_at + index × 10 µs then). See api/clocktimes.py.
ALTER TABLE sessions ADD COLUMN measured_s DOUBLE PRECISION NOT NULL DEFAULT 0;
ALTER TABLE sessions ADD COLUMN clock_points JSONB NOT NULL DEFAULT '[]';

UPDATE sessions s SET measured_s = r.n * s.sample_period_s
FROM (SELECT session_id, sum(n)::bigint AS n FROM rollup_10ms GROUP BY session_id) r
WHERE r.session_id = s.id;
