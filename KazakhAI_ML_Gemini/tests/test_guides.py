import re
from pathlib import Path
import pytest

from test_forecast_api import few_runs, slick, weather  # noqa: F401  (all are fixtures)

REPO = Path(__file__).resolve().parents[2]
GUIDES = ["README.md", "frontend_integ.md", "KazakhAI_ML_Gemini/README.md"]
OLD_CLAIMS = ["91.00%", "91% IoU", "verify_ai_engine", "synthetic-fallback", "src/checkpoints"]

@pytest.mark.parametrize("name", GUIDES)
def test_guide_has_no_old_claims(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert [c for c in OLD_CLAIMS if c in text] == []

def test_frontend_guide_uses_the_real_values(client):
    from src.forecasting.run import THREATS
    text = (REPO / "frontend_integ.md").read_text(encoding="utf-8")
    categories = {a["category"] for a in client.get("/api/v1/assets").json()["assets"]}
    line = next(l for l in text.splitlines() if l.strip().startswith('"category":'))
    assert {c.strip() for c in line.split("//")[1].split("|")} == categories
    line = next(l for l in text.splitlines() if l.strip().startswith('"inspection_priority":'))
    assert {c.strip() for c in line.split("//")[1].split("|")} == {look for _, _, look in THREATS}
    assert '"storage_backend"' in text
    assert '"infrastructure_assets":%d,' % len(client.get("/api/v1/assets").json()["assets"]) in text

def test_every_setting_is_in_the_guides():
    root = REPO / "KazakhAI_ML_Gemini"
    code = "".join(p.read_text(encoding="utf-8") for d in ("api", "src", "run.py")
                   for p in ([root / d] if d.endswith(".py") else (root / d).rglob("*.py")))
    settings = set(re.findall(r'(?:environ(?:\.get\(|\[)|_switch\()"([A-Z_0-9]+)"', code))
    assert {"DATABASE_URL", "BUCKET", "CDSE_CLIENT_SECRET", "SENTINEL_1", "PHOTOS", "MAPS"} <= settings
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
    assert client.get("/api/v1/health").json()["api_version"] == "3.6.0"
    assert '"api_version": "3.6.0"' in text and "What changed in 3.6.0" in text

def test_frontend_guide_describes_finds_and_incidents(client, db, monkeypatch):
    from test_candidates_api import ANNA, PASS, say, with_slicks
    monkeypatch.setenv("REVIEWER_KEYS", f"anna:{ANNA}")
    first, _ = with_slicks(db, "A", PASS, (42.0, 51.0, 28.0, 90), (42.1, 51.0, 3.0, 50))
    answer = say(client, first, "oil").json()
    find = client.get(f"/api/v1/candidates/{first}").json()
    detail = client.get(f"/api/v1/incidents/{answer['incident']['incident_id']}").json()
    history = client.get(f"/api/v1/candidates/{first}/reviews", headers={"X-API-Key": ANNA}).json()
    text = (REPO / "frontend_integ.md").read_text(encoding="utf-8")
    fields = [*answer, *answer["incident"], *find, *find["candidate"], *find["nearby"][0], *detail, *history["reviews"][0],
              *client.get("/api/v1/health").json()["reviewing"]]
    assert [field for field in fields if f'"{field}"' not in text] == []
    paths = [path for path in client.get("/openapi.json").json()["paths"] if "candidates" in path]
    assert len(paths) == 5 and [path for path in paths if path not in text] == []

def test_frontend_guide_describes_the_forecast(slick, db):
    text = (REPO / "frontend_integ.md").read_text(encoding="utf-8")
    body, animation = (slick.get(f"/api/v1/{page}?days=7").json() for page in (
        f"incidents/{slick.name}/forecast", f"forecast/trajectory/{slick.name}"))
    (incident, *_), (risk, *_) = (slick.get(f"/api/v1/{page}").json()[key] for page, key in (
        ("incidents", "incidents"), ("oil-gas/risk", "risk_scores")))
    fields = [*body, *body["forecast"][0], *body["shore"][0], *body["places"][0], *body["wind"], *animation,
              *animation["simulation_metadata"], *animation["animation_frames"][0], *incident, *incident["priority_factors"],
              *risk, *risk["asset"], *slick.get("/api/v1/health").json()["forecasts"]]
    assert [field for field in fields if f'"{field}"' not in text] == []
    assert body["attribution"] in text and all(f'"{label}"' in text for label in body["labels"])

def test_frontend_guide_describes_the_satellites(client, db):
    from test_images_api import DAY
    from tests_support import store_image
    store_image(db, "X", DAY)
    text = (REPO / "frontend_integ.md").read_text(encoding="utf-8")
    body, health = client.get("/api/v1/satellites").json(), client.get("/api/v1/health").json()
    fields = [*body, *body["satellites"][0], *body["satellites"][0]["finds"], *health, *health["images"],
              *health["active_models"], *health["photos"], *health["maps"]]
    assert [field for field in fields if f'"{field}"' not in text] == [] and "`POST /images`" in text

def owners_guide():
    return (REPO / "docs" / "connect-a-satellite.md").read_text(encoding="utf-8")

def test_the_call_in_the_guide_for_owners_works(client, tmp_path, monkeypatch):
    from test_received import send
    key = "kazsar-key-0123456789-abc"
    monkeypatch.setenv("SATELLITE_KEYS", f"kazsar-1:{key}")
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    (address,) = re.findall(r'"https://<address>(/api/v1/images\?[^"]+)"', owners_guide())
    told = dict(part.split("=") for part in address.split("?")[1].split("&"))
    send(tmp_path / "image.tif", values=told["values"], factor=float(told["factor"]))
    answer = client.post(address, content=(tmp_path / "image.tif").read_bytes(), headers={"X-API-Key": key})
    assert answer.status_code == 201, answer.text

def test_an_image_can_be_taken_out_as_the_hosting_guide_says(db):
    import psycopg
    from test_received_storage import FILE, NOW, outcome, received, say, slick
    (commands,) = re.findall(r"```sql\n(.+?)```", (REPO / "docs" / "deploy-railway.md").read_text(encoding="utf-8"), re.S)
    def take_out(name):
        db._run(commands.replace("<image_id>", name).replace("BEGIN;", "").replace("COMMIT;", ""))
    for name in ("WRONG", "ANSWERED", "RIGHT"):
        db.add_received(received(name), FILE, NOW)
        db.check_done(db.claim_check(NOW), outcome(slick(), slick()), NOW)
    take_out("WRONG")
    assert db.image("WRONG") is None and db.count_images() == {"stored": 2} and len(db.candidates()) == 4
    say(db, db.patches_of("ANSWERED")[0]["patch_id"], "unsure")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        take_out("ANSWERED")
    assert len(db.patches_of("ANSWERED")) == 2 and db.count_images() == {"stored": 2}

def test_example_keys_of_the_guide_for_owners_do_not_open_sending(monkeypatch):
    from api.auth import sending_problem
    (example,) = [line.strip() for line in owners_guide().splitlines() if line.strip().startswith("kazsar-1:")]
    monkeypatch.setenv("SATELLITE_KEYS", example)
    assert sending_problem() is not None

def test_guide_for_owners_has_every_parameter_and_every_answer(client):
    call, text = client.get("/openapi.json").json()["paths"]["/api/v1/images"]["post"], owners_guide()
    names = [f"| `{one['name']}` | {'yes' if one['required'] else 'no'} |" for one in call["parameters"]]
    codes = [f"`{code}`" for code in call["responses"] if code != "400"]
    assert [part for part in names + codes if part not in text] == []

def test_guide_for_owners_explains_every_refusal():
    """Each sentence that starts with a capital letter in the code is quoted in the guide, at least by its first words."""
    root, quoted = REPO / "KazakhAI_ML_Gemini", " ".join(re.findall(r'^\| ("[^|]+") \|', owners_guide(), re.M))
    code = (root / "src/images/received.py").read_text(encoding="utf-8")
    starts = re.findall(r'(?:ReceivedError|return)\(\s*f?"([^"{]{12,})', code)
    assert len(starts) >= 12
    assert [start for start in starts if " ".join(start.split()[:4]) not in quoted] == []

def test_example_keys_of_the_hosting_guide_do_not_open_reviewing(monkeypatch):
    from api.auth import reviewing_problem
    guide = (REPO / "docs" / "deploy-railway.md").read_text(encoding="utf-8")
    (example,) = [line.strip() for line in guide.splitlines() if line.strip().startswith("reviewer-1:")]
    monkeypatch.setenv("REVIEWER_KEYS", example)          # pasted as it is printed in the public repo
    assert reviewing_problem() is not None

def test_reviewers_are_told_how_to_undo_a_join(client):
    schema = client.get("/openapi.json").json()["components"]["schemas"]["ReviewRequest"]["properties"]
    guide = (REPO / "docs" / "deploy-railway.md").read_text(encoding="utf-8")
    assert "SLICK-<day of the image>-<patch_id>" in schema["incident_id"]["description"]
    assert "SLICK-<day of the image>-<patch_id>" in guide
