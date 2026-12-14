"""Small synthetic solids, without invoking a CAD program or project code."""

import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workshop import core, machine
from workshop.app import Session, projects
from workshop.app import mesh_assembly as engine
from workshop.review.records import sha


def tetrahedron():
    a, b, c, d = (0, 0, 0), (2, 0, 0), (0, 4, 0), (0, 0, 3)
    return (
        b" " * 80
        + struct.pack("<I", 4)
        + b"".join(
            struct.pack("<12x9f2x", *x, *y, *z)
            for x, y, z in ((a, c, b), (a, b, d), (a, d, c), (b, c, d))
        )
    )


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "fixture"
        self.src = self.folder / "src"
        self.src.mkdir(parents=True)
        self.manifest = self.src / "assembly.json"
        self.raw = tetrahedron()
        self.data = dict(
            name="fixture",
            title="Assembly",
            revision="a" * 40,
            size_mm=[4, 4, 4],
            bed_mm=[10, 10],
            parts=[],
        )
        for role in ("coupon", "base", "panel"):
            filename = role + ".stl"
            (self.src / filename).write_bytes(self.raw)
            self.data["parts"].append(
                dict(
                    file=filename,
                    label=role.title(),
                    role=role,
                    sha256=sha(self.raw),
                    offset=[4, 0, 0] if role == "panel" else [0, 0, 0],
                    explode=[0, 0, 4],
                    axes=[-1, 3, 2] if role == "panel" else [1, 2, 3],
                )
            )
        self.write()

    def write(self):
        self.manifest.write_text(json.dumps(self.data))

    def test_browser_build_guards_and_exports(self):
        s = Session(self.folder.parent, machine.defaults(), demo=True)
        s.projects = self.folder.parent
        (source,) = projects.projects(s.projects)

        def ask(action, info, **extra):
            fields = {k: info[k] for k in ("name", "sha", "revision", "digest")}
            return s.dispatch({"op": "assembly-" + action, **fields, **extra})

        for extra in ({"name": ".."}, {"offset": [0, 0, 0]}, {"sha": "old"}):
            with self.assertRaises(ValueError):
                ask("build", source, **extra)
        result = ask("build", source)
        with self.assertRaises(ValueError):
            ask("build", source)
        self.assertEqual(ask("validate", result), result)
        self.assertEqual(len(ask("mesh", result)["mesh"]), 3)
        self.assertEqual(ask("file", result, file="base.stl"), self.raw)
        with self.assertRaises(ValueError):
            ask("file", result, file="../src/assembly.json")
        s.demo = False
        with (
            patch.object(core, "data_root", return_value=Path("elsewhere")),
            self.assertRaises(ValueError),
        ):
            ask("validate", result)

    def test_roundtrip_and_preserve_first_revision(self):
        self.assertEqual(engine.describe(self.folder)["status"], "Unbuilt")
        built = engine.build(self.folder)
        self.assertEqual(engine.describe(self.folder), built)
        self.assertEqual(engine.validate(self.folder), built)
        self.assertEqual(built["metrics"]["size_mm"], [4, 4, 4])
        self.assertEqual(built["parts"][2]["size_mm"], [2, 4, 3])
        self.assertEqual(built["parts"][2]["volume_cm3"], 0.004)
        self.assertEqual(engine.mesh(self.folder)[2]["role"], "panel")
        self.assertEqual(engine.export(self.folder, "coupon.stl"), self.raw)
        checks = json.loads(engine.export(self.folder, "checks.json"))
        blob = engine.export(self.folder, "assembly.3mf")
        self.assertEqual(checks["assembly_parts"], 2)
        self.assertEqual(sha(blob), checks["model_sha256"])
        self.data["revision"] = "c" * 40
        self.write()
        self.assertEqual(engine.describe(self.folder)["status"], "Rebuild")
        again = engine.build(self.folder)
        self.assertNotEqual(again["build_id"], built["build_id"])
        self.assertEqual(
            (self.folder / "out" / built["build_id"] / "assembly.3mf").read_bytes(),
            blob,
        )

    def test_no_links_or_arbitrary_paths(self):
        engine.build(self.folder)
        for name in ("../assembly.json", "src/assembly.json", "assembly.json", 2):
            with self.assertRaises(ValueError):
                engine.export(self.folder, name)
        original = self.src / "panel.stl"
        original.rename(self.folder / "other")
        original.hardlink_to(self.folder / "other")
        with self.assertRaises(ValueError):
            engine.build(self.folder)

    def test_tampered_stl_output_and_report(self):
        info = engine.build(self.folder)
        where = self.folder / "out" / info["build_id"]
        for path in (
            self.src / "base.stl",
            where / "assembly.3mf",
            where / "checks.json",
        ):
            old = path.read_bytes()
            path.write_bytes(old + b" ")
            self.assertEqual(engine.describe(self.folder)["status"], "Rebuild")
            with self.assertRaises(ValueError):
                engine.validate(self.folder)
            path.write_bytes(old)
        other = b"not a package"
        (where / "assembly.3mf").write_bytes(other)
        (where / "checks.json").write_bytes(engine._report(info, other))
        with self.assertRaises(ValueError):
            engine.validate(self.folder)

    def test_invalid_sources_and_reflections(self):
        part = self.data["parts"][0]
        for record, key, value in (
            (self.data, "bed_mm", [1, 1]),
            (self.data, "size_mm", [3, 4, 4]),
            (self.data, "name", "another"),
            (part, "file", "../outside.stl"),
            (part, "axes", [1, 2, -3]),
            (part, "axes", [1, 2, 2]),
            (part, "offset", [True, 0, 0]),
            (part, "role", "other"),
            (part, "sha256", "f" * 64),
        ):
            original = record[key]
            record[key] = value
            self.write()
            with self.subTest(key=key), self.assertRaises(ValueError):
                engine.build(self.folder)
            record[key] = original
        self.assertFalse((self.folder / "out").exists())

    def test_mesh_integrity(self):
        for body in (
            self.raw[:-1],
            self.raw[:84] + self.raw[134:184] + self.raw[134:],
            self.raw[:96] + struct.pack("<f", float("nan")) + self.raw[100:],
        ):
            (self.src / "coupon.stl").write_bytes(body)
            self.data["parts"][0]["sha256"] = sha(body)
            self.write()
            with self.assertRaises(ValueError):
                engine.build(self.folder)

    def test_straight_edge_chain_preserves_geometry_and_input(self):
        a, b, c = (0, 0, 0), (2, 0, 0), (0, 4, 0)
        m, n = (1, 0, 0), (1.5, 0, 0)
        # Subdivide one side into three and pair it with two zero-area faces.
        rows = ((a, c, m), (m, c, n), (n, c, b), (a, m, n), (a, n, b))
        raw = (
            self.raw[:80]
            + struct.pack("<I", 8)
            + b"".join(struct.pack("<12x9f2x", *x, *y, *z) for x, y, z in rows)
            + self.raw[134:]
        )
        (self.src / "base.stl").write_bytes(raw)
        self.data["parts"][1]["sha256"] = sha(raw)
        self.write()
        info = engine.build(self.folder)
        self.assertEqual(info, engine.validate(self.folder))
        self.assertEqual((self.src / "base.stl").read_bytes(), raw)
        part = info["parts"][1]
        self.assertEqual(part["straight_edge_splits"], 2)
        self.assertEqual(part["volume_cm3"], 0.004)
        printed = engine.export(self.folder, "base.stl")
        self.assertNotEqual(printed, raw)
        self.assertEqual(sha(printed), part["print_sha256"])
        (self.folder / "out" / info["build_id"] / "base.stl").write_bytes(raw)
        with self.assertRaises(ValueError):
            engine.validate(self.folder)

    def test_changed_during_build_leaves_no_revision(self):
        with patch.object(
            engine, "_reopen", side_effect=lambda *_: self.manifest.write_text("{}")
        ):
            with self.assertRaises(ValueError):
                engine.build(self.folder)
        self.assertFalse(list((self.folder / "out").iterdir()))
