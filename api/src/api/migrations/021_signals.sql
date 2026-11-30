-- A recording says what it stored, and doesn't need current.
-- signals: [{kind, id, label}], fixed at its start: kind current (id: the meter), voltage (a module's reading), serial (a
-- log: its source), bus ("analyzer:i2c"). Without current: charge_c is empty (never 0) and there's no kind (detail or
-- soak is about how much of the current is kept).
-- The default is what a capture from before this stores: current from the PPK2.
ALTER TABLE sessions ADD COLUMN signals JSONB NOT NULL DEFAULT '[{"kind": "current", "id": "ppk2", "label": "PPK2"}]';
ALTER TABLE sessions ALTER COLUMN charge_c DROP NOT NULL;
ALTER TABLE sessions ALTER COLUMN kind DROP NOT NULL;

-- Old sessions have current (the default), plus the logs and buses that are stored with them, the main log first.
UPDATE sessions s SET signals = s.signals || coalesce((
    SELECT jsonb_agg(jsonb_build_object('kind', 'serial', 'id', l.source, 'label',
                     CASE l.source WHEN 'uart' THEN 'UART' WHEN 'usb' THEN 'USB' ELSE l.source END)
                     ORDER BY l.source IS DISTINCT FROM (s.config->>'main_log'), l.source)
    FROM (SELECT DISTINCT source FROM log_lines WHERE session_id = s.id) l), '[]') || coalesce((
    SELECT jsonb_agg(jsonb_build_object('kind', 'bus', 'id', b.module || ':' || b.kind, 'label', upper(b.kind))
                     ORDER BY b.module, b.kind)
    FROM (SELECT DISTINCT split_part(module, ':', 1) AS module, kind FROM events
          WHERE session_id = s.id AND module IS NOT NULL AND kind IN ('i2c', 'spi', 'uart')) b), '[]');
