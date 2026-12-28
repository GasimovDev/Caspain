-- What people say about the patches. Only their answer "oil" makes an incident.

-- What the reviewer looks at. A patch from before this version has none until its image is checked again.
CREATE TABLE patch_pictures (
    patch_id BIGINT PRIMARY KEY REFERENCES patches (patch_id) ON DELETE CASCADE,
    png BYTEA NOT NULL
);

-- Until now nothing could make an incident, so there are none that miss these.
ALTER TABLE incidents
    ADD COLUMN image_id TEXT NOT NULL REFERENCES images (image_id),
    ADD COLUMN confirmed_by TEXT NOT NULL,  -- the work name in the latest answer "oil"
    ADD COLUMN confirmed_at TIMESTAMPTZ NOT NULL,
    ALTER COLUMN detected_at SET NOT NULL,  -- when the radar image was taken
    ALTER COLUMN status SET NOT NULL,
    ADD CHECK (status IN ('confirmed', 'withdrawn'));

-- Every answer is kept. The latest one of a patch counts.
CREATE TABLE reviews (
    review_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    patch_id BIGINT NOT NULL REFERENCES patches (patch_id),
    reviewer TEXT NOT NULL,
    answer TEXT NOT NULL CHECK (answer IN ('oil', 'not_oil', 'unsure')),
    note TEXT,
    -- Looked at when everything is stored: an incident is built from the answers about its patches.
    incident_id TEXT REFERENCES incidents (incident_id) DEFERRABLE INITIALLY DEFERRED,
    reviewed_at TIMESTAMPTZ NOT NULL,
    CHECK ((answer = 'oil') = (incident_id IS NOT NULL))
);
CREATE INDEX reviews_by_patch ON reviews (patch_id, review_id DESC);
CREATE INDEX reviews_by_incident ON reviews (incident_id);
