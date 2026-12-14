-- A revision's guided setup (#104, guide.py): the steps a person marked done or skipped, whether the Overview's Setup
-- panel is folded, and for a revision made with + New revision what changed against the one before (which picks the
-- steps of its guide).
--   {"marks": {"logs": "done", "upload": "skipped"}, "hidden": false, "changes": ["sensors", "pins"], "asked": true}
-- Not copied with a new revision: each revision has its own setup. {} = the project guide, nothing marked.
-- 023 and 024 stay reserved for the voltage-signal and measure-only branches (migrate.py applies files in name order).
ALTER TABLE revisions ADD COLUMN guide JSONB NOT NULL DEFAULT '{}';
