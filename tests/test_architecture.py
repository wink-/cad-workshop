"""Coordinate a full project across geometry, exchange, review and recovery."""

import json
import tomllib
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import ezdxf
import ifcopenshell

from integrations import bim as native_bim
from workshop import architecture, bim, core, revisions
from workshop.architecture import envelope, exchange, plans, view
from workshop.review import records


def garage():
    return tomllib.loads(architecture.starter("sample"))


class Envelope(TestCase):
    def test_coordinated_level_heights_and_contacts(self):
        m = architecture.parse(garage())
        lower, upper = m.tables["levels.csv"]
        self.assertAlmostEqual(lower["gross_m2"], 24 * 36 * 0.3048**2)
        self.assertAlmostEqual(upper["stair_void_m2"], 5.556)
        self.assertAlmostEqual(upper["net_m2"] + lower["net_m2"], 141.30722112)
        self.assertEqual(len(m.tables["openings.csv"]), 8)
        self.assertEqual(len(m.tables["spaces.csv"]), 3)
        self.assertEqual(m.tables["site.csv"][0]["status"], "clear")
        self.assertIn("ridge", {r["type"] for r in m.tables["roof-edges.csv"]})
        for level in m.levels.values():
            solids = [p for p in m.elements if p.level == level.id and p.role == "slab"]
            row = next(r for r in (lower, upper) if r["id"] == level.id)
            self.assertAlmostEqual(
                sum(s.volume for s in solids) / level.slab / 1e6,
                row["gross_m2"] - row["stair_void_m2"],
            )

    def test_reject_uncoordinated_inputs(self):
        for group, num, key, bad in [
            ("levels", 1, "z_mm", 3000),
            ("levels", 0, "wall_mm", 0),
            ("levels", 1, "outline", [[0, 0], [22000, 0], [22000, 4000], [0, 4000]]),
            ("levels", 1, "outline", [[0, 0], [0, 4000], [4000, 4000], [4000, 0]]),
            ("partitions", 0, "start", [0, 9700]),
            ("openings", 1, "wall", "missing"),
            ("openings", 1, "offset_mm", 34),
            ("openings", 1, "hinge", "side"),
            ("openings", 1, "sill_mm", 10),
            ("openings", 3, "height_mm", 2150),
            ("openings", 4, "offset_mm", 2600),
        ]:
            with self.subTest(group=group, num=num, key=key):
                d = garage()
                d[group][num][key] = bad
                with self.assertRaises(ValueError):
                    envelope.assemble(d)

    def test_raft_and_reentrant_corner(self):
        d = core.read_toml(core.ROOT / "examples/architecture/courtyard.toml")
        d["foundation"] = {"type": "raft", "depth_mm": 225}
        m = architecture.parse(d)
        area = m.levels["studio"].polygon.area
        self.assertAlmostEqual(
            sum(p.volume for p in m.elements if p.role == "foundation"), area * 225
        )
        self.assertTrue(any(r["type"] == "valley" for r in m.tables["roof-edges.csv"]))
        self.assertTrue(all(p.volume > 0 for p in m.elements))

    def test_single_level_and_below_datum_preview(self):
        d = core.read_toml(core.ROOT / "examples/architecture/courtyard.toml")
        d["levels"][0]["z_mm"] = -300
        model = architecture.parse(d)
        preview = plans.preview(model)
        self.assertIn(b"1 level   /", preview)
        self.assertIn(b"1 level   /", view.html(model))
        self.assertIn(b"studio   /   -300 mm", preview)
        self.assertNotIn(b"First 1 of 1", preview)

    def test_dxf_drift(self):
        m = architecture.parse(garage())
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plans.dxf"
            plans.write(path, m)
            self.assertEqual(plans.verify(path, m)["dxf_storeys"], 2)
            doc = ezdxf.readfile(path)
            doc.modelspace().query("LWPOLYLINE")[0].translate(10, 0, 0)
            doc.saveas(path)
            with self.assertRaisesRegex(ValueError, "positions"):
                plans.verify(path, m)


class Integration(TestCase):
    def test_revision_import_and_reference(self):
        with TemporaryDirectory(prefix="IFC review ") as tmp:
            root = Path(tmp)
            p = core.new_project("architecture", "unit", base=root / "projects")
            # Small native issue tests round trip, including source comments.
            (p / "design.toml").write_text(
                """# keep this note
name = "unit"
kind = "architecture"
units = "mm"
[[levels]]
id="base"
wall_mm=120
height_mm=2800
slab_mm=180
z_mm=0
outline=[[0,0],[6000,0],[6000,4000],[0,4000]]
[[roofs]]
id="main"
style="hip"
level="base"
pitch=5
""",
                encoding="utf8",
            )
            out, r = architecture.build(p, "a2", 50)
            self.assertEqual(architecture.validate(p), (out, r))
            self.assertEqual(r["scale"], 50)
            self.assertEqual(r["checks"]["ifc"]["verified_shapes"], r["elements"])
            self.assertEqual(records.describe(records.read(p))["metrics"]["storeys"], 1)
            report = StringIO()
            with patch.object(core, "ROOT", root), redirect_stdout(report):
                self.assertEqual(
                    bim.run(
                        SimpleNamespace(
                            name="unit", revision=None, height_mm=None, json=True
                        )
                    ),
                    0,
                )
            self.assertEqual(
                json.loads(report.getvalue())["output"], str(out / "model.ifc")
            )
            model = ifcopenshell.open(out / "model.ifc")
            self.assertTrue(native_bim.audit(out, model)["ok"])
            model.by_type("IfcWall")[0].Name = "changed"
            self.assertFalse(native_bim.audit(out, model)["ok"])
            native = exchange.ingest("other", out / "model.ifc", root=root)
            q = Path(native["directory"])
            self.assertTrue(
                (q / "design.toml").read_text().startswith("# keep this note")
            )
            self.assertEqual(
                (q / "references/source.ifc").read_bytes(),
                (out / "model.ifc").read_bytes(),
            )
            self.assertEqual(architecture.validate(q)[1]["net_m2"], r["net_m2"])
            with self.assertRaisesRegex(ValueError, "unused project name"):
                exchange.ingest("other", out / "model.ifc", root=root)
            ext = exchange.ingest("readonly", out / "model.ifc", True, root=root)
            self.assertEqual(ext["mode"], "reference")
            self.assertFalse((root / "projects/readonly").exists())
            ref = Path(ext["directory"])
            self.assertEqual(ext["geometry"]["shapes"], r["elements"])
            self.assertTrue((ref / "model.html").is_file())
            (out / "openings.csv").write_bytes(b"changed")
            r["sha256"] = revisions.hashes(out, architecture.FILES)
            (out / "checks.json").write_text(json.dumps(r), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "Incorrect openings"):
                architecture.validate(p)

    def test_failed_stage_is_not_published(self):
        with TemporaryDirectory() as tmp:
            p = core.new_project("architecture", "trial", base=Path(tmp))
            with (
                patch.object(architecture, "draw", side_effect=ValueError("failed")),
                self.assertRaisesRegex(ValueError, "failed"),
            ):
                architecture.build(p)
            self.assertEqual(list((p / "out").iterdir()), [])
