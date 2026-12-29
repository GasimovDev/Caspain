# Frontend Integration Guide: Khudaferin API

This document is the contract between the backend and the frontend: every address, its parameters and
the shape of its answer.

---

## What changed in 3.5.0

The backend now also looks through colour photos (Sentinel-2) and daily maps of the water (Sentinel-3), and says which
type of pollution a find probably is: oil, algae or muddy water. **Nothing was removed or renamed.**

| Address | What is new |
| :--- | :--- |
| `/candidates`, `/candidates/{patch_id}` | New fields `source`, `likely_type`, `type_confidence`, `type_reasons` and `network_agrees`, see 3.10. `contrast_db` and `wind_ms` are `null` for finds from photos and maps |
| `/images/{image_id}` | The same type fields in `possible_slicks`. It also answers for a photo or a map, by the `image_id` of a find. `/images` still lists only radar images |
| `POST /candidates/{patch_id}/review` | Two new answers: `algae` and `muddy_water`. `not_oil` now means "none of the three" |
| `/incidents` | `pollution_type` can also be `algal_bloom` and `river_sediment`. Their IDs start with `ALGAE-` and `MUD-` |
| `/health` | New parts `photos` and `maps`, and `photo_detection` and `map_detection` in `active_models`. `slick_detection` also names the network that gives a second opinion |
| `/stats` | New counts `colour_photos`, `daily_maps`, `candidates_algae` and `candidates_muddy_water` |
| `/satellites` | Counts for the two new answers. It still lists only radar satellites |

What the frontend needs to do:

1. Show `likely_type` as a guess, for example "Probably algae (medium)", with the sentences of `type_reasons` below it.
   Only after a person has answered is it an incident with a `pollution_type`.
2. Show a find with the `likely_type` `unknown` as "Type not clear".
3. Handle `null` in `contrast_db` and `wind_ms`.
4. Do not treat every incident as oil: look at `pollution_type`.

---

## What changed in 3.4.0

The owner of another radar satellite can now send images to the backend. They go through the same search as those of
Sentinel-1. **Nothing was removed or renamed.**

| Address | What is new |
| :--- | :--- |
| `/satellites` | New. For each satellite: its images, and what people said about the finds in them, see 3.11 |
| `/images`, `/images/{image_id}`, `/candidates`, `/candidates/{patch_id}` | New field `detector_tested`. `platform` can be another satellite, for example `"kazsar-1"` |
| `/health` | New part `sending`, and `images.sentinel_1` |
| `POST /images` | New, for the computer of a satellite's owner, see [`docs/connect-a-satellite.md`](docs/connect-a-satellite.md). A frontend never calls it |

What the frontend needs to do:

1. Show the `platform` of an image and of a find, and do not expect only names that start with `sentinel-1`.
2. If `detector_tested` is `false`, write something like "Detector not tested on this satellite" beside it. Nobody has
   measured yet how often it is right there.
3. Do not build a download address from `image_id`. Only the IDs of Sentinel-1 images are known outside this backend.

---

## What changed in 3.3.0

People can now judge the possible slicks. A find that a person calls oil becomes an incident at once, so `/incidents`
gets its first real entries. **Nothing was removed or renamed.**

| Address | What is new |
| :--- | :--- |
| `/candidates`, `/candidates/{patch_id}`, `/candidates/{patch_id}/image` | New. The finds that wait for an answer, one find, and its picture, see 3.10 |
| `POST /candidates/{patch_id}/review`, `GET /candidates/{patch_id}/reviews` | New, for reviewers with a key of their own |
| `/incidents`, `/incidents/{incident_id}` | Confirmed slicks, with the new fields `image_id`, `confirmed_by` and `confirmed_at`. The single address also has `pieces`. `status` is `active`, `past` or `withdrawn` |
| `/images/{image_id}` | Each possible slick also has `state` and `incident_id` |
| `/stats` | New counts `candidates_...`, `answered_by_two` and `two_agree` |
| `/health` | New part `reviewing` |

What the frontend needs to do:

1. Show an incident with many `null` fields. Only its place, size, time, image and reviewer are known. Toxicity,
   priority, distance to the coast and the drift forecast come later, and are never guessed.
2. Expect an incident to change or to become `withdrawn`, because a new answer corrects an old one. Load the list again
   instead of keeping your own copy.
3. If you build a screen for reviewers: let them type their key, and do not put a key into the code.

---

## What changed in 3.2.0

Every stored radar image is now searched for dark patches that could be oil. The API calls them **possible slicks**.
Nobody has confirmed them, so please never show one as oil. **Nothing was removed or renamed.**

| Address | What is new |
| :--- | :--- |
| `/images`, `/images/{image_id}` | `checked_for_oil` becomes `true` after the search. New part `check` with the result, and how much of the sea could be judged, see 3.9 |
| `/images/{image_id}` | New list `possible_slicks` with the outline, size and score of each patch |
| `/images?result=...` | New filter |
| `/detect/segment` | Answers with the stored result of the image you name. Still `404` for an image that was not checked |
| `/health` | `active_models.slick_detection` is the name of the method, for example `"dark-patch-3"` |
| `/stats` | New counts `images_checked`, `checks_waiting`, `checks_failed` and `possible_slicks` |

