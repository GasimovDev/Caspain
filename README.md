# Khudaferin: Caspian Sea pollution backend

Backend for finding oil, algae and muddy water in the Caspian Sea on satellite images, letting a person confirm
them, forecasting where they drift and ranking what to clean up first.

**Current state (3.6.0): it finds pollution, names its likely type, and forecasts where oil can go.** A worker looks every 30 minutes for new radar images
(Sentinel-1) and colour photos (Sentinel-2) of the watched part of the sea, and each afternoon for the map of chlorophyll, mud and
temperature of the day (Sentinel-3). It outlines places that could be polluted, and says for each whether oil, algae or muddy water
is most likely, how sure that is, and why. A person looks at the picture of each one and decides. Only that makes an incident.
For an incident of oil, the worker then calculates where it can go within 1, 2, 3 or 7 days, which shores and places it could
reach, and how critical that is from 0 to 100. The owner of another radar satellite can send images to the API, and they go the
same way. Paused panels answer `not_available`. The hackathon demo version is kept as the first commit, [`7ce7362`](https://github.com/GasimovDev/Caspain/tree/7ce73623a7729f465c8324a03fce98d3d988d28d).
This repo continues the hackathon repo [Riad374-code/kazakh_backend](https://github.com/Riad374-code/kazakh_backend).

- What we are building and why: [`docs/superpowers/specs/2026-12-28-caspian-backend-design.md`](docs/superpowers/specs/2026-12-28-caspian-backend-design.md)
- How step 1 was built: [`docs/superpowers/plans/2026-12-28-clean-start.md`](docs/superpowers/plans/2026-12-28-clean-start.md)
- How step 2 was built: [`docs/superpowers/plans/2026-12-28-step-2-real-images.md`](docs/superpowers/plans/2026-12-28-step-2-real-images.md)
- How step 3 was built, and how well the detector works: [`docs/superpowers/plans/2026-12-28-step-3-first-detector.md`](docs/superpowers/plans/2026-12-28-step-3-first-detector.md)
- How step 4 was built: [`docs/superpowers/plans/2026-12-28-step-4-human-check.md`](docs/superpowers/plans/2026-12-28-step-4-human-check.md)
- How another satellite was connected: [`docs/superpowers/plans/2026-12-29-connect-a-satellite.md`](docs/superpowers/plans/2026-12-29-connect-a-satellite.md)
- How the AI was built, and how good it is: [`docs/superpowers/plans/2026-12-29-pollution-ai.md`](docs/superpowers/plans/2026-12-29-pollution-ai.md)
- How the forecast and the criticality were built, and how good they are: [`docs/superpowers/plans/2026-12-30-forecast-and-criticality.md`](docs/superpowers/plans/2026-12-30-forecast-and-criticality.md)
- How to train the AI again: [`training/README.md`](training/README.md)
- How to connect a satellite: [`docs/connect-a-satellite.md`](docs/connect-a-satellite.md)
- How to put it online: [`docs/deploy-railway.md`](docs/deploy-railway.md)
- API contract for the frontend team: [`frontend_integ.md`](frontend_integ.md)

```
.
├── KazakhAI_ML_Gemini/   → the server that is deployed: two programs, one image
│   ├── api/              → the API (FastAPI): addresses, key checks, shared responses
│   ├── src/              → the worker, images, watched area, detector, review rules, storage, weather, forecast and criticality
│   ├── tests/            → automatic tests
│   └── tools/            → scripts that are run by hand, such as the ones that built the maps of the sea and the list of places
├── training/             → how the two networks and the maps of what is normal were made. Not part of the server
├── pipeline/             → command line tool that downloads and prepares satellite data
├── docs/                 → design, build plans, hosting guide and the guide for a satellite's owner
├── Dockerfile            → image for the API and the worker
└── frontend_integ.md     → API contract
```

## How possible slicks are found

Oil smooths the small waves, so less radar comes back and the place looks dark. The detector
([`src/detection/`](KazakhAI_ML_Gemini/src/detection)) has fixed rules and no training:

1. It averages the grain of the image and compares each point with the sea in the 12 km around it.
2. It outlines places from 1 to 300 km² and up to 6 km wide that are clearly darker, by at least 2.5 dB on average
   (a little over half of the radar signal comes back).
3. It leaves out sea where nobody can judge: closer than 3 km to the shore, right beside land that has come out of
   the water since the sea mask was made, under ice, in wind under 2 or over 12 m/s, and in large calm areas (more
   than half of the 12 km around is dark, or the sea sends back less than -26 dB, the noise of Sentinel-1. Another
   satellite can name its own limit). Places without data count too. Wind
   and ice come from NOAA's weather model for the hour of the image.
4. It gives each patch a score from 0 to 100, which sorts them. The score is not a chance of being oil.

An image without a patch is `nothing_found` if at least half of its sea could be judged, and `not_reliable` if not.
Small spills, thin oil, spills wider than 6 km, oil close to the shore or right beside a large bright area, and oil in
very calm water are not found. Calm streaks, currents and algae can look like oil. On the 8 fairest
test images there were 3.4 patches per image, and 2.6 of those did not look like oil when checked by hand. The plan of
step 3 has all the numbers. To look at a result yourself, with the settings of the worker:

```bash
python tools/draw_check.py <image id> <folder>    # in KazakhAI_ML_Gemini/, draws the outlines on the radar image
```

## How the type of pollution is named

Radar sees a smooth place, but not what makes it smooth. So the backend also looks at the colour of the water:

| Source | What it shows | How often | Method |
| :--- | :--- | :--- | :--- |
| Sentinel-1, radar | Dark, smooth places, also through clouds and at night | About three images a day | See above |
| Sentinel-2, colour photos | Algae, muddy water, clean water, ships and ice, 20 m sharp | Each place every 2 to 5 days, without clouds | A trained network, [`photo.py`](KazakhAI_ML_Gemini/src/detection/photo.py) |
| Sentinel-3, daily maps | Chlorophyll, mud and water temperature, 500 m sharp | Once a day, without clouds | Compared with what was normal there in that month in 2025 and 2026, [`colour_map.py`](KazakhAI_ML_Gemini/src/detection/colour_map.py) |

- A photo makes a find where the network sees algae in water that is normally clear. In the shallow, muddy north, plants on
  the bottom look like a bloom, so there only the daily maps report algae. The network does not report oil: in the exam on
  whole photos of the Caspian it took natural films in the glare of the sun for oil.
- A second network looks at each dark place that the rules find on radar, and says whether it takes it for oil too. That is a
  note for the reviewer. It agreed with all 6 likely finds on the counted images, but also with 24 of the other 63, and only
  with one of the four pieces of the spill of August 2025. So it changes neither the finds nor the confidence.
- A map makes a find where chlorophyll or mud is at least three times the normal value, on at least 20 km² for algae and
  50 km² for mud. The north and the river mouths are always muddy, so mud there is no find.
- For each find, [`kind.py`](KazakhAI_ML_Gemini/src/detection/kind.py) compares radar, photo and map of the same place within 24 hours. If photo
  and map show the same type, the confidence is `high`. If they do not agree, the type is `unknown`. Radar
  alone gives oil with `low` confidence, also in muddy water, because mud does not make the sea smooth.
- A bloom is on the map every day. People are asked about it once a week, or when it has grown to twice the size.
- The type is named again whenever a new image, photo or map arrives, until a person has answered.

The networks run on an ordinary processor. Each file is only used if its checksum is the one that was tested. If the
network for photos cannot be used, photos are switched off. Without the one for radar, only the note is missing.
`/api/v1/health` shows which ones are in use. What each one may do, and why, is in [`training/README.md`](training/README.md).

Satellites cannot tell industrial waste water from other coloured water, and cannot see thin oil in every light. The type
is a likely one until a person or a water sample confirms it.

## How a find becomes an incident

- The worker draws a picture of every find and stores both together. Nobody can judge a find without a picture.
- A reviewer answers with a key of their own. The latest answer counts, and every answer is kept with its name and time.
- "Oil", "algae" and "muddy water" make an incident of that type, or add a piece to one that a satellite saw on the same pass, or
  another satellite at the same place within 24 hours. The incident is built from its pieces after every answer, so a
  correction changes it, and without any piece it is `withdrawn`. Its size is that of the pass that saw most of it. What
  the same satellite sees again on a later pass is a new incident.
- Values that nobody measured, such as toxicity, are `null`.

"Confirmed" means that a person judged the image, not that the water was sampled. The rules are in
[`src/review.py`](KazakhAI_ML_Gemini/src/review.py), and [step 8 of the hosting guide](docs/deploy-railway.md#8-let-people-judge-the-finds) explains how
to set up reviewers.

## Where the oil can go

The wind and the currents move oil. The wind comes from NOAA's weather model GFS. Nobody measures the currents of the Caspian, and
no free model has them. So [`drift.py`](KazakhAI_ML_Gemini/src/forecasting/drift.py) does not draw one track. It calculates 200 runs with 100
drops of oil each:

- In each run the oil moves with 2 to 4% of the wind, turned 0 to 25 degrees to the right, plus an unknown current of
  about 0.1 m/s in a random direction. The first two are usual values for the open sea. The current was chosen after the
  spill of August 2025, and it fits the eight slicks that satellites saw twice.
- The **likely area** is where the oil still floats in 5 of 10 runs, the **possible area** in 9 of 10. After 3 days a small slick has a
  possible area of about 8,000 km². That is honest: without currents nobody can say more.
- Oil that touches the land stays there. [`coast.tif`](KazakhAI_ML_Gemini/src/forecasting) knows sea, land and **dry seabed**, which is land now but was
  water at some time since 1984. It is of summer 2026, because the sea falls every year.
- [`reach.py`](KazakhAI_ML_Gemini/src/forecasting/reach.py) counts how many runs reach each stretch of shore and each of 44 places: ports, terminals, platforms,
  water intakes and protected areas. [`places.geojson`](KazakhAI_ML_Gemini/src/forecasting/places.geojson) names the source of each one.
- The first three days are the real forecast. The view of 7 days is rough, and the API sends a warning with it.

The **criticality** goes from 0 to 100. It is the average of five numbers: the size, the distance to the coast, the hours until the
oil could be at the coast, the same for a place, and how sure the backend was that it is oil. A slick of 25 km² or more is always at
least `high`. All settings are in one file, [`settings.json`](KazakhAI_ML_Gemini/src/forecasting/settings.json), so experts can change them without touching the code.

The worker calculates again when a person changes an incident, and every 6 hours when NOAA has new wind, for three days. Algae and
muddy water get no forecast, because the rules above are for oil on the surface.

What it does not know: how thick the oil is, how it evaporates, waves, currents, and what is in the ground of the dry
seabed. Oil that landed never floats again. The open map has no outline of the Astrakhan reserve and only a part of the Hazar
reserve. Every answer has the labels `wind_only` and `not_validated`.

## Images of other satellites

The owner of a radar satellite sends each image as a GeoTIFF to `POST /api/v1/images`, with a key of their own. The API
checks it, turns it into brightness in dB on the same 40 m grid as the Sentinel-1 images, and stores only that. From
there everything is the same. The code is in [`src/images/received.py`](KazakhAI_ML_Gemini/src/images/received.py) and
[`api/sending.py`](KazakhAI_ML_Gemini/api/sending.py).

The detector was tuned and measured on Sentinel-1 only. Images and finds of any other satellite say
`"detector_tested": false`, and `/api/v1/satellites` counts the answers of people for each satellite. Camera images
cannot be used.

## Two programs

The API and the worker are separate programs, so a slow download never slows an answer. They share one
PostgreSQL database. Images are kept in a storage bucket, or in a local folder on your own computer.

## Run it locally

Needs Python 3.12 or newer and PostgreSQL 14 or newer. If you have Docker, this starts a database:

```bash
docker run -d --name caspian-db -p 5432:5432 \
  -e POSTGRES_USER=caspian -e POSTGRES_PASSWORD=local-only -e POSTGRES_DB=caspian postgres:16
```

Then, in `KazakhAI_ML_Gemini/`:

```bash
./setup.sh        # Windows: setup.bat
export DATABASE_URL=postgresql://caspian:local-only@localhost/caspian    # Windows: set DATABASE_URL=...
./run.sh          # Windows: run.bat     → the API on http://localhost:8000
```

And in a second terminal, also in `KazakhAI_ML_Gemini/`:

```bash
export DATABASE_URL=postgresql://caspian:local-only@localhost/caspian    # the same as above
export IMAGE_DIR=data/images   # where to keep the images
source .venv/bin/activate      # Windows: .venv\Scripts\activate
python -m src.worker                                     # runs until you stop it
python -m src.worker --from 2025-08-16 --to 2025-08-18   # or: fetches and checks 16 and 17 August once
```

Both create the tables they need. The worker loads the list of ports and platforms and collects weather from
Open-Meteo right away and then every `REFRESH_INTERVAL_SECONDS`. If a weather station cannot be read, nothing is
stored for it. To download images, the worker needs a free login of the
[Copernicus Data Space](https://dataspace.copernicus.eu) in `CDSE_CLIENT_ID` and `CDSE_CLIENT_SECRET`. Without
it, new images are listed as `waiting`.

- Health check: `http://localhost:8000/api/v1/health`
- Radar images: `http://localhost:8000/api/v1/images`
- Satellites: `http://localhost:8000/api/v1/satellites`
- Finds that wait for a person: `http://localhost:8000/api/v1/candidates`
- All addresses: `http://localhost:8000/api/v1`
- Interactive docs: `http://localhost:8000/docs`

## Settings

| Variable | Used by | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | both | none, required | Address of the PostgreSQL database. |
| `REFRESH_INTERVAL_SECONDS` | both | `3600` | Time between weather updates. |
| `ADMIN_API_KEY` | API | not set | Key for the `/admin` addresses, in English letters and digits. While it is not set, they are closed. |
| `REVIEWER_KEYS` | API | not set | The people who judge possible slicks, written `name:key,name:key`. A name has 1 to 30 letters, digits, `-` or `_`, and is public. A key has at least 20 English letters, digits or signs, without commas. While it is not set or has a mistake, nobody can answer, and the API's log says why. |
| `SATELLITE_KEYS` | API | not set | The satellites whose owners send images, written `name:key,name:key` by the same rules. A name may not start with `sentinel-1`, and no key may also be in `REVIEWER_KEYS`. See [`docs/connect-a-satellite.md`](docs/connect-a-satellite.md). |
| `CORS_ORIGINS` | API | `*` | Comma-separated frontend addresses. |
| `PORT` | API | `8000` | HTTP port. Railway sets it. |
| `CDSE_CLIENT_ID`, `CDSE_CLIENT_SECRET` | worker | not set | Copernicus login (an OAuth client). |
| `SENTINEL_1` | worker | `on` | `off` stops the search and the downloads of Sentinel-1 images, and only radar images of other satellites are looked through. |
| `PHOTOS` | worker | `on` | `off` stops the colour photos. They are free and need no login. |
| `MAPS` | worker | `on` | `off` stops the daily maps. They need the Copernicus login, and without it they are off. |
| `BUCKET`, `ENDPOINT`, `REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY` | both | not set | Storage bucket for the images, S3-compatible. The API needs it only to take in images of other satellites. |
| `IMAGE_DIR` | both | not set | Folder for the images, for use on your own computer. Give both programs the same one. Without it and without `BUCKET`, no image is downloaded or taken in. |

Never put keys or passwords in the repo.

## Tests

```bash
cd KazakhAI_ML_Gemini
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql://caspian:local-only@localhost/caspian
python -m pytest -q

cd ../pipeline/marine_dataset
uv sync --all-extras && uv run pytest
```

Each test makes its own schema in that database and removes it afterwards. No test needs the internet.

## Put it online

Follow [`docs/deploy-railway.md`](docs/deploy-railway.md).

## Data credits

- Radar images, colour photos and daily maps: contain modified Copernicus Sentinel data. Radar images and maps are processed by
  Sentinel Hub in the Copernicus Data Space Ecosystem. The photos come from
  [Google's public archive of Sentinel-2](https://cloud.google.com/storage/docs/public-datasets/sentinel-2).
- Images that the networks learned from: see [`training/README.md`](training/README.md).
- Sea mask: made from [ESA WorldCover 2021](https://worldcover2021.esa.int/) (CC BY 4.0). © ESA WorldCover project
  2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium.
- Wind and ice at the hour of an image: [NOAA's Global Forecast System](https://registry.opendata.aws/noaa-gfs-bdp-pds),
  open to the public.
- Weather: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
