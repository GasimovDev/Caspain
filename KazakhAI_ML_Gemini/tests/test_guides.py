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
