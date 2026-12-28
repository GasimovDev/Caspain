"""
Advanced Cleanup Priority & Risk Ranking Engine for KazakhAI_ML_Gemini.
Computes rigorous marine cleanup priority scores by integrating 8 fundamental environmental and economic factors,
returning a definitively ranked pollution emergency response list.
"""

import math
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List

logging.basicConfig(level=logging.INFO, format="%(levelname)s: [%(name)s] %(message)s")
logger = logging.getLogger("PriorityEngine")

class CaspianPriorityEngine:
    """
    Computes holistic cleanup priority scores for Caspian Sea pollution incidents.
    Integrates size, toxicity, coastline distance, population proximity, protected ecosystems,
    economic disruption, forecast spread speed, and sensor detection confidence.
    """
    def __init__(self, output_dir: str = "../checkpoints"):
        self.output_dir = Path(__file__).resolve().parent / output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Initialized Caspian Cleanup Priority Ranking Engine (8-Factor Multi-Criteria Evaluation Matrix).")

    def compute_incident_priority(self, incident: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculates a normalized cleanup priority score (0.0 to 100.0) based on Riad's 8 core factors.
        """
        # 1. Pollution Size (Area in km^2, normalized against a catastrophic 50 km^2 benchmark)
        size_km2 = float(incident.get("pollution_size_km2", 2.0))
        size_score = min(100.0, (size_km2 / 25.0) * 100.0)

        # 2. Toxicity Factor (0.0 to 1.0 chemical severity scale)
        # Refined petroleum hydrocarbons = 1.0, industrial effluent = 0.8, natural silt = 0.2
        toxicity = float(incident.get("toxicity_score", 0.9))
        toxicity_score = toxicity * 100.0

        # 3. Coastline Distance (Meters from shore - logarithmic risk amplification as distance decreases)
        dist_shore_m = float(incident.get("coastline_distance_m", 15000.0))
        # Spills within 1 km (1000m) score max priority (100); spills further out decay exponentially
        coastline_score = max(5.0, 100.0 * math.exp(-dist_shore_m / 12000.0))

        # 4. Population Exposure (Coastal urban density nearby - e.g., Baku vs remote coastlines)
        pop_density = float(incident.get("affected_population_density", 500.0)) # people per km^2
        population_score = min(100.0, (pop_density / 2000.0) * 100.0)

        # 5. Protected Ecosystems (Binary flag & biodiversity vulnerability score)
        in_protected_zone = bool(incident.get("in_protected_ecosystem_zone", False))
        biodiversity_index = float(incident.get("biodiversity_sensitivity_index", 0.5))
        ecosystem_score = min(100.0, (100.0 if in_protected_zone else (biodiversity_index * 80.0)))

        # 6. Economic & Energy Impact (USD damage estimate to offshore oil infrastructure or commercial fisheries)
        economic_loss_usd = float(incident.get("economic_impact_estimate_usd", 150000.0))
        economic_score = min(100.0, (math.log10(max(1000.0, economic_loss_usd)) / 7.0) * 100.0) # $10M scales to ~100

        # 7. Forecast Spread Rate (Plume dispersion acceleration from Step 16 Lagrangian math, in km^2 per day)
        spread_rate_km2_day = float(incident.get("forecast_spread_rate_km2_day", 1.5))
        spread_score = min(100.0, (spread_rate_km2_day / 5.0) * 100.0)

        # 8. Detection Confidence (Sensor fusion AI classification accuracy percentage from Step 15)
        confidence = float(incident.get("detection_confidence", 0.90))
        confidence_multiplier = max(0.2, min(1.0, confidence))

        # Weighted Multi-Criteria Integration Formula
        # Weights prioritize immediate ecological hazard, toxicity, and coastal contamination risks
        weights = {
            "size": 0.15,
            "toxicity": 0.18,
            "coastline": 0.16,
            "population": 0.12,
            "ecosystem": 0.15,
            "economic": 0.10,
            "spread": 0.14
        }

        raw_weighted_score = (
            size_score * weights["size"] +
            toxicity_score * weights["toxicity"] +
            coastline_score * weights["coastline"] +
            population_score * weights["population"] +
            ecosystem_score * weights["ecosystem"] +
            economic_score * weights["economic"] +
            spread_score * weights["spread"]
        )

        # Apply AI sensor confidence scaling factor
        final_priority_score = round(raw_weighted_score * confidence_multiplier, 2)

        # Assign operational emergency response categorization
        if final_priority_score >= 75.0:
            urgency_level = "CRITICAL EMERGENCY - IMMEDIATE COASTAL CONTAINMENT REQUIRED"
        elif final_priority_score >= 50.0:
            urgency_level = "HIGH PRIORITY - DISPATCH FAST RESPONSE SKIMMERS"
        elif final_priority_score >= 30.0:
            urgency_level = "MODERATE RISK - INITIATE HOURLY SATELLITE TRACKING"
        else:
            urgency_level = "LOW RISK - CONTINUOUS BACKGROUND ROUTINE MONITORING"

        return {
            "incident_id": incident.get("incident_id", "UNKNOWN_SPILL_EVENT"),
            "location_name": incident.get("location_name", "Offshore Caspian Sector"),
            "coordinates": incident.get("coordinates", [40.0, 51.0]),
            "priority_score": final_priority_score,
            "urgency_classification": urgency_level,
            "factor_breakdown": {
                "pollution_size_km2": size_km2,
                "toxicity_index": round(toxicity, 2),
                "coastline_distance_m": dist_shore_m,
                "population_density_sqkm": pop_density,
                "protected_ecosystem_zone": in_protected_zone,
                "economic_loss_usd": economic_loss_usd,
                "forecast_spread_km2_day": spread_rate_km2_day,
                "ai_detection_confidence": round(confidence * 100, 1)
            }
        }

    def rank_pollution_incidents(self, incident_list: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Evaluates a portfolio of detected marine incidents and returns a sorted, ranked cleanup priority report.
        """
        logger.info(f"Evaluating and ranking clean-up priorities across {len(incident_list)} active marine events...")
        evaluated = [self.compute_incident_priority(inc) for inc in incident_list]
        
        # Sort descending by calculated priority score
        ranked_list = sorted(evaluated, key=lambda x: x["priority_score"], reverse=True)
        
        # Add ordinal rank index
        for i, item in enumerate(ranked_list, start=1):
            item["priority_rank"] = i

        report = {
            "evaluation_timestamp": datetime.now(timezone.utc).isoformat(),
            "total_incidents_evaluated": len(ranked_list),
            "ranked_pollution_list": ranked_list,
            "provenance": "KazakhAI_ML_Gemini 8-Factor Cleanup Priority Engine"
        }

        output_file = self.output_dir / "ranked_pollution_priority_list.json"
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

        logger.info(f"Successfully generated prioritized response database at: {output_file}")
        return report
