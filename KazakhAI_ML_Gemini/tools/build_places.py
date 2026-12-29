"""
Builds src/forecasting/places.geojson: the places on the Caspian that oil must not reach.

The result is committed. To build it again, for example with a newer release of the map:

    pip install pyarrow shapely
    python tools/build_places.py <empty folder for the downloads>

Ports, terminals and protected areas come from Overture Maps, which has them from OpenStreetMap
(© OpenStreetMap contributors, licence ODbL). Each one was chosen by hand below. The platforms of
Azeri-Chirag-Gunashli and Shah Deniz are not on that map. They were read from Sentinel-1 images:
bright points that stood at the same place in all four images of August and September 2026.
"""

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import pyarrow.compute as pc
import pyarrow.dataset
import pyarrow.fs
import pyarrow.parquet
import shapely
from rasterio.warp import transform

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.area.area import CRS  # noqa: E402
from src.forecasting.coast import SEA, whole_coast  # noqa: E402
from src.forecasting.reach import squares_near  # noqa: E402
from src.forecasting.settings import SETTINGS  # noqa: E402

TARGET = Path(__file__).resolve().parent.parent / "src" / "forecasting" / "places.geojson"
RELEASE = "2026-12-16.0"
FROM_MAP = "OpenStreetMap, through Overture Maps " + RELEASE
FROM_RADAR = "read from Sentinel-1 images of August and September 2026"
SIMPLER = 0.002         # degrees, about 200 m
PLATFORM = "oil drilling production platform"

