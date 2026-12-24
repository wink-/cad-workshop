"""Program round trips, individual attachment checks and project-scoped wood publication."""

import copy
import json
import os
import struct
import tomllib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, cutting, intent, wood
from workshop.intelligence import designer
from workshop.review import model, records, server
from workshop.wood import connections, params, requirements, workflow
from workshop.wood.appearance import linear_rgb, resolve_piece_finish
from workshop.wood.program import WoodProgram, check, resolve


def shelf():
    p = WoodProgram(units="mm", material="oak")
    p.board("side", (0, 0, 0), (40, 120, 365), axes="zyx", role="leg",
            material="ash", count=2, step=(360, 0, 0))
    for group, y in (("front", 0), ("rear", 70)):
        p.board(group, (40, y, 40), (320, 50, 20), role="slat", count=3, step=(0, 0, 150))
        p.joint(group + "-dowels", group, "side", kind="dowel", points=[[12, 10], [38, 10]],
                diameter=6, length=30, expect=12, basis="proposed")
    p.levels("slat", 3, per_level=2, min_clearance=120)
    p.gap("front-01.z+", "front-02.z-", 130, id="opening")
    p.board_lengths(1000)
    p.edge_profile("eased", "front", face="z+", edges=["front"], kind="roundover", radius=3)
    p.material_finish("ash", color="#282c2f", finish="stained", sheen="matte")
    p.material_finish("oak", color="#d6b576", finish="clear-coat", sheen="satin")
    return p.expect(2, (40, 120, 365), material="ash").expect(6, (320, 50, 20), material="oak")


def small():
    p = WoodProgram(units="mm", material="ash")
    p.board("base", (0, 0, 0), (200, 80, 30), role="rail")
    p.board("cap", (0, 0, 30), (200, 80, 20), role="top")
    p.gap("base.z-", "cap.z+", 50, id="height").board_lengths(600)
    return p


def signature(folder):
    return {p.relative_to(folder): records.file_sha(p) for p in folder.rglob("*") if p.is_file()}


