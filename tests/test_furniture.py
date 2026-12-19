"""Check the furniture generators independently of the export kernel."""

import tomllib
from collections import Counter, defaultdict
from itertools import combinations
from unittest import TestCase

from workshop import core
from workshop.wood import furniture


def sample(family="workbench"):
    return tomllib.loads(furniture.starter("demo", family))


def span(piece):
    return [(a, a + s) for a, s in zip(piece.origin, piece.size)]


def overlap(a, b):
    return all(min(u, v) - max(x, y) > 1e-6 for (x, u), (y, v) in zip(a, b))


def drill_envelope(op, piece):
    """Bounding prism for a circular hole, in assembled coordinates."""
    axis = "xyz".index(op.face[0])
    r = op.size[0] / 2
    result = [(u - r, u + r) for u in op.uv]
    d = piece.size[axis]
    result.insert(axis, (0, op.depth) if op.face.endswith("-") else (d - op.depth, d))
    return [(a + x, b + x) for (a, b), x in zip(result, piece.origin)]


class Furniture(TestCase):
    def check_design(self, data):
        job = furniture.parse(data)
        parts = {p.id: p for p in job.pieces}
        for values in (job.pieces, job.operations, job.hardware):
            ids = {item.id for item in values}
            self.assertEqual(len(ids), len(values))
            for uid in ids:
                core.valid_name(uid)
        for i, key in enumerate(("width_mm", "depth_mm", "height_mm")):
            self.assertAlmostEqual(min(p.origin[i] for p in parts.values()), 0)
            self.assertAlmostEqual(
                max(span(p)[i][1] for p in parts.values()), data[key]
            )
        for p, q in combinations(job.pieces, 2):
            self.assertFalse(overlap(span(p), span(q)), (p.id, q.id))
        # Each starter piece fits measured 4x8 sheet stock or a 12 ft board,
        # after removing 5 mm trim from each end. Respect sheet grain.
        for p in job.pieces:
            self.assertEqual(sorted(p.axes), [0, 1, 2])
            self.assertGreater(min(p.size), 0)
            a, b, t = (p.size[axis] for axis in p.axes)
            if p.stock == "board":
                self.assertEqual((b, t), (38.1, 88.9))
                self.assertLessEqual(a, 3657.6 - 10)
            else:
                self.assertEqual(p.stock, "sheet")
                self.assertIn(p.grain, ("width", "height", "none"))
                if p.grain == "height" or (p.grain == "none" and a < b):
                    a, b = b, a
                self.assertLessEqual(a, 2438.4 - 10)
                self.assertLessEqual(b, 1219.2 - 10)
        holes = defaultdict(list)
        for op in job.operations:
            p = parts[op.piece]
            self.assertGreater(op.depth, 0)
            self.assertEqual(len(op.size), 1)
            self.assertGreater(op.size[0], 0)
            prism = drill_envelope(op, p)
            for (a, b), (lo, hi) in zip(prism, span(p)):
                self.assertGreaterEqual(a, lo - 1e-6)
                self.assertLessEqual(b, hi + 1e-6)
            for other in holes[p.id]:
                self.assertFalse(overlap(prism, other), op.id)
            holes[p.id].append(prism)
        for hardware in job.hardware:
            p = parts[hardware.piece]
            self.assertGreaterEqual(hardware.unit_cost, 0)
            for (lo, hi), x in zip(span(p), hardware.at):
                self.assertTrue(lo - 1e-6 <= x <= hi + 1e-6, hardware.id)
        self.assertTrue(job.steps)
        return job

    def test_all_starters_fit_stock(self):
        for family in furniture.FAMILIES:
            with self.subTest(family=family):
                data = sample(family)
                self.assertEqual(data["family"], family)
                self.assertEqual(data["name"], "demo")
                self.assertEqual(data["kind"], "wood")
                self.check_design(data)

    def test_workbench_supports_and_screws(self):
        data = tomllib.loads(furniture.starter("demo"))
        self.assertAlmostEqual(data["width_mm"], 12 * 304.8)
        job = furniture.parse(data)
        pieces = {p.id: p for p in job.pieces}
        self.assertEqual(len(pieces), 60)
        self.assertEqual(
            Counter(h.kind for h in job.hardware),
            {
                "case-screw": 24,
                "top-screw": 8,
                "hinge": 4,
                "slide": 4,
                "shelf-pin": 8,
                "handle": 4,
            },
        )
        self.assertEqual(pieces["top-01"].size, (1828.8, 762, 18))
        seam = pieces["top-02"].origin[0]
        self.assertAlmostEqual(seam, 1828.8)
        cross = pieces["cross-post-03"]
        self.assertAlmostEqual(cross.origin[0] + cross.size[0] / 2, seam)
        self.assertAlmostEqual(span(cross)[2][1], pieces["top-02"].origin[2])
        # Every clearance hole meets a matching pilot in the adjacent workpiece.
        holes = {o.id: drill_envelope(o, pieces[o.piece]) for o in job.operations}
        through = [op for op in job.operations if op.kind == "through"]
        pilots = [op for op in job.operations if op.kind == "pilot" and op.size == (3,)]
        self.assertEqual(len(through), 32)
        for op in through:
            axis = "xyz".index(op.face[0])
            shape = holes[op.id]
            matches = []
            for pilot in pilots:
                if op.face != pilot.face:
                    continue
                other = holes[pilot.id]
                if all(
                    abs(sum(a) - sum(b)) < 1e-5
                    for i, (a, b) in enumerate(zip(shape, other))
                    if i != axis
                ):
                    end = 0 if op.face.endswith("+") else 1
                    if abs(shape[axis][end] - other[axis][1 - end]) < 1e-5:
                        matches.append(pilot)
            self.assertEqual(len(matches), 1, op.id)

    def test_adjustments_and_concealed_hinges(self):
        data = sample("kitchen")
        data["case"].update(doors=1, shelves=3)
        data["hardware"].update(hinge_inset_mm=105, pin_pitch_mm=25)
        data["prices"] = {"hinge": 6.5}
        job = self.check_design(data)
        panels = {p.id: p for p in job.pieces}
        self.assertEqual(panels["case-left"].origin[2], 100)
        self.assertEqual(panels["base-front"].origin[1], 60)
        cups = [op for op in job.operations if op.kind == "hinge-cup"]
        self.assertEqual(len(cups), 2)
        self.assertEqual(
            (cups[0].face, cups[0].uv, cups[0].size, cups[0].depth),
            ("y+", (22.5, 105), (35,), 12),
        )
        self.assertEqual(
            [h.unit_cost for h in job.hardware if h.kind == "hinge"], [6.5, 6.5]
        )
        plate = [op for op in job.operations if op.kind == "plate-pilot"]
        self.assertEqual(plate[0].uv, (37, 91))
        self.assertEqual(plate[1].uv, (37, 123))
        shelf = panels["case-shelf-01"]
        pins = [
            o.uv[1]
            for o in job.operations
            if o.id.startswith("case-left-shelf-01-front-")
        ]
        mid = shelf.origin[2] - 100 - 3
        self.assertEqual(pins, [mid - 25, mid, mid + 25])

    def test_drawer_pulls_and_slide_stations(self):
        data = sample("workshop")
        lengths = [500, 500, 450]
        data["hardware"].update(
            slide_clearance_mm=15, pull_centers_mm=128, slide_length_mm=lengths
        )
        data["case"].update(drawers=3)
        job = self.check_design(data)
        panels = {p.id: p for p in job.pieces}
        holes = {op.id: drill_envelope(op, panels[op.piece]) for op in job.operations}
        for n, length in enumerate(lengths, 1):
            drawer = f"case-drawer-{n:02}"
            floor = panels[f"{drawer}-floor"]
            self.assertEqual(floor.size[1], length)
            self.assertEqual(span(panels[f"{drawer}-rear"])[1][1], span(floor)[1][1])
            for hand in ("left", "right"):
                self.assertEqual(panels[f"{drawer}-{hand}"].size[1], length)
                panel = holes[f"{drawer}-face-pull-{hand}"]
                box = holes[f"{drawer}-front-pull-{hand}"]
                self.assertAlmostEqual(panel[0][0], box[0][0])
                self.assertAlmostEqual(panel[2][0], box[2][0])
                self.assertAlmostEqual(panel[1][1], box[1][0])
                for end in ("front", "rear"):
                    moving = holes[f"{drawer}-{hand}-slide-{end}"]
                    fixed = holes[f"case-{hand}-slide-{n:02}-{end}"]
                    offset = 37 if end == "front" else length - 45
                    self.assertAlmostEqual(
                        sum(fixed[1]) / 2, panels[f"case-{hand}"].origin[1] + offset
                    )
                    self.assertAlmostEqual(moving[1][0], fixed[1][0])
                    self.assertAlmostEqual(moving[2][0], fixed[2][0])
                    gap = max(moving[0][0], fixed[0][0]) - min(
                        moving[0][1], fixed[0][1]
                    )
                    self.assertAlmostEqual(gap, 15)

    def test_slide_length_per_bay_and_scalar_compatibility(self):
        data = sample()
        data["frame"]["bays"][1] = "drawers"
        scalar = furniture.parse(data)
        data["hardware"]["slide_length_mm"] = [500, 500]
        self.assertEqual(furniture.parse(data), scalar)
        data["hardware"]["slide_length_mm"] = [500, 350]
        slides = [h for h in furniture.parse(data).hardware if h.kind == "slide"]
        self.assertEqual([h.length_mm for h in slides], [500, 500, 350, 350] * 2)

    def test_invalid_slide_lengths(self):
        data = sample()
        for lengths in (
            [], [500], [500, 450, 400], [149, 500], [500, 1001],
            [500, True], [500, "450"], [500, float("nan")],
        ):
            data["hardware"]["slide_length_mm"] = lengths
            with (
                self.subTest(lengths=lengths),
                self.assertRaisesRegex(ValueError, "slide_length"),
            ):
                furniture.parse(data)
        data["hardware"]["slide_length_mm"] = [500, 800]
        with self.assertRaisesRegex(ValueError, "setback.*drawer 2"):
            furniture.parse(data)

    def test_custom_drawers_shelves_and_reversed_hinge(self):
        data = sample("workbench")
        data["case"].update(
            doors=1, single_hinge="right", shelf_bottoms_mm=[310], drawer_ratios=[2, 1]
        )
        job = self.check_design(data)
        pieces = {p.id: p for p in job.pieces}
        leaf = pieces["bay-04-door-right"]
        cup = next(op for op in job.operations if op.kind == "hinge-cup")
        self.assertEqual(cup.piece, leaf.id)
        self.assertAlmostEqual(cup.uv[0], leaf.size[0] - 22.5)
        self.assertAlmostEqual(
            pieces["bay-03-shelf-01"].origin[2] - pieces["bay-03-left"].origin[2], 310
        )
        self.assertAlmostEqual(
            pieces["bay-01-drawer-01-face"].size[2],
            2 * pieces["bay-01-drawer-02-face"].size[2],
        )

    def test_invalid_settings(self):
        for family, section, key, value in [
            ("workbench", "", "units", "cm"),
            ("workbench", "", "material", "=bad"),
            ("workbench", "", "width_mm", float("inf")),
            ("workbench", "", "height_mm", 250),
            ("workbench", "frame", "bays", []),
            ("workbench", "frame", "bays", ["unknown"]),
            ("workbench", "frame", "top_sections", 3),
            ("workbench", "frame", "thickness_mm", 25),
            ("workbench", "case", "drawer_ratios", [1]),
            ("workbench", "case", "drawer_ratios", [1, 0]),
            ("workbench", "case", "shelf_bottoms_mm", [1]),
            ("workbench", "case", "single_hinge", "top"),
            ("workbench", "case", "drawers", True),
            ("workbench", "case", "drawers", 8),
            ("workbench", "hardware", "slide_length_mm", 800),
            ("workbench", "hardware", "spacing", 1),
            ("workbench", "prices", "hinge", -1),
            ("kitchen", "case", "fronts", "bad"),
            ("garage", "case", "doors", 3),
            ("shelves", "case", "shelves", 80),
            ("kitchen", "case", "shelves", 10),
            ("table", "frame", "top_sections", False),
            ("bench", "", "currency", "U$D"),
        ]:
            data = sample(family)
            (data[section] if section else data)[key] = value
            with (
                self.subTest(family=family, section=section, key=key, value=value),
                self.assertRaises(ValueError),
            ):
                furniture.parse(data)
        with self.assertRaises(ValueError):
            furniture.starter("demo", "../outside")
