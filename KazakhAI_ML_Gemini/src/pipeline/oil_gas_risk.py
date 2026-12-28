"""
Oil & Gas infrastructure risk scoring (Stages 5-6, Backend Task 7).

For every pollution incident with a stored drift forecast, computes per-asset risk
against offshore platforms, pipelines, ports, export terminals and refineries around
the Caspian Sea: distance, expected arrival time, threat level, risk score and a
suggested inspection priority. An incident with a missing input gets no score.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from src.infrastructure.assets import build_asset_catalog, haversine_km
from src.storage.db import CaspianDatabase

logging.basicConfig(level=logging.INFO, format="%(levelname)s: [%(name)s] %(message)s")
logger = logging.getLogger("OilGasRiskEngine")

# Pollution-type impact multipliers against fixed energy infrastructure.
# Hydrocarbons are the dominant threat to platforms/pipelines/ports.
TYPE_IMPACT = {
    "oil_hydrocarbon": 1.0,
    "industrial_runoff": 0.75,
    "exposed_contaminated_lakebed": 0.55,
    "algal_bloom": 0.4,
    "river_sediment": 0.3,
    "unknown": 0.5,
}

ASSET_CRITICALITY = {
    "platform": 1.0,
    "pipeline": 0.9,
    "terminal": 0.85,
    "port": 0.8,
    "refinery": 0.75,
    "renewable": 0.55,
}

# Without these values an incident cannot be scored.
REQUIRED_FIELDS = ("coordinates_lat", "coordinates_lon", "toxicity_score", "detection_confidence")

ARRIVAL_SLICE_KM = 40.0  # "reaches asset" threshold in km from a weekly centroid


def _threat_level(score: float) -> str:
    if score >= 70.0:
        return "CRITICAL"
    if score >= 45.0:
        return "HIGH"
    if score >= 20.0:
        return "MODERATE"
    return "LOW"


def _inspection_priority(score: float) -> str:
    if score >= 70.0:
        return "IMMEDIATE"
    if score >= 45.0:
        return "Within 48 hours"
    if score >= 20.0:
        return "Within 7 days"
    return "Routine"


def forecast_arrival_days(
    asset_lat: float, asset_lon: float, forecasts: List[Dict[str, Any]],
) -> Optional[float]:
    """First forecast day on which the slick is near the asset, or None if it never is."""
    days = [
        float(f["forecast_day"]) for f in forecasts
        if haversine_km(asset_lat, asset_lon, f["centroid_lat"], f["centroid_lon"]) <= ARRIVAL_SLICE_KM
    ]
    return round(min(days), 1) if days else None


class OilGasRiskEngine:
    """Scores every active incident against the full Caspian asset catalog."""

    def __init__(self, db: Optional[CaspianDatabase] = None):
        self.db = db or CaspianDatabase()

    def score_incident(self, incident: Dict[str, Any]) -> List[Dict[str, Any]]:
        incident_id = incident["incident_id"]
        forecasts = self.db.forecasts_for(incident_id)
        missing = [field for field in REQUIRED_FIELDS if incident.get(field) is None]
        if missing or not forecasts:
            logger.info(f"No risk score for {incident_id}: missing {', '.join(missing) or 'forecast'}")
            return []
        lat, lon = incident["coordinates_lat"], incident["coordinates_lon"]
        toxicity, confidence = incident["toxicity_score"], incident["detection_confidence"]
        type_impact = TYPE_IMPACT.get(incident.get("pollution_type"), 0.5)

        scored = []
        for asset in build_asset_catalog():
            asset_lat = float(asset["coordinates_lat"])
            asset_lon = float(asset["coordinates_lon"])
            distance_km = haversine_km(lat, lon, asset_lat, asset_lon)
            if distance_km > 300.0:
                continue  # out of operational threat radius

            arrival_days = forecast_arrival_days(asset_lat, asset_lon, forecasts)
            if arrival_days is None:
                continue  # the forecast never reaches this asset
            criticality = ASSET_CRITICALITY.get(asset["category"], 0.5)

            # Proximity term: 100 at 0 km decaying to ~15 at 200 km
            proximity = 100.0 * pow(0.985, distance_km)
            urgency = max(0.0, 100.0 - arrival_days * 4.0)  # faster arrival = higher risk
            severity = 100.0 * toxicity

            risk_score = round(
                0.40 * proximity +
                0.20 * (urgency * criticality) +
                0.20 * severity * type_impact +
                0.20 * 100.0 * confidence * criticality,
                2,
            )
            risk_score = round(max(0.0, min(100.0, risk_score)), 2)

            record = {
                "incident_id": incident_id,
                "asset_id": asset["asset_id"],
                "distance_km": round(distance_km, 2),
                "arrival_days": arrival_days,
                "threat_level": _threat_level(risk_score),
                "risk_score": risk_score,
                "inspection_priority": _inspection_priority(risk_score),
                "computed_at": datetime.now(timezone.utc).isoformat(),
            }
            scored.append({**record, "asset": asset})

        for row in scored:
            self.db.upsert_risk_score(row)
        scored.sort(key=lambda r: r["risk_score"], reverse=True)
        return scored

    def recompute_all(self) -> Dict[str, Any]:
        # Every score is recomputed, so none may survive from an older forecast.
        self.db.conn.execute("DELETE FROM risk_scores")
        scored, total_rows = 0, 0
        for inc in self.db.all_incidents():
            try:
                rows = self.score_incident(inc)
            except Exception as exc:  # one bad record must not stop the others
                logger.error(f"Could not score {inc['incident_id']}: {exc!r}")
                continue
            scored += bool(rows)
            total_rows += len(rows)
        self.db.commit()
        return {"incidents_scored": scored, "risk_rows": total_rows}
