from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parents[2]
GUIDES = ["README.md", "frontend_integ.md", "KazakhAI_ML_Gemini/README.md"]
OLD_CLAIMS = ["91.00%", "91% IoU", "verify_ai_engine", "synthetic-fallback", "src/checkpoints"]

@pytest.mark.parametrize("name", GUIDES)
def test_guide_has_no_old_claims(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert [c for c in OLD_CLAIMS if c in text] == []
