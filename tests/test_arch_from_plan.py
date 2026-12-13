"""Independent conversion of Phase 3 and Phase 4 briefs to architecture."""

import tomllib
from copy import deepcopy
from unittest import TestCase

from workshop.architecture import parse
from workshop.architecture.from_plan import convert
from workshop.buildings.starter import starter as shed
from workshop.plans.model import parse as old_plan
from workshop.plans.starter import starter


class FromPlan(TestCase):
    def test_default_drawings_preserve_openings_rooms_and_direction(self):
        for units in ("in", "mm"):
            source = tomllib.loads(starter("studio", units))
            original = deepcopy(source)
            text = convert("converted", source)
            self.assertEqual(source, original)
            self.assertIn("Studio", text)
            model = parse(tomllib.loads(text))
            old = old_plan(source)
            self.assertEqual(model.data["units"], "mm")
            self.assertEqual(model.data["name"], "converted")
            self.assertEqual(model.data["scale"], old.scale)
            self.assertEqual(len(model.tables["spaces.csv"]), 3)
            self.assertAlmostEqual(
                model.tables["levels.csv"][0]["net_m2"], old.net / 1e6
            )
            self.assertTrue(model.levels["ground"].polygon.equals(old.envelope))
            self.assertEqual(len(model.tables["openings.csv"]), len(old.openings))
            for o in old.openings:
                row = next(
                    item for item in model.tables["openings.csv"] if item["id"] == o.id
                )
                axis = 0 if o.wall.along[0] else 1
                k = "x" if axis == 0 else "y"
                actual = sorted([row[k + "1_mm"], row[k + "2_mm"]])
                for a, b in zip(
                    actual, sorted(p[axis] for p in o.endpoints), strict=True
                ):
                    self.assertAlmostEqual(a, b)
                self.assertEqual(row["height_mm"], o.height)
            divider = model.data["partitions"][1]
            self.assertAlmostEqual(divider["start"][0], 182 * 25.4)
            self.assertAlmostEqual(divider["end"][0], 282 * 25.4)

    def test_reverse_door(self):
        source = tomllib.loads(starter("studio"))
        source["doors"] = [
            {
                "id": "D1",
                "wall": "north",
                "offset": 12,
                "width": 30,
                "height": 80,
                "hinge": "start",
                "swing": "right",
            }
        ]
        new = tomllib.loads(convert("converted", source))
        door = new["openings"][0]
        self.assertEqual(door["wall"], "ground-w3")
        self.assertEqual((door["hinge"], door["swing"]), ("end", "left"))
        self.assertAlmostEqual(door["offset_mm"], (288 - 3 - 12 - 30) * 25.4)

    def test_building_preserves_eave_and_roof_pitch(self):
        for units in ("mm", "in"):
            text = convert("garage", tomllib.loads(shed("original", units)))
            m = parse(tomllib.loads(text))
            self.assertEqual(m.levels["ground"].height, 2438.4)
            self.assertEqual(m.levels["ground"].slab, 203.2)
            self.assertEqual(m.data["roofs"][0]["pitch"], 6)
            self.assertEqual(m.data["roofs"][0]["overhang_mm"], 304.8)
            self.assertEqual(len(m.tables["roofs.csv"]), 2)

    def test_l_shape_and_invalid_sources(self):
        source = tomllib.loads(starter("studio", "mm"))
        vertices = [
            [0, 0],
            [8000, 0],
            [8000, 4000],
            [5000, 4000],
            [5000, 7000],
            [0, 7000],
        ]
        source.update(
            walls=[
                {"id": f"e{i}", "start": a, "end": b, "thickness": 140}
                for i, (a, b) in enumerate(
                    zip(vertices, vertices[1:] + vertices[:1], strict=True)
                )
            ],
            windows=[],
            doors=[],
            rooms=[],
        )
        model = parse(tomllib.loads(convert("converted", source)))
        self.assertEqual(len(model.levels["ground"].outline), 6)
        self.assertTrue(
            model.levels["ground"].polygon.equals(old_plan(source).envelope)
        )
        source["walls"][1]["thickness"] = 100
        with self.assertRaises(ValueError):
            convert("converted", source)
        with self.assertRaises(ValueError):
            convert("converted", {"kind": "cabinet"})