class RequirementTests(TestCase):
    def test_native_inches_and_mm_preserve_targets_and_reject_edits(self):
        for unit in ("in", "mm"):
            with self.subTest(unit=unit):
                source = designer.compile_for_wood("shelf", shelf().spec(), units=unit)
                data = params.normalize(tomllib.loads(source))
                job = wood.parse(data)
                report = requirements.verify(job, data)
                self.assertEqual(len(job.pieces), 8)
                self.assertEqual(report["levels"][0]["members"], [2, 2, 2])
                self.assertAlmostEqual(report["gaps"][0]["actual_mm"], 130, places=5)
                self.assertEqual(report["dowel_pairs"], 24)
                self.assertEqual(report["cut_rows"], 2)
                self.assertEqual(len(job.edge_profiles), 3)
                self.assertEqual(data["board_lengths_mm"], [1000])
                for change, error in (
                    ("move", "Gap from front-01"),
                    ("species", "oak blank"),
                    ("station", "Changed points_mm"),
                    ("tiers", "needs 2 members"),
                    ("quantity", "Cut list expects"),
                    ("missing", "Missing joint"),
                ):
                    edited = copy.deepcopy(data)
                    if change == "move":
                        for b in edited["extra_boards"]:
                            if b["id"] in ("front-02", "rear-02"):
                                b["origin_mm"][2] -= 40
                    elif change == "species":
                        edited["extra_boards"][-1]["material"] = "ash"
                    elif change == "station":
                        edited["connections"][0]["points_mm"][0][0] += 1
                    elif change == "tiers":
                        edited["extra_boards"][-1]["role"] = "support"
                    elif change == "quantity":
                        edited["requirements"]["cuts"][0]["qty"] += 1
                    else:
                        edited["connections"].pop()
                    with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                        wood.parse(edited)

    def test_automatic_horizontal_tiers_and_minimum_clearances(self):
        p = shelf()
        p.data.pop("levels")
        self.assertEqual(p.check()["levels"][0]["tops_mm"], [60, 210, 360])
        p.levels("slat", 3, per_level=2, min_clearance=131)
        self.assertIn("Need at least 131", p.check()["issues"][0])
        p.data["levels"][0]["min_clearance"] = 130
        self.assertTrue(p.check()["ok"])
        p.levels("slat", 3)
        self.assertFalse(p.check()["ok"])
        panel = WoodProgram(units="mm")
        panel.board("screen", (0, 0, 0), (100, 20, 300), role="slat")
        self.assertEqual(panel.check()["levels"], [])

    def test_estimate_and_independent_evidence(self):
        p = shelf()
        p.gap("front-01.z+", "front-02.z-", relative_to="side-01", fraction=.1, id="photo")
        raw = tomllib.loads(p.toml("shelf"))
        report = requirements.verify(wood.parse(raw), raw)
        self.assertTrue(report["gaps"][1]["estimated"])
        self.assertIn("warning", report["gaps"][1])
        raw["params"] = {"height": 130}
        raw["requirements"]["gaps"][0]["size_mm"] = "=height"
        with self.assertRaises(ValueError):
            wood.parse(raw)

    def test_recompile_keeps_omitted_evidence_and_prevents_relaxation(self):
        p = shelf()
        old = tomllib.loads(p.toml("shelf"))
        for key in ("cuts", "levels", "gaps", "board_lengths", "edge_profiles"):
            p.data.pop(key)
        spec = p.spec()
        spec.pop("appearance")
        source = designer.compile_for_wood("shelf", spec, previous_wood=old)
        current = tomllib.loads(source)
        self.assertEqual(current["requirements"], old["requirements"])
        self.assertEqual(current["board_lengths_mm"], [1000])
        self.assertEqual(current["edge_profiles"], old["edge_profiles"])
        self.assertEqual(current["appearance"], old["appearance"])
        p.data["joints"][0]["points"][0][0] += 1
        with self.assertRaisesRegex(ValueError, "Changed saved joints"):
            designer.compile_for_wood("shelf", p.spec(), previous_wood=old)
        p = shelf().board_lengths(1200)
        with self.assertRaisesRegex(ValueError, "Purchase lengths"):
            designer.compile_for_wood("shelf", p.spec(), previous_wood=old)

    def test_same_size_material_swaps_preserve_totals_but_fail_by_piece(self):
        p = WoodProgram(units="mm", material="oak")
        for i, (pid, material) in enumerate((("first", "ash"), ("second", "oak"))):
            p.board(pid, (0, 50 * i, 0), (200, 50, 25), material=material)
            p.expect(1, (200, 50, 25), material=material)
        old = tomllib.loads(p.toml("pair"))
        p.data["parts"][0]["material"], p.data["parts"][1]["material"] = "oak", "ash"
        swapped = tomllib.loads(p.toml("pair"))
        self.assertEqual(swapped["requirements"]["cuts"], old["requirements"]["cuts"])
        swapped["requirements"] = old["requirements"]
        with self.assertRaisesRegex(ValueError, "first requires ash. Found oak"):
            wood.parse(swapped)
        with self.assertRaisesRegex(ValueError, "first requires ash. Found oak"):
            designer.compile_for_wood("pair", p.spec(), previous_wood=old)

    def test_each_bearing_end_and_both_sides_of_a_bore(self):
        p = shelf()
        first = p.data["joints"][0]
        first.update(mate="side-01", expect=6)
        r = p.check()
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["missing_ends"]), 3)
        self.assertIn("front-02.x+ to side-02", " ".join(r["issues"]))
        p.data.pop("joints")
        r = p.check()
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["missing_ends"]), 12)
        self.assertIn("12 bearing ends", r["review"])
        job = wood.parse(tomllib.loads(shelf().toml("shelf")))
        pairs = connections.check_dowels(job)
        self.assertEqual(len(pairs), 24)
        index = next(i for i, op in enumerate(job.operations) if op.id == pairs[0]["bores"][1])
        op = job.operations[index]
        for mismatch in (replace(op, uv=(op.uv[0] + .4, op.uv[1])), replace(op, depth=op.depth + 1),
                         replace(op, size=(op.size[0] + 1,)), replace(op, piece="side-02")):
            job.operations[index] = mismatch
            with self.assertRaisesRegex(ValueError, op.id):
                connections.check_dowels(job)
            self.assertEqual(len(job.operations), 48)

    def test_trim_kerf_and_section_limits(self):
        p = small().board_lengths(200)
        r = p.check()
        self.assertFalse(r["ok"])
        self.assertEqual(r["board_capacity"], [{"raw_mm": 200, "usable_mm": 190}])
        self.assertEqual(r["default_kerf_mm"], 3.2)
        self.assertIn("trim at each end", r["issues"][0])
        self.assertTrue(p.check(board_trim_mm=0)["ok"])
        self.assertFalse(p.check(board_trim_mm=-1)["ok"])
        p.board_lengths(210)
        self.assertTrue(p.check()["ok"])
        imp = WoodProgram(units="in").board("cap", (0, 0, 0), (24, 3, 1))
        imp.board_lengths(24, 36).board_lengths(24, section=(1, 3))
        self.assertFalse(imp.check()["ok"])
        self.assertAlmostEqual(imp.check()["board_trim_mm"], 6.35)

    def test_per_attribute_finish_and_legacy_roles(self):
        p = shelf().part_finish("front-01", sheen="matte")
        r = p.check(include_parts=True)
        keyed = {row["id"]: row for row in r["parts"]}
        self.assertEqual(keyed["front-01"]["sheen"], "matte")
        self.assertEqual(keyed["front-02"]["sheen"], "satin")
        self.assertEqual(keyed["front-01"]["color"], keyed["front-02"]["color"])
        self.assertNotEqual(keyed["front-01"]["color"], keyed["side-01"]["color"])
        self.assertEqual(keyed["front-01"]["finish"], "clear-coat")
        bad = p.part_finish("missing", color="#bbbbbb")
        self.assertFalse(bad.check()["ok"])
        r = check(p.data, "oak", include_parts=True,
                  appearance=dict(frame_color="#000000", panel_color="#ffffff"))
        self.assertEqual([i["color"] for i in r["parts"]].count([1, 1, 1]), 6)
        p = WoodProgram(units="in", material="oak_in").board("cap_in", (0, 0, 0), (24, 2, 1))
        p.material_finish("oak_in", color="#282828").part_finish("cap_in", sheen="matte")
        job = wood.parse(tomllib.loads(p.toml("table")))
        self.assertEqual(resolve_piece_finish(job.pieces[0], job.appearance)["sheen"], "matte")


