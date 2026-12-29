-- Images of other satellites, which their owners send. Those of Sentinel-1 have none of these.
ALTER TABLE images
    ADD COLUMN noise_db DOUBLE PRECISION,   -- below this brightness the satellite sees only its own noise
    ADD COLUMN sea_db DOUBLE PRECISION,     -- the middle brightness of the sea in it
    ADD COLUMN original_sha256 TEXT;        -- of the file as it was sent. We keep only our copy on the 40 m grid

ALTER TABLE worker_status
    ADD COLUMN sentinel_1 BOOLEAN NOT NULL DEFAULT TRUE; -- whether the worker looks for its images
