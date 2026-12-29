"""
FastAPI "Logic API" server for the Khudaferin Caspian Sea backend.

Every answer comes from stored data. When there is none, the API says so with an
empty list, a null, the status "not_available" or a 404. It never fills gaps.
"""

import os
import sys
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException, Path as InPath, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

# Add parent directories to Python path for internal model imports
current_dir = Path(__file__).resolve().parent
project_root = current_dir.parent
for p in (str(project_root), str(project_root / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

from api import sending  # noqa: E402
from api.auth import (require_admin_key, require_reviewer, require_satellite, reviewing_problem,  # noqa: E402
                      satellites_with_a_key, sending_problem)
from api.responses import not_available  # noqa: E402
from src.detection.colour_map import DETECTOR as MAP_DETECTOR  # noqa: E402
from src.detection.check import method  # noqa: E402
from src.detection.detector import was_tested_on  # noqa: E402
from src.forecasting.settings import SETTINGS  # noqa: E402
from src.infrastructure.assets import haversine_km  # noqa: E402
from src.review import ReviewError, no_such_find, review  # noqa: E402
from src.storage.db import ANSWERS, open_database  # noqa: E402
from src.worker import MONTHLY_UNITS, REFRESH_EVERY  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s: [%(name)s] %(message)s")
logger = logging.getLogger("LogicAPI_Server")

# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------
_db = None
_db_lock = threading.Lock()

def _get_db():
    global _db
    with _db_lock:
        if _db is None:
            _db = open_database()
        return _db


def _run_refresh() -> Dict[str, Any]:
    """Brings the list of assets up to date."""
    from src.pipeline.bootstrap import run_full_refresh
    return run_full_refresh(_get_db())


def _run_refresh_with_weather() -> Dict[str, Any]:
    """Refresh and weather collection, as the worker does it every hour."""
    from src.ingestion.weather_ingest import ingest_weather
    result = _run_refresh()
    try:
        weather = ingest_weather(_get_db())
        result["weather"] = weather
    except Exception as exc:  # never let weather failure break the refresh cycle
        logger.warning(f"Weather ingestion skipped ({exc}).")
        result["weather"] = {"status": "error", "message": str(exc)}
    return result


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Without its database the server must not start.
    db = _get_db()
    if problem := reviewing_problem():
        logger.warning(f"Nobody can judge possible slicks on this server. {problem}")
    if os.environ.get("SATELLITE_KEYS", "").strip() and (problem := sending_problem()):
        logger.warning(f"No other satellite can send images to this server. {problem}")
    logger.info("Logic API ready.")
    yield
    db.close()


# The worker reports every minute, and after each download.
WORKER_SILENT_AFTER = timedelta(minutes=15)
# Other finds this close, from the same pass, may be pieces of the same slick.
NEARBY_KM = 50.0


def _utc(moment: Optional[datetime]) -> Optional[datetime]:
    """A time without a zone counts as UTC."""
    return moment.replace(tzinfo=timezone.utc) if moment and moment.tzinfo is None else moment


def _detector_tested(row: Dict[str, Any]) -> bool:
    """Only radar images come from satellites that we do not know."""
    return row["source"] != "radar" or was_tested_on(row["platform"])


def _image_answer(row: Dict[str, Any]) -> Dict[str, Any]:
    """What the API tells about one radar image."""
    return {
        "image_id": row["image_id"],
        "platform": row["platform"],
        "detector_tested": _detector_tested(row),
        "captured_at": row["captured_at"],
        "published_at": row["published_at"],
        "stored_at": row["stored_at"],
        "status": row["status"],
        "reason": row["last_error"],
        "sea_area_km2": row["sea_area_km2"],
        "valid_share": row["valid_share"],
        "checked_for_oil": row["check_state"] == "done" and row["source"] != "map",
        "check": _check_answer(row),
    }


def _check_answer(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the search for possible slicks found out about an image. None before it is stored."""
    if row["check_state"] is None:
        return None
    return {
        "state": row["check_state"],
        "result": "failed" if row["check_state"] == "failed" else row["result"],
        "reason": row["check_error"],
        **{key: row[key] for key in ("possible_slick_count", "checkable_share", "left_out", "wind_low_ms",
                                     "wind_high_ms", "weather_source", "detector", "checked_at")},
    }


def _find_answer(row: Dict[str, Any]) -> Dict[str, Any]:
    """What the API tells about one find."""
    return {**row, "detector_tested": _detector_tested(row)}


def _image_with_slicks(row: Dict[str, Any]) -> Dict[str, Any]:
    """One image and the patches that could be oil. They are None if it was not checked."""
    checked = row["check_state"] == "done"
    return {
        "status": "success",
        "image": _image_answer(row),
        "possible_slicks": [{key: value for key, value in patch.items() if key != "image_id"}
                            for patch in _get_db().patches_of(row["image_id"])] if checked else None,
    }


def _images_summary(worker: Dict[str, Any]) -> Dict[str, Any]:
    db, now = _get_db(), datetime.now(timezone.utc)
    last = db.last_stored_image()
    counts = db.count_images()
    return {
        "sentinel_1": "on" if worker["sentinel_1"] else "off",
        "last_stored": last and {key: last[key] for key in ("image_id", "captured_at", "stored_at")},
        "waiting": counts.get("waiting", 0) + counts.get("fetching", 0),
        "failed": counts.get("failed", 0),
        "units_this_month": round(db.units_this_month(now), 1),
        "units_limit": MONTHLY_UNITS,
        "last_search_at": worker["last_search_at"],
        "last_error": worker["last_error"] and {"message": worker["last_error"], "at": worker["last_error_at"]},
    }


def _source_summary(source: str, on: bool) -> Dict[str, Any]:
    """Whether the worker looks for photos or maps, and how fresh the newest one is."""
    db = _get_db()
    last, counts = db.last_stored_image(source), db.count_images(source=source)
    return {"status": "on" if on else "off", "last_captured_at": last and last["captured_at"],
            "waiting": counts.get("waiting", 0) + counts.get("fetching", 0), "failed": counts.get("failed", 0)}


def _worker_is_alive(last_loop_at: Optional[datetime]) -> bool:
    return last_loop_at is not None and datetime.now(timezone.utc) - last_loop_at < WORKER_SILENT_AFTER


API_VERSION = "3.6.0"

# Initialize core FastAPI server app
app = FastAPI(
    title="Khudaferin - Caspian Sea Pollution Logic API",
    description="Backend for finding, confirming and tracking oil slicks in the Caspian Sea. "
                "Panels without measured data answer with the status \"not_available\".",
    version=API_VERSION,
    lifespan=lifespan,
)

# CORS: allow origins from env (comma-separated), default to wide-open for demo.
# allow_credentials=False is required when origins is "*" (per CORS spec).
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or ["*"],
    allow_credentials=("*" not in _cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)

# --------------------------------------------------------------------------
# Typed request bodies (expose clean schemas to the frontend via /docs)
# --------------------------------------------------------------------------
class SegmentRequest(BaseModel):
    """Names the satellite image whose stored result is wanted."""

    scene_id: str = Field(default="LIVE_SAR_OBSERVATION_CASPIAN", description="Satellite image identifier.")
    latitude: float = Field(default=40.35, ge=-90.0, le=90.0, description="WGS84 latitude of observation.")
    longitude: float = Field(default=50.45, ge=-180.0, le=180.0, description="WGS84 longitude of observation.")


class ReviewRequest(BaseModel):
    """What a person says about one find."""

    model_config = ConfigDict(
        extra="forbid",  # a misspelled name must not be passed over in silence
        json_schema_extra={"examples": [{"answer": "unsure", "note": "What you saw"}]})

    answer: Literal["oil", "algae", "muddy_water", "not_oil", "unsure"] = Field(
        description="Your judgement. It counts until somebody gives a new one. \"not_oil\" also says that it is neither algae "
                    "nor muddy water.")
    note: Optional[str] = Field(default=None, description="What you saw, up to 1,000 characters. Only reviewers can read it.")
    incident_id: Optional[str] = Field(
        default=None, description="Only with \"oil\", \"algae\" or \"muddy_water\": the incident that this find is another piece of. "
                                  "Without it the find goes back to the incident it was in last. If it was in none, it joins "
                                  "what another satellite saw at the same place on the same day, or gets a new one. To take it "
                                  "out into one of its own, write SLICK-<day of the image>-<patch_id>, such as "
                                  "SLICK-20261228-17, with ALGAE or MUD instead of SLICK for the other two types.")


class RefreshRequest(BaseModel):
    """Optional body for the admin refresh trigger."""

    recompute_weather: bool = Field(default=True, description="Whether to collect live weather during refresh.")


@app.get("/", summary="Root API Health Checkpoint")
@app.get("/api/v1/health", summary="Detailed Diagnostic & Readiness Evaluation")
def check_health() -> Dict[str, Any]:
    """Reports whether the server is up and which parts have real data."""
    db = _get_db()
    worker = db.worker_status()
    return {
        "server_status": "ONLINE",
        "project": "khudaferin",
        "api_version": API_VERSION,
        "region_coverage": "Caspian Sea Basin (EPSG:4326)",
        "storage_backend": "PostgreSQL",
        "active_models": {
            "slick_detection": method(worker["networks"].get("radar")),
            "photo_detection": worker["networks"].get("photo", "not_available") if worker["photos"] else "not_available",
            "map_detection": MAP_DETECTOR if worker["maps"] else "not_available",
            "drift_forecast": "available",
            "cleanup_priority": "available",
        },
        "database_counts": db.stats(),
        "images": _images_summary(worker),
        "photos": _source_summary("photo", worker["photos"]),
        "maps": _source_summary("map", worker["maps"]),
        "reviewing": {"status": "not_set_up" if reviewing_problem() else "ready", **db.waiting_for_review()},
        "sending": {"status": "not_set_up" if sending_problem() else "ready"},
        "forecasts": db.forecasts_summary(),
        "background_scheduler": {
            "status": "active" if _worker_is_alive(worker["last_loop_at"]) else "stopped",
            "interval_seconds": int(REFRESH_EVERY.total_seconds()),
            "endpoint": "POST /api/v1/admin/refresh",
        },
    }


@app.get("/api/v1", summary="API Discovery Index (for frontend integration)")
def api_index() -> Dict[str, Any]:
    """Returns the Khudaferin API base info plus the full list of available routes."""
    routes = []
    for route in app.routes:
        methods = sorted(getattr(route, "methods", []) or [])
        if not methods:
            continue
        path = getattr(route, "path", "")
        if path.startswith("/api"):
            routes.append({"method": methods[0], "path": path, "methods": methods})
    routes.sort(key=lambda r: (r["method"], r["path"]))
    return {
        "status": "success",
        "project": "khudaferin",
        "api_version": app.version,
        "documentation": "/docs",
        "openapi_spec": "/openapi.json",
        "routes": routes,
    }


# ===========================================================================
# Radar images
# ===========================================================================
@app.get("/api/v1/images", summary="Radar images of the watched area, newest first")
def list_images(
    status_filter: Optional[Literal["waiting", "fetching", "stored", "failed"]] = Query(default=None, alias="status"),
    start: Optional[datetime] = Query(default=None, alias="from", description="Taken at this time or later."),
    end: Optional[datetime] = Query(default=None, alias="to", description="Taken before this time."),
    limit: int = Query(default=100, ge=1, le=1000),
    result: Optional[Literal["possible_slicks", "nothing_found", "not_reliable", "failed"]] = Query(
        default=None, description="What the search for possible slicks found."),
) -> Dict[str, Any]:
    rows = _get_db().images(status_filter, _utc(start), _utc(end), limit, result)
    return {
        "status": "success",
        "data_type": "radar_images",
        "count": len(rows),
        "images": [_image_answer(row) for row in rows],
    }


@app.get("/api/v1/images/{image_id}", summary="One radar image and the possible slicks in it")
def get_image(image_id: str) -> Dict[str, Any]:
    row = _get_db().image(image_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Image {image_id} not found.")
    return _image_with_slicks(row)


@app.post("/api/v1/images", summary="Send one radar image of another satellite (satellite key)", status_code=201,
          openapi_extra=sending.DESCRIPTION, responses=sending.RESPONSES)
async def send_image(request: Request, response: Response, satellite: str = Depends(require_satellite)) -> Dict[str, Any]:
    """The body is the file itself, a GeoTIFF of up to 1 GB. The answer comes when the image is on our map grid.

    `sea_brightness_db` is the middle brightness of the sea that we read from the file. Compare it with what your own
    software shows: if `values` is wrong, the finds are wrong too. Sending the same image twice is fine. Its finds
    appear in `/api/v1/candidates` a few minutes later.
    """
    db = _get_db()
    image_id, is_new = await sending.receive(request, satellite, db)
    response.status_code = 201 if is_new else 200
    row = await run_in_threadpool(db.image, image_id)
    return {"status": "success", "image": _image_answer(row), "sea_brightness_db": row["sea_db"]}


@app.get("/api/v1/satellites", summary="The satellites, their images, and what people said about the finds in them")
def list_satellites() -> Dict[str, Any]:
    """`detector_tested` is false for a satellite on which nobody has measured how often the detector is right."""
    known = {row["platform"]: row for row in _get_db().satellites()}
    for name in satellites_with_a_key():
        known.setdefault(name, {"platform": name, "images": 0, "images_checked": 0, "last_image_at": None,
                                "finds": dict.fromkeys(("waiting", *ANSWERS), 0)})
    rows = [{**known[name], "detector_tested": was_tested_on(name)} for name in sorted(known)]
    return {"status": "success", "count": len(rows), "satellites": rows}


# ===========================================================================
# Finds: possible slicks that people judge
# ===========================================================================
PatchId = Annotated[int, InPath(ge=1, le=2**63 - 1, description="The `patch_id` of a possible slick.")]


def _no_such_find(patch_id: int) -> HTTPException:
    return HTTPException(status_code=404, detail=no_such_find(patch_id))


@app.get("/api/v1/candidates", summary="Possible slicks that wait for a person, newest image first")
def list_candidates(
    state: Literal["waiting", "oil", "algae", "muddy_water", "not_oil", "unsure", "all"] = Query(
        default="waiting", description="The latest answer, or waiting without one."),
    start: Optional[datetime] = Query(default=None, alias="from", description="Taken at this time or later."),
    end: Optional[datetime] = Query(default=None, alias="to", description="Taken before this time."),
    limit: int = Query(default=100, ge=1, le=1000),
) -> Dict[str, Any]:
    rows = _get_db().candidates(state, _utc(start), _utc(end), limit)
    return {"status": "success", "data_type": "candidates", "count": len(rows), "candidates": [_find_answer(row) for row in rows]}


@app.get("/api/v1/candidates/{patch_id}", summary="One possible slick, and others beside it from the same pass")
def get_candidate(patch_id: PatchId) -> Dict[str, Any]:
    db = _get_db()
    find = db.candidate(patch_id)
    if find is None:
        raise _no_such_find(patch_id)
    nearby = []
    for other in db.candidates_of_pass(find["captured_at"], find["platform"]):
        distance = haversine_km(find["centre_lat"], find["centre_lon"], other["centre_lat"], other["centre_lon"])
        if other["patch_id"] != patch_id and distance <= NEARBY_KM:
            nearby.append({**_find_answer(other), "distance_km": round(distance, 1)})
    return {"status": "success", "candidate": _find_answer(find), "nearby": sorted(nearby, key=lambda other: other["distance_km"])}


@app.get("/api/v1/candidates/{patch_id}/image", summary="The radar image around a possible slick, without and with its outline",
         response_class=Response, responses={200: {"content": {"image/png": {}}}})
def get_candidate_image(patch_id: PatchId) -> Response:
    png = _get_db().picture_of(patch_id)
    if png is None:
        raise _no_such_find(patch_id)
    # The number of a find is never used again, so its picture never changes.
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.post("/api/v1/candidates/{patch_id}/review", summary="Answer whether a possible slick is oil (reviewers)")
def answer_candidate(patch_id: PatchId, body: ReviewRequest, reviewer: str = Depends(require_reviewer)) -> Dict[str, Any]:
    """Stores your answer. "oil" makes an incident at once, and a new answer corrects an old one."""
    try:
        result = review(_get_db(), patch_id, reviewer, body.answer, body.note, body.incident_id, datetime.now(timezone.utc))
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    logger.info(f"{reviewer} answered {body.answer} for find {patch_id}.")
    return {"status": "success", **result, "candidate": _find_answer(result["candidate"])}


@app.get("/api/v1/candidates/{patch_id}/reviews", summary="Every answer about a possible slick, latest first (reviewers)",
         dependencies=[Depends(require_reviewer)])
def list_reviews(patch_id: PatchId) -> Dict[str, Any]:
    db = _get_db()
    if db.candidate(patch_id) is None:
        raise _no_such_find(patch_id)
    rows = db.reviews_of(patch_id)
    return {"status": "success", "count": len(rows),
            "reviews": [{key: value for key, value in row.items() if key != "patch_id"} for row in rows]}


# ===========================================================================
# Confirmed pollution incidents (list / detail / filters)
# ===========================================================================
@app.get("/api/v1/incidents", summary="Current Pollution Incidents (Index Data, filterable)")
def list_incidents(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    pollution_type: Optional[str] = Query(default=None, alias="type"),
    min_priority: Optional[float] = Query(default=None, alias="min_priority"),
    max_priority: Optional[float] = Query(default=None, alias="max_priority"),
    limit: int = Query(default=100, ge=1, le=1000),
) -> Dict[str, Any]:
    """Returns the ranked pollution incident table (Index Data) with optional filters.

    Withdrawn incidents are listed only with `status=withdrawn`. An incident without a priority counts as 0
    in the filters for it.
    """
    db = _get_db()
    incidents = db.all_incidents(withdrawn=(status_filter or "").lower() == "withdrawn")
    if status_filter:
        incidents = [i for i in incidents if (i.get("status") or "").lower() == status_filter.lower()]
    if pollution_type:
        incidents = [i for i in incidents if (i.get("pollution_type") or "").lower() == pollution_type.lower()]
    if min_priority is not None:
        incidents = [i for i in incidents if (i.get("priority_score") or 0) >= min_priority]
    if max_priority is not None:
        incidents = [i for i in incidents if (i.get("priority_score") or 0) <= max_priority]
    incidents = incidents[:limit]
    return {
        "status": "success",
        "data_type": "pollution_index",
        "returned": len(incidents),
        "incidents": incidents,
    }


@app.get("/api/v1/incidents/{incident_id}", summary="Pollution Incident Details")
def get_incident_detail(incident_id: str) -> Dict[str, Any]:
    db = _get_db()
    # Legacy route alias: /api/v1/incidents/index served the ranked Index Data table.
    if incident_id == "index":
        incidents = db.all_incidents()
        return {
            "status": "success",
            "data_type": "incident_index_table",
            "total_active_incidents": sum(incident["status"] == "active" for incident in incidents),
            "incidents": incidents,
        }
    with db.snapshot():
        incident, run = db.incident_by_id(incident_id), db.forecast_run(incident_id)
        pieces, frames, risks = db.patches_of_incident(incident_id), db.forecasts_for(incident_id), db.risk_scores(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found.")
    return {
        "status": "success",
        "incident": incident,
        "pieces": [{key: value for key, value in _find_answer(piece).items() if key not in ("review_id", "reviewer", "reviewed_at")}
                   for piece in pieces],
        **_how_sure(max((frame["forecast_day"] for frame in frames), default=None), bool(run and run["under_ice"])),
        "forecasts": frames,
        "risk_scores": risks,
        "energy_impact": [],  # not measured yet
    }


DAYS = (1, 2, 3, 7)
# How many days of the forecast are wanted.
Days = Annotated[int, Query(description="1, 2, 3 or 7. The first 3 days are the real forecast, 7 is a rough view.")]
WEEK_WARNING = ("Only the first 3 days are a real forecast. What comes after them is a rough view: the wind is uncertain, and "
                "nobody measures the currents. Look at a new satellite image before you act on it.")
ICE_WARNING = "There is ice where the oil could go. Oil moves differently under ice, and this forecast cannot calculate that."


def _how_sure(days: Optional[float], under_ice: bool) -> Dict[str, Any]:
    """The labels and the warning that belong to a forecast of so many days. `days` is None if there is no forecast."""
    if days is None:
        return {"labels": [], "warning": None}
    warnings = [text for text, shown in ((WEEK_WARNING, days > 3), (ICE_WARNING, under_ice)) if shown]
    return {"labels": ["wind_only", "not_validated"], "warning": " ".join(warnings) or None}


def _forecast(incident_id: str, days: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """What the two addresses for a forecast have in common, and how the forecast was made. Refuses with the reason if
    there is none."""
    if days not in DAYS:
        raise HTTPException(status_code=422, detail="days must be 1, 2, 3 or 7. The wind is not known well enough for others.")
    db = _get_db()
    with db.snapshot():
        incident, run = db.incident_by_id(incident_id), db.forecast_run(incident_id)
        frames = db.forecasts_for(incident_id, areas=True)
    if incident is None:
        reason = f"Incident {incident_id} not found."
    elif incident["status"] == "withdrawn":
        reason = f"Incident {incident_id} was withdrawn, so it has no forecast."
    elif incident["pollution_type"] != "oil_hydrocarbon":
        reason = "There is no forecast for this type of pollution."
    elif run is None:
        reason = "The forecast is not ready yet. The worker makes it within some minutes after each answer of a reviewer."
    else:
        reason = run["problem"]
    if reason:
        raise HTTPException(status_code=404, detail=reason)
    return {
        "status": "success",
        "incident_id": incident_id,
        "days": days,
        **_how_sure(days, run["under_ice"]),
        "made_at": run["made_at"],
        "starts_at": run["starts_at"],
        "wind": {"source": run["wind_source"], "run": run["wind_run"]},
        "under_ice": run["under_ice"],
        "runs": run["settings"]["drift"]["runs"],
        "forecast": [frame for frame in frames if frame["hours"] <= days * 24],
        "shore": _within(run["shore"], days),
        "places": _within(run["places"], days),
        "attribution": "© OpenStreetMap contributors",
    }, run


def _within(reached: List[Dict[str, Any]], days: int) -> List[Dict[str, Any]]:
    """The shores or places that the oil could reach in these days, the likeliest first."""
    rows = [{**{key: value for key, value in one.items() if key != "chance"},
             "chance_percent": round(one["chance"][str(days * 24)] * 100, 1),
             "first_hour": one["first_hour"] if one["first_hour"] is not None and one["first_hour"] <= days * 24 else None}
            for one in reached]
    kept = [row for row in rows if row["chance_percent"] >= SETTINGS["reach"]["smallest_chance"] * 100]
    return sorted(kept, key=lambda row: -row["chance_percent"])


@app.get("/api/v1/incidents/{incident_id}/forecast", summary="Where the oil of one incident could go")
def get_incident_forecast(incident_id: str, days: Days = 3) -> Dict[str, Any]:
    return _forecast(incident_id, days)[0]


@app.get("/api/v1/incidents/{incident_id}/risk", summary="Oil & gas risk scores for one incident")
def get_incident_risk(incident_id: str) -> Dict[str, Any]:
    db = _get_db()
    rows = db.risk_scores(incident_id)
    if not rows:
        _forecast(incident_id, 3)       # if there is no forecast, this says why
        raise HTTPException(status_code=404,
                            detail="The forecast reaches no port, terminal, platform or water intake within 72 hours.")
    assets = {a["asset_id"]: a for a in db.all_assets()}
    enriched = [{**r, "asset": assets.get(r["asset_id"])} for r in rows]
    return {"status": "success", "incident_id": incident_id, "risk_scores": enriched}


@app.get("/api/v1/energy-impact", summary="Savings per incident (not available yet)")
def list_energy_impact() -> Dict[str, Any]:
    return not_available(
        "energy_impact",
        "Savings are not calculated yet. No measured data supports them.",
        incidents={},
    )


# ===========================================================================
# Oil & Gas risk & infrastructure
# ===========================================================================
@app.get("/api/v1/oil-gas/risk", summary="Global Oil & Gas per-asset risk ranking")
def oil_gas_risk(
    country: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> Dict[str, Any]:
    """The assets that the active slicks could reach within 72 hours, the most threatened first."""
    db = _get_db()
    rows = db.risk_scores()
    assets = {a["asset_id"]: a for a in db.all_assets()}
    enriched = []
    for r in rows:
        asset = assets.get(r["asset_id"]) or {}
        if country and asset.get("country", "").lower() != country.lower():
            continue
        if category and asset.get("category", "").lower() != category.lower():
            continue
        enriched.append({**r, "asset": asset})
    enriched.sort(key=lambda x: x["risk_score"], reverse=True)
    return {
        "status": "success",
        "data_type": "oil_gas_risk",
        "returned": len(enriched[:limit]),
        "risk_scores": enriched[:limit],
    }


@app.get("/api/v1/assets", summary="Ports, terminals, platforms and water intakes")
def list_assets(category: Optional[str] = None) -> Dict[str, Any]:
    db = _get_db()
    assets = db.all_assets()
    if category:
        assets = [a for a in assets if a["category"] == category]
    return {"status": "success", "assets": assets, "count": len(assets)}


# ===========================================================================
# Regional heatmap, statistics, trends, anomalies, timeline
# ===========================================================================
@app.get("/api/v1/stats", summary="Global database statistics")
def global_stats() -> Dict[str, Any]:
    db = _get_db()
    return {"status": "success", "stats": db.stats()}


@app.get("/api/v1/trends/sea-level", summary="Caspian sea level series (not available yet)")
def trends_sea_level() -> Dict[str, Any]:
    return not_available(
        "sea_level_trend",
        "Sea level is not available yet. No measured series is connected.",
        records=[],
    )


@app.get("/api/v1/trends", summary="Caspian trend panel (not available yet)")
def trends_panel() -> Dict[str, Any]:
    return not_available(
        "caspian_trend_panel",
        "Trends are not available yet. No measured series is connected.",
        sea_level=[],
        exposed_area=[],
        pollution_statistics=[],
        projections=[],
    )


@app.get("/api/v1/anomalies", summary="Weekly water quality anomalies (not available yet)")
def list_anomalies(week: Optional[str] = Query(default=None, alias="week")) -> Dict[str, Any]:
    return not_available(
        "anomaly_masks",
        "Water quality checks are not available yet.",
        count=0,
        masks=[],
    )


@app.get("/api/v1/timeline", summary="Pollution incident timeline (forecast milestones within date range)")
def timeline(
    incident_id: Optional[str] = Query(default=None),
    start_day: Optional[int] = Query(default=None, ge=0, le=35),
    end_day: Optional[int] = Query(default=None, ge=0, le=35),
) -> Dict[str, Any]:
    db = _get_db()
    events, under_ice = [], False
    incidents = [db.incident_by_id(incident_id)] if incident_id else db.all_incidents()
    for inc in incidents:
        if not inc:
            continue
        with db.snapshot():
            run, frames = db.forecast_run(inc["incident_id"]), db.forecasts_for(inc["incident_id"])
        for f in frames:
            day = float(f.get("forecast_day", 0))
            if start_day is not None and day < start_day:
                continue
            if end_day is not None and day > end_day:
                continue
            under_ice = under_ice or run["under_ice"]
            events.append({
                "incident_id": inc["incident_id"],
                "status": inc["status"],
                "detected_at": inc["detected_at"],
                "location_name": inc.get("location_name"),
                "pollution_type": inc.get("pollution_type"),
                "priority_score": inc.get("priority_score"),
                "forecast_day": day,
                "horizon_week": f.get("horizon_week"),
                "centroid_lat": f.get("centroid_lat"),
                "centroid_lon": f.get("centroid_lon"),
                "dispersion_radius_km": f.get("dispersion_radius_km"),
                "spread_area_km2": f.get("spread_area_km2"),
                "remaining_mass_tons": f.get("remaining_mass_tons"),
                "active_fraction": f.get("active_fraction"),
                "beached_fraction": f.get("beached_fraction"),
            })
    events.sort(key=lambda e: (e["incident_id"], e["forecast_day"]))
    return {"status": "success", "data_type": "timeline",
            **_how_sure(max((event["forecast_day"] for event in events), default=None), under_ice),
            "events": events, "count": len(events)}


@app.get("/api/v1/weather", summary="Weather history records")
def weather_history(limit: int = Query(default=100, ge=1, le=1000)) -> Dict[str, Any]:
    db = _get_db()
    return {"status": True, "data_type": "weather_history", "records": db.weather(limit)}


# ===========================================================================
# Admin / integration endpoints
# ===========================================================================
@app.post("/api/v1/admin/refresh", summary="Refresh the list of assets and collect weather",
          dependencies=[Depends(require_admin_key)])
def admin_refresh(body: Optional[RefreshRequest] = None) -> Dict[str, Any]:
    try:
        if body is not None and not body.recompute_weather:
            return _run_refresh()
        return _run_refresh_with_weather()
    except Exception as exc:
        logger.error(f"Admin refresh failed: {exc}")
        raise HTTPException(status_code=500, detail=f"Refresh failed: {exc}")


@app.post("/api/v1/admin/weather", summary="Trigger a live weather/rainfall ingestion pass",
          dependencies=[Depends(require_admin_key)])
def admin_weather(_: Optional[RefreshRequest] = None) -> Dict[str, Any]:
    from src.ingestion.weather_ingest import ingest_weather
    return ingest_weather(_get_db())


@app.get("/api/v1/forecast/trajectory/{incident_id}", summary="Drift animation for one incident")
def get_drift_prediction_map(incident_id: str, days: Days = 3) -> Dict[str, Any]:
    """The same forecast as `/incidents/{incident_id}/forecast`, with the names that an animation needs."""
    answer, run = _forecast(incident_id, days)
    frames, drift = answer.pop("forecast"), run["settings"]["drift"]
    particles = drift["runs"] * drift["particles"]
    return {
        **answer,
        "data_type": "prediction_map_trajectory",
        "simulation_metadata": {"origin_coordinates": [frames[0]["centroid_lat"], frames[0]["centroid_lon"]],
                                "total_duration_days": days, "particle_count": particles},
        "animation_frames": [{
            "step": step,
            "day": frame["forecast_day"],
            "active_particles": particles - round(frame["beached_fraction"] * particles),
            "beached_particles": round(frame["beached_fraction"] * particles),
            "remaining_floating_oil_tons": None,        # a satellite does not see how thick the oil is
            **{key: frame[key] for key in ("hours", "centroid_lat", "centroid_lon", "dispersion_radius_km", "spread_area_km2",
                                           "likely_area", "possible_area")},
        } for step, frame in enumerate(frames)],
    }


@app.get("/api/v1/heatmap/grid", summary="Regional risk map (not available yet)")
def get_regional_heatmap() -> Dict[str, Any]:
    return not_available(
        "regional_heatmap_grid",
        "The risk map is not available yet. It needs confirmed slicks.",
        grid_resolution=None,
        grid_cells=[],
    )


@app.post("/api/v1/detect/segment", summary="Stored detection result for one satellite image")
def get_detection_result(payload: SegmentRequest) -> Dict[str, Any]:
    row = _get_db().image(payload.scene_id)
    if row is None or row["check_state"] != "done":
        raise HTTPException(status_code=404, detail=f"Image {payload.scene_id} has not been checked.")
    return _image_with_slicks(row)
