-- Where the oil can go in the next days, and how critical that is.
ALTER TABLE forecasts
    ADD COLUMN hours INTEGER,           -- after the image. 0 is the slick as it was seen
    ADD COLUMN likely_area JSONB,       -- GeoJSON. Each piece of oil is in it in 5 of 10 runs
    ADD COLUMN possible_area JSONB;     -- the same for 9 of 10 runs

ALTER TABLE incidents
    ADD COLUMN priority_factors JSONB;  -- the numbers behind priority_score

-- Where the name and the position of a place come from.
ALTER TABLE infrastructure ADD COLUMN source TEXT;

-- How the forecast of an incident was made. It goes together with the forecast when the incident gets other pieces.
CREATE TABLE forecast_runs (
    incident_id TEXT PRIMARY KEY REFERENCES incidents (incident_id),
    made_at TIMESTAMPTZ NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,     -- when the satellite saw the slick
    pieces BIGINT[] NOT NULL,           -- the patches that it was made for
    wind_run TIMESTAMPTZ,               -- the newest run of the weather model that was used
    wind_source TEXT,
    under_ice BOOLEAN NOT NULL DEFAULT FALSE,
    shore JSONB NOT NULL DEFAULT '[]',  -- stretches of the shore that the oil could reach
    places JSONB NOT NULL DEFAULT '[]', -- ports, platforms, protected areas
    settings JSONB NOT NULL,
    problem TEXT,                       -- why there can be no forecast
    CHECK ((problem IS NULL) = (wind_run IS NOT NULL))
);
