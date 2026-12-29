from fetch_photos import BANDS, tile_files


def names(scene, tile, waves):
    folders = [metres for metres, _ in BANDS]
    return [f"MADOS/Scene_{scene}/{m}/Scene_{scene}_L2R_rhorc_{w}_{tile}.tif" for m, w in zip(folders, waves)] + [
        f"MADOS/Scene_{scene}/10/Scene_{scene}_L2R_cl_{tile}.tif", f"MADOS/Scene_{scene}/10/Scene_{scene}_L2R_rgb_{tile}.png"]


def test_bands_of_both_satellites_are_found_in_the_right_order():
    a = names(7, 1, (443, 492, 560, 665, 704, 740, 783, 833, 865, 1614, 2202))
    b = names(12, 3, (442, 492, 559, 665, 704, 739, 780, 833, 864, 1610, 2186))
    tiles = tile_files([*reversed(a), *b])
    assert list(tiles) == ["Scene_7_1", "Scene_12_3"]
    assert tiles["Scene_7_1"] == a[:12] and tiles["Scene_12_3"] == b[:12]
