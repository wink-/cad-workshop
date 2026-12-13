"""Coordinated stairs, guard runs, porch roof and deck datums."""

import json
import math
from unittest import TestCase

from shapely import Polygon, box, union_all

from workshop.architecture import access, envelope, solids


def project():
    ring = [[0, 0], [7315.2, 0], [7315.2, 10972.8], [0, 10972.8]]
    return {
        "name": "access",
        "kind": "architecture",
        "units": "mm",
        "levels": [
            {
                "id": "ground",
                "z_mm": 0,
                "height_mm": 2848,
                "wall_mm": 180,
                "slab_mm": 150,
                "outline": ring,
            },
            {
                "id": "loft",
                "z_mm": 3048,
                "height_mm": 2438.4,
                "wall_mm": 180,
                "slab_mm": 200,
                "outline": ring,
            },
        ],
        "stairs": [
            {
                "id": "main-stair",
                "level": "ground",
                "to": "loft",
                "direction": "north",
                "start": [5700, 1700],
                "width": 1120,
                "treads": 17,
                "going": 270,
            }
        ],
        "porches": [
            {
                "id": "east-porch",
                "level": "ground",
                "edge": 2,
                "offset": 7200,
                "span": 3400,
                "depth": 2200,
                "gate": 1200,
            }
        ],
        "decks": [
            {
                "id": "rear",
                "level": "ground",
                "edge": 3,
                "offset": 500,
                "span": 4200,
                "depth": 2400,
            }
        ],
        "railings": [
            {
                "id": "short-rail",
                "level": "loft",
                "start": [900, 3000],
                "end": [2500, 4200],
                "height": 990,
            }
        ],
    }


def make(data):
    model = envelope.assemble(data, access.slab_holes)
    access.populate(model)
    return model


