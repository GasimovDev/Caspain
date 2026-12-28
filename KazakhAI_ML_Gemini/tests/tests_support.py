"""Shared by several test files."""
from datetime import datetime, timedelta, timezone

from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.images.radar import FetchResult

PNG = b"\x89PNG\r\n\x1a\n and the rest of a picture"

def store_image(db, name, captured, now=datetime(2026, 12, 28, 12, tzinfo=timezone.utc)):
    """An image that was found and downloaded. Its check is waiting."""
    db.add_images([CatalogueImage(
        image_id=name, platform="sentinel-1a", captured_at=captured, capture_ended_at=captured + timedelta(seconds=25),
        published_at=captured + timedelta(hours=1), orbit_direction="descending", relative_orbit=79,
        footprint={"type": "Polygon", "coordinates": []}, sea_area_km2=25369.9)])
    db.image_stored(db.claim_image(now), SavedFile(f"radar/{name}.tif", "ab" * 32, 12_345_678),
                    FetchResult(units_spent=60.0, valid_share=0.97), now)
