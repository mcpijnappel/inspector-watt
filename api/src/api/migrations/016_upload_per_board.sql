-- An upload token per board (controller) instead of one for the whole tracker. The token says which board an upload
-- is for (PlatformIO: custom_tracker_token, or the Arduino OTA password), so the tracker can check its chip and ask
-- to switch the bench to it. A retired revision's tokens stop working (checked where they're used).
-- firmware: what the tracker last flashed on it {project, env, version, git, at, chip, mac, source}; new sessions
-- copy it into config.firmware.
ALTER TABLE controllers ADD COLUMN upload_token TEXT NOT NULL
    DEFAULT replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', '');
ALTER TABLE controllers ADD COLUMN firmware JSONB;
CREATE UNIQUE INDEX controllers_upload_token ON controllers (upload_token);

-- the one token for every upload is gone
DELETE FROM settings WHERE key = 'flash';
