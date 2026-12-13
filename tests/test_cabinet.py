"""Verify nominal cabinet joinery and the exported panel set."""

import csv
import io
import json
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf

from workshop import cabinet, core, revisions
from workshop.cabinet import dxf


def example(**changes):
    data = tomllib.loads(cabinet.starter("bookcase"))
    return cabinet.parse(data | changes)


def table(job, filename):
    return list(csv.DictReader(io.StringIO(job.tables()[filename].decode("utf8"))))


class CabinetDesign(TestCase):
    def test_starter(self):
        job = example()
        self.assertEqual(job.size, [800, 320, 1200])
        self.assertEqual(job.openings, (277.5,) * 4)
        self.assertAlmostEqual(job.mass, 28.783673, places=5)
        panels = {p.id: p for p in job.panels}
        self.assertEqual(len(panels), 8)
        for side in ("left", "right"):
            self.assertEqual(panels[side].stock, (314, 1200, 18))
            self.assertEqual(panels[side].grain, "height")
        self.assertEqual(panels["right"].origin, (782, 0, 0))
        self.assertEqual(panels["bottom"].stock, (764, 314, 18))
        self.assertEqual(panels["top"].origin, (18, 0, 1182))
        self.assertEqual(panels["shelf-01"].origin, (19, 5, 295.5))
        self.assertEqual(panels["shelf-02"].stock, (762, 304, 18))
        self.assertEqual(panels["shelf-03"].grain, "width")
        self.assertEqual(panels["back"].stock, (800, 1200, 6))
        self.assertEqual(panels["back"].origin, (0, 314, 0))
        self.assertEqual(panels["back"].grain, "none")

    def test_pin_stations_and_assembly_allowances(self):
        job = example(
            width_mm=825.4,
            depth_mm=420,
            shelf_bottoms_mm=[170, 390, 710],
            thickness_mm=19,
            side_gap_mm=1.5,
            shelf_setback_mm=10,
        )
        self.assertEqual(job.openings, (151, 201, 301, 452))
        self.assertEqual(job.panels[4].stock, (784.4, 394, 19))
        self.assertEqual(job.panels[4].origin, (20.5, 10, 170))
        drills = table(job, "drilling.csv")
        self.assertEqual(len(drills), 20)
        self.assertEqual(sum(r["operation"] == "THROUGH" for r in drills), 8)
        pins = [r for r in drills if r["operation"] == "PINS"]
        self.assertEqual({float(r["v_mm"]) for r in pins}, {167, 387, 707})
        for row in pins:
            self.assertEqual(row["face"], "inside")
            self.assertEqual(row["depth_mm"], "10")
            self.assertEqual(row["diameter_mm"], "5")
            y = int(row["from_front_mm"])
            self.assertIn(y, (37, 377))
            self.assertEqual(int(row["u_mm"]), y if row["panel"] == "left" else 414 - y)
        hardware = {r["item"]: r["quantity"] for r in table(job, "hardware.csv")}
        self.assertEqual(
            hardware,
            {
                "shelf-pin": "12",
                "case-screw": "8",
                "tip-restraint": "1",
                "back-bond": "3974.8",
            },
        )

    def test_rotatable_case_with_vertical_back(self):
        job = example(
            material="mdf",
            directional_grain=False,
            back_material="ply",
            back_grain="height",
        )
        rows = table(job, "panels.csv")
        self.assertTrue(
            all(
                row["grain"] == "none" and row["material"] == "mdf" for row in rows[:-1]
            )
        )
        self.assertEqual(rows[-1]["grain"], "height")

    def test_open_frame(self):
        job = example(back_mm=0, shelves=0)
        self.assertEqual(len(job.panels), 4)
        self.assertEqual(job.openings, (1164,))
        self.assertTrue(all(p.size[1] == 320 for p in job.panels))
        self.assertEqual(len(table(job, "drilling.csv")), 8)
        self.assertEqual(
            {r["item"] for r in table(job, "hardware.csv")},
            {"case-screw", "tip-restraint"},
        )

    def test_invalid_inputs(self):
        for field, value in [
            ("units", "in"),
            ("directional_grain", "off"),
            ("back_grain", "vertical"),
            ("unexpected", 1),
            ("height_mm", 110),
            ("width_mm", float("inf")),
            ("density_kg_m3", float("nan")),
            ("shelves", True),
            ("shelves", -1),
            ("shelves", 33),
            ("shelves", 2.5),
            ("material", "=formula"),
            ("back_mm", -1),
            ("side_gap_mm", -1),
            ("shelf_setback_mm", 36),
            ("shelf_bottoms_mm", "automatic"),
            ("shelf_bottoms_mm", [10]),
            ("shelf_bottoms_mm", [115, 100, 330]),
            ("shelf_bottoms_mm", [115, 136, 330]),
            ("shelf_bottoms_mm", [115, 150, 1182]),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                example(**{field: value})
        for key, value in [
            ("edge_offset_mm", 157),
            ("edge_offset_mm", 2),
            ("pin_diameter_mm", 10),
            ("pin_depth_mm", 18),
            ("pin_drop_mm", 1),
            ("pin_drop_mm", 40),
            ("screw_clearance_mm", 16),
            ("pin_mm", 4),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec = example().data["drilling"] | {key: value}
                example(drilling=spec, shelf_bottoms_mm=[40, 400, 600], thickness_mm=17)


class CabinetExports(TestCase):
    def test_round_trip_and_staging(self):
        with TemporaryDirectory(prefix="cabinet project ") as tmp:
            folder = core.new_project("cabinet", "display", base=Path(tmp))
            dest, report = cabinet.build(folder)
            self.assertTrue(dest.name.startswith("cabinet-"))
            self.assertEqual(set(report["sha256"]), set(cabinet.FILES))
            self.assertEqual((dest, report), cabinet.validate(folder))
            self.assertEqual(report["checks"]["step_solids"], 8)
            self.assertEqual(report["checks"]["dxf_panels"], 8)
            self.assertEqual(report["checks"]["verified_bores"], 20)
            self.assertEqual(report["checks"]["dxf_bores"], 20)
            ET.parse(dest / "review.svg")
            self.assertIn(
                "277.5 clear", (dest / "review.svg").read_text(encoding="utf8")
            )
            self.assertIn("shelf-03", (dest / "model.html").read_text(encoding="utf8"))
            # Moving rows preserves the volume and the quantity of holes.
            from workshop.cabinet import solids

            shifted = example(
                drilling=example().data["drilling"] | {"edge_offset_mm": 47}
            )
            with self.assertRaisesRegex(ValueError, "Incorrect bore position"):
                solids.verify(dest / "model.step", shifted)
            # Move only the first shelf 1 mm forward, leaving the holes alone.
            original = example()
            panels = list(original.panels)
            panels[4] = replace(panels[4], origin=(19, 4, 295.5))
            with self.assertRaisesRegex(ValueError, "Incorrect placement"):
                solids.verify(
                    dest / "model.step", replace(original, panels=tuple(panels))
                )
            # A failed read-back leaves the last approved build untouched.
            with (
                patch.object(
                    cabinet, "report", side_effect=ValueError("failed review")
                ),
                self.assertRaisesRegex(ValueError, "failed review"),
            ):
                cabinet.build(folder)
            self.assertEqual(list((folder / "out").iterdir()), [dest])
            source = folder / "design.toml"
            original = source.read_bytes()
            source.write_bytes(original + b"\n")
            with self.assertRaisesRegex(ValueError, "Design changed"):
                cabinet.validate(folder)
            source.write_bytes(original)
            panels = dest / "panels.csv"
            panels.write_bytes(panels.read_bytes().replace(b"birch-ply", b"pine"))
            with self.assertRaisesRegex(ValueError, "Export files changed"):
                cabinet.validate(folder)
            # Even a regenerated manifest cannot excuse wrong panel sizes or stock.
            report["sha256"] = revisions.hashes(dest, cabinet.FILES)
            (dest / "checks.json").write_text(json.dumps(report), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "Incorrect cabinet schedule"):
                cabinet.validate(folder)

    def test_altered_drill_in_dxf(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cuts.dxf"
            job = example()
            dxf.write(path, job)
            doc = ezdxf.readfile(path)
            doc.modelspace().query("CIRCLE")[0].dxf.radius += 0.5
            doc.saveas(path)
            with self.assertRaisesRegex(ValueError, "Incorrect DXF drilling"):
                dxf.verify(path, job)
