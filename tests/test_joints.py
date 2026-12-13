"""Check workshop joinery at the two meeting faces and stock datums."""

import math
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from build123d import Plane, Solid, import_step

from workshop.review.delta import volume
from workshop.wood import joints, solids


def sample(family, **changes):
    return tomllib.loads(joints.starter("test-joint", family)) | changes


class JointTests(TestCase):
    def test_assembly_extents_and_stable_ids(self):
        for family in ("dado", "rabbet", "dowel", "mortise-tenon"):
            with self.subTest(family=family):
                design = sample(family)
                job = joints.parse(design)
                self.assertEqual(len(job.pieces), 2)
                for i, dim in enumerate(("width_mm", "depth_mm", "height_mm")):
                    self.assertEqual(min(p.origin[i] for p in job.pieces), 0)
                    self.assertAlmostEqual(
                        max(p.origin[i] + p.size[i] for p in job.pieces), design[dim]
                    )
                changed = joints.parse(design | {"width_mm": 301.25, "clearance_mm": 0})
                for key in ("pieces", "operations", "hardware"):
                    ids = [x.id for x in getattr(job, key)]
                    self.assertEqual(len(ids), len(set(ids)))
                    self.assertEqual(ids, [x.id for x in getattr(changed, key)])
                for p in job.pieces:
                    self.assertEqual(sorted(p.axes), [0, 1, 2])
                    if p.stock == "board":
                        self.assertEqual(p.size[p.axes[0]], max(p.size))

    def test_reopen_machined_assemblies_and_check_physical_contacts(self):
        for family in joints.FAMILIES:
            with self.subTest(family=family), TemporaryDirectory() as tmp:
                design = sample(family)
                job = joints.parse(design)
                solids.write(Path(tmp), job, design)
                path = Path(tmp) / "model.step"
                checks = solids.verify(path, job, design)
                self.assertEqual(checks["clashes"], 0)
                self.assertEqual(checks["verified_operations"], len(job.operations))
                a, b = import_step(path).children
                self.assertLess(a.distance_to(b), 0.001)
                # A virtual pin centered at each hardware station must fit both
                # opposing blind seats, even though the stock STEP omits pins.
                for pin in job.hardware:
                    x, y, z = pin.at
                    length = design["dowel_length_mm"]
                    axis = Plane(origin=(x, y - length / 2, z), z_dir=(0, 1, 0))
                    body = Solid.make_cylinder(
                        design["dowel_diameter_mm"] / 2, length, axis
                    )
                    for plank in (a, b):
                        self.assertLess(volume(body.intersect(plank)), 1e-6)
                        self.assertAlmostEqual(
                            body.distance_to(plank),
                            design["clearance_mm"] / 2,
                            places=5,
                        )

    def test_housing_seats_mate_and_preserves_engagement(self):
        for family in ("dado", "rabbet"):
            with self.subTest(family=family):
                job = joints.parse(
                    sample(
                        family,
                        side_thickness_mm=17.8,
                        mate_thickness_mm=11.9,
                        housing_depth_mm=6.5,
                        clearance_mm=0.25,
                    )
                )
                side, mate = job.pieces
                (op,) = job.operations
                self.assertEqual((op.piece, op.face, op.kind), ("side", "x+", family))
                self.assertEqual(op.uv, (0, mate.origin[2]))
                self.assertEqual(op.size[0], side.size[1])
                self.assertEqual(side.axes[2], 0)
                self.assertEqual(mate.axes[2], 2)
                self.assertAlmostEqual(side.size[0] - mate.origin[0], 6.25)
                self.assertAlmostEqual(mate.origin[0] - (side.size[0] - op.depth), 0.25)
                if family == "dado":
                    self.assertEqual(op.uv[1], 70)
                    self.assertAlmostEqual(op.size[1] - mate.size[2], 0.2)
                    self.assertLess(op.uv[1] + op.size[1], side.size[2])
                else:
                    self.assertEqual(op.size[1], mate.size[2])
                    self.assertAlmostEqual(mate.origin[2] + mate.size[2], side.size[2])

    def test_paired_dowel_seats_match_pins_and_end_gaps(self):
        job = joints.parse(
            sample(
                "dowel",
                width_mm=210,
                seam_y_mm=44,
                edge_offset_mm=25,
                dowel_count=5,
                dowel_length_mm=35,
                dowel_diameter_mm=6.5,
                clearance_mm=0.15,
                end_gap_mm=1.25,
                dowel_unit_cost=0.23,
            )
        )
        front, rear = job.pieces
        self.assertEqual(front.size[1], rear.origin[1])
        self.assertEqual(len(job.hardware), 5)
        self.assertEqual(len(job.operations), 10)
        self.assertAlmostEqual(sum(pin.unit_cost for pin in job.hardware), 1.15)
        for i, pin in enumerate(job.hardware):
            a, b = job.operations[2 * i : 2 * i + 2]
            self.assertEqual(
                (a.piece, a.face, b.piece, b.face), ("front", "y+", "rear", "y-")
            )
            self.assertEqual(pin.at, (25 + i * 40, 44, 10))
            self.assertEqual(a.uv, b.uv)
            self.assertEqual(a.uv, (pin.at[0], pin.at[2]))
            for seat in (a, b):
                self.assertAlmostEqual(seat.size[0] - 6.5, 0.15)
                self.assertAlmostEqual(seat.depth - 35 / 2, 1.25)

    def test_mortise_clearance_and_tenon_stock_balance(self):
        job = joints.parse(
            sample(
                "mortise-tenon",
                rail_z_mm=20,
                rail_height_mm=48,
                depth_mm=23,
                tenon_thickness_mm=7,
                tenon_height_mm=26,
                tenon_length_mm=21,
                clearance_mm=0.4,
                end_gap_mm=1.5,
            )
        )
        stile, rail = job.pieces
        pocket, *cuts = job.operations
        self.assertEqual((pocket.piece, pocket.face), ("stile", "x+"))
        self.assertEqual(pocket.size, (7.4, 26.4))
        self.assertEqual(pocket.uv, (7.8, 30.8))
        self.assertEqual(stile.size[0] - rail.origin[0], 21)
        self.assertEqual(pocket.depth, 22.5)
        self.assertEqual([op.face for op in cuts], ["y-", "y+", "z-", "z+"])
        for c in cuts[:2]:
            self.assertEqual((c.uv, c.size, c.depth), ((0, 0), (21, 48), 8))
        for c in cuts[2:]:
            self.assertEqual((c.uv, c.size, c.depth), ((0, 8), (21, 7), 11))
        removed = sum(math.prod(c.size) * c.depth for c in cuts)
        self.assertEqual(21 * 23 * 48 - removed, 21 * 7 * 26)

    def test_reject_breakouts_interference_and_bad_inputs(self):
        for family, bad in {
            "dado": [
                {"shelf_z_mm": 0},
                {"shelf_z_mm": 142},
                {"housing_depth_mm": 18},
                {"slot_allowance_mm": -0.2},
                {"clearance_mm": 6},
            ],
            "rabbet": [
                {"mate_thickness_mm": 160},
                {"width_mm": 16},
                {"clearance_mm": -0.5},
            ],
            "dowel": [
                {"dowel_count": True},
                {"dowel_count": 1},
                {"dowel_count": 22},
                {"dowel_diameter_mm": 18},
                {"dowel_length_mm": 119},
                {"edge_offset_mm": 2},
                {"seam_y_mm": 22 - 0.1},
                {"dowel_unit_cost": -0.1},
            ],
            "mortise-tenon": [
                {"rail_z_mm": 130},
                {"tenon_thickness_mm": 22},
                {"tenon_height_mm": 54},
                {"tenon_length_mm": 54},
                {"end_gap_mm": -1},
            ],
        }.items():
            for change in bad + [
                {"units": "in"},
                {"width_mm": float("inf")},
                {"material": "../foo"},
                {"bogus": 1},
                {"height_mm": True},
                {"currency": "$"},
            ]:
                with (
                    self.subTest(family=family, change=change),
                    self.assertRaises(ValueError),
                ):
                    joints.parse(sample(family, **change))