class ArchitectureAccess(TestCase):
    def test_floor_cut_treads_and_landings(self):
        model = make(project())
        self.assertEqual(access.slab_holes(model, "ground"), [])
        (hole,) = access.slab_holes(model, model.levels["loft"])
        self.assertTrue(hole.equals(box(5660, 1660, 6860, 6290)))
        upper = union_all(
            [
                e.footprint
                for e in model.elements
                if e.level == "loft" and e.role == "slab"
            ]
        )
        self.assertEqual(hole.intersection(upper).area, 0)
        self.assertTrue(upper.covers(box(5700, 6290, 6820, 7490)))
        (row,) = model.tables["stairs.csv"]
        self.assertEqual([row["x_mm"], row["y_mm"]], [6260, 1700])
        self.assertEqual(row["run_mm"], 4590)
        self.assertEqual(row["risers"], 18)
        self.assertEqual(row["clear_width_mm"], 1020)
        self.assertAlmostEqual(row["rise_mm"] * row["risers"], 3048)
        self.assertTrue(Polygon(json.loads(row["hole_xy_mm"])).equals(hole))
        steps = [e for e in model.elements if e.role == "stair-tread"]
        self.assertEqual(len(steps), 17)
        for i, tread in enumerate(steps, 1):
            self.assertAlmostEqual(tread.bounds[5], i * 3048 / 18)
            self.assertAlmostEqual(tread.bounds[1], 1700 + (i - 1) * 270)
            self.assertTrue(hole.covers(tread.footprint))
        self.assertEqual(steps[-1].bounds[4], 6290)
        for key, header in access.HEADERS.items():
            self.assertTrue(model.tables[key])
            for row in model.tables[key]:
                self.assertEqual(list(row), header.split())

    def test_rails_platforms_and_zero_overlaps(self):
        model = make(project())
        by_id = {e.id: e for e in model.elements}
        self.assertEqual(
            by_id["east-porch"].bounds, (7315.2, 7200, -150, 9515.2, 10600, 0)
        )
        self.assertEqual(
            by_id["rear"].bounds, (2615.2, 10972.8, -150, 6815.2, 13372.8, 0)
        )
        deck, porch = model.tables["platforms.csv"]
        self.assertEqual(deck["roof_area_m2"], 0)
        self.assertAlmostEqual(porch["roof_area_m2"], 2.2 * 3.4 * math.hypot(1, 2 / 12))
        self.assertAlmostEqual(porch["beam_headroom_mm"], 2750 - 2200 / 6 - 100 - 150)
        roof = by_id["east-porch-roof"]
        self.assertAlmostEqual(roof.volume, 2200 * 3400 * 100, delta=1e-4)
        self.assertAlmostEqual(roof.bounds[5], 2750)
        self.assertAlmostEqual(roof.bounds[2], 2750 - 2200 / 6 - 100)
        outer = box(9415.2, 8300, 9515.2, 9500)
        for e in model.elements:
            if e.role in ("guard", "handrail", "railing-post", "porch-post"):
                self.assertAlmostEqual(outer.intersection(e.footprint).area, 0)
        runs = model.tables["railings.csv"]
        self.assertEqual(len(runs), 13)
        for row in runs:
            start, end = [json.loads(row[k]) for k in ("start_xyz_mm", "end_xyz_mm")]
            self.assertAlmostEqual(math.dist(start, end), row["length_mm"])
            self.assertEqual(row["posts"], row["panels"] + 1)
            if row["kind"] == "flight":
                self.assertAlmostEqual(start[2], 3048 / 18 + 920)
                self.assertAlmostEqual(end[2], 3048 + 920)
            if row["id"] == "short-rail":
                self.assertEqual(row["length_mm"], 2000)
                self.assertAlmostEqual(start[2], 3048 + 990)
        shapes = {e.id: solids.solid(e) for e in model.elements}
        for e in model.elements:
            self.assertTrue(shapes[e.id].is_valid, e.id)
            self.assertTrue(
                math.isclose(e.volume, shapes[e.id].volume, rel_tol=1e-8), e.id
            )
        self.assertEqual(solids.clashes(model.elements, shapes), [])

    def test_thin_floor_zone_closes_last_rise(self):
        data = project()
        data["levels"][1]["slab_mm"] = 100
        data["levels"][0]["height_mm"] = 2948
        m = make(data)
        closure = next(e for e in m.elements if e.id == "main-stair-riser-18")
        self.assertAlmostEqual(closure.bounds[2], 3048 - 3048 / 18)
        self.assertAlmostEqual(closure.bounds[5], 2948)

    def test_all_stair_axes_and_empty_tables(self):
        for direction, forward in access.DIRECTIONS.items():
            with self.subTest(direction=direction):
                data = project()
                for lev in data["levels"]:
                    lev["outline"] = [[0, 0], [14000, 0], [14000, 14000], [0, 14000]]
                data["stairs"][0].update(start=[7000, 7000], direction=direction)
                model = make(data)
                row = model.tables["stairs.csv"][0]
                last = next(e for e in model.elements if e.id == "main-stair-tread-17")
                x, y = last.footprint.centroid.coords[0]
                self.assertAlmostEqual(x - row["x_mm"], forward[0] * 16.5 * 270)
                self.assertAlmostEqual(y - row["y_mm"], forward[1] * 16.5 * 270)
        data = project()
        for key in ("stairs", "railings", "porches", "decks"):
            del data[key]
        model = make(data)
        for key in access.HEADERS:
            self.assertEqual(model.tables[key], [])

    def test_reject_bad_dimensions_and_obstructions(self):
        for field, changes, reason in (
            ("stairs", {"direction": "up"}, "direction"),
            ("stairs", {"to": "ground"}, "next level"),
            ("stairs", {"start": [5700, 250]}, "landing"),
            ("stairs", {"treads": True}, "whole stair treads"),
            ("stairs", {"start": [0, math.inf]}, "finite number"),
            ("decks", {"edge": 0}, "perimeter edge"),
            ("decks", {"level": "basement"}, "Unknown level"),
            ("decks", {"pitch": 2}, "Unexpected fields"),
            ("decks", {"id": "main-stair"}, "Duplicate access"),
            ("porches", {"gate": 3300}, "guards"),
            ("porches", {"pitch": 14}, "roof or beam"),
            ("porches", {"offset": 9000}, "host wall"),
            ("railings", {"end": [6000, 3000]}, "interior slab"),
            ("railings", {"end": [900, 3000]}, "too short"),
        ):
            with self.subTest(changes), self.assertRaisesRegex(ValueError, reason):
                data = project()
                data[field][0].update(changes)
                make(data)

    def test_clashing_stairs_platforms_and_partitions(self):
        data = project()
        data["stairs"].append(dict(data["stairs"][0], id="second"))
        with self.assertRaisesRegex(ValueError, "Overlapping stair"):
            make(data)
        data = project()
        data["decks"][0].update(edge=2, offset=4000)
        with self.assertRaisesRegex(ValueError, "Overlapping deck"):
            make(data)
        data = project()
        data["partitions"] = [
            {
                "id": "divider",
                "level": "ground",
                "start": [5500, 1200],
                "end": [6900, 1200],
                "thickness_mm": 80,
            }
        ]
        with self.assertRaisesRegex(ValueError, "obstructs stair"):
            make(data)
