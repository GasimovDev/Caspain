-- The search for possible slicks: one row per stored image, and the patches that were found.
CREATE TABLE image_checks (
    image_id TEXT PRIMARY KEY REFERENCES images (image_id),
    state TEXT NOT NULL DEFAULT 'waiting'
        CHECK (state IN ('waiting', 'checking', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try_at TIMESTAMPTZ,
    postponed_since TIMESTAMPTZ,            -- when the weather was first missing
    started_at TIMESTAMPTZ,
    last_error TEXT,
    result TEXT CHECK (result IN ('possible_slicks', 'nothing_found', 'not_reliable')),
    checkable_share DOUBLE PRECISION,       -- of the watched sea in its outline, 0 to 1
    left_out JSONB,                         -- the rest of it, by reason
    wind_low_ms DOUBLE PRECISION,
    wind_high_ms DOUBLE PRECISION,
    weather_source TEXT,
    detector TEXT,                          -- name and version of the method
    checked_at TIMESTAMPTZ,
    CHECK (state <> 'done' OR (result IS NOT NULL AND detector IS NOT NULL AND checked_at IS NOT NULL))
);
CREATE INDEX image_checks_by_state ON image_checks (state);

-- Dark patches that could be oil. Only a person can say that one is.
CREATE TABLE patches (
    patch_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, -- never used again for another patch
    image_id TEXT NOT NULL REFERENCES image_checks (image_id),
    outline JSONB NOT NULL,                 -- GeoJSON, longitude and latitude
    centre_lat DOUBLE PRECISION NOT NULL,
    centre_lon DOUBLE PRECISION NOT NULL,
    area_km2 DOUBLE PRECISION NOT NULL,
    length_km DOUBLE PRECISION NOT NULL,
    contrast_db DOUBLE PRECISION NOT NULL,  -- how much darker than the sea around it
    wind_ms DOUBLE PRECISION NOT NULL,
    score INTEGER NOT NULL                  -- 0 to 100, for sorting. Not a chance of being oil
);
CREATE INDEX patches_by_image ON patches (image_id, score DESC);

-- Images from before this version are looked through as well.
INSERT INTO image_checks (image_id) SELECT image_id FROM images WHERE status = 'stored';
