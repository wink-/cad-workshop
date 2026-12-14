"""Two-material package exchange, analytic geometry and failure cases."""

import csv
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np

from tests import fixtures
from workshop import core, profile
from workshop.manufacturing import multimaterial as mm
from workshop.manufacturing.multimaterial import package, partition
from workshop.parts import catalog, workflow
from workshop.review import records


class MultiMaterial(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="CAD two materials ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.config = core.read_toml(
            core.ROOT / "examples/manufacturing/multimaterial.toml"
        )
        folder = core.new_project("profile", "brick", base=cls.root)
        brief = profile.source(
            "brick", [[17, -20], [27, -20], [27, -14], [17, -14]], [], 5
        )
        (folder / "design.toml").write_text(brief, encoding="utf8")
        cls.brick, _ = profile.build(folder)
        cls.source, _, _ = mm.source_mesh(cls.brick)

    def setUp(self):
        self.out = self.root / self._testMethodName
        self.out.mkdir()

    def test_known_offset_block(self):
        cfg = self.config | {"cap": self.config["cap"] | {"density_g_cm3": 1.5}}
        result = mm.run(cfg, self.brick, self.out)
        self.assertNotIn(str(self.root), json.dumps(result, allow_nan=False))
        self.assertTrue(all(c is True for c in result["checks"].values()))
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["metrics"]["Contact area (mm²)"], 60)
        self.assertAlmostEqual(result["metrics"]["Source print volume (mm³)"], 300)
        base, cap = result["bodies"]
        self.assertAlmostEqual(base["volume_mm3"], 240)
        self.assertAlmostEqual(cap["volume_mm3"], 60)
        self.assertAlmostEqual(cap["solid_g"], 0.09)
        self.assertAlmostEqual(cap["solid_cost"], 0.09 * 25 / 1000)
        self.assertAlmostEqual(base["solid_filament_m"], 0.24 / (math.pi * 0.875**2))
        self.assertEqual(base["z_max_mm"], 4)
        self.assertEqual(cap["z_min_mm"], 4)
        with (self.out / "materials.csv").open(encoding="utf8", newline="") as stream:
            self.assertEqual(
                [item["body"] for item in csv.DictReader(stream)], ["Base", "Cap"]
            )
        svg = ET.parse(self.out / "preview.svg")
        self.assertIn("Marigold", "".join(svg.getroot().itertext()))
        self.assertIsNotNone(svg.find(".//{*}image"))
        m3 = self.out / "multimaterial.3mf"
        for mesh in package.read(m3, mm.settings(cfg)):
            np.testing.assert_array_equal(mesh[:, :, :2].min(axis=(0, 1)), [17, -20])
            np.testing.assert_array_equal(mesh[:, :, :2].max(axis=(0, 1)), [27, -14])
        with ZipFile(m3) as archive:
            xml = ET.fromstring(archive.read(package.MODEL))
        self.assertEqual(
            [item.get("objectid") for item in xml.findall(".//{*}build/{*}item")], ["4"]
        )
        self.assertEqual(
            [item.get("objectid") for item in xml.findall(".//{*}component")],
            ["2", "3"],
        )
        self.assertEqual(
            [item.get("pindex") for item in xml.findall(".//{*}object")],
            ["0", "1", None],
        )
        self.assertEqual(
            [item.get("displaycolor") for item in xml.findall(".//{*}base")],
            ["#187889", "#F2A438"],
        )

    def test_tapered_solid(self):
        # Half the height of a tetrahedron captures one eighth of its volume.
        a, b, c, d = [0, 0, 0], [10, 0, 0], [0, 6, 0], [0, 0, 5]
        source = np.array([[a, c, b], [a, b, d], [a, d, c], [b, c, d]], dtype=float)
        cut = partition.split(source, 2.5)
        self.assertAlmostEqual(cut.interface.area, 7.5)
        path = self.out / "taper.3mf"
        materials = mm.settings(self.config)
        package.write(path, materials, cut.meshes)
        volumes = partition.verify(source, 2.5, cut, package.read(path, materials))
        np.testing.assert_allclose(volumes, [43.75, 6.25])

    def test_compensated_plate(self):
        plate = core.new_project(
            "part", "fixture", part="plate", fastener="M4", base=self.root
        )
        printer = replace(catalog.profile("generic-pla"), hole_correction_mm=0.15)
        with patch.object(catalog, "profile", return_value=printer):
            source, report = workflow.build(plate, "generic-pla")
        settings = self.config | {"cap_mm": 1.4}
        result = mm.run(settings, source, self.out)
        rows = result["bodies"]
        volume = report["checks"]["3mf"]["volume_mm3"]
        self.assertAlmostEqual(rows[1]["volume_mm3"], volume * 1.4 / 5, places=5)
        self.assertAlmostEqual(rows[0]["volume_mm3"], volume * 3.6 / 5, places=5)
        self.assertAlmostEqual(
            result["metrics"]["Contact area (mm²)"], volume / 5, places=5
        )
        bodies = package.read(self.out / "multimaterial.3mf", mm.settings(settings))
        for body in bodies:
            for x in (-30, 30):
                for y in (-15, 15):
                    radii = np.linalg.norm(body[:, :, :2] - [x, y], axis=2)
                    self.assertAlmostEqual(radii.min(), 4.65 / 2, delta=0.001)

    def test_enclosure_and_rejected_cuts(self):
        src_root = Path(self.enterContext(TemporaryDirectory(dir=self.root)))
        project = fixtures.copy_built(src_root, "custom", "tray")
        source = records.read(project).directory
        result = mm.run(self.config, source, self.out)
        area = 92 * 62 - (92 - 4.8) * (62 - 4.8)
        self.assertAlmostEqual(result["bodies"][1]["volume_mm3"], area, places=3)
        self.assertAlmostEqual(result["metrics"]["Contact area (mm²)"], area, places=3)
        mesh, _, _ = mm.source_mesh(source)
        with self.assertRaisesRegex(ValueError, "vertex"):
            partition.split(mesh, 11)  # level with the tops of the posts
        cut = partition.split(mesh, 10)
        with self.assertRaisesRegex(ValueError, "connected"):
            partition.verify(mesh, 10, cut, cut.meshes)

    def test_material_warnings(self):
        cfg = self.config | {
            "cap_mm": 0.15,
            "cap": self.config["cap"] | {"filament_mm": 2.85, "polymer": "PETG"},
        }
        warnings = mm.run(cfg, self.brick, self.out)["warnings"]
        for keyword in ("polymer", "diameters", "thinner", "between"):
            self.assertTrue(any(keyword in line for line in warnings))

    def test_missing_or_unsafe_settings(self):
        for item in (
            {"cap_mm": False},
            {"cap_mm": 0},
            {"cap_mm": 5},
            {"cap_mm": math.nan},
            {"currency": "usd"},
            {"axis": "X"},
            {"base": []},
            {"base": self.config["cap"]},
        ):
            with self.subTest(item=item), self.assertRaises(ValueError):
                mm.run(self.config | item, self.brick, self.out)
        for field in (
            {"density_g_cm3": -2},
            {"color": "#GGGGGG"},
            {"price_per_kg": True},
            {"name": "=unsafe"},
            {"polymer": "PLA;extra"},
            {"color": "#f2a438"},
            {"script": "none"},
            {"filament_mm": float("inf")},
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                mm.settings(self.config | {"base": self.config["base"] | field})
        self.assertEqual(list(self.out.iterdir()), [])

    def test_3mf_tampering(self):
        good = self.out / "good.3mf"
        bad = self.out / "altered.3mf"
        materials = mm.settings(self.config)
        package.write(good, materials, partition.split(self.source, 4).meshes)
        with ZipFile(good) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        for before, after in (
            (b'pindex="1"', b'pindex="0"'),
            (b'displaycolor="#F2A438"', b'displaycolor="#FF0000"'),
            (b'objectid="2"', b'objectid="2" transform="1 0 0 0 1 0 0 0 1 0 0 1"'),
            (b'unit="millimeter"', b'unit="inch"'),
            (b"<triangle v1=", b'<triangle pid="1" p1="1" v1='),
            (b'objectid="4"', b'objectid="3"'),
        ):
            self.assertIn(before, files[package.MODEL])
            with ZipFile(bad, "w") as archive:
                for name, raw in files.items():
                    archive.writestr(name, raw.replace(before, after, 1))
            with self.subTest(before=before), self.assertRaises(ValueError):
                package.read(bad, materials)

    def test_displacement_and_missing_faces(self):
        cut = partition.split(self.source, 4)
        base, cap = cut.meshes
        # Translation preserves volume. The audit must still reject it.
        for shifted in (cap + [0.1, 0, 0], cap + [0, 0, -0.1], cap[:-1]):
            with self.assertRaises(ValueError):
                partition.verify(self.source, 4, cut, (base, shifted))
        with self.assertRaisesRegex(ValueError, "gap or overlap"):
            partition.verify(
                self.source, 4, cut, (base + [0.1, 0, 0], cap + [0.1, 0, 0])
            )
        # A shear also preserves volume and leaves the common face untouched.
        skewed = base.copy()
        skewed[:, :, 0] += 0.05 * (4 - base[:, :, 2])
        self.assertAlmostEqual(partition.volume(base), partition.volume(skewed))
        with self.assertRaisesRegex(ValueError, "source plane|outside"):
            partition.verify(self.source, 4, cut, (skewed, cap))