`/incidents` stays empty until a person has confirmed a slick.

---

## What changed in 3.1.0

The backend now collects real radar images of the sea. **Nothing was removed or renamed**, so a frontend that works
with 3.0.0 keeps working.

| Address | What is new |
| :--- | :--- |
| `/images`, `/images/{image_id}` | New. The radar images and the state of each one, see 3.9 |
| `/health` | New part `images`. `background_scheduler.status` now says whether the separate worker program reported in the last 15 minutes |
| `/stats` | New count `radar_images` |

---

## What changed in 3.0.0

The hackathon demo data is gone. **No address was removed and no field was renamed**, but many answers
are now empty until real slicks have been found and confirmed.

| Address | Before | Now |
| :--- | :--- | :--- |
| `/incidents`, `/oil-gas/risk`, `/timeline` | Demo incidents and their rows | `"status": "success"` with empty lists |
| `/energy-impact`, `/trends`, `/trends/sea-level`, `/anomalies`, `/heatmap/grid` | Invented numbers | `"status": "not_available"`, a `reason` to show the user, and the usual fields empty |
| `/forecast/trajectory/{id}` | The same demo animation for every id | `404` |
| `/detect/segment` | The same demo polygon for every request | `404` |
| `/stats` | Dollar totals | `total_maintenance_savings_usd` and `total_disruption_avoided_usd` are `null` |
| `/assets` | A dollar value per asset, and two pipelines that do not exist | `replacement_value_usd` is `null`, and those two (`PIPE_CPC_CASPIAN`, `PIPE_AKTAU_TUBE`) are gone |
| `/health` | Fixed accuracy claims | `active_models` has the keys `slick_detection`, `drift_forecast` and `cleanup_priority`, all `"not_available"` for now |
| `/weather` | Wind in km/h labelled as m/s, air temperature labelled as sea temperature, made-up rows when offline | Wind really in m/s, new field `air_temp_c`, `sea_surface_temp_c` is `null`, no made-up rows |
| `/admin/refresh`, `/admin/weather` | Open to anyone | Need the `X-API-Key` header |

What the frontend needs to do:

1. Handle `"status": "not_available"`: show the `reason` text in place of the chart or map layer.
2. Handle `null` in the dollar fields and in `sea_surface_temp_c`.
3. Handle empty lists and `404` as "nothing found yet", not as a failure.
4. Remove any button that calls `/admin/*` from the browser.

---

## 1. How to run the backend

### Local development

```
cd KazakhAI_ML_Gemini
uvicorn api.app:app --host 0.0.0.0 --port 8000 --reload
```

It needs a PostgreSQL database in `DATABASE_URL`. The [main README](README.md) shows how to start one.

- API base URL (local dev): `http://localhost:8000`
- Swagger/OpenAPI UI: `http://localhost:8000/docs`
- Redoc UI: `http://localhost:8000/redoc`

The API only reads and answers. A second program, the worker, fetches radar images and weather. While the worker is
not running, `/weather`, `/assets` and `/images` get nothing new.

### Deployed (Railway)

[`docs/deploy-railway.md`](docs/deploy-railway.md) describes the setup and every setting. The API base URL is the
domain that Railway generates, e.g. `https://khudaferin.up.railway.app`. Swagger lives at `<base>/docs`; the
machine-readable spec at `<base>/openapi.json`.

Use `GET <base>/api/v1` to programmatically discover the full route list at runtime.

### CORS
CORS is wide open by default (`allow_origins=["*"]`, credentials disabled). In production,
set `CORS_ORIGINS` to your frontend host(s) so the browser allows credentialed requests.

### Auth
Reading is open, except for the reviewers' notes. Two kinds of keys go into the header `X-API-Key`:

| Key | Opens |
| :--- | :--- |
| Admin key | `/admin/*` |
| Reviewer key, one for each reviewer | `POST /candidates/{patch_id}/review` and `GET /candidates/{patch_id}/reviews` |
| Satellite key, one for each satellite | `POST /images`. It belongs to the computer of the satellite's owner |

| Answer | Meaning |
| :--- | :--- |
| `401` | The key is missing or wrong. |
| `503` | No key has been set on this server, or the setting has a mistake, so these addresses are closed. |

Never put a key in frontend code. Anyone who opens the page could read it. A reviewer types their own key.

---

## 2. Global response envelope

Non-streaming REST endpoints return JSON with this shape:

```jsonc
{
  "status": "success",
  "data_type": "<what kind of data this is>",
  "...": "endpoint-specific payload"
}
```

- `status` is `"success"` normally. `/weather` answers `true` instead, for compatibility.
- `status` is `"not_available"` when the backend has no measured data for that panel. The HTTP code is
  still `200`, the usual fields are there but empty, and `reason` says why:

```jsonc
{
  "status": "not_available",
  "data_type": "sea_level_trend",
  "reason": "Sea level is not available yet. No measured series is connected.",
  "records": []
}
```

