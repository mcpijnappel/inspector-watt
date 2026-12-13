-- A revision's power design (#102): the converters on your own PCB and where each I2C bus is pulled up. The board's
-- own power inputs and 3V3 output come from the controller library; this holds only what the revision adds.
--   {"rails":   [{id "r1", name "1V8", from "3V3" (a rail by name), part? (a power part in the sensor library),
--                 mv? (its output), notes, source, agent, checked, fine?: [{check, reason, on}]}],
--    "pullups": [{bus_no 1, port? (a switch port with its own pull-ups), rail "3V3"}]}
-- voltages.py checks it with the parts list (revisions.sensors: rail, io_rail, behind, breakout, vfine). Copied with a
-- new revision. An empty design ({}) says nothing: parts are then assumed on the controller's I/O voltage.
-- 023 and 024 stay reserved for the voltage-signal and measure-only branches (migrate.py applies files in name order).
ALTER TABLE revisions ADD COLUMN power_design JSONB NOT NULL DEFAULT '{}';
