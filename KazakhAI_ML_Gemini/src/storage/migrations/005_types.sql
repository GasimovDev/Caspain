-- Colour photos and daily maps next to the radar images, and the likely type of each find.
ALTER TABLE images
    ADD COLUMN source TEXT NOT NULL DEFAULT 'radar' CHECK (source IN ('radar', 'photo', 'map'));
CREATE INDEX images_by_source ON images (source, status, captured_at);

ALTER TABLE patches
    ALTER COLUMN contrast_db DROP NOT NULL, -- only radar measures it
    ALTER COLUMN wind_ms DROP NOT NULL,     -- only looked up for radar
    ADD COLUMN likely_type TEXT NOT NULL DEFAULT 'unknown'
        CHECK (likely_type IN ('oil', 'algae', 'muddy_water', 'unknown')),
    ADD COLUMN type_confidence TEXT CHECK (type_confidence IN ('high', 'medium', 'low')),
    ADD COLUMN type_reasons JSONB NOT NULL DEFAULT '[]',
    ADD COLUMN network_agrees BOOLEAN,      -- whether the network for radar images takes it for oil too
    ADD CHECK ((likely_type = 'unknown') = (type_confidence IS NULL));

-- Until now the detector looked for oil only, on radar only.
UPDATE patches SET likely_type = 'oil', type_confidence = 'low',
    type_reasons = '["Radar shows a dark, smooth place. Oil does that, but calm water and algae can too."]';

ALTER TABLE reviews
    DROP CONSTRAINT reviews_answer_check,
    DROP CONSTRAINT reviews_check,
    ADD CONSTRAINT reviews_answer_check CHECK (answer IN ('oil', 'algae', 'muddy_water', 'not_oil', 'unsure')),
    ADD CONSTRAINT reviews_check CHECK ((answer IN ('oil', 'algae', 'muddy_water')) = (incident_id IS NOT NULL));

-- Whether the worker looks for them, and whether the network for photos could be used.
ALTER TABLE worker_status
    ADD COLUMN photos BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN maps BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN networks JSONB NOT NULL DEFAULT '{}';