# Our ID, name, kind, country, and the ID of the entry on the map.
ON_THE_MAP = [
    ("PLAT_KASHAGAN", "Kashagan field, D Island", "platform", "Kazakhstan", "fc08efbc-d7fc-30f6-a9bf-8c85c48c3254"),
    ("PLAT_KASHAGAN_A", "Kashagan field, A Island", "platform", "Kazakhstan", "93198c22-f7f9-3d5a-a0a6-fa14c427c287"),
    ("PLAT_SANGACHAL", "Sangachal oil terminal", "terminal", "Azerbaijan", "042d6941-ca46-37ad-b61b-c5907a2a118b"),
    ("TERM_DUBENDI", "Dubendi oil terminal", "terminal", "Azerbaijan", "e088386f-538b-30ac-8f1d-8a15abe23a1c"),
    ("TERM_KIYANLY", "Kiyanly condensate plant", "terminal", "Turkmenistan", "5b22ce66-e828-38a5-b2d5-e783e5d7fa57"),
    ("TERM_EKEREM", "Ekerem oil terminal", "terminal", "Turkmenistan", "cc3b2105-6397-3c35-84d6-22dde50ec978"),
    ("PORT_AKTAU", "Port of Aktau", "port", "Kazakhstan", "8d745d6a-2582-3828-9e54-b2070c8510a0"),
    ("PORT_KURYK", "Port of Kuryk", "port", "Kazakhstan", "190193ed-aeab-3ef1-a33d-cd0069bed1d7"),
    ("PORT_BAUTINO", "Bautino harbour", "port", "Kazakhstan", "dad17297-3a68-3e41-8085-9d80825d6c44"),
    ("PORT_BAKU", "Port of Baku (Alat)", "port", "Azerbaijan", "87ba552e-a5f2-369c-a423-62153e4be5fd"),
    ("PORT_TURKMENBASHI", "Port of Turkmenbashi", "port", "Turkmenistan", "a5d4abf7-3369-3eb3-a53a-9feb5be5e86e"),
    ("PORT_GARABOGAZ", "Port of Garabogaz", "port", "Turkmenistan", "6708174d-4e94-3759-9d2a-a0a96a978201"),
    ("PORT_MAKHACHKALA", "Port of Makhachkala", "port", "Russia", "d5ac719b-88ea-3402-ba2e-df82ae064567"),
    ("PORT_KAZANKA", "Port of Bandar-e Anzali", "port", "Iran", "0c579f97-edb5-36a3-85b5-4adc1c07368a"),
    ("PORT_NOWSHAHR", "Port of Nowshahr", "port", "Iran", "eaf6f89e-3d37-3cbb-9b84-dbccb791a6e8"),
    ("PORT_AMIRABAD", "Port of Amirabad", "port", "Iran", "5cd2f842-1456-37b7-aa8c-648cd6878dcc"),
    # The bus stop beside the channel is called "Water intake channel". The plant itself is 4 km inland.
    ("COOL_AKTAU_POWER", "Sea water intake of the MAEK plant, Aktau", "water_intake", "Kazakhstan",
     "8aea39cf-7b42-3603-9135-5ff80602952a"),
    ("WATER_TURKMENBASHI", "Turkmenbashi desalination plant", "water_intake", "Turkmenistan", "ac97d251-f10d-3c80-9d2b-df92e44ee7f0"),
    ("AREA_NORTH_CASPIAN", "State Reserved Zone of the northern Caspian", "protected_area", "Kazakhstan", "2ee12aa8-da2d-3a7d-ab2c-f4db016ab8f8"),
    ("AREA_AKZHAIYK", "Akzhaiyk State Nature Reserve", "protected_area", "Kazakhstan", "3e7ff994-fb41-32b6-b763-0d543021c721"),
    ("AREA_ZHANA_ZHER", "Zhana Zher State Reserve", "protected_area", "Kazakhstan", "2ba38648-2674-3651-b9a1-96ae7eaa010f"),
    ("AREA_AKTAU_BUZACHI", "Aktau-Buzachi Zoological Reserve", "protected_area", "Kazakhstan", "20141516-2e8f-3b07-a82f-4136aa9e725a"),
    ("AREA_KARAKIYA", "Karakiya-Karakol Zoological Reserve", "protected_area", "Kazakhstan", "657f34dc-32ac-31a1-93dc-5d16ac72ca6a"),
    ("AREA_ABSHERON", "Absheron National Park (Shah Dili)", "protected_area", "Azerbaijan", "af184d9c-35ff-3483-89ca-825aa46a066d"),
    ("AREA_GIZILAGAJ", "Gizilagaj State Reserve", "protected_area", "Azerbaijan", "33c55a72-9611-3d76-86aa-253e99fd7efb"),
    ("AREA_TURKMENBASHI", "Protected shoal in Turkmenbashi Bay", "protected_area", "Turkmenistan", "6e55d2f5-8d69-3f08-ac7d-2ad955141daa"),
    ("AREA_BIRD_ISLAND", "Artificial Bird Island, Turkmenbashi Bay", "protected_area", "Turkmenistan", "a25d854c-0496-3230-8f40-e17ecf5ffd78"),
    ("AREA_AGRAKHAN", "Agrakhan Reserve", "protected_area", "Russia", "b92ce48e-4c5c-39d8-9af3-d2016bbdc46d"),
    ("AREA_SULAK", "Sulak Lagoon", "protected_area", "Russia", "1ca578eb-67a8-3eb2-b83e-4171f77299dd"),
    ("AREA_SAMUR", "Samursky National Park", "protected_area", "Russia", "bfc25548-ee84-3268-96a3-4db2347ef433"),
    ("AREA_MIANKALEH", "Miankaleh Wildlife Refuge", "protected_area", "Iran", "ad645e0f-dcc5-353e-a25b-9af72c9a6ad4"),
    ("AREA_BOUJAGH", "Boujagh National Park", "protected_area", "Iran", "e5528c3a-710a-32e1-a3e5-50e2b2a803f6"),
    ("AREA_ALBORZ", "Central Alborz Protected Area", "protected_area", "Iran", "bf42aa0e-59af-332f-beff-4874486da805"),
    ("AREA_KHOSHKEH_DARAN", "Khoshkeh Daran National Monument", "protected_area", "Iran", "edd025b0-50b6-3a55-858b-96c87d61f25f"),
    ("AREA_GISUM", "Gisum National Park", "protected_area", "Iran", "6b50370f-2b27-359c-9a73-937c8f53a028"),
    ("AREA_LISAR", "Lisar Protected Area", "protected_area", "Iran", "629e9d10-2f92-3a1e-9c38-09f285b0c9fc"),
    ("AREA_LAVANDEVIL", "Lavandevil Wildlife Refuge", "protected_area", "Iran", "c564d698-70b1-3a14-b7d0-a0206fc59ed4"),
]
# Fields with many platforms on the map: west, south, east, north.
FIELDS = [
    ("PLAT_NEET_DASHLARI", "Oil Rocks (Neft Daşları)", "Azerbaijan", (50.68, 40.17, 50.98, 40.34)),
    ("PLAT_BAKU_ARCHIPELAGO", "Platforms of the Baku Archipelago", "Azerbaijan", (49.40, 39.50, 50.10, 40.20)),
    ("PLAT_CHELEKEN", "Platforms off Cheleken", "Turkmenistan", (52.45, 39.35, 53.05, 39.65)),
]
# Latitude and longitude, read from radar images.
READ = [
    ("PLAT_GGS", "Gunashli field", "Azerbaijan",
     [(40.217, 51.064), (40.206, 51.044), (40.206, 51.086), (40.193, 51.088), (40.171, 51.166)]),
    ("PLAT_CHIRAG", "Chirag field", "Azerbaijan", [(40.127, 51.221), (40.084, 51.238)]),
    ("PLAT_ARAL_CHIENG", "Azeri field", "Azerbaijan", [(40.055, 51.306), (40.031, 51.350), (40.021, 51.409), (40.019, 51.452)]),
    ("PLAT_SHAH_DENIZ", "Shah Deniz gas field", "Azerbaijan",
     [(39.897, 50.445), (39.885, 50.371), (39.861, 50.397), (39.838, 50.509)]),
]