- Most list addresses also report `count` or `returned`.
- **404** errors return `{"detail": "..."}`.
- **422** errors mean a parameter is out of range or a body is not right. `detail` is a list of `{"loc", "msg", ...}`
  if a field has the wrong name or type, and a sentence if the rules of a review refuse it.
- **500** admin errors return `{"detail": "..."}` with a message.

---

## 3. Endpoint reference (grouped)

Legend — `B` = Business data, `A` = Admin/system, `L` = Legacy compatibility.

---

### 3.1 Glass / Health

#### `GET /`
**Purpose:** Root health checkpoint.

#### `GET /api/v1`
**Purpose:** API discovery index. Returns project metadata plus the full list of routes so
the frontend can render navigation / confirm a route exists before calling it.

```jsonc
{
  "status": "success",
  "project": "khudaferin",
  "api_version": "3.5.0",
  "documentation": "/docs",
  "openapi_spec": "/openapi.json",
  "routes": [ {"method": "GET", "path": "/api/v1/health", "methods": ["GET"]}, ... ]
}
```

#### `GET /api/v1/health`
**Purpose:** Whether the server is up, which parts have real data behind them, record counts, the
state of the radar images and of the worker. `background_scheduler.status` is `"active"` or `"stopped"`.

```jsonc
{
  "server_status": "ONLINE",
  "project": "khudaferin",
  "api_version": "3.5.0",
  "region_coverage": "Caspian Sea Basin (EPSG:4326)",
  "storage_backend": "PostgreSQL",
  "active_models": {
    "slick_detection": "dark-patch-3 with radar-net-1",   // the rules for radar images, and the trained network that gives
                                                     // a second opinion. Without it only "dark-patch-3"
    "photo_detection": "photo-net-1",                // the trained network for photos, or not_available
    "map_detection": "colour-map-2",                 // the method for daily maps, or not_available
    "drift_forecast": "not_available",
    "cleanup_priority": "not_available"
  },
  "database_counts": { /* same as /api/v1/stats */ },
  "images": {
    "sentinel_1": "on",                               // on | off (then only images of other satellites come in)
    "last_stored": {"image_id": "...", "captured_at": "ISO", "stored_at": "ISO"},  // null before the first image
    "waiting": 0, "failed": 0,
    "units_this_month": 183.0, "units_limit": 9000,   // monthly quota of the image service
    "last_search_at": "ISO",                          // null before the first search
    "last_error": {"message": "...", "at": "ISO"}     // latest problem, also after it is solved. null if none
  },
  "photos": {                                         // colour photos
    "status": "on",                                   // on | off
    "last_captured_at": "ISO",                        // when the newest one was taken. null before the first
    "waiting": 0, "failed": 0
  },
  "maps": { "status": "on", "last_captured_at": "ISO", "waiting": 0, "failed": 0 },     // daily maps, the same fields
  "reviewing": {
    "status": "ready",                                // ready | not_set_up (then nobody can answer)
    "waiting": 7,                                     // finds without an answer
    "oldest_waiting_at": "ISO"                        // when the one that waits longest was found. null if none waits
  },
  "sending": { "status": "not_set_up" },              // ready | not_set_up (then no other satellite can send images)
  "background_scheduler": { "status": "active", "interval_seconds": 3600, "endpoint": "POST /api/v1/admin/refresh" }
}
```

---

### 3.2 Pollution incidents

#### `GET /api/v1/incidents`
**Purpose:** Table of the confirmed pollution, by priority and then the newest first. A find is in it only after a
person has called it oil, algae or muddy water.
**Query params (all optional):**
- `status` — `active`, `past` or `withdrawn`. Withdrawn incidents are listed only when you ask for them.
- `type` — exact match on `pollution_type`: `oil_hydrocarbon`, `algal_bloom` or `river_sediment`
- `min_priority` / `max_priority` — numeric `priority_score` bounds. An incident without a priority counts as 0 here
- `limit` — default 100, max 1000

**Response:**
```jsonc
{
  "status": "success",
  "data_type": "pollution_index",
  "returned": 1,
  "incidents": [ /* incident objects, see 3.2.1 */ ]
}
```

#### 3.2.1 The `incident` object (used in many endpoints)
The values below only show the format. They are not real measurements. The fields under "not measured yet" are `null`
for now.

```jsonc
{
  "incident_id": "SLICK-20261228-17", // the day of the image and the number of the first find. ALGAE-... or MUD-... for those types
  "status": "active",                 // active | past | withdrawn, see below
  "image_id": "S1A_IW_GRDH_1SDV_...", // the image, photo or map of the largest piece
  "detected_at": "2026-...",          // when that image was taken
  "confirmed_by": "reviewer-1",       // the work name in the latest answer
  "confirmed_at": "2026-...",
  "location_name": "40.38 N, 50.05 E",
  "coordinates_lat": 40.38,           // WGS84, the centre of the largest piece
  "coordinates_lon": 50.05,
  "pollution_type": "oil_hydrocarbon", // oil_hydrocarbon | algal_bloom | river_sediment
  "size_km2": 18.5,                   // all pieces together. If it was seen several times, those of the pass that saw most

  // not measured yet
  "toxicity_score": 1.0,             // 0..1
  "severity_index": null,            // nullable
  "detection_confidence": 0.96,      // 0..1
  "priority_score": 78.1,            // higher = more urgent (drives global ranking)
  "urgency_classification": "CRITICAL EMERGENCY - IMMEDIATE COASTAL CONTAINMENT REQUIRED",
  "coastline_distance_m": 1200.0,
  "population_density_sqkm": 2800.0,
  "in_protected_ecosystem_zone": 0, // 0 | 1
  "economic_impact_estimate_usd": null,
  "forecast_spread_rate_km2_day": 3.8
}
```

