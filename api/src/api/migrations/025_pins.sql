-- A revision's pin map (#54): what the pins of its controllers do in this hardware design, by pin name (D4 is D4 on
-- every XIAO, so all controllers of a revision share one map). Copied with a new revision, like its sensors.
--   {"uses":   [{id "u1", pin "D4", name "SDA", kind "i2c_sda", for ["s2"], wake?, notes, source, agent, checked,
--                fine?: [{check, pin, reason}]}],
--    "points": [{id "x1", at "J1-3", group "J1", signal "u1" | "3v3" | "gnd" | a name, notes, source, agent, checked}]}
-- projects.py checks and explains it. An empty map ({}) says nothing and changes no behaviour.
-- 025 before 023 and 024: those numbers are kept for the voltage-signal and measure-only branches. migrate.py applies
-- every file it hasn't applied yet, in name order, so they still run when they arrive; none of them touches this column.
ALTER TABLE revisions ADD COLUMN pins JSONB NOT NULL DEFAULT '{}';
