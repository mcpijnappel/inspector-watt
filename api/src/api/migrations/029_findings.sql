-- Findings of a session: what a person wrote about a piece of it, and which of the app's own they hid there. What the app
-- finds itself isn't here: it's worked out from the recording each time (findings.py), so it follows the phase rules.
CREATE TABLE findings (
    id         BIGSERIAL PRIMARY KEY,
    session_id BIGINT NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    author     TEXT NOT NULL DEFAULT 'person',  -- who wrote it
    start_idx  BIGINT,                          -- the piece it's about, in sample indexes like events
    end_idx    BIGINT,
    text       TEXT,
    data       JSONB NOT NULL DEFAULT '{}',     -- what was measured there when it was written: mean_a, charge_c
    hides      TEXT,                            -- or: the key of a finding of the app that's hidden in this session
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (CASE WHEN hides IS NULL THEN text <> '' AND text IS NOT NULL AND start_idx >= 0 AND end_idx >= start_idx
                     AND start_idx IS NOT NULL AND end_idx IS NOT NULL
                ELSE text IS NULL END),
    UNIQUE (session_id, hides)
);
CREATE INDEX ON findings (session_id, start_idx);
