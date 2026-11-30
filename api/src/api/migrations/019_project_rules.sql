-- A project has its own phase rules. A profile without a project is a preset in the Library; one with a project holds
-- that project's rules (revision_id NULL: the project's, else that revision's own). Rules are copied between them, so
-- editing a preset touches no project and editing a project's rules touches no other project. Every project has one;
-- a revision without its own follows the project, a controller follows its revision. A session is read with the
-- rules of where it is (its revision's own, else its project's), so it keeps no profile itself.
-- Runs on an existing database too: each project gets a copy of the profile it uses now (else of Default).
ALTER TABLE profiles ADD COLUMN project_id BIGINT REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE profiles ADD COLUMN revision_id BIGINT REFERENCES revisions (id) ON DELETE CASCADE;
ALTER TABLE profiles ADD CONSTRAINT profiles_revision CHECK (revision_id IS NULL OR project_id IS NOT NULL);
ALTER TABLE profiles DROP CONSTRAINT profiles_name_key;
CREATE UNIQUE INDEX profiles_preset_name ON profiles (name) WHERE project_id IS NULL;
CREATE UNIQUE INDEX profiles_owner ON profiles (project_id, revision_id) NULLS NOT DISTINCT WHERE project_id IS NOT NULL;

INSERT INTO profiles (name, project_id, rules, types, wake_pattern)
SELECT '', p.id, coalesce(f.rules, '[]'), coalesce(f.types, '[]'), f.wake_pattern
FROM projects p LEFT JOIN profiles f
  ON f.id = coalesce(p.profile_id, (SELECT d.id FROM profiles d WHERE d.name = 'Default' AND d.project_id IS NULL));

INSERT INTO profiles (name, project_id, revision_id, rules, types, wake_pattern)
SELECT '', r.project_id, r.id, f.rules, f.types, f.wake_pattern
FROM revisions r JOIN profiles f ON f.id = (r.overrides ->> 'profile_id')::bigint;

UPDATE revisions SET overrides = overrides - 'profile_id' WHERE overrides ? 'profile_id';
UPDATE controllers SET overrides = overrides - 'profile_id' WHERE overrides ? 'profile_id';
ALTER TABLE projects DROP COLUMN profile_id;
ALTER TABLE sessions DROP COLUMN profile_id;