class PublicationTests(TestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(TemporaryDirectory(prefix="Wood agent test "))).resolve()
        self.enterContext(patch.dict(os.environ, CAD_WORKSPACE=str(self.ws)))
        self.folder = self.ws / "projects" / "shelf"

    def test_scoped_mcp_read_only_permissions_and_invalid_inputs(self):
        for kwargs in ({}, {"actions": True}, {"skills": True, "preview": True}, {"studio": True}):
            node = server.Server("shelf", **kwargs)
            self.assertNotIn("save_wood_program", node.tools)
            self.assertTrue(node.call("save_wood_program", {})["isError"])
        with self.assertRaises(ValueError):
            server.Server(studio=True, wood_write=True)
        with self.assertRaises(ValueError):
            server.config("shelf", studio=True, wood_write=True)
        reader = server.Server("shelf", skills=True, preview=True)
        self.assertIn("preview_wood_program", reader.tools)
        node = server.Server("shelf", wood_write=True)
        tools = node.tools
        self.assertNotIn("build_project", tools)
        self.assertTrue(tools["save_wood_program"]["annotations"]["destructiveHint"])
        self.assertFalse(tools["save_wood_program"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["preview_wood_program"]["annotations"]["readOnlyHint"])
        self.assertNotIn("include_mesh", tools["preview_wood_program"]["inputSchema"]["properties"])
        self.assertIn("--allow-wood-write", server.config("shelf", wood_write=True)["mcpServers"]["cad-shelf"]["args"])
        for args in ({}, {"document": {}}, {"document": {}, "preview_sha256": "x"},
                     {"document": {}, "preview_sha256": "0" * 64, "project": "other"}):
            self.assertTrue(node.call("save_wood_program", args)["isError"])
        with patch.object(core, "data_root", return_value=self.ws / "new"):
            self.assertTrue(node.call("preview_wood_program", {"document": small().data})["isError"])
        self.assertFalse(self.folder.exists())

    def test_scoped_preview_publish_and_reopen_assets(self):
        node = server.Server("shelf", preview=True, wood_write=True)
        doc = shelf().document()
        before = signature(self.ws)
        answer = node.call("preview_wood_program", dict(document=doc, include_mesh=True))
        self.assertFalse(answer["isError"], str(answer)[:200])
        trial = answer["structuredContent"]
        self.assertNotIn(str(self.ws), str(trial))
        self.assertEqual(len(trial["bodies"]), 8)
        self.assertEqual(len(trial["dowel_pairs"]), 24)
        self.assertNotIn("revision", trial)
        self.assertEqual(before, signature(self.ws))
        proof = dict(document=doc, preview_sha256=trial["preview_sha256"])
        ans = node.call("save_wood_program", proof)
        self.assertFalse(ans["isError"], str(ans)[:200])
        saved = ans["structuredContent"]
        self.assertEqual(saved["source_sha256"], trial["source_sha256"])
        self.assertEqual(saved["changes"], trial["changes"])
        self.assertEqual(len(saved["changes"]["added"]), 8)
        self.assertTrue(node.call("save_wood_program", proof)["isError"])
        rec = records.read(self.folder)
        self.assertEqual(saved["record_sha256"], rec.digest)
        self.assertEqual(rec.report["checks"]["verified_colors"], 8)
        self.assertEqual(saved["purchases"]["unpriced_hardware"], 24)
        plan = saved["purchases"]["board_plan"]
        self.assertEqual(len(plan), 3)
        self.assertCountEqual([r["id"] for b in plan for r in b["cuts"]], saved["changes"]["added"])
        for board in plan:
            self.assertEqual(board["raw_mm"] - board["total_trim_mm"], board["usable_mm"])
            self.assertAlmostEqual(board["usable_mm"], board["kerf_loss_mm"] + board["offcut_mm"]
                                   + sum(cut["span_mm"] for cut in board["cuts"]))
        self.assertEqual(saved["checks"]["requirements"]["dowel_pairs"], 24)
        self.assertEqual(saved["checks"]["verified_edge_profiles"], 3)
        self.assertEqual({x["code"] for x in saved["findings"]}, {"CONCEPT_ONLY", "UNCONFIRMED_CONNECTION"})
        self.assertEqual(intent.measure(rec)["feature.gap.opening.actual_mm"], 130)
        self.assertEqual(intent.measure(rec)["feature.levels.slat.count"], 3)
        self.assertIn("Matched drilling", (rec.directory / "assembly.html").read_text(encoding="utf8"))
        self.assertIn("#d6b576", (rec.directory / "assembly.html").read_text(encoding="utf8"))
        plan, report = cutting.validate(self.folder)
        self.assertEqual(report["stock_count"], 3)
        self.assertIn("24 unpriced", (plan / "cutting.html").read_text(encoding="utf8"))
        data = model.glb_bytes(rec)
        header = json.loads(data[20:20 + struct.unpack_from("<I", data, 12)[0]])
        colors = {m["name"]: m["pbrMetallicRoughness"] for m in header["materials"]}
        for body in trial["bodies"]:
            actual = colors[body["id"]]["baseColorFactor"][:3]
            for a, b in zip(actual, linear_rgb(body["color"]), strict=True):
                self.assertAlmostEqual(a, b, places=5)
        self.assertNotEqual(colors["side-01"]["roughnessFactor"], colors["front-01"]["roughnessFactor"])

    def test_protect_existing_source_settings_and_intent(self):
        core.new_project("wood", "shelf", family="workshop", units="mm")
        source = self.folder / "design.toml"
        original = source.read_bytes()
        cfg = self.folder / "src" / "cutting.toml"
        cfg.write_text("board_trim_mm = 0\n", encoding="utf8")
        p = small().board_lengths(200)
        proof = p.preview_project("shelf", write=self.ws / "offline")
        self.assertTrue((self.ws / "offline" / "index.html").is_file())
        self.assertEqual(proof["purchases"]["board_trim_mm"], 0)
        self.assertEqual([b["offcut_mm"] for b in proof["purchases"]["board_plan"]], [0, 0])
        self.assertEqual(source.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "unused directory"):
            p.preview_project("shelf", write=self.ws / "offline")
        with self.assertRaisesRegex(ValueError, "outside the projects"):
            p.preview_project("shelf", write=self.folder / "private")
        digest = proof["preview_sha256"]
        for path in (source, cfg, self.folder / "brief.md"):
            contents = path.read_bytes()
            path.write_bytes(contents + b"\n")
            with self.assertRaisesRegex(ValueError, "stale"):
                p.save_project("shelf", digest)
            path.write_bytes(contents)
        other = small().board_lengths(200).material_finish("ash", color="#444444")
        with self.assertRaisesRegex(ValueError, "stale"):
            other.save_project("shelf", digest)
        spec = self.folder / "intent.json"
        spec.write_text(json.dumps(dict(schema=1, project="shelf", kind="wood", units="mm",
                                        rules={"step.z_mm": 42.0})), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "stale"):
            p.save_project("shelf", digest)
        with self.assertRaisesRegex(ValueError, "Correction required"):
            p.preview_project("shelf")
        spec.unlink()
        self.assertFalse(list((self.folder / "out").glob("wood-*Z")))
        saved = p.save_project("shelf", digest)
        self.assertTrue(saved["ok"])
        backup = self.folder / "out" / ("wood-source-" + records.sha(original) + ".toml")
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(cfg.read_bytes().strip(), b"board_trim_mm = 0")
        self.assertEqual(records.read(self.folder).directory.name, saved["revision"])

    def test_preserve_native_screw_stations_and_rough_stock_in_preview(self):
        core.new_project("wood", "shelf", family="workshop", units="mm")
        p = small().board_lengths(230)
        master = self.folder / "design.toml"
        master.write_text(p.toml("shelf") + """
[[screw_joints]]
id = "top-fix"
piece = "cap"
receiver = "base"
face = "z+"
diameter_mm = 5
gauge = 8
length_mm = 35
points_mm = [[30, 24], [170, 24]]
pilot_mm = [3, 15]
counterbore_mm = [12, 4]
""", encoding="utf8")
        settings = self.folder / "src" / "cutting.toml"
        settings.write_text("board_trim_mm=5\n[rough_lengths_mm]\ncap=215\n", encoding="utf8")
        original = signature(self.folder)
        report = p.preview_project("shelf")
        self.assertEqual(signature(self.folder), original)
        self.assertEqual(report["changes"]["unchanged"], 2)
        self.assertEqual(report["purchases"]["hardware_count"], 2)
        self.assertEqual(report["checks"]["verified_operations"], 6)
        board = next(b for b in report["purchases"]["board_plan"] if b["cuts"][0]["id"] == "cap")
        self.assertEqual(board["raw_mm"], 230)
        self.assertEqual(board["usable_mm"], 220)
        self.assertEqual(board["cuts"][0]["span_mm"], 215)
        self.assertEqual(board["cuts"][0]["finished_mm"], 200)
        settings.write_text("board_trim_mm=5\n[rough_lengths_mm]\ncap=221\n", encoding="utf8")
        with self.assertRaises(ValueError):
            p.preview_project("shelf")

    def test_history_rejects_loss_of_one_stock_rule(self):
        p = small().board_lengths(600, section=(80, 30)).board_lengths(600, section=(80, 20))
        source = p.toml("shelf").encode()
        stage = self.folder / "out" / "wood-20250101-000000-000001Z"
        stage.mkdir(parents=True)
        (stage / "design.toml").write_bytes(source)
        (stage / "checks.json").write_text(json.dumps({"sha256": {"design.toml": records.sha(source)}}))
        data = params.normalize(tomllib.loads(source.decode()))
        requirements.check_history(self.folder, data)
        data["board_rules"].pop()
        with self.assertRaisesRegex(ValueError, "Missing saved purchase lengths for"):
            requirements.check_history(self.folder, data)

    def test_rebuild_rejects_dropped_table_and_ignores_sibling_outputs(self):
        p = small()
        token = p.preview_project("shelf")["preview_sha256"]
        saved = p.save_project("shelf", token)
        source = self.folder / "design.toml"
        initial = source.read_text(encoding="utf8")
        source.write_text(initial.split("[[requirements.gaps]]")[0], encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Missing saved gaps"):
            wood.build(self.folder)
        with self.assertRaisesRegex(ValueError, "Missing saved gaps"):
            p.preview_project("shelf")
        self.assertEqual(records.history(self.folder)[-1], saved["revision"])
        source.write_text(initial, encoding="utf8")
        changed = small().material_finish("ash", color="#333333")
        trial = changed.preview_project("shelf")
        self.assertEqual(trial["retained"]["gaps"], 1)
        self.assertEqual(trial["changes"]["modified"], ["base", "cap"])
        self.assertEqual(trial["changes"]["removed"], [])
        changed.data.pop("gaps")
        changed.data["parts"][1]["size"][2] = 25
        with self.assertRaisesRegex(ValueError, "must be 50"):
            changed.preview_project("shelf")

    def test_rollback_and_link_checks(self):
        core.new_project("wood", "shelf", family="workshop", units="mm")
        p = small()
        token = p.preview_project("shelf")["preview_sha256"]
        source = self.folder / "design.toml"
        original = source.read_bytes()
        real = os.replace

        def fail_master(src, dest):
            if Path(dest) == source:
                raise OSError("simulated publication failure")
            return real(src, dest)

        with patch.object(os, "replace", side_effect=fail_master), self.assertRaisesRegex(OSError, "simulated"):
            p.save_project("shelf", token)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(list((self.folder / "out").glob("*-20*Z")))
        self.assertFalse((self.folder / "out" / ".workshop-save").exists())
        os.link(source, self.ws / "link")
        with self.assertRaisesRegex(ValueError, "regular file"):
            p.preview_project("shelf")
        core.new_project("part", "unrelated")
        with self.assertRaisesRegex(ValueError, "not a wood design"):
            p.preview_project("unrelated")

    def test_malformed_documents_and_unsafe_project_names(self):
        for invalid in ([], {"kind": "other", "wood_program": {}},
                        {"kind": "wood", "wood_program": [], "title": "t"},
                        {"kind": "wood", "wood_program": {}, "file": "local"},
                        {"kind": "wood", "wood_program": {}, "material": 10},
                        {"kind": "wood", "wood_program": {"x": "a" * 90000}}):
            with self.subTest(kind=type(invalid)), self.assertRaises(ValueError):
                workflow.document(invalid)
        for bad in ("../other", "folder/part", "", "Mixed"):
            with self.assertRaises(ValueError):
                workflow.run(bad, small().data)
        self.assertFalse(self.folder.exists())