| `status` | Meaning |
| :--- | :--- |
| `active` | The image is at most 72 hours old. For algae and muddy water at most 7 days, because people are asked about the same bloom once a week |
| `past` | The image is older. This does not mean that the oil is gone: only a new image can tell |
| `withdrawn` | The reviewers took it back. Nothing about it counts any more, and it keeps the values it had last |

**Frontend use:** incident map markers, ranked leaderboard, detail drill-down.

#### `GET /api/v1/incidents/{incident_id}`
**Purpose:** Full incident detail with its pieces, forecast frames, oil&gas risk scores, and energy
impact rows all in one call (single round-trip for a detail page). It also answers for a withdrawn incident.
**Special value:** `{incident_id}` may be `index` → returns the raw ranked index table.

```jsonc
{
  "status": "success",
  "incident": { /* Incident object */ },
  "pieces":      [ /* finds with their "outline", as in 3.10, the largest first. Empty if withdrawn */ ],
  "forecasts":   [ /* fields as in /timeline, see 3.5 */ ],
  "risk_scores": [ /* RiskScore, see 3.4.1 */ ],
  "energy_impact":[]        // not available yet
}
```

#### `GET /api/v1/incidents/{incident_id}/forecast`
**Purpose:** the stored forecast frames for one incident. `404` when there is no forecast.

#### `GET /api/v1/incidents/{incident_id}/risk`
**Purpose:** risk scores for one incident, already enriched with the matching `asset` catalog
object on each row (`{...risk, "asset": {...}}`). Use for the per-incident infrastructure
risk panel. `404` when there are no scores.

---

### 3.3 Energy impact (not available yet)

#### `GET /api/v1/energy-impact`
```jsonc
{ "status": "not_available", "data_type": "energy_impact", "reason": "...", "incidents": {} }
```

---

### 3.4 Oil & Gas risk & infrastructure

#### `GET /api/v1/oil-gas/risk`
**Purpose:** risk per asset, highest first. Only assets that the drift forecast reaches are listed, so
it is empty until there are confirmed slicks with a forecast.
```jsonc
{
  "status":"success","data_type":"oil_gas_risk","returned":1,
  "risk_scores":[ { ...RiskScore, "asset": {Asset} } ]   // sorted risk_score DESC
}
```
Query params (optional): `country`, `category`, `limit` (default 200).

#### 3.4.1 The `RiskScore` object
```jsonc
{
  "risk_id": 1, "incident_id": "EXAMPLE_ID", "asset_id": "PLAT_NEET_DASHLARI",
  "distance_km": 27.75,
  "arrival_days": 3.3,            // how many days until slick reaches asset
  "threat_level": "CRITICAL",     // LOW | MODERATE | HIGH | CRITICAL
  "risk_score": 82.86,            // 0..100
  "inspection_priority": "IMMEDIATE", // IMMEDIATE | Within 48 hours | Within 7 days | Routine
  "computed_at": "ISO"
}
```

#### `GET /api/v1/assets`
**Purpose:** infrastructure catalog (platforms, ports, pipelines, refineries, renewables). Names and
positions are approximate and not yet checked against an official source.
`?category=` filters. Response: `{ "status","assets":[Asset],"count":n }`.

#### 3.4.2 The `Asset` object
```jsonc
{
  "asset_id": "PLAT_NEET_DASHLARI",
  "name": "Neft Daslari (Oil Rocks)",
  "category": "offshore_platform",  // platform | terminal | pipeline | port | refinery | renewable
  "subcategory": "...",
  "country": "Azerbaijan",          // Kazakhstan | Azerbaijan | Russia | Iran | Turkmenistan
  "coordinates_lat": 40.0, "coordinates_lon": 50.0,
  "replacement_value_usd": null,    // no sourced value yet
  "description": "..."
}
```

---

### 3.5 Heatmap, stats, trends, anomalies, timeline

#### `GET /api/v1/stats`
**Purpose:** single object with everything for overview KPIs.
```jsonc
{
  "status":"success",
  "stats": {
    "incidents":0,"forecast_frames":0,"anomaly_masks":0,"risk_scores":0,
    "energy_impacts":0,"infrastructure_assets":21,"heatmap_cells":0,
    "radar_images":0,"colour_photos":0,"daily_maps":0,
    "images_checked":0,"checks_waiting":0,"checks_failed":0,  // the search for possible slicks in radar images
    "possible_slicks":0,                                      // dark patches in all checked radar images
    "candidates_waiting":0,                                   // finds of all sources that nobody has judged yet
    "candidates_oil":0,"candidates_algae":0,"candidates_muddy_water":0,"candidates_not_oil":0,"candidates_unsure":0,  // by the latest answer
    "answered_by_two":0,"two_agree":0,                        // judged by two people or more, and how often they agree
    "weather_records":6,"max_priority_score":0,
    "incidents_by_type": {},
    "total_maintenance_savings_usd":null,
    "total_disruption_avoided_usd":null
  }
}
```

