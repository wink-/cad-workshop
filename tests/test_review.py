"""Acceptance examples, read-only boundaries and the CAD review tool protocol."""

import json
import os
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core
from workshop.buildings import workflow as buildings
from workshop.parts import workflow as parts
from workshop.plans import starter
from workshop.plans import workflow as plans
from workshop.review import access, assembly, cli, model, records, server, sheet
from workshop.review.delta import compare


def make_pair(root, kind, name, edit):
    project = fixtures.copy_built(
        root, kind, name, **({"part": "plate"} if kind == "part" else {})
    )
    first = records.read(project).directory
    source = project / "design.toml"
    build = {
        "part": lambda p: parts.build(p, "generic-pla"),
        "plan": plans.build,
        "building": buildings.build,
    }[kind]
    source.write_text(edit(source.read_text(encoding="utf8")), encoding="utf8")
    second = build(project)[0]
    return (records.read(project, first.name), records.read(project, second.name))


class AccessTests(TestCase):
    def route(self, data):
        return access.routes(access.from_source(data, data["paper"], data["scale"]))

    def test_units_and_thick_walls(self):
        for units in ("in", "mm"):
            data = tomllib.loads(starter.starter("studio", units))
            data["walls"][4]["thickness"] = 10 if units == "in" else 254
            self.assertEqual(
                self.route(data)["routes"]["Office"],
                ["Exterior", "D1", "Studio", "D3", "Office"],
            )

    def test_missing_exterior_door_and_duplicate_names(self):
        data = tomllib.loads(starter.starter("studio"))
        data["rooms"][0]["name"] = "Office"
        data["doors"].pop(0)
        result = self.route(data)
        self.assertEqual(len(set(result["unreachable"])), 3)
        self.assertFalse(result["routes"])

    def test_auto_room(self):
        data = tomllib.loads(starter.starter("studio"))
        data["rooms"] = []
        self.assertEqual(len(self.route(data)["routes"]), 3)


class ReviewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory(prefix="CAD reviews ")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.base = cls.root / "projects"
        cls.plate = make_pair(
            cls.base,
            "part",
            "mount",
            lambda s: s.replace("pitch_x_mm = 60", "pitch_x_mm = 54"),
        )
        cls.studio = make_pair(
            cls.base,
            "plan",
            "studio",
            lambda s: "".join(l for l in s.splitlines(True) if 'id = "D3"' not in l),
        )
        cls.shed = make_pair(
            cls.base,
            "building",
            "shed",
            lambda s: s.replace("offset = 22.25", "offset = 50.25"),
        )

    def test_equal_volume_not_equal_feature(self):
        diff = compare(*self.plate, locks=["pitch_x_mm", "bore.1"])
        self.assertAlmostEqual(diff["material"]["added_mm3"], 248.392909, places=4)
        self.assertEqual(diff["material"]["added_mm3"], diff["material"]["removed_mm3"])
        self.assertEqual(len(diff["features"]), 4)
        self.assertEqual(diff["metrics"]["pitch_x_mm"], {"before": 60, "after": 54})
        self.assertIn("volume_mm3", diff["unchanged"])
        self.assertEqual([f["code"] for f in diff["findings"]], ["LOCK_CHANGED"] * 2)
        with self.assertRaises(ValueError):
            compare(*self.plate, locks=["typo"])

    def test_same_revision(self):
        for r, _ in (self.plate, self.studio, self.shed):
            result = compare(r, r)
            for key in (
                "metrics",
                "features",
                "input_sections",
                "cuts",
                "routes",
                "takeoff",
            ):
                self.assertFalse(result.get(key))
            findings = result.get("findings") or []
            self.assertTrue(
                all(item.get("code") == "CONCEPT_ONLY" for item in findings),
                findings,
            )
            if r.kind == "part":
                self.assertEqual(result["material"], {"added_mm3": 0, "removed_mm3": 0})

    def test_plan_and_html(self):
        before, after = self.studio
        a, b, result = cli.pair(after.folder)
        self.assertEqual(a.digest, before.digest)
        self.assertEqual(b.digest, after.digest)
        self.assertEqual(result["unreachable"], ["Office"])
        self.assertIsNone(result["routes"]["Office"]["after"])
        self.assertIn("opening.D3", result["features"])
        self.assertEqual(result["findings"][0]["code"], "NO_DOOR_ROUTE")
        html = sheet.render(a, b, result)
        self.assertIn("NO_DOOR_ROUTE", html)
        self.assertEqual(html.count("data:image/svg+xml;base64,"), 2)
        self.assertNotIn("<script", html)

    def test_cut_list_attribution(self):
        result = compare(*self.shed)
        self.assertEqual(result["metrics"]["cuts"], {"before": 160, "after": 159})
        self.assertEqual(result["metrics"]["count.stud"], {"before": 35, "after": 34})
        self.assertIn("roof_area_m2", result["unchanged"])
        cuts = result["cuts"]["south/-/base-plate"]
        self.assertEqual(sorted(x[2] for x in cuts["added"]), [1320.8, 2641.6])
        self.assertIn("opening.D1", result["features"])
        self.assertTrue(result["takeoff"])

    def test_tamper_and_paths(self):
        a, b = self.studio
        for name in (
            "../other",
            "../mount/out/" + self.plate[0].directory.name,
            "",
            str(b.directory),
        ):
            with self.assertRaises(ValueError):
                records.read(a.folder, name)
        for file in [b.directory / "walls.csv", b.folder / "design.toml"]:
            original = file.read_bytes()
            try:
                file.write_bytes(original + b"\n")
                with self.assertRaises(ValueError):
                    records.read(a.folder)
                self.assertEqual(
                    records.read(a.folder, a.directory.name).digest, a.digest
                )
            finally:
                file.write_bytes(original)

    def test_block_links(self):
        _a, b = self.studio
        file = b.directory / "review.svg"
        target = self.root / "outside.svg"
        target.write_bytes(file.read_bytes())
        backup = file.with_suffix(".orig")
        file.rename(backup)
        try:
            os.link(target, file)
            with self.assertRaises(ValueError):
                records.read(b.folder)
            file.unlink()
            if os.name != "nt":
                file.symlink_to(target)
                with self.assertRaises(ValueError):
                    records.read(b.folder)
        finally:
            file.unlink(missing_ok=True)
            backup.rename(file)

    def test_read_only_and_pin(self):
        a, b = self.studio
        with patch.object(core, "ROOT", self.root):
            s = server.Server("studio")
            initial = set(self.root.rglob("*"))
            self.assertNotIn("get_preview", s.tools)
            self.assertEqual(len(s.tools), 4)
            self.assertTrue(
                all(x["annotations"]["readOnlyHint"] for x in s.tools.values())
            )
            self.assertTrue(s.call("list_revisions", {"project": "mount"})["isError"])
            self.assertTrue(
                s.call("describe_revision", {"revision": "../mount"})["isError"]
            )
            args = {"revision": b.directory.name, "record_sha256": a.digest}
            self.assertTrue(s.call("review_revision", args)["isError"])
            args["record_sha256"] = b.digest
            self.assertFalse(s.call("review_revision", args)["isError"])
            preview = server.Server("studio", True).call("get_preview", args)
            self.assertIn("<svg", preview["content"][0]["text"])
            resp = s.call(
                "compare_revisions",
                {
                    "base": a.directory.name,
                    "base_sha256": a.digest,
                    "target": b.directory.name,
                    "target_sha256": b.digest,
                },
            )
            self.assertIn("NO_DOOR_ROUTE", resp["content"][0]["text"])
            self.assertNotIn(str(self.root), str(resp))
            self.assertEqual(initial, set(self.root.rglob("*")))

    def test_stdio_handshake(self):
        cfg = server.config("example")["mcpServers"]["cad-example"]
        reqs = [
            ("initialize", {"protocolVersion": "2025-11-25"}),
            ("notifications/initialized", {}),
            ("tools/list", {}),
            ("tools/call", {"name": "get_preview"}),
            ("ping", {}),
        ]
        lines = ["{"] + [
            json.dumps(
                dict(jsonrpc="2.0", method=m, params=p, **({} if i == 1 else {"id": i}))
            )
            for i, (m, p) in enumerate(reqs)
        ]
        result = subprocess.run(
            [cfg["command"], *cfg["args"]],
            cwd=self.root,
            input="\n".join(lines) + "\n",
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        bad, init, tools, rejected, pong = map(json.loads, result.stdout.splitlines())
        self.assertEqual(bad["error"]["code"], -32700)
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(len(tools["result"]["tools"]), 4)
        self.assertEqual(rejected["error"]["code"], -32602)
        self.assertEqual(pong["result"], {})

    def spec(self, change=lambda s: s):
        r = self.plate[1]
        src = r.folder / "src"
        src.mkdir(exist_ok=True)
        doc = (
            (core.ROOT / "examples/assembly/assembly.toml")
            .read_text(encoding="utf8")
            .replace("-30", "-27")
        )
        (src / "assembly.toml").write_text(change(doc), encoding="utf8")
        return r

    def test_catalog_and_assembly(self):
        self.assertEqual(assembly.catalog()["bearing-608"]["bore_mm"], 8)
        items, report = assembly.check(self.spec())
        self.assertTrue(report["ok"])
        self.assertFalse(report["findings"])
        self.assertEqual(len(items), 3)
        self.assertEqual(report["pairs"][1]["gap_mm"], 0.25)
        self.assertEqual(len(report["contact_groups"]), 1)

    def test_clash_and_bottoming(self):
        r = self.spec(
            lambda s: s.replace("[-27", "[-29").replace(
                "length_mm = 12", "length_mm = 14"
            )
        )
        _, report = assembly.check(r)
        self.assertFalse(report["ok"])
        self.assertEqual(
            {f["code"] for f in report["findings"]}, {"CLASH", "BOTTOMING"}
        )
        self.assertGreater(report["pairs"][1]["overlap_mm3"], 32)

    def test_driver_and_gap(self):
        r = self.spec(
            lambda s: (
                s
                + '\n[[items]]\nid="stop"\nsource="model"\nat_mm=[1,0,20]\n'
                + '[[gaps]]\na="bolt"\nb="plate"\nmin_mm=0.5\n'
            )
        )
        findings = assembly.check(r)[1]["findings"]
        self.assertEqual(
            {f["code"] for f in findings}, {"GAP", "DISCONNECTED", "DRIVER_BLOCKED"}
        )

    def test_imported_step_and_traversal(self):
        r = self.spec(lambda s: s.replace("washer-m4", "../model.step"))
        with self.assertRaises(ValueError):
            assembly.check(r)
        r = self.spec(lambda s: s.replace("washer-m4", "other.step"))
        (r.folder / "src/other.step").write_bytes(r.files["model.step"])
        self.assertIn("other.step", assembly.check(r)[1]["source_files"])

    def test_native_and_viewer(self):
        r = self.spec()
        view = model.inspection(r.folder, True)
        self.assertIn('id="explode"', Path(view["viewer"]).read_text(encoding="utf8"))
        result = model.publish_live(r.folder, True, False)
        live = Path(result["snapshot"])
        objs = json.loads(live.read_bytes())["objects"]
        self.assertEqual(len(objs), 3)
        self.assertTrue(all(o["brep"] and o["faces"] for o in objs))
        live.write_text("{}", encoding="utf8")
        with self.assertRaises(ValueError):
            model.publish_live(r.folder, True, False)

    def test_unknown_ids(self):
        for name in ("CON", "../../file", "/root", "c:stuff", "_"):
            with self.assertRaises(ValueError):
                server.Server(name)
        with self.assertRaises(ValueError):
            cli.pair(self.shed[0].folder, target=self.shed[0].directory.name)
