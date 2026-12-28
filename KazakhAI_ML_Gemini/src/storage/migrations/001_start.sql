CREATE TABLE incidents (
    incident_id TEXT PRIMARY KEY,
    location_name TEXT,
    coordinates_lat DOUBLE PRECISION,
    coordinates_lon DOUBLE PRECISION,
    pollution_type TEXT,
    size_km2 DOUBLE PRECISION,
    toxicity_score DOUBLE PRECISION,
    severity_index DOUBLE PRECISION,
    detection_confidence DOUBLE PRECISION,
    priority_score DOUBLE PRECISION,
    urgency_classification TEXT,
    coastline_distance_m DOUBLE PRECISION,
    population_density_sqkm DOUBLE PRECISION,
    in_protected_ecosystem_zone INTEGER,
    economic_impact_estimate_usd DOUBLE PRECISION,
    forecast_spread_rate_km2_day DOUBLE PRECISION,
    status TEXT,
    detected_at TIMESTAMPTZ
);

CREATE TABLE forecasts (
    forecast_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents (incident_id),
    horizon_week INTEGER,
    forecast_day DOUBLE PRECISION,
    centroid_lat DOUBLE PRECISION,
    centroid_lon DOUBLE PRECISION,
    dispersion_radius_km DOUBLE PRECISION,
    spread_area_km2 DOUBLE PRECISION,
    remaining_mass_tons DOUBLE PRECISION,
    active_fraction DOUBLE PRECISION,
    beached_fraction DOUBLE PRECISION,
    confidence DOUBLE PRECISION
);
CREATE INDEX forecasts_by_incident ON forecasts (incident_id);

CREATE TABLE infrastructure (
    asset_id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    subcategory TEXT,
    country TEXT,
    coordinates_lat DOUBLE PRECISION,
    coordinates_lon DOUBLE PRECISION,
    replacement_value_usd DOUBLE PRECISION,
    description TEXT
);

CREATE TABLE risk_scores (
    risk_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents (incident_id),
    asset_id TEXT NOT NULL REFERENCES infrastructure (asset_id),
    distance_km DOUBLE PRECISION,
    arrival_days DOUBLE PRECISION,
    threat_level TEXT,
    risk_score DOUBLE PRECISION,
    inspection_priority TEXT,
    computed_at TIMESTAMPTZ,
    UNIQUE (incident_id, asset_id)
);
CREATE INDEX risk_scores_by_asset ON risk_scores (asset_id);

CREATE TABLE weather_history (
    record_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    observed_at TIMESTAMPTZ NOT NULL,
    coordinates_lat DOUBLE PRECISION NOT NULL,
    coordinates_lon DOUBLE PRECISION NOT NULL,
    wind_speed_ms DOUBLE PRECISION,
    wind_direction_deg DOUBLE PRECISION,
    rainfall_mm DOUBLE PRECISION,
    air_temp_c DOUBLE PRECISION,
    sea_surface_temp_c DOUBLE PRECISION,
    source TEXT NOT NULL
);
CREATE INDEX weather_history_by_time ON weather_history (observed_at DESC);

-- One row per Sentinel-1 radar image over the watched area.
CREATE TABLE images (
    image_id TEXT PRIMARY KEY,              -- the Copernicus product name
    platform TEXT NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    capture_ended_at TIMESTAMPTZ NOT NULL,
    published_at TIMESTAMPTZ,
    orbit_direction TEXT,
    relative_orbit INTEGER,
    footprint JSONB NOT NULL,               -- GeoJSON, longitude and latitude
    sea_area_km2 DOUBLE PRECISION NOT NULL, -- watched sea inside the footprint
    status TEXT NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'fetching', 'stored', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try_at TIMESTAMPTZ,
    last_error TEXT,
    file_key TEXT,
    file_sha256 TEXT,
    file_bytes BIGINT,
    valid_share DOUBLE PRECISION,           -- how much of sea_area_km2 has radar data, 0 to 1
    units_spent DOUBLE PRECISION NOT NULL DEFAULT 0, -- Copernicus processing units, all attempts
    found_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    stored_at TIMESTAMPTZ,
    CHECK (status <> 'stored'
           OR (file_key IS NOT NULL AND file_sha256 IS NOT NULL AND stored_at IS NOT NULL))
);
CREATE INDEX images_by_time ON images (captured_at DESC);
CREATE INDEX images_by_status ON images (status, captured_at);

-- A single row that the worker keeps up to date.
CREATE TABLE worker_status (
    only_row BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (only_row),
    last_loop_at TIMESTAMPTZ,
    last_search_at TIMESTAMPTZ,             -- last catalogue search that worked
    last_error TEXT,
    last_error_at TIMESTAMPTZ
);
INSERT INTO worker_status DEFAULT VALUES;
