"""Roof slopes, cladding closures, exterior coverage and STEP solids."""

from collections import Counter
from itertools import combinations
from math import dist, hypot
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from shapely import Point, Polygon, union_all
from shapely.affinity import rotate

from workshop.architecture import roofs, solids
from workshop.architecture.types import Level, Model

RECT = ((0, 0), (7315.2, 0), (7315.2, 10972.8), (0, 10972.8))
ELL = ((0, 0), (8000, 0), (8000, 3000), (3500, 3000), (3500, 7000), (0, 7000))
TEE = (
    (0, 0),
    (8000, 0),
    (8000, 3000),
    (5500, 3000),
    (5500, 8000),
    (2000, 8000),
    (2000, 3000),
    (0, 3000),
)


def design(style, outline=RECT, **options):
    cfg = {
        "id": "main",
        "style": style,
        "level": "loft",
        "pitch": 10,
        "overhang_mm": 300,
    } | options
    level = Level("loft", 3048, 2438.4, 200, 140, outline)
    model = Model({"roofs": [cfg]}, {"loft": level})
    roofs.populate(model)
    return model


def surface_z(facet, x, y):
    nx, ny, nz = facet.area_vector
    a, b, c = facet.bottom[0]
    return c - ((x - a) * nx + (y - b) * ny) / nz


