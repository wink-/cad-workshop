"""Synthetic parcel, terrain, clearance and georeferencing checks."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from shapely import Polygon, union_all

from workshop.architecture import site
from workshop.architecture.types import Level, Model, box

BOUNDARY = [[0, 0], [20000, 0], [20000, 15000], [0, 15000]]


def model(**options):
    floor = Level(
        "main",
        0,
        2400,
        150,
        120,
        ((4000, 3000), (14000, 3000), (14000, 9000), (4000, 9000)),
    )
    data = {"boundary": BOUNDARY, "setbacks": [2000, 2000, 1000, 3000]} | options
    return Model({"site": data}, {floor.id: floor})


class Parcel(TestCase):
    def test_decks_and_outside(self):
        m = model()
        m.add(box("covered", "porch", "main", "wood", 6000, 1000, 0, 6000, 2000, 120))
        m.add(box("platform", "deck", "main", "wood", 4000, 9000, 0, 5000, 7000, 120))
        site.populate(m)
        summary = m.tables["site.csv"][0]
        self.assertEqual(summary["area_m2"], 300)
        self.assertEqual(summary["buildable_m2"], 180)
        self.assertEqual(summary["footprint_m2"], 107)
        self.assertEqual(summary["outside_m2"], 5)
        self.assertEqual(summary["encroachment_m2"], 16)
        self.assertEqual(summary["status"], "violation")
        self.assertEqual(m.tables["setbacks.csv"][0]["residual_mm"], -1000)
        self.assertTrue(any("outside" in warning for warning in m.warnings))
        self.assertEqual(len(m.warnings), 3)
        for name, keys in site.HEADERS.items():
            for row in m.tables[name]:
                self.assertEqual(list(row), keys.split())

    def test_exact_clearance_and_no_space(self):
        m = model(setbacks=3000)
        site.populate(m)
        self.assertEqual(m.tables["site.csv"][0]["status"], "clear")
        self.assertEqual(m.warnings, [])
        m = model(setbacks=9000)
        site.populate(m)
        self.assertTrue(site.plan(m)["buildable"].is_empty)
        self.assertEqual(m.tables["site.csv"][0]["encroachment_m2"], 60)

    def test_clipped_slope_on_concave_parcel(self):
        def z(x, y):
            return 100 + 0.1 * x - 0.2 * y

        points = [[x, y, z(x, y)] for x in (-1000, 22000) for y in (-1000, 21000)]
        parcel = [
            [0, 0],
            [20000, 0],
            [20000, 7000],
            [16000, 7000],
            [16000, 15000],
            [0, 15000],
        ]
        m = model(terrain=points, boundary=parcel, setbacks=0)
        site.populate(m)
        triangles = site.terrain(m)
        top = []
        for triangle in triangles:
            poly = Polygon([p[:2] for p in triangle])
            self.assertTrue(poly.exterior.is_ccw)
            top.append(poly)
            for x, y, elevation in triangle:
                self.assertAlmostEqual(elevation, z(x, y))
        self.assertAlmostEqual(
            union_all(top).symmetric_difference(Polygon(parcel)).area, 0
        )
        summary = m.tables["site.csv"][0]
        self.assertAlmostEqual(summary["terrain_m2"], 268 * math.sqrt(1.05), places=5)
        self.assertAlmostEqual(summary["max_grade_percent"], math.sqrt(500), places=4)

    def test_partial_survey(self):
        m = model(terrain=[[0, 0, -10], [20000, 0, 20], [0, 15000, 70]])
        site.populate(m)
        self.assertIn("50.00%", m.warnings[0])
        self.assertEqual(len(site.terrain(m)), 1)

    def test_local_and_projected(self):
        with TemporaryDirectory(prefix="survey ") as tmp:
            path = Path(tmp) / "site.geojson"
            m = model(terrain=[[0, 0, -380], [20000, 0, 0], [0, 15000, 400]])
            site.write(path, m)
            self.assertIsNone(site.verify(path, m)["epsg"])
            self.assertIsNone(json.loads(path.read_bytes())["crs"])
            m.data["site"].update(epsg=32618, origin_m=[500000, 4500000, 100])
            site.write(path, m)
            info = site.verify(path, m)
            self.assertEqual(info["counts"]["spot"], 3)
            self.assertEqual(info["epsg"], 32618)
            payload = json.loads(path.read_bytes())
            spot = next(f for f in payload["features"] if f["id"] == "p1")
            self.assertEqual(spot["geometry"]["coordinates"], [500000, 4500000, 99.62])
            spot["geometry"]["coordinates"][2] += 1
            path.write_text(json.dumps(payload), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "GeoJSON"):
                site.verify(path, m)
            empty = Model({})
            site.populate(empty)
            site.write(path, empty)
            self.assertEqual(site.verify(path, empty)["features"], 0)
            self.assertIsNone(site.plan(empty))
            self.assertEqual(site.terrain(empty), [])

    def test_bad_parcel_and_survey(self):
        for edit in (
            {"boundary": [[0, 0], [8, 8], [0, 8], [8, 0]]},
            {"boundary": [*BOUNDARY, BOUNDARY[0]]},
            {"setbacks": -1},
            {"setbacks": [0, 0]},
            {"terrain": [[1, 2, 3], [1, 2, 5], [2, 4, 8]]},
            {"terrain": [[0, 0, 1], [1, 1, 2], [2, 2, 3]]},
            {"terrain": [[0, 0, 7], [4, 0, 2], [0, 4, float("nan")]]},
            {"epsg": 4326, "origin_m": [0, 0, 0]},
            {"epsg": 32618},
            {"other": 1},
        ):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                site.populate(model(**edit))
