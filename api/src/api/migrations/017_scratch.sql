-- Scratch: a built-in project for a board that isn't part of any project, so every session has a project (recording
-- needs a board on the bench). It always exists, can't be deleted or renamed, and has one revision. Only in Scratch a
-- controller may be a Generic board: no library entry (type_id NULL), just the supply voltage and its max.
-- Only adds things: it runs on an existing database too.
ALTER TABLE projects ADD COLUMN scratch BOOLEAN NOT NULL DEFAULT false;
CREATE UNIQUE INDEX projects_one_scratch ON projects (scratch) WHERE scratch;

-- "Scratch", unless a project of the user's already has that name
INSERT INTO projects (name, notes, scratch)
SELECT CASE WHEN EXISTS (SELECT 1 FROM projects WHERE lower(name) = 'scratch') THEN 'Scratch (built in)' ELSE 'Scratch' END,
       'For quick tests with a board that isn''t part of a project. A session recorded here can be moved to a project later.',
       true
WHERE NOT EXISTS (SELECT 1 FROM projects WHERE scratch);
INSERT INTO revisions (project_id, name, status)
SELECT id, 'Scratch', 'current' FROM projects WHERE scratch
  AND NOT EXISTS (SELECT 1 FROM revisions r JOIN projects p ON p.id = r.project_id WHERE p.scratch);

-- a Generic board has no library entry, so it needs its own limit
ALTER TABLE controllers ALTER COLUMN type_id DROP NOT NULL;
ALTER TABLE controllers ADD CONSTRAINT controllers_generic_max CHECK (type_id IS NOT NULL OR max_mv IS NOT NULL);
