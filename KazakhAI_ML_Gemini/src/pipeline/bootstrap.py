"""
Prepares the operational database and recomputes what depends on stored data.

Safe to call on every server start, on every scheduler pass and from the
/admin/refresh endpoint. It never creates incidents.
"""

from __future__ import annotations

import logging
from typing import Dict, Any, Optional

from src.storage.db import CaspianDatabase
from src.infrastructure.assets import build_asset_catalog
from src.pipeline.oil_gas_risk import OilGasRiskEngine

logging.basicConfig(level=logging.INFO, format="%(levelname)s: [%(name)s] %(message)s")
logger = logging.getLogger("BootstrapOrchestrator")


def run_full_refresh(db: Optional[CaspianDatabase] = None) -> Dict[str, Any]:
    db = db or CaspianDatabase()

    # Serialize the entire refresh cycle: the background scheduler and the
    # /admin/refresh endpoint share the same SQLite connection, and concurrent
    # multi-statement writes surface as sqlite3 SQLITE_MISUSE errors.
    with db.locked():
        return _run_full_refresh_locked(db)


def _run_full_refresh_locked(db: CaspianDatabase) -> Dict[str, Any]:
    catalog = build_asset_catalog()
    db.delete_infrastructure_except([asset["asset_id"] for asset in catalog])
    for asset in catalog:
        db.upsert_infrastructure(asset)
    db.commit()

    risk_result = OilGasRiskEngine(db).recompute_all()

    stats = db.stats()
    logger.info(f"Refresh complete: {stats['incidents']} incidents, "
                f"{stats['infrastructure_assets']} assets, {stats['risk_scores']} risk scores.")
    return {"status": "success", "stats": stats, "risk": risk_result}
