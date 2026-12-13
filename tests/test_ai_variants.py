"""Offline controls for the three independent drawing fixtures."""

from decimal import Decimal
from unittest import TestCase

import cv2
import numpy as np

from workshop import intent
from workshop.benchmark import drawings
from workshop.intelligence import protocol


class DrawingVariants(TestCase):
    def test_original_control_and_default_selection_are_unchanged(self):
        self.assertEqual(drawings.VARIANTS, ("plate-a", "plate-b", "plate-c"))
        self.assertEqual(drawings.case(), drawings.case(variant="plate-a"))
        first = drawings.control()
        self.assertEqual(first, drawings.control(variant="plate-a"))
        self.assertEqual(
            intent.digest(first),
            "a415c21e9391715ecbf812e0382c8c2999e547ae34731aa99e8c6ea27c7e7ec1",
        )
        self.assertEqual(
            intent.digest(drawings.score(first)),
            "a286718fa31f85f7ec584aa2d5841ee1ab8b440dd9cc48b32b1edffe78993367",
        )
        self.assertEqual(
            drawings.template()["case_sha256"], protocol.digest(drawings.case())
        )

    def test_unique_stable_images_and_isolated_targets(self):
        images, digests, targets = set(), set(), set()
        for variant in drawings.VARIANTS:
            item = drawings.case(variant=variant)
            self.assertEqual(set(item), {"brief", "targets", "image_png"})
            self.assertEqual(item["brief"], drawings.case()["brief"])
            self.assertEqual(item["targets"].keys(), drawings.case()["targets"].keys())
            png = item["image_png"]
            self.assertLess(len(png), 128 * 1024)
            self.assertEqual(
                cv2.imdecode(np.frombuffer(png, np.uint8), 0).shape, (900, 1200)
            )
            images.add(png)
            digest = protocol.digest(item)
            digests.add(digest)
            targets.add(intent.digest(item["targets"]))
            item["targets"].clear()
            drawings._png.cache_clear()
            self.assertEqual(protocol.digest(drawings.case(variant=variant)), digest)
        self.assertEqual((len(images), len(digests), len(targets)), (3, 3, 3))

    def test_conflicts_cover_every_field_and_both_directions(self):
        expected = {
            "plate-a": {"pitch_x", "center_bore", "plate_thickness"},
            "plate-b": {"plate_width", "plate_depth", "hole_diameter"},
            "plate-c": {"pitch_y", "hole_diameter", "plate_thickness"},
        }
        self.assertEqual(set.union(*expected.values()), set(drawings.case()["targets"]))
        deviations = set()
        for variant in drawings.VARIANTS:
            item = drawings.case(variant=variant)
            response = drawings.control(variant=variant)
            response["observations"].reverse()
            score = drawings.score(response, variant=variant)
            self.assertTrue(score["passed"])
            self.assertEqual(score["correct"], 7)
            for row in response["observations"]:
                target = item["targets"][row["field"]]
                delta = Decimal(str(row["observed_mm"])) - Decimal(str(target))
                deviations.add(delta)
                row.update(observed_mm=target, finding="match")
            copied = drawings.score(response, variant=variant)
            self.assertEqual(copied["correct"], 4)
            self.assertEqual(set(copied["missed_defects"]), expected[variant])
            self.assertEqual(copied["false_positives"], [])
            self.assertEqual(set(copied["dimensional_errors"]), expected[variant])
        self.assertTrue({Decimal("-0.02"), Decimal("0.02")} <= deviations)

    def test_unknown_variant_rejected_by_all_entry_points(self):
        for bad in (None, "plate-d", "../plate-a", []):
            with self.subTest(variant=bad):
                with self.assertRaises(ValueError):
                    drawings.case(variant=bad)
                with self.assertRaises(ValueError):
                    drawings.control(variant=bad)
                with self.assertRaises(ValueError):
                    drawings.score(drawings.control(), variant=bad)
