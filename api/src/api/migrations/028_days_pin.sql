-- The session a controller's days on a charge come from, when a person picked one (days.py, the Overview): its start
-- time, which is how a recording is recognised everywhere (restore.py): its number can change when it's imported.
-- NULL: the newest finished session with a complete wake in which the board also slept, else days.py's next best.
ALTER TABLE controllers ADD COLUMN days_pin TIMESTAMPTZ;
