# Build plan, step 2: real images

Dec 28, 2026

After this step the backend finds, downloads and stores every new Sentinel-1 radar image over our area by itself, and `GET /images` lists them with their real IDs and times. It does not look for oil yet. That is step 3. This plan carries out step 2 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md).

## What you will be able to see

- A list of real radar images that grows by itself, about 100 a month.
- For each image: its Copernicus ID, when it was taken, and whether it is waiting, stored or failed, with the reason.
- The radar images of 16 and 17 August 2025 from the Kuryk to Baku route, ready for the first detector in step 3.

## What I need from you

- [ ] Look at the outline (`KazakhAI_ML_Gemini/src/area/watch_area.geojson`) and tell me if the area is right.
- [ ] Make a free [Copernicus Data Space](https://dataspace.copernicus.eu/) account. I will send the steps for connecting it once you approve this plan. Everything after task 1 can only be proven with it.
- [ ] Before the new version goes live: a PostgreSQL database, a storage bucket and a second service in your hosting. Railway offers all three, and the guide from task 7 will list each click.

## The area we watch

The dark area is about 113,000 km² of sea. It covers the Kazakh waters and a strip 40 km either side of the ferry route from Kuryk to Baku. The straight edges are my simplification and not a legal border.

**A limit to know about:** the last 1 km before the coast is left out, because the shoreline moves and land looks like oil on radar. Harbours are therefore not watched.

## What it costs and how fast it is

I counted every radar image of our area from the last two months in the Copernicus catalogue.

| Question | Answer |
| --- | --- |
| Images over our area | 95 to 100 a month, from Sentinel-1C and 1D |
| How often one place is seen | About 10 times a month, and at least 4. A spill can go unseen for days |
| Time from capture to catalogue | Usually 2.6 hours (the median of 42 images), 5 hours at most, measured on the Kuryk to Baku part |
| Free Copernicus quota used | About 5,500 of [10,000 units a month](https://documentation.dataspace.copernicus.eu/Quotas.html), by their [price formula](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Overview/ProcessingUnit.html) |
| Storage | At most 4.4 GB a month. A Railway bucket costs [$0.015 per GB a month](https://docs.railway.com/storage-buckets), so about $0.80 a month after a year |

Railway also charges for the database and the second service by use. I have no reliable figure for that yet.

## The two open risks

1. **Sentinel-1D in the ready-calibrated service.** About two thirds of our images come from this new satellite. Its files are in the catalogue, but I found no page that confirms the calibrated service delivers them. Task 1 checks this first. If the answer is no, I stop and bring you a second way: download the original files and calibrate them ourselves.
2. **Sea currents.** Task 1 also checks whether the Copernicus ocean model has values inside the Caspian. This does not block step 2. It decides what the drift forecast in step 5 can use.

## Choices I made

Change any of them before we start.

| Choice | Why |
| --- | --- |
| A separate worker program does the downloading, weather and risk refresh. The API only reads | A slow download can never slow down the API |
| Images go to a storage bucket and not into the database | They are large, and two services cannot share one Railway volume |
| The old SQLite file is not moved over | It holds only weather readings. The new database starts empty |
| Every image is kept | They are cheap, and step 6 needs them for training |
| The worker stops downloading at 9,000 units in a month and says so | It never runs into the limit silently |
| The list starts with the last 48 hours | Older images are fetched only on request, as for August 2025 |

## Rules for every task

- No invented value is ever stored or returned. A failed download is shown as failed, with the reason.
- Every address in frontend\_integ.md keeps its path and its field names.
- Keys come only from settings. They never appear in the code, the logs or an error message.
- New server packages: psycopg, numpy, rasterio, requests and boto3. Nothing else.
- Tests never call an outside service. The real services are used only in task 1 and in the real run at the end.
- Work happens on the branch `real-images`, one commit per task, with a pull request at the end.
- For agentic workers: use superpowers:executing-plans or superpowers:subagent-driven-development, task by task.

### What is most likely to go wrong

Each of these has a test in the task named beside it.

1. The worker is stopped in the middle of a download. The image must not stay stuck (task 6).
2. Copernicus is down for a day. Nothing may be missed when it comes back (tasks 4 and 6).
3. The service answers with pixels from a neighbouring image. They must not be stored under the wrong ID (task 5).
4. The monthly quota runs out. Images wait and the API says why (task 5).
5. The database is unreachable when the server starts. It must stop with a clear message (task 2).

## How the parts fit together

Paths are inside `KazakhAI_ML_Gemini` unless they start with `docs` or `pipeline`.

| File | What it does |
| --- | --- |
| `tools/try_copernicus.py` | One-time check of the real services (task 1) |
| `src/storage/db.py`, `src/storage/migrations/001_start.sql` | PostgreSQL storage. Replaces the SQLite code |
| `src/area/watch_area.geojson`, `sea_mask.tif`, `area.py`, `tools/build_sea_mask.py` | The watched area and which pixels are sea |
| `src/images/catalogue.py` | Asks the Copernicus catalogue for images |
| `src/images/radar.py` | Downloads the calibrated pixels of one image |
| `src/images/files.py` | Saves files to the bucket, or to a folder on a developer’s computer |
| `src/worker.py` | The loop that runs everything. Replaces `src/pipeline/scheduler.py` |
| `api/app.py` | New `/images` addresses. No background thread any more |

**An image row** has: `image_id` (the Copernicus product name), `platform`, `captured_at`, `capture_ended_at`, `published_at`, `orbit_direction`, `relative_orbit`, `footprint`, `sea_area_km2`, `status`, `attempts`, `next_try_at`, `last_error`, `file_key`, `file_sha256`, `file_bytes`, `units_spent`, `found_at`, `started_at`, `stored_at`.

**The status** is one of `waiting`, `fetching`, `stored` or `failed`. Step 3 adds the results of the oil check.

## Task 1: try the real services

This is first because its result can change the rest of the plan. The script prints a table and stores nothing.

- [ ] Write `tools/try_copernicus.py`. It gets a token from `identity.dataspace.copernicus.eu` with `CDSE_CLIENT_ID` and `CDSE_CLIENT_SECRET`, and calls `https://sh.dataspace.copernicus.eu/process/v1`.
- [ ] Ask for one 10 by 10 km box of open sea from three images: the newest Sentinel-1C, the newest Sentinel-1D, and Sentinel-1A of 16 August 2025, 02:43 UTC. Settings: `IW`, `DV`, `HIGH`, `SIGMA0_ELLIPSOID`, orthorectified, 40 m, bands VV, VH and dataMask.
- [ ] For each, print the share of valid pixels, the median VV and VH in decibels, the source product ID and the `x-processingunits-spent` header. **Expected:** more than 90% valid, VV between -30 and 0 dB, the ID equal to the catalogue’s, about 0.3 units.
- [ ] Ask the Copernicus Marine map service for the `uo` current at 51.0°E, 42.5°N and at one point in the Black Sea. **Expected:** a number for the Black Sea. The Caspian answer, number or empty, goes into the design document.
- [ ] If any satellite gives no pixels, stop and ask. Otherwise commit: “Check the Copernicus services”.

## Task 2: PostgreSQL storage

**Produces:** `Database(url: str)` in `src/storage/db.py` with a connection pool, `transaction()` as a context manager, `migrate() -> list[str]` returning the files it applied, and the same read methods the API uses today. `open_database() -> Database` reads `DATABASE_URL`.

The tables are `incidents`, `forecasts`, `risk_scores`, `infrastructure`, `weather_history`, `images` and `worker_status`. The tables of the paused panels and the demo clean-up code go away, because the demo release cannot write to this database.

- [ ] Change `tests/conftest.py` so that every test gets its own empty schema in the database named by `TEST_DATABASE_URL`. Delete `tests/test_purge.py`.
- [ ] Write `tests/test_storage.py` and see it fail:
  - `test_migrate_twice_changes_nothing`: the second `migrate()` returns `[]`.
  - `test_reading_does_not_wait_for_a_writer`: with an open `transaction()` that inserted a weather row, `stats()` returns in under 1 second and does not count the row.
  - `test_failed_transaction_leaves_nothing`: an exception inside `transaction()` leaves the row count unchanged.
  - `test_missing_setting_stops_the_server`: without `DATABASE_URL`, start-up raises “DATABASE\_URL is not set.”
  - `test_unreachable_database_stops_the_server`: start-up fails within 15 seconds, and the message does not contain the password.
- [ ] Write the migration and the new `db.py`. Use psycopg 3 with plain SQL.
- [ ] Run all tests. **Expected:** the route, honesty, weather, risk, admin and guide tests pass with no change to their assertions.
- [ ] Commit: “Store data in PostgreSQL”.

## Task 3: the watched area

**Produces:** in `src/area/area.py`, `watched_area() -> dict` (GeoJSON, longitude and latitude), `sea_part(footprint: dict) -> Extent | None` with `bounds` in EPSG:32639 snapped to the 40 m grid and `area_km2`, and `sea_mask(bounds) -> numpy.ndarray` of booleans.

The mask comes from [ESA WorldCover 2021](https://worldcover2021.esa.int/download), class 80 (water), licence CC BY 4.0. I tried it already: the file is about 100 kB and the places below come out right.

- [ ] Write `tests/test_area.py` and see it fail:
  - Sea: 51.03°E 43.60°N (10 km off Aktau), 50.90°E 41.90°N (the ferry route), 51.90°E 46.35°N (Kashagan).
  - Not sea: 51.21°E 43.60°N (Aktau port), 49.87°E 40.40°N (Baku), 51.80°E 45.00°N (Buzachi).
  - Total area between 110,000 and 125,000 km².
  - `sea_part` is `None` for a footprint in the Black Sea and for one that covers less than 25 km² of the area.
- [ ] Write `tools/build_sea_mask.py`: join the six WorldCover tiles on the 40 m grid, keep the one connected water body that contains 51.05°E 42.50°N, remove 1 km along the shore, cut to the watched area. Commit its result with the credit line for ESA.
- [ ] Run the tests, then commit: “Add the watched area and sea mask”.

## Task 4: find new images

**Produces:** `find_images(start: datetime, end: datetime, session=None) -> list[CatalogueImage]` in `src/images/catalogue.py`, and `Database.add_images(images) -> int` returning how many were new.

The code follows the tested connector in `pipeline/marine_dataset`, which is not part of the deployed server.

- [ ] Save two real catalogue answers as test files, one with a second page.
- [ ] Write `tests/test_catalogue.py` and see it fail:
  - Both pages are read, and a next link to another host raises `CatalogueError`.
  - Images outside the watched area and modes other than `IW` are left out.
  - The same image found twice is stored once, and `add_images` returns 0 the second time.
  - A 503 answer is tried 3 times, then raises `CatalogueError`.
  - `test_nothing_is_missed_after_a_break`: `search_window(last_success, now)` starts 3 days before the last success, so images published late are still found. With no last success it starts 48 hours back.
- [ ] Write the code. Add `sentinel-1d` to the satellite list in `pipeline/marine_dataset/src/marine_dataset/sources/sentinel1.py`, with one test there.
- [ ] Commit: “Find new radar images”.

## Task 5: fetch and store one image

**Produces:** `fetch_image(image, target: Path, session=None) -> FetchResult` in `src/images/radar.py` with `units_spent` and `valid_share`, and in `src/images/files.py` `save(path, key) -> SavedFile` with `key`, `sha256` and `bytes`, and `open_file(key)`.

**The file:** one compressed GeoTIFF per image, EPSG:32639, 40 m, two 16-bit bands, VV and VH. A pixel holds `round((dB + 60) * 500)`, and 0 means no data. Land, the coastal strip and everything outside the area are 0. The key is `radar/<year>/<month>/<image_id>.tif`.

- [ ] Write `tests/test_radar.py` against a fake service that returns known numbers, and see it fail:
  - An image larger than 2,500 pixels is asked for in several pieces, and the joined file has no gap and no doubled row.
  - A known value survives: -20 dB reads back as -20 dB within 0.01.
  - Land and coast pixels are 0, checked with the real mask near Aktau.
  - `test_wrong_source_is_refused`: pieces whose source product ID is not this image raise `RadarError`, and no file is saved.
  - An answer with less than 1% valid pixels raises `RadarError` “no radar data returned”.
  - A 401 answer gets one new token. A 429 answer waits as long as `Retry-After` says.
  - The client secret and the token never appear in an error or a log line.
- [ ] Write `tests/test_files.py`: the checksum matches the saved bytes, saving the same key again with the same bytes is fine, and with other bytes it raises.
- [ ] Write `Database.units_this_month()` and its test: at 9,000 units or more no download starts, the image stays `waiting`, and `last_error` is “Monthly Copernicus quota reached.”
- [ ] Write the code, then commit: “Fetch and store radar images”.

## Task 6: the worker

**Produces:** `python -m src.worker` runs forever. `python -m src.worker --from 2025-08-16 --to 2025-08-18` fetches a past period once and ends.

Every 30 minutes it looks for new images. Then it fetches everything that is `waiting`, oldest first. Every 60 minutes it also collects the weather and recomputes risk, which the API does today.

- [ ] Write `tests/test_worker.py` with a fake clock, a fake catalogue and a fake radar service, and see it fail:
  - `test_new_image_ends_up_stored`: from the catalogue to a stored file with its checksum and time.
  - `test_failed_image_is_tried_again`: after 10 minutes, 1 hour, 6 hours and 24 hours. After the fifth failure it is `failed` and keeps its reason.
  - `test_stopped_download_is_picked_up_again`: an image that has been `fetching` for over an hour goes back to `waiting`.
  - `test_two_workers_never_take_the_same_image`: uses `FOR UPDATE SKIP LOCKED`.
  - `test_catalogue_down_does_not_stop_downloads`: waiting images are still fetched, and the error is recorded.
  - `test_worker_reports_that_it_is_alive`: `worker_status` has the time of the last loop, the last successful search and the last error.
  - A stop signal ends the loop within 5 seconds.
- [ ] Write the worker, remove the scheduler and the start-up refresh from the API, and keep `/admin/refresh` and `/admin/weather` working as they do now.
- [ ] Commit: “Run the image worker”.

## Task 7: addresses, guides and deployment

**Produces:** version 3.1.0 with these answers.

| Address | Answer |
| --- | --- |
| `GET /images?status=&from=&to=&limit=` | `status`, `data_type` “radar\_images”, `count`, and `images`, newest first |
| `GET /images/{image_id}` | One image, or 404 |
| `GET /health` | As today, plus `images`: last image stored, how many wait, how many failed, units used this month, last error. `background_scheduler.status` is “active” only if the worker reported in the last 15 minutes |
| `GET /stats` | As today, plus `radar_images` |

One image in the list has `image_id`, `platform`, `captured_at`, `published_at`, `stored_at`, `status`, `reason`, `sea_area_km2` and `checked_for_oil`, which is `false` until step 3.

- [ ] Write `tests/test_images_api.py` and see it fail: filters, the limit, 404, a stored and a failed image with its reason, an old worker report shown as “stopped”, and no file key or setting in any answer.
- [ ] Write the code. Update `frontend_integ.md` with a “What changed in 3.1.0” section, both README files, `Dockerfile` and `railway.toml`.
- [ ] Write `docs/deploy-railway.md`: each click for the database, the bucket, the API service and the worker service, with the name of every setting and no values.
- [ ] Build the Docker image. Start the API and the worker from it against a real PostgreSQL. **Expected:** `/api/v1/health` shows the worker as “active”.
- [ ] Commit: “List radar images in the API”.

## The real run

This is the proof that step 2 works, done with your Copernicus login before the pull request.

- [ ] Run the worker for the last 48 hours. **Expected:** every image the catalogue lists for the area is `stored`, or `failed` with a reason that I explain.
- [ ] Fetch 16 to 18 August 2025. **Expected:** the images of 02:43 UTC and 14:29 UTC are stored.
- [ ] Look at both as pictures and send them to you. I expect a dark patch on the route, but I have not seen these pictures yet.
- [ ] Compare the units spent with the 5,500 a month estimated above.
- [ ] One independent review of the whole branch, one round of fixes, then the pull request.