#### `GET /api/v1/trends/sea-level` (not available yet)
Answers `"not_available"` with `"records": []`.

#### `GET /api/v1/trends` (not available yet)
Answers `"not_available"` with `sea_level`, `exposed_area`, `pollution_statistics` and `projections`
as empty lists.

#### `GET /api/v1/anomalies?week=YYYY-MM-DD` (not available yet)
Answers `"not_available"` with `"count": 0` and `"masks": []`.

#### `GET /api/v1/timeline`
**Purpose:** a flat event list across forecast milestones for building a timeline.
```jsonc
{ "status":"success","events":[ { incident + forecast-frame fields below } ],"count":n }
```
Event fields: `incident_id, location_name, pollution_type, priority_score, forecast_day,
horizon_week, centroid_lat, centroid_lon, dispersion_radius_km, spread_area_km2,
remaining_mass_tons, active_fraction, beached_fraction`.
Params: `incident_id`, `start_day`, `end_day` (0..35).

#### `GET /api/v1/weather?limit=`
**Purpose:** current weather at six coastal points (Aktau, Baku, Turkmenbashi, Makhachkala, Anzali,
Atyrau), stored on every refresh, newest first. The list is in `records`:
```jsonc
{"record_id":1, "observed_at":"ISO", "coordinates_lat":43.65, "coordinates_lon":51.26,
 "wind_speed_ms":12.7, "wind_direction_deg":295.0, "rainfall_mm":0.0,
 "air_temp_c":14.2, "sea_surface_temp_c":null, "source":"open-meteo-live"}
```
> A station that could not be read has no record for that time. Use `observed_at` for a freshness badge.

---

### 3.6 Drift animation & heatmap

#### `GET /api/v1/forecast/trajectory/{incident_id}`
**Purpose:** drift animation for one incident. Answers `404` for every incident until the forecast is
built.

#### `GET /api/v1/heatmap/grid` (not available yet)
Answers `"not_available"` with `"grid_resolution": null` and `"grid_cells": []`.

---

### 3.7 Admin (never from a browser)

Both need the `X-API-Key` header, see "Auth" above.

#### `POST /api/v1/admin/refresh`
Recomputes risk scores and collects weather. `500` on failure.
**Body (optional):** `{"recompute_weather": false}` skips the weather.

#### `POST /api/v1/admin/weather`
Collects weather only.
```jsonc
{ "status":"partial",          // success | partial | error
  "stations":5,                // how many were stored
  "failed":["ANZALI"],         // which could not be read
  "source":"open-meteo-live", "observed_at":"ISO" }
```

---

### 3.8 Detection result

#### `POST /api/v1/detect/segment`
**Purpose:** the stored detection result for one satellite image.
**Body:**
```jsonc
{ "scene_id": "<satellite image id>", "latitude": 40.4, "longitude": 50.3 }
```
All fields are optional. `latitude` and `longitude` outside `±90` / `±180` give `422`, and are not used otherwise.
The answer is the same as that of `GET /api/v1/images/{image_id}`, see 3.9. It is `404` for an image that is unknown,
or was not checked yet, or could not be checked.

---

### 3.9 Radar images

#### `GET /api/v1/images`
**Purpose:** radar images of the watched part of the sea, newest first. Use it to show how fresh the
data is. Sentinel-1 gives about three new images a day. The picture itself is not in the answer.

**Query params (all optional):**
- `status` of the download: `waiting`, `fetching`, `stored` or `failed`
- `result` of the search: `possible_slicks`, `nothing_found`, `not_reliable` or `failed`
- `from`, `to`: limits for `captured_at`, as a day (`2025-08-16`) or a time (`2025-08-16T12:00:00Z`). `from` is
  included, `to` is not. Without a zone they count as UTC.
- `limit`: default 100, max 1000

