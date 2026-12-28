# Khudaferin: Caspian Sea pollution backend

Backend for finding oil slicks in the Caspian Sea on satellite radar, letting a person confirm
them, forecasting where they drift and ranking what to clean up first.

**Current state (3.0.0): clean start.** The hackathon demo data has been removed. The API runs and
stores real weather, but it does not detect slicks yet, so the incident list is empty and paused
panels answer `not_available`. The demo version is kept as the first
commit, [`7ce7362`](https://github.com/GasimovDev/Caspain/tree/7ce73623a7729f465c8324a03fce98d3d988d28d).
This repo continues the hackathon repo [Riad374-code/kazakh_backend](https://github.com/Riad374-code/kazakh_backend).

- What we are building and why: [`docs/superpowers/specs/2026-12-28-caspian-backend-design.md`](docs/superpowers/specs/2026-12-28-caspian-backend-design.md)
- How step 1 was built: [`docs/superpowers/plans/2026-12-28-clean-start.md`](docs/superpowers/plans/2026-12-28-clean-start.md)
- API contract for the frontend team: [`frontend_integ.md`](frontend_integ.md)

```
.
├── KazakhAI_ML_Gemini/   → the API server (FastAPI) that is deployed
│   ├── api/              → addresses, admin key check, shared responses
│   ├── src/              → storage, weather, scheduler, risk, drift and priority engines
│   └── tests/            → automatic tests
├── pipeline/             → command line tool that downloads and prepares satellite data
├── docs/                 → design and build plans
├── Dockerfile, railway.toml → deployment
└── frontend_integ.md     → API contract
```

## Run it locally

Needs Python 3.11 or newer.

```bash
cd KazakhAI_ML_Gemini
./setup.sh        # Windows: setup.bat
./run.sh          # Windows: run.bat     → http://localhost:8000
```

On start the server opens its SQLite database, deletes any demo rows in it, loads the list of ports and
platforms, and starts a background scheduler. If the demo rows cannot be deleted, it does not start. The scheduler collects weather from
Open-Meteo right away and then every `REFRESH_INTERVAL_SECONDS`. If a weather station cannot be read,
nothing is stored for it.

- Health check: `http://localhost:8000/api/v1/health`
- All addresses: `http://localhost:8000/api/v1`
- Interactive docs: `http://localhost:8000/docs`

## Settings

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `ADMIN_API_KEY` | not set | Key for the `/admin` addresses, in English letters and digits. While it is not set, they are closed. |
| `DATABASE_PATH` | `data/kazakh_ai.db` | Path of the SQLite file. |
| `DATA_DIR` | `data/` | Folder for the SQLite file, used when `DATABASE_PATH` is not set. |
| `REFRESH_INTERVAL_SECONDS` | `3600` | Time between background refreshes. |
| `CORS_ORIGINS` | `*` | Comma-separated frontend addresses. |
| `PORT` | `8000` | HTTP port. Railway sets it. |

## Tests

```bash
cd KazakhAI_ML_Gemini
pip install -r requirements-dev.txt
python -m pytest -q

cd ../pipeline/marine_dataset
uv sync --all-extras && uv run pytest
```

## Deploy to Railway

Connect this repo to Railway. It finds the root `Dockerfile` and `railway.toml` by itself.

- Set `ADMIN_API_KEY` in the Railway settings, never in the repo.
- Set `CORS_ORIGINS` to the frontend's address.
- To keep data between deployments, add a volume and set `DATABASE_PATH=/data/kazakh_ai.db`.