class RoofProfiles(TestCase):
    def check_coverage(self, model):
        rows = model.tables["roofs.csv"]
        faces = [e for e in model.elements if e.role == "roof"]
        ends = [e for e in model.elements if e.role == "roof-infill"]
        self.assertEqual(len(rows), len(faces))
        plan = model.levels["loft"].polygon.buffer(
            model.data["roofs"][0]["overhang_mm"], join_style="mitre"
        )
        projected = union_all([f.footprint for f in faces])
        self.assertLess(projected.symmetric_difference(plan).area, 0.001)
        self.assertAlmostEqual(sum(r["plan_m2"] for r in rows), plan.area / 1e6)
        for part, row in zip(faces, rows):
            self.assertEqual(tuple(row), tuple(roofs.HEADERS["roofs.csv"].split()))
            self.assertEqual(part.id, row["id"])
            self.assertAlmostEqual(row["area_m2"], hypot(*part.area_vector) / 1e6)
            self.assertAlmostEqual(
                part.volume / 1e6, row["plan_m2"] * row["thickness_mm"]
            )
            self.assertAlmostEqual(row["eave_mm"], 5486.4)
        for a, b in combinations(faces, 2):
            seam = a.footprint.intersection(b.footprint)
            self.assertLess(seam.area, 1e-5)
            if seam.length > 1:
                mid = seam.interpolate(0.5, normalized=True)
                self.assertAlmostEqual(
                    surface_z(a, mid.x, mid.y), surface_z(b, mid.x, mid.y), places=5
                )
        for end in ends:
            # All vertices above eave height land exactly on the roof underside.
            for x, y, z in end.points:
                if z > 5486.4 + 1e-6:
                    hits = [
                        f for f in faces if f.footprint.distance(Point(x, y)) < 1e-5
                    ]
                    self.assertTrue(hits)
                    for f in hits:
                        self.assertAlmostEqual(surface_z(f, x, y), z, places=5)
        edges = model.tables["roof-edges.csv"]
        seen = set()
        facets = {f.id: f for f in faces}
        for edge in edges:
            self.assertEqual(
                tuple(edge), tuple(roofs.HEADERS["roof-edges.csv"].split())
            )
            points = tuple(
                tuple(edge[f"{axis}{n}_mm"] for axis in "xyz") for n in (1, 2)
            )
            self.assertNotIn(points, seen)
            seen.add(points)
            self.assertAlmostEqual(edge["length_mm"], dist(*points))
            for uid in (edge["facet1"], edge["facet2"]):
                if not uid:
                    continue
                facet = facets[uid]
                for x, y, z in points:
                    self.assertLess(
                        facet.footprint.boundary.distance(Point(x, y)), 1e-5
                    )
                    self.assertAlmostEqual(
                        surface_z(facet, x, y) + facet.vector[2], z, places=5
                    )
        # A joined edge contributes to two perimeters but has one schedule row.
        perimeter = sum(
            dist(a, b) for f in faces for a, b in zip(f.top, f.top[1:] + f.top[:1])
        )
        total = sum(e["length_mm"] * (2 if e["facet2"] else 1) for e in edges)
        self.assertAlmostEqual(total, perimeter, places=4)
        return faces, ends

    def test_edge_classification_and_lengths(self):
        garage = design("gambrel", ridge_axis="y")
        rows = garage.tables["roof-edges.csv"]
        self.assertEqual(
            Counter(r["type"] for r in rows),
            {"rake": 8, "eave": 2, "break": 2, "ridge": 1},
        )
        ridge = next(edge for edge in rows if edge["type"] == "ridge")
        self.assertAlmostEqual(ridge["length_mm"], 11572.8)
        self.assertAlmostEqual(ridge["z1_mm"], 7720)
        for style, outline, kind, n in [
            ("hip", RECT, "hip", 4),
            ("lean-to", RECT, "high-edge", 1),
            ("intersecting", ELL, "valley", 1),
            ("intersecting", TEE, "valley", 2),
        ]:
            edges = design(style, outline).tables["roof-edges.csv"]
            self.assertEqual(sum(row["type"] == kind for row in edges), n)

    def test_gambrel_breaks_and_area(self):
        model = design("gambrel", ridge_axis="y", upper_pitch=4, break_fraction=0.5)
        faces, ends = self.check_coverage(model)
        self.assertEqual((len(faces), len(ends)), (4, 2))
        self.assertTrue(all(len(e.bottom) == 5 for e in ends))
        self.assertAlmostEqual(max(e.bounds[5] for e in ends), 7620)
        self.assertAlmostEqual(max(e.bounds[5] for e in faces), 7720)
        self.assertAlmostEqual(min(e.bounds[2] for e in faces), 5236.4)
        self.assertAlmostEqual(
            max(e.bounds[5] for e in faces if e.props["pitch"] == 10), 7110.4
        )
        half = 1828.8
        expected = (
            2
            * (hypot(half + 300, (half + 300) * 10 / 12) + hypot(half, half / 3))
            * (10972.8 + 600)
        )
        self.assertAlmostEqual(sum(e.props["area_m2"] for e in faces), expected / 1e6)
        alternative = design(
            "gambrel", ridge_axis="x", upper_pitch=3, break_fraction=0.3, pitch=15
        )
        self.check_coverage(alternative)
        self.assertAlmostEqual(
            max(e.bounds[5] for e in alternative.elements),
            5586.4 + 5486.4 * (0.3 * 15 + 0.7 * 3) / 12,
        )

    def test_hip_ridge_and_square_pyramid(self):
        faces, ends = self.check_coverage(design("hip", pitch=6))
        self.assertFalse(ends)
        self.assertEqual(sorted(len(e.bottom) for e in faces), [3, 3, 4, 4])
        ridge = {
            (x, y)
            for e in faces
            for x, y, z in e.bottom
            if abs(z - (5486.4 + 7315.2 / 4)) < 1e-5
        }
        self.assertEqual(ridge, {(3657.6, 3657.6), (3657.6, 7315.2)})
        square = ((0, 0), (4000, 0), (4000, 4000), (0, 4000))
        faces, ends = self.check_coverage(design("hip", square))
        self.assertEqual([len(e.bottom) for e in faces], [3] * 4)

    def test_high_wall_bevel_and_cardinal_directions(self):
        for side in ("north", "south", "east", "west"):
            with self.subTest(side=side):
                faces, ends = self.check_coverage(
                    design("lean-to", high_side=side, pitch=3, overhang_mm=0)
                )
                self.assertEqual((len(faces), len(ends)), (1, 3))
                wall = next(e for e in ends if len(e.bottom) == 4)
                dx, dy = (
                    (7315.2, 10972.8)
                    if side in ("north", "south")
                    else (10972.8, 7315.2)
                )
                self.assertAlmostEqual(wall.bounds[5], 5486.4 + dy / 4)
                self.assertAlmostEqual(
                    wall.volume / 1e6, (dx - 280) * 140 * (dy - 70) / 4 / 1e6
                )

    def test_gable_ends(self):
        faces, ends = self.check_coverage(
            design("gable", pitch=6, thickness_mm=70, overhang_mm=0)
        )
        self.assertEqual((len(faces), len(ends)), (2, 2))
        for e in ends:
            self.assertAlmostEqual(e.volume / 1e6, 10972.8**2 / 8 * 140 / 1e6)
        self.assertAlmostEqual(
            max(p.bounds[5] for p in faces), 5486.4 + 10972.8 / 4 + 70
        )

    def test_l_and_t_wings_rotate_with_plan(self):
        for outline, n in ((ELL, 2), (TEE, 3)):
            for theta in (0, 90, 180, 270):
                with self.subTest(outline=outline, rotation=theta):
                    ring = tuple(
                        rotate(Polygon(outline), theta, origin=(0, 0)).exterior.coords
                    )[:-1]
                    faces, ends = self.check_coverage(
                        design("intersecting", ring, pitch=6)
                    )
                    self.assertEqual(len(ends), n)
                    self.assertAlmostEqual(
                        max(p.bounds[5] for p in faces), 5586.4 + 1750 * 0.5
                    )
                    if not theta:
                        # The valley is the diagonal from the re-entrant corner.
                        x, y = (3000, 2500) if n == 2 else (2500, 2500)
                        hits = [p for p in faces if p.footprint.covers(Point(x, y))]
                        self.assertEqual(len(hits), 2)
                        self.assertAlmostEqual(surface_z(hits[0], x, y), 5486.4 + 250)

    def test_step_readback_and_no_clashes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "roof.step"
            for style, outline in (
                ("hip", RECT),
                ("gambrel", RECT),
                ("gable", RECT),
                ("lean-to", RECT),
                ("intersecting", ELL),
                ("intersecting", TEE),
            ):
                with self.subTest(style=style, outline=outline):
                    model = design(style, outline)
                    solids.write(path, model)
                    report = solids.verify(path, model)
                    self.assertEqual(report["step_solids"], len(model.elements))
                    self.assertEqual(report["clashes"], 0)

    def test_reject_ambiguous_geometry(self):
        for style, args in [
            ("flat", {}),
            ("hip", {"pitch": False}),
            ("gable", {"pitch": float("nan")}),
            ("gambrel", {"upper_pitch": 10}),
            ("gambrel", {"break_fraction": 1}),
            ("lean-to", {"high_side": "up"}),
            ("hip", {"ridge_axis": "x"}),
            ("gable", {"level": "missing"}),
            ("gable", {"overhang_mm": -2}),
            ("gable", {"thickness_mm": 0}),
            ("gable", {"extra": 10}),
            ("intersecting", {}),
            ("hip", {"outline": TEE}),
            (
                "intersecting",
                {
                    "outline": (
                        (0, 0),
                        (6000, 0),
                        (6000, 5000),
                        (4500, 5000),
                        (4500, 2000),
                        (1500, 2000),
                        (1500, 5000),
                        (0, 5000),
                    )
                },
            ),
        ]:
            with self.subTest(style=style, options=args), self.assertRaises(ValueError):
                design(style, **args)
        empty = Model({})
        roofs.populate(empty)
        self.assertEqual(empty.tables, {"roofs.csv": [], "roof-edges.csv": []})