```jsonc
{
  "status": "success",
  "data_type": "radar_images",
  "count": 1,
  "images": [
    {
      "image_id": "S1A_IW_GRDH_1SDV_20250816T024319_...",
      "platform": "sentinel-1a",
      "detector_tested": true,                 // false: nobody has measured how often the detector is right on this satellite
      "captured_at": "2025-08-16T02:43:19Z",   // when the satellite took it
      "published_at": "2025-08-16T03:51:02Z",  // when it became available. For an image that was sent to us, when it came
      "stored_at": "2025-08-16T04:05:11Z",     // null until it is stored
      "status": "stored",                      // waiting | fetching | stored | failed
      "reason": null,                          // why the last attempt failed
      "sea_area_km2": 25369.9,                 // watched sea inside the image's outline
      "valid_share": 0.97,                     // 0..1, how much of that sea the image really shows. null until stored
      "checked_for_oil": true,                 // true when "check" has a result
      "check": {                               // null until the image is stored
        "state": "done",                       // waiting | checking | done | failed
        "result": "possible_slicks",           // possible_slicks | nothing_found | not_reliable | failed, null before
        "reason": null,                        // why the last try failed or has to wait
        "possible_slick_count": 2,
        "checkable_share": 0.55,               // 0..1, how much of the watched sea in the image could be judged
        "left_out": {                          // the rest of it, and why
          "shore": 0.02,                       // closer than 3 km to the shore, or right beside new dry land
          "ice": 0.0,
          "wind": 0.0,                         // under 2 or over 12 m/s
          "calm_water": 0.40,                  // so calm that everything looks dark, or a dark area too large for a slick
          "no_data": 0.03                      // the image shows nothing there
        },
        "wind_low_ms": 3.1, "wind_high_ms": 5.2,
        "weather_source": "NOAA GFS, run of 2025-08-16 00:00 UTC, hour 3",
        "detector": "dark-patch-3 with radar-net-1",   // the method, and the network if it gave a second opinion
        "checked_at": "2025-08-16T04:05:30Z"
      }
    }
  ]
}
```
The values only show the format. An image with `status` `failed` has been tried five times and is given up.

How to show the result:

| `result` | Meaning | Text for the user |
| :--- | :--- | :--- |
| `possible_slicks` | At least one dark patch that could be oil | "Possible slicks, not confirmed". Once each has a `state` other than `waiting`, show those instead |
| `nothing_found` | No dark patch, and at least half of the sea could be judged | "Nothing found", together with `checkable_share` |
| `not_reliable` | No dark patch, but more than half of the sea could not be judged | "Could not be judged", with the largest part of `left_out` |
| `failed` | The search failed three times, or the weather was missing for two days | "Not checked", with `reason` |

Thin oil, oil under 1 km², wider than 6 km, close to the shore, or in very calm water is not found. So `nothing_found`
does not mean that the sea is clean.

#### `GET /api/v1/images/{image_id}`
**Purpose:** one image and the finds in it, or `404`. It also answers for a photo (`S2...`) or a daily map (`S3-<day>`)
that a find comes from. For those, `check.left_out` has the shares under `clouds` and near the
`shore`, for a map also `no_normal` (nobody knows yet what is normal there in that month), and the wind is `null`. A map
has `checked_for_oil` `false`, because it cannot show oil.
```jsonc
{
  "status": "success",
  "image": { /* as in the list */ },
  "possible_slicks": [                         // the highest score first. null if the image was not checked
    {
      "patch_id": 17,                          // stays the same as long as the image is not checked again
      "outline": { "type": "MultiPolygon", "coordinates": [ ... ] },   // GeoJSON, longitude first
      "centre_lat": 41.81, "centre_lon": 51.08,
      "area_km2": 27.8,
      "length_km": 26.0,                       // corner to corner of the box around it
      "contrast_db": 3.5,                      // how much darker than the sea around it
      "wind_ms": 4.5,                          // wind there at that hour
      "score": 89,                             // 0..100, for sorting. It is not a chance of being oil
      "likely_type": "oil", "type_confidence": "low", "type_reasons": [ "..." ],   // see 3.10
      "network_agrees": true,                  // see 3.10
      "state": "waiting",                      // the latest answer of a person, see 3.10
      "incident_id": null                      // set when the state is oil, algae or muddy_water
    }
  ]
}
```

---

### 3.10 Finds that people judge

A find is a place in a radar image, a colour photo or a daily map that could be pollution, with its picture. `patch_id`
is its number, also in 3.9. Until a person has answered, please do not call it oil. After that, "confirmed" means that a
person judged the image. Nobody has taken a sample of the water, so please write "Confirmed on satellite images" and not
"Proven".

**The likely type.** For each find the backend compares what radar, the closest colour photo and the daily map show at
the same place within 24 hours:

| Field | Values |
| :--- | :--- |
| `source` | What found it: `radar` (a dark, smooth place), `photo` (a trained network saw algae where the water is normally clear) or `map` (far more chlorophyll or mud than is normal there in that month) |
| `likely_type` | `oil`, `algae`, `muddy_water`, or `unknown` when the sources do not agree. Algae that grow in muddy water are `algae` |
| `type_confidence` | `high`: a photo and the map show the same type. `medium`: a photo or the map shows it. `low`: only radar speaks for oil, which cannot tell it from calm water, or the map shows algae where a photo shows clean water. `null` if the type is `unknown` |
| `type_reasons` | One to five English sentences, ready to show. With algae they also give the temperature of the water |
| `network_agrees` | Only for `radar`: `true` if a trained network also takes the find for oil, `false` if not, `null` if it gave no opinion. Good for sorting, because all 6 finds that looked like oil in a test had `true`. But `false` is no all-clear: it was also `false` for three of the four pieces of the real spill of August 2025 |

A dark place on radar stays `oil` when the water there is muddy, because mud does not make the sea smooth.

The type can change during a day, because the photo and the map come hours after the radar image. It stays as it is once
a person has answered. Satellites cannot tell industrial waste water from other coloured water, so there is no such type.

