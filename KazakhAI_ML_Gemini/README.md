# Khudaferin API server

The FastAPI server that the frontend talks to. Setup, settings, tests and deployment are described in
the [main README](../README.md). The full API contract is in [`frontend_integ.md`](../frontend_integ.md).

| Part | What it does | State |
| :--- | :--- | :--- |
| `api/app.py` | All addresses | In use |
| `api/auth.py` | Checks the admin key | In use |
| `api/responses.py` | The `not_available` answer | In use |
| `src/storage/db.py` | SQLite storage. Deletes demo rows each time it opens | In use |
| `src/pipeline/bootstrap.py`, `scheduler.py` | Refresh on start and on a timer | In use |
| `src/ingestion/weather_ingest.py` | Current weather at six coastal points | In use |
| `src/infrastructure/assets.py` | Ports, platforms, pipelines, refineries | In use, names and positions not yet checked |
| `src/pipeline/oil_gas_risk.py` | Risk to each asset that a drift forecast reaches | Waits for confirmed slicks and forecasts |
| `src/forecasting/` | Drift engine and sea outline | Not connected. Its wind and currents are formulas, so it needs repair first |
| `src/pipeline/priority_engine.py` | Cleanup priority | Not connected. It still expects inputs nobody measures |

Run one refresh without starting the server:

```bash
python -m src.pipeline.scheduler --run-once
```
