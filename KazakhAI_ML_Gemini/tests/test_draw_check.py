"""The tool that draws a check for a person."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import rasterio

from test_check import CAPTURED, KM, stored  # noqa: F401  (a fixture)
from tests_support import store_image

ROOT = Path(__file__).resolve().parent.parent

def draw(database_url, folder, name):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "draw_check.py"), name, str(folder / "out")],
                          capture_output=True, text=True, timeout=60,
                          env={"DATABASE_URL": database_url, "IMAGE_DIR": str(folder / "images"), "PATH": ""})

def test_patches_are_drawn(stored, db, database_url, tmp_path):  # noqa: F811
    from src.detection.check import check_image
    stored.db[10 * KM:30 * KM, 20 * KM:21 * KM] -= 5
    store_image(db, "A", CAPTURED)
    saved = stored.save()
    db._run("UPDATE images SET file_key = %s, file_sha256 = %s", (saved["file_key"], saved["file_sha256"]))
    image = db.claim_check(CAPTURED)
    db.check_done(image, check_image(image), CAPTURED)
    done = draw(database_url, tmp_path, "A")
    assert done.returncode == 0, done.stderr
    (patch,) = db.patches_of("A")
    assert done.stdout.startswith(f"{patch['patch_id']}.png  score {patch['score']}")
    assert {file.name for file in (tmp_path / "out").iterdir()} == {"A.png", f"{patch['patch_id']}.png"}
    with rasterio.open(tmp_path / "out" / "A.png") as file:
        colours = file.read()
    assert colours.shape == (3, 500, 500)
    red = (colours[0] == 255) & (colours[1] == 40)
    rows, columns = np.nonzero(red)
    # The rim runs around the line, which is 1 km wide and 20 km long, in points of 80 m.
    assert 120 <= rows.min() < 126 and 374 < rows.max() <= 381 and 245 <= columns.min() and columns.max() <= 267
    assert not red[200, 256]

def test_unchecked_image_is_refused(db, database_url, tmp_path):
    done = draw(database_url, tmp_path, "NONE")
    assert done.returncode == 1 and done.stderr.strip().endswith("Image NONE has not been checked.")
