# Khudaferin server

The API that the frontend talks to, and the worker that fetches satellite images and weather. Setup, settings, tests and deployment are described in
the [main README](../README.md). The full API contract is in [`frontend_integ.md`](../frontend_integ.md).

| Part | What it does | State |
| :--- | :--- | :--- |
| `api/app.py` | All addresses | In use |
| `api/auth.py` | Checks the admin key and the keys of reviewers and satellites | In use |
| `api/sending.py` | Takes in an image from the owner of another satellite | In use |
| `api/responses.py` | The `not_available` answer | In use |
| `src/worker.py` | The worker: searches, downloads, looks for possible slicks, collects weather, recomputes risk | In use |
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
| `src/pipeline/bootstrap.py` | Loads the assets and recomputes risk | In use |
| `src/ingestion/weather_ingest.py` | Current weather at six coastal points | In use |
| `src/infrastructure/assets.py` | Ports, platforms, pipelines, refineries | In use, names and positions not yet checked |
| `src/pipeline/oil_gas_risk.py` | Risk to each asset that a drift forecast reaches | Waits for forecasts |
| `src/forecasting/` | Drift engine and sea outline | Not connected. Its wind and currents are formulas, so it needs repair first |
| `src/pipeline/priority_engine.py` | Cleanup priority | Not connected. It still expects inputs nobody measures |

To change a table, add a numbered `.sql` file to `src/storage/migrations/`. Both programs apply new files when
they start. Never edit a file that has already been deployed.
