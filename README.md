# Khudaferin: Caspian Sea pollution backend

Backend for finding oil slicks in the Caspian Sea on satellite radar, letting a person confirm
them, forecasting where they drift and ranking what to clean up first.

**Current state (3.1.0): real images.** A worker looks for new Sentinel-1 radar images of the watched part of
the sea every 30 minutes and stores them. The backend does not look for slicks in them yet, so the incident
list is empty and paused panels answer `not_available`. The hackathon demo version is kept as the first
commit, [`7ce7362`](https://github.com/GasimovDev/Caspain/tree/7ce73623a7729f465c8324a03fce98d3d988d28d).
This repo continues the hackathon repo [Riad374-code/kazakh_backend](https://github.com/Riad374-code/kazakh_backend).

- What we are building and why: [`docs/superpowers/specs/2026-12-28-caspian-backend-design.md`](docs/superpowers/specs/2026-12-28-caspian-backend-design.md)
- How step 1 was built: [`docs/superpowers/plans/2026-12-28-clean-start.md`](docs/superpowers/plans/2026-12-28-clean-start.md)
- How step 2 was built: [`docs/superpowers/plans/2026-12-28-step-2-real-images.md`](docs/superpowers/plans/2026-12-28-step-2-real-images.md)
- How to put it online: [`docs/deploy-railway.md`](docs/deploy-railway.md)
- API contract for the frontend team: [`frontend_integ.md`](frontend_integ.md)

```
.
├── KazakhAI_ML_Gemini/   → the server that is deployed: two programs, one image
│   ├── api/              → the API (FastAPI): addresses, admin key check, shared responses
│   ├── src/              → the worker, images, watched area, storage, weather, risk, drift and priority engines
│   ├── tests/            → automatic tests
│   └── tools/            → scripts that are run by hand, such as the one that built the sea mask
├── pipeline/             → command line tool that downloads and prepares satellite data
├── docs/                 → design, build plans and hosting guide
├── Dockerfile            → image for the API and the worker
└── frontend_integ.md     → API contract
```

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
python -m src.worker --from 2025-08-16 --to 2025-08-18   # or: fetches 16 and 17 August once
```

Both create the tables they need. The worker loads the list of ports and platforms and collects weather from
Open-Meteo right away and then every `REFRESH_INTERVAL_SECONDS`. If a weather station cannot be read, nothing is
stored for it. To download images, the worker needs a free login of the
[Copernicus Data Space](https://dataspace.copernicus.eu) in `CDSE_CLIENT_ID` and `CDSE_CLIENT_SECRET`. Without
it, new images are listed as `waiting`.

- Health check: `http://localhost:8000/api/v1/health`
- Radar images: `http://localhost:8000/api/v1/images`
- All addresses: `http://localhost:8000/api/v1`
- Interactive docs: `http://localhost:8000/docs`

## Settings

| Variable | Used by | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | both | none, required | Address of the PostgreSQL database. |
| `REFRESH_INTERVAL_SECONDS` | both | `3600` | Time between weather updates. |
| `ADMIN_API_KEY` | API | not set | Key for the `/admin` addresses, in English letters and digits. While it is not set, they are closed. |
| `CORS_ORIGINS` | API | `*` | Comma-separated frontend addresses. |
| `PORT` | API | `8000` | HTTP port. Railway sets it. |
| `CDSE_CLIENT_ID`, `CDSE_CLIENT_SECRET` | worker | not set | Copernicus login (an OAuth client). |
| `BUCKET`, `ENDPOINT`, `REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY` | worker | not set | Storage bucket for the images, S3-compatible. |
| `IMAGE_DIR` | worker | not set | Folder for the images, for use on your own computer. Without it and without `BUCKET`, nothing is downloaded. |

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

- Radar images: contains modified Copernicus Sentinel data, processed by Sentinel Hub in the Copernicus Data Space
  Ecosystem.
- Sea mask: made from [ESA WorldCover 2021](https://worldcover2021.esa.int/) (CC BY 4.0). © ESA WorldCover project
  2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium.
- Weather: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
