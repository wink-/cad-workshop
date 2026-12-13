"""Geometric and schedule checks for architectural service routes and finishes."""

import unittest
from itertools import combinations

from shapely import box

from workshop.architecture import envelope, services


def job(**extra):
    level = {
        "id": "ground",
        "z_mm": 0,
        "height_mm": 2500,
        "wall_mm": 100,
        "slab_mm": 120,
        "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]],
    }
    return {
        "name": "services-check",
        "kind": "architecture",
        "units": "mm",
        "levels": [level, {**level, "id": "loft", "z_mm": 2620}],
        **extra,
    }


def fixture(uid, kind, at, level="ground"):
    return {"id": uid, "kind": kind, "level": level, "at_mm": at}


def route(uid, system, src, dst, *via):
    return {"id": uid, "system": system, "from": src, "to": dst, "via_mm": list(via)}


PARTITION = {
    "id": "mid",
    "level": "ground",
    "start": [3000, 100],
    "end": [3000, 3900],
    "thickness_mm": 100,
}


class ArchitectureServices(unittest.TestCase):
    def test_empty_schedules_and_standalone_fixture(self):
        empty = envelope.assemble(job())
        services.populate(empty)
        self.assertTrue(all(empty.tables[k] == [] for k in services.HEADERS))
        one = envelope.assemble(
            job(fixtures=[fixture("point1", "outlet", [600, 600, 800])])
        )
        services.populate(one)
        self.assertEqual(one.tables["fixtures.csv"][0]["id"], "point1")
        self.assertTrue(any("Unrouted" in warning for warning in one.warnings))

    def test_wall_areas_use_exposed_faces_and_correct_opening_multiplicity(self):
        design = job(
            partitions=[PARTITION],
            openings=[
                {
                    "id": "entry",
                    "wall": "mid",
                    "kind": "door",
                    "offset_mm": 500,
                    "width_mm": 900,
                    "height_mm": 2000,
                },
                {
                    "id": "window",
                    "wall": "ground-w1",
                    "kind": "window",
                    "offset_mm": 500,
                    "width_mm": 1200,
                    "height_mm": 1000,
                    "sill_mm": 900,
                },
            ],
            finishes={
                "floor": "sealed concrete",
                "ceiling": "paint",
                "interior": "gypsum",
                "exterior": "siding",
                "insulation": "wool",
                "insulation_mm": 80,
                "waste_percent": 10,
            },
        )
        model = envelope.assemble(design, {"loft": [box(1000, 1500, 2000, 3500)]})
        services.populate(model)
        finish = {
            (row["level"], row["surface"]): row for row in model.tables["finishes.csv"]
        }
        self.assertEqual(len(finish), 10)
        expected = {
            ("ground", "floor"): 21.66,
            ("ground", "ceiling"): 19.66,
            ("loft", "floor"): 20.04,
            ("loft", "ceiling"): 22.04,
            ("ground", "interior"): 61.7,
            ("ground", "exterior"): 48.8,
            ("ground", "insulation"): 47.8,
        }
        for k, v in expected.items():
            self.assertAlmostEqual(finish[k]["net_m2"], v)
            self.assertAlmostEqual(finish[k]["with_allowance_m2"], v * 1.1)
        self.assertEqual(finish["ground", "interior"]["deduction_m2"], 4.8)
        self.assertEqual(finish["ground", "insulation"]["net_m3"], 3.824)
        self.assertEqual(finish["ground", "insulation"]["with_allowance_m3"], 4.2064)
        self.assertEqual(finish["ground", "exterior"]["net_m3"], "")
        self.assertFalse(model.tables["fixtures.csv"])

    def test_risers_have_continuous_lengths_and_clear_slab_geometry(self):
        design = job(
            fixtures=[
                fixture("panel", "panel", [500, 800, 1000]),
                fixture("outlet", "outlet", [500, 800, 800], "loft"),
                fixture("socket", "outlet", [2000, 1000, 800], "loft"),
                fixture("valve", "manifold", [3500, 3200, 650]),
                fixture("basin", "sink", [4300, 3200, 650]),
            ],
            routes=[
                route("rise", "power", "panel", "outlet"),
                route("feed", "power", "outlet", "socket", [2000, 800, 800]),
                route("water", "cold", "valve", "basin"),
            ],
        )
        model = envelope.assemble(design)
        first = len(model.elements)
        services.populate(model)
        for filename, columns in services.HEADERS.items():
            for row in model.tables[filename]:
                self.assertEqual(list(row), columns.split())
        segments = model.tables["routes.csv"]
        self.assertEqual([r["length_mm"] for r in segments], [2420, 1500, 200, 800])
        self.assertEqual(segments[1]["z1_mm"], 3420)
        totals = model.tables["service-lengths.csv"]
        self.assertEqual(
            totals,
            [
                {
                    "trade": "electrical",
                    "system": "power",
                    "routes": 2,
                    "segments": 3,
                    "length_m": 4.12,
                },
                {
                    "trade": "plumbing",
                    "system": "cold",
                    "routes": 1,
                    "segments": 1,
                    "length_m": 0.8,
                },
            ],
        )
        symbols = model.elements[first:]
        risers = [e for e in symbols if e.props.get("route") == "rise"]
        self.assertEqual(
            [(e.bounds[2], e.bounds[5]) for e in risers], [(1040, 2500), (2620, 3380)]
        )
        self.assertTrue(any("slabs" in warning for warning in model.warnings))
        for a, b in combinations(symbols, 2):
            z = min(a.bounds[5], b.bounds[5]) - max(a.bounds[2], b.bounds[2])
            if z > 0:
                self.assertAlmostEqual(a.footprint.intersection(b.footprint).area, 0)

    def test_horizontal_run_cannot_cross_a_partition_or_leave_a_concave_level(self):
        design = job(
            partitions=[PARTITION],
            fixtures=[
                fixture("a", "panel", [1000, 3200, 1000]),
                fixture("b", "light", [5000, 3200, 1000]),
            ],
            routes=[route("run", "lighting", "a", "b")],
        )
        with self.assertRaisesRegex(ValueError, "crosses a wall"):
            services.populate(envelope.assemble(design))
        del design["partitions"]
        design["levels"] = design["levels"][:1]
        design["levels"][0]["outline"] = [
            [0, 0],
            [6000, 0],
            [6000, 4000],
            [4000, 4000],
            [4000, 2000],
            [2000, 2000],
            [2000, 4000],
            [0, 4000],
        ]
        with self.assertRaisesRegex(ValueError, "crosses a wall"):
            services.populate(envelope.assemble(design))

    def test_spatial_clashes_and_grade_separated_crossings(self):
        ports = [
            fixture("a", "panel", [500, 1000, 1200]),
            fixture("b", "outlet", [2000, 1000, 1200]),
            fixture("c", "manifold", [1000, 500, 1200]),
            fixture("d", "sink", [1000, 2000, 1200]),
        ]
        design = job(
            fixtures=ports,
            routes=[
                route("branch", "power", "a", "b"),
                route("pipe", "cold", "c", "d"),
            ],
        )
        with self.assertRaisesRegex(ValueError, "overlap"):
            services.populate(envelope.assemble(design))
        ports[2]["at_mm"][2] = 900
        ports[3]["at_mm"][2] = 900
        services.populate(envelope.assemble(design))

    def test_invalid_input_never_silently_changes_the_route_or_allowances(self):
        a = fixture("a", "panel", [500, 500, 1000])
        b = fixture("b", "light", [1000, 1000, 1200])
        cases = [
            ({"fixtures": [a, a]}, "Duplicate fixture"),
            ({"fixtures": [fixture("o", "outlet", [800, 800, 10])]}, "crosses floor"),
            (
                {"fixtures": [fixture("o", "faucet", [800, 800, 50])]},
                "Unsupported fixture",
            ),
            (
                {"fixtures": [a, b], "routes": [route("r", "cold", "a", "b")]},
                "Incompatible",
            ),
            (
                {"fixtures": [a, b], "routes": [route("r", "power", "a", "missing")]},
                "known fixtures",
            ),
            (
                {"fixtures": [a, b], "routes": [route("r", "power", "a", "b")]},
                "one changing axis",
            ),
            (
                {
                    "fixtures": [a, b],
                    "routes": [
                        route(
                            "r", "power", "a", "b", [800, 500, 1000], [1000, 500, 1000]
                        )
                    ],
                },
                "Redundant",
            ),
            ({"finishes": {"insulation": "wool"}}, "together"),
            ({"finishes": {"insulation": "wool", "insulation_mm": 101}}, "at most"),
            ({"finishes": {"floor": "paint", "waste_percent": -1}}, "at least"),
            ({"finishes": {"walll": "paint"}}, "Unexpected fields"),
        ]
        for case, message in cases:
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, message):
                services.populate(envelope.assemble(job(**case)))
