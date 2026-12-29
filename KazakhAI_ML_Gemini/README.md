# Khudaferin server

The API that the frontend talks to, and the worker that fetches satellite images and weather. Setup, settings, tests and deployment are described in
the [main README](../README.md). The full API contract is in [`frontend_integ.md`](../frontend_integ.md).

| Part | What it does | State |
| :--- | :--- | :--- |
| `api/app.py` | All addresses | In use |
| `api/auth.py` | Checks the admin key and the keys of reviewers and satellites | In use |
| `api/sending.py` | Takes in an image from the owner of another satellite | In use |
| `api/responses.py` | The `not_available` answer | In use |
| `src/worker.py` | The worker: searches, downloads, looks for possible slicks, collects weather, makes the forecasts | In use |
| `src/area/` | The watched area and the sea mask on a 40 m grid | In use |
| `src/images/catalogue.py` | Finds new Sentinel-1 images of the area | In use |
| `src/images/radar.py` | Downloads an image as calibrated VV and VH in decibels | In use |
| `src/images/received.py` | Puts an image of any radar satellite on our grid, or says why not | In use |
| `src/images/files.py` | Keeps image files in a bucket or a folder | In use |
| `src/detection/check.py` | Looks for possible slicks in one stored image | In use |
| `src/detection/detector.py` | The rules that outline dark patches | In use, version `dark-patch-3` |
| `src/detection/picture.py` | Draws the picture of a find for the reviewer | In use |
| `src/review.py` | The rules of an answer, and the incidents that follow from it | In use |
| `src/detection/conditions.py` | Wind and ice at the hour of an image, from NOAA | In use |
| `src/storage/` | PostgreSQL storage and its table changes (`migrations/`) | In use |
| `src/pipeline/bootstrap.py` | Brings the list of assets in the database up to date | In use |
| `src/ingestion/weather_ingest.py` | Current weather at six coastal points | In use |
| `src/infrastructure/assets.py` | Ports, terminals, platforms and water intakes, from `places.geojson` | In use |
| `src/forecasting/run.py` | Makes the forecast of one incident and stores it | In use |
| `src/forecasting/wind.py`, `coast.py` | The wind of the coming days, and the map of sea, land and dry seabed | In use |
| `src/forecasting/drift.py` | Moves the oil, and outlines the likely and the possible area | In use |
| `src/forecasting/reach.py` | Which shores and places the oil could reach, and when | In use |
| `src/forecasting/criticality.py` | The criticality from 0 to 100 | In use |
| `src/forecasting/settings.json` | Every number of the forecast and the criticality | In use |

To change a table, add a numbered `.sql` file to `src/storage/migrations/`. Both programs apply new files when
they start. Never edit a file that has already been deployed.