def layer(folder: Path, kind: str) -> pyarrow.Table:
    """One layer of the map around the Caspian. It is downloaded once."""
    file = folder / f"{kind}-{RELEASE}.parquet"
    if not file.exists():
        proxy = urlparse(os.environ.get("HTTPS_PROXY", ""))
        through = {"proxy_options": {"scheme": proxy.scheme, "host": proxy.hostname, "port": proxy.port}} if proxy.hostname else {}
        store = pyarrow.fs.S3FileSystem(anonymous=True, region="us-west-2", **through)
        data = pyarrow.dataset.dataset(f"overturemaps-us-west-2/release/{RELEASE}/theme=base/type={kind}/", filesystem=store)
        near = ((pc.field("bbox", "xmin") < 55) & (pc.field("bbox", "xmax") > 46.5)
                & (pc.field("bbox", "ymin") < 47.5) & (pc.field("bbox", "ymax") > 36.3))
        pyarrow.parquet.write_table(data.to_table(columns=["id", "names", "geometry"], filter=near), file)
    return pyarrow.parquet.read_table(file)


def one_per_km(points: np.ndarray) -> list:
    """Platforms stand close together, so one in each square of about 1 km is enough."""
    _, first = np.unique(np.round(points / [0.012, 0.009]), axis=0, return_index=True)
    return points[np.sort(first)].tolist()


def main(folder: Path) -> None:
    entries, platforms = {}, []
    for table in (layer(folder, "land_use"), layer(folder, "infrastructure")):
        shapes = shapely.from_wkb(table["geometry"].to_numpy(zero_copy_only=False))
        for number, (entry, names) in enumerate(zip(table["id"].to_pylist(), table["names"].to_pylist())):
            entries[entry] = shapes[number]
            if names and PLATFORM in str(names):
                platforms.append(shapes[number].centroid.coords[0])
    platforms = np.unique(platforms, axis=0)

    found = []
    for place, name, kind, country, entry in ON_THE_MAP:
        shape = entries[entry]
        shape = shape.simplify(SIMPLER) if kind == "protected_area" else shape.centroid
        found.append((place, name, kind, country, shape, f"{FROM_MAP}, entry {entry}"))
    for place, name, country, (west, south, east, north) in FIELDS:
        there = (platforms >= [west, south]).all(axis=1) & (platforms <= [east, north]).all(axis=1)
        found.append((place, name, "platform", country, shapely.MultiPoint(one_per_km(platforms[there])), FROM_MAP))
    for place, name, country, places in READ:
        found.append((place, name, "platform", country, shapely.MultiPoint([(lon, lat) for lat, lon in places]), FROM_RADAR))

    features = []
    for place, name, kind, country, shape, source in sorted(found, key=lambda one: one[0]):
        geometry = json.loads(shapely.to_geojson(shapely.set_precision(shape, 0.0001)))
        zone = squares_near(geometry, SETTINGS["reach"]["place_km"])
        if not (whole_coast().kinds[zone] == SEA).any():
            raise SystemExit(f"{place} is too far from the sea of our map, so oil could never reach it.")
        middle = shape.centroid
        features.append({"type": "Feature", "geometry": geometry, "properties": {
            "id": place, "name": name, "kind": kind, "country": country, "source": source,
            "latitude": round(middle.y, 4), "longitude": round(middle.x, 4)}})
        print(f"{place}: {middle.y:.3f} N {middle.x:.3f} E, {shape.geom_type}, "
              f"{(whole_coast().kinds[zone] == SEA).sum() / 4:.0f} km2 of sea")
    lines = ",\n".join(json.dumps(feature, ensure_ascii=False) for feature in features)
    TARGET.write_text('{"type": "FeatureCollection", "features": [\n' + lines + "\n]}\n", encoding="utf-8")
    print(f"{len(features)} places, {TARGET.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