A screen for reviewers needs these calls, in this order:

1. The reviewer types their key. Keep it only in the memory of the page, never in your code or in an address.
2. `GET /candidates` for the list. `GET /candidates?state=unsure` is a second list, for the other reviewer.
3. `GET /candidates/{patch_id}` and its `/image` for the find that is open. If something in `nearby` has the `state`
   `oil`, ask whether this find is another piece of that slick, and send its `incident_id`.
4. `POST /candidates/{patch_id}/review` for the answer.
5. `GET /candidates/{patch_id}/reviews` shows what was answered before, with the notes.

Until there is such a screen, reviewers use `<base>/docs`, see step 8 of [`docs/deploy-railway.md`](docs/deploy-railway.md).

#### `GET /api/v1/candidates`
**Purpose:** the finds that wait for an answer. The newest image comes first, and in it the highest score.

**Query params (all optional):**
- `state`: `waiting` (default), `oil`, `algae`, `muddy_water`, `not_oil`, `unsure` or `all`
- `from`, `to`: limits for `captured_at`, as in `/images`
- `limit`: default 100, max 1000

```jsonc
{
  "status": "success",
  "data_type": "candidates",
  "count": 1,
  "candidates": [
    {
      "patch_id": 17,
      "image_id": "S1A_IW_GRDH_1SDV_20250816T024319_...",
      "captured_at": "2025-08-16T02:43:19Z",   // when the satellite took the image
      "platform": "sentinel-1a",
      "detector_tested": true,                 // as in 3.9
      "centre_lat": 41.81, "centre_lon": 51.08,
      "area_km2": 27.8, "length_km": 26.0, "contrast_db": 3.5, "wind_ms": 4.5, "score": 89,   // as in 3.9. Only radar has contrast_db and wind_ms
      "source": "radar",                       // radar | photo | map
      "likely_type": "oil",                    // oil | algae | muddy_water | unknown
      "type_confidence": "low",                // high | medium | low, null if unknown
      "type_reasons": [ "Radar shows a dark, smooth place. Oil does that, but calm water and algae can too.",
                        "The trained network for radar images also takes it for oil." ],
      "network_agrees": true,                  // true | false, or null without a second opinion
      "state": "waiting",                      // waiting | oil | algae | muddy_water | not_oil | unsure, the latest answer
      "incident_id": null                      // set when the state is oil, algae or muddy_water
    }
  ]
}
```

#### `GET /api/v1/candidates/{patch_id}`
**Purpose:** one find with its `outline`, and others that may be pieces of the same slick.
```jsonc
{
  "status": "success",
  "candidate": { /* as in the list */ "outline": { "type": "MultiPolygon", "coordinates": [ ... ] } },
  "nearby": [ { /* as in the list */ "distance_km": 21.4 } ]   // same pass of the same satellite, within 50 km, nearest first
}
```

#### `GET /api/v1/candidates/{patch_id}/image`
**Purpose:** a PNG with the radar image, photo or map around the find on the left, and the same with its outline in red on
the right. In a map, dark blue is little and yellow is much chlorophyll or mud. Other finds are blue, places without data are dark grey, and the yellow bar is 10 km long. Use it directly in an
`<img>`. It never changes, so the browser may keep it.

#### `POST /api/v1/candidates/{patch_id}/review` (reviewer key)
**Purpose:** a person's answer. The latest one counts, whoever gives it, and every answer is kept.
**Body:**
```jsonc
{
  "answer": "oil",                       // oil | algae | muddy_water | not_oil | unsure
  "note": "Starts at a platform",        // optional, up to 1,000 characters. Only reviewers can read it
  "incident_id": "SLICK-20250816-16"     // optional, not with not_oil or unsure: this find is another piece of that incident
}
```
- `oil`, `algae` and `muddy_water` make an incident of that type, or add the find to the one in `incident_id`. If the find
  was in an incident of this type before, it goes back to that one. If another satellite saw the same place within 24 hours
  and that is an incident of this type, it joins it. If the find touches several such incidents, they become one, and the
  others are `withdrawn`. What the same satellite sees again on a later pass is a new incident. To take it out into one of its own, name
  `SLICK-<day of the image>-<patch_id>`, such as `SLICK-20250816-17`, with `ALGAE` or `MUD` for the other types.
- `not_oil` means that it is none of the three. `not_oil` and `unsure` take the find out of its incident. An incident without any piece becomes `withdrawn`.

The answer shows the find, and the incident it belongs to now:
```jsonc
{ "status": "success", "candidate": { ... }, "incident": { ... } }    // incident is null if it belongs to none
```

| Code | Meaning |
| :--- | :--- |
| `404` | There is no such find or incident. A find without an answer is replaced when its image is looked through again: load the list again |
| `409` | The incident has another type, or was seen at another time or place. `detail` says which |
| `422` | The body is not right: a wrong or misspelled field, a note that is too long, or `incident_id` with `not_oil` or `unsure` |

