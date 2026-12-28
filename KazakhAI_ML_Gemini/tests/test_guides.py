import re
from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parents[2]
GUIDES = ["README.md", "frontend_integ.md", "KazakhAI_ML_Gemini/README.md"]
OLD_CLAIMS = ["91.00%", "91% IoU", "verify_ai_engine", "synthetic-fallback", "src/checkpoints"]

@pytest.mark.parametrize("name", GUIDES)
def test_guide_has_no_old_claims(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert [c for c in OLD_CLAIMS if c in text] == []

def test_frontend_guide_uses_the_real_values(client):
    from src.pipeline.oil_gas_risk import _inspection_priority
    text = (REPO / "frontend_integ.md").read_text(encoding="utf-8")
    categories = {a["category"] for a in client.get("/api/v1/assets").json()["assets"]}
    line = next(l for l in text.splitlines() if l.strip().startswith('"category":'))
    assert {c.strip() for c in line.split("//")[1].split("|")} == categories
    line = next(l for l in text.splitlines() if l.strip().startswith('"inspection_priority":'))
    assert {c.strip() for c in line.split("//")[1].split("|")} == {_inspection_priority(s) for s in (0, 30, 50, 90)}
    assert '"storage_backend"' in text
    assert '"infrastructure_assets":%d,' % len(client.get("/api/v1/assets").json()["assets"]) in text

def test_every_setting_is_in_the_guides():
    root = REPO / "KazakhAI_ML_Gemini"
    code = "".join(p.read_text(encoding="utf-8") for d in ("api", "src", "run.py")
                   for p in ([root / d] if d.endswith(".py") else (root / d).rglob("*.py")))
    settings = set(re.findall(r'environ(?:\.get\(|\[)"([A-Z_]+)"', code))
    assert {"DATABASE_URL", "BUCKET", "CDSE_CLIENT_SECRET"} <= settings
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    hosting = (REPO / "docs" / "deploy-railway.md").read_text(encoding="utf-8")
    assert [s for s in sorted(settings) if f"`{s}`" not in readme] == []
    only_local = {"PORT", "IMAGE_DIR"}  # Railway sets the port, and a bucket replaces the folder
    assert [s for s in sorted(settings - only_local) if f"`{s}`" not in hosting] == []

def test_frontend_guide_describes_an_image(client, db):
    text = (REPO / "frontend_integ.md").read_text(encoding="utf-8")
    from test_images_api import DAY, NOW, result
    from tests_support import store_image
    store_image(db, "X", DAY)
    db.check_done(db.claim_check(NOW), result("possible_slicks", [50]), NOW)
    body = client.get("/api/v1/images/X").json()
    stats = client.get("/api/v1/stats").json()["stats"]
    for field in [*body, *body["image"], *body["image"]["check"], *body["image"]["check"]["left_out"],
                  *body["possible_slicks"][0], *stats]:
        assert f'"{field}"' in text, field
    assert client.get("/api/v1/health").json()["api_version"] == "3.2.0"
    assert '"api_version": "3.2.0"' in text and "What changed in 3.2.0" in text
