"""
Brings the list of assets in the database up to date.

The worker calls it every hour, and so does /admin/refresh. It never creates incidents.
"""

from __future__ import annotations

import logging
from typing import Dict, Any

from src.storage.db import LOCK_REFRESH, Database
from src.infrastructure.assets import build_asset_catalog

logger = logging.getLogger("BootstrapOrchestrator")


def run_full_refresh(db: Database) -> Dict[str, Any]:
    # The worker and /admin/refresh may both ask for this at the same time.
    with db.transaction(lock=LOCK_REFRESH):
        catalog = build_asset_catalog()
        db.delete_infrastructure_except([asset["asset_id"] for asset in catalog])
        for asset in catalog:
            db.upsert_infrastructure(asset)

    stats = db.stats()
    # The worker makes the forecasts, and the risk for the assets with them. Here they are only counted.
    risk = {"incidents_scored": len({row["incident_id"] for row in db.risk_scores()}), "risk_rows": stats["risk_scores"]}
    logger.info(f"Refresh complete: {stats['incidents']} incidents, "
                f"{stats['infrastructure_assets']} assets, {stats['risk_scores']} risk scores.")
    return {"status": "success", "stats": stats, "risk": risk}
