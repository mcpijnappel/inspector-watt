-- A project's batteries, for its battery-life estimates (projects.py): [{id, name, capacity_mah, default}], one of them
-- the default; none yet: no estimate. A revision uses the default unless revisions.overrides.battery names another of
-- them (its id, "b2").
ALTER TABLE projects ADD COLUMN batteries JSONB NOT NULL DEFAULT '[]';