#### `GET /api/v1/candidates/{patch_id}/reviews` (reviewer key)
**Purpose:** every answer about a find, the latest first.
```jsonc
{
  "status": "success",
  "count": 1,
  "reviews": [ { "review_id": 5, "reviewer": "reviewer-1", "answer": "oil", "note": "Starts at a platform",
                 "incident_id": "SLICK-20250816-16", "reviewed_at": "ISO" } ]
}
```

---

### 3.11 Satellites

#### `GET /api/v1/satellites`
**Purpose:** which radar satellites the images come from, and how the detector does on each. Each Sentinel-1 satellite is a
row of its own. A satellite that is set up but has sent nothing yet is listed with 0 images.
```jsonc
{
  "status": "success",
  "count": 1,
  "satellites": [
    {
      "platform": "sentinel-1a",
      "detector_tested": true,                 // as in 3.9
      "images": 40, "images_checked": 39,      // stored, and looked through
      "last_image_at": "ISO",                  // when the newest one was taken. null without images
      "finds": { "waiting": 5, "oil": 2, "algae": 1, "muddy_water": 0, "not_oil": 11, "unsure": 1 }    // by the latest answer
    }
  ]
}
```
Two satellites can see the same slick on the same day. Those are two finds. If people call both oil, they become one
incident as long as they touch and lie within 24 hours, and two otherwise. The areas are never added up.

---

## 4. Frontend checklist / recommendations

1. **Models/Fetch strategy (SSR vs CSR):**
   - Use a typed fetch layer; map every response shape above into TS/JS interfaces to avoid
     stringly drift. This doc's JSON samples are copy-paste-able type seeds.
2. **Map layers recommended:**
   - Incident markers ← `/api/v1/incidents`. Their outlines ← `pieces[].outline` in `/incidents/{id}`
   - Asset icons ← `/api/v1/assets`
   - Possible slicks ← `possible_slicks[].outline` in `/images/{image_id}`. Draw them unlike confirmed incidents, with a
     colour for each `likely_type`, and leave out those with the `state` `not_oil`.
   - "Last satellite image" badge ← `images.last_stored.captured_at` in `/health`
   - Drift animation, regional heat overlay and weekly anomalies: hide them or show the `reason` for now
3. **Live-ish dashboards:**
   - Sea level / trends ← `/trends`, `/trends/sea-level`: show the `reason` for now
   - Timeline ← `/timeline` (interval scrubber `start_day`/`end_day`)
4. **Polling plan (no websocket):** the backend has no push API.
   - Poll `/health` or `/stats` every 30 to 60 s. Images and weather change about once an hour,
     incidents as soon as a reviewer answers.
   - A "Refresh data" button should only fetch the lists again. It must not call `/admin/refresh`.
5. **Error handling:** handle `404` with `{"detail"}`, `"not_available"` with `reason`, and empty lists.
   An empty incident list means that no confirmed slick is stored. It does not mean the sea is clean.

---

## 5. Data semantics cheat-sheet

| Field | Meaning | Typical/units |
|---|---|---|
| `priority_score` | global urgency score | 0..100 (higher=more urgent, sort desc) |
| `risk_score` (oil) | per-asset risk | 0..100 |
| `score` (possible slick) | sorts the patches of an image, not a chance of being oil | 0..100 |
| `threat_level` | TEXT | LOW/MODERATE/HIGH/CRITICAL |
| `urgency_classification` | TEXT label | free text control |
| `coordinates_*` | WGS84 (EPSG:4326) | decimal degrees |
| money fields | not available yet | `null` |

---

## 6. Quick verify script (for frontend smoke test)

Expect `200` unless another code is given.
```
GET  /
GET  /api/v1
GET  /api/v1/health
GET  /api/v1/incidents                       (+ ?status=&type=&min/max_priority=&limit=)
GET  /api/v1/incidents/{id}                  404 for an unknown incident
GET  /api/v1/incidents/{id}/forecast         404 until there is a forecast
GET  /api/v1/incidents/{id}/risk             404 until there is a forecast
GET  /api/v1/energy-impact
GET  /api/v1/oil-gas/risk?country=&category=&limit=
GET  /api/v1/stats
GET  /api/v1/images?status=&result=&from=&to=&limit=
GET  /api/v1/images/{image_id}               404 for an unknown image
GET  /api/v1/satellites
GET  /api/v1/candidates?state=&from=&to=&limit=
GET  /api/v1/candidates/{patch_id}           404 for an unknown find
GET  /api/v1/candidates/{patch_id}/image     404 for an unknown find
GET  /api/v1/candidates/{patch_id}/reviews   401 without a reviewer key, 503 if none is set
POST /api/v1/candidates/{patch_id}/review    401 without a reviewer key, 503 if none is set
POST /api/v1/images                          401 without a satellite key, 503 if none is set
GET  /api/v1/trends/sea-level
GET  /api/v1/trends
GET  /api/v1/anomalies?week=
GET  /api/v1/timeline
GET  /api/v1/weather
GET  /api/v1/forecast/trajectory/{id}        404 for now
GET  /api/v1/heatmap/grid
POST /api/v1/detect/segment   {}             404 without the id of a checked image
POST /api/v1/admin/refresh                   401 without the key, 503 if no key is set
POST /api/v1/admin/weather                   401 without the key, 503 if no key is set
```
