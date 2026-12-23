"""Checked hardware edits using an existing joint and a two-layer pull."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
from unittest import TestCase

from workshop import cutting, packet, wood
from workshop.app import joinery, projects
from workshop.intelligence import agent
from workshop.review import records
from workshop.wood import solids, templates
from tests.test_joinery_chat import PLAN, SOURCE


FIT = b"""
[[extra_boards]]
id = "inner"
role = "rail"
material = "ash"
origin_mm = [16, 19, 0]
size_mm = [330, 19, 38]

[[extra_hardware]]
id = "bar"
kind = "handle"
piece = "rail"
at_mm = [180, 0, 19]

[[extra_hardware]]
id = "runner"
kind = "slide"
piece = "inner"
at_mm = [346, 28, 19]
"""
PULL = ["bar", "inner", "x", 96, 5, 44]
SLIDE = ["runner", "end"]
REQUEST = {"counterbores": {"joint-01": [12, 4]}, "pulls": [PULL], "pending_slides": [SLIDE]}


class HardwareChatTests(TestCase):
    def setUp(self):
        self.raw = joinery.propose(SOURCE + FIT, PLAN)["text"].replace("\n", "\r\n").encode()

    def test_hardware_preview_save_and_packet(self):
        with TemporaryDirectory() as tmp:
            project = Path(tmp) / "frame"
            (project / "out").mkdir(parents=True)
            (project / "src").mkdir()
            master = project / "design.toml"
            master.write_bytes(self.raw)
            wood.build(project)
            info = projects.describe(project)
            info["joinery"] = ctx = joinery.context(records.read(project))
            self.assertEqual(ctx["existing_joints"], [["joint-01", "cap", "end", "z+", 1, 5, False]])
            self.assertEqual({h[0] for h in ctx["fittings"]}, {"bar", "runner"})
            reply = agent.parse_reply(json.dumps({"joinery": REQUEST}), info)
            req = {k: info[k] for k in ("name", "sha", "revision", "digest", "intent_sha")}
            req["text"] = joinery.propose(projects.guard(project, req), reply["joinery"])["text"]
            preview = projects.preview_source(project, req, {})
            self.assertEqual(master.read_bytes(), self.raw)
            self.assertIn("SLIDE_PATTERN_PENDING", [f["code"] for f in preview["findings"]])
            projects.save_source(project, dict(req, preview=preview["preview"]), {})
            _, report = wood.validate(project)
            checks = report["checks"]
            self.assertEqual(checks["verified_operations"], 8)
            self.assertEqual(checks["dxf_operations"], 8)
            removed = math.pi / 4 * ((12**2 - 5**2) * 4 + 4 * 5**2 * 19)
            self.assertAlmostEqual(info["metrics"]["net_wood_mm3"] - removed, checks["net_wood_mm3"], delta=.002)
            ctx = joinery.context(records.read(project))
            self.assertEqual(ctx["pending_slides"], ["runner"])
            self.assertEqual(ctx["mounted_pulls"], ["bar"])
            self.assertTrue(ctx["existing_joints"][0][-1])
            cutting.build(project)
            cutting.validate(project)
            parts = {p["id"]: p for p in packet._build_guide(packet.collect(project))["parts"]}
            self.assertEqual({k for k, p in parts.items() if any(
                "Slide mounting holes" in a for a in p.get("advisories", []))}, {"inner", "end"})
            self.assertEqual([o["kind"] for o in parts["cap"]["ops"]], ["counterbore", "screw-clearance"])
            self.assertEqual(parts["cap"]["hardware"][0]["at"][2], 196)
            bolts = [h for h in parts["inner"]["hardware"] if h["kind"] == "handle-bolt"]
            self.assertEqual([h["at"] for h in bolts], [(132, 38, 19), (228, 38, 19)])
            self.assertEqual([h["length"] for h in bolts], [44, 44])
            for name, start in (("rail", 132), ("inner", 116)):
                self.assertEqual([o["uv"] for o in parts[name]["ops"] if o["kind"] == "pull-clearance"],
                                 [(start, 19), (start + 96, 19)])
            _, proof = templates.build(project, paper="letter", compact=True, all_pages=True)
            self.assertEqual(proof["scale"], 1)
            self.assertGreater(proof["verified_segments"], 0)

    def test_reject_unchecked_recesses(self):
        for pair in ([5, 3], [10, 19], [40, 2], [10, 0], [10], [True, 3]):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                joinery.propose(self.raw, {"counterbores": {"joint-01": pair}})
        with self.assertRaisesRegex(ValueError, "stop inside"):
            joinery.propose(self.raw.replace(b"length_mm = 35", b"length_mm = 198"), REQUEST)
        result = joinery.propose(self.raw, REQUEST)
        with self.assertRaisesRegex(ValueError, "already has"):
            joinery.propose(result["text"].encode(), REQUEST)
        job = wood.parse(tomllib.loads(result["text"]))
        op = next(o for o in job.operations if o.kind == "counterbore")
        with self.assertRaisesRegex(ValueError, "matching clearance"):
            solids.bore_volume(op, [op])

    def test_reject_missing_patterns_bad_mounts_and_overlaps(self):
        for pull in (PULL[:-1], PULL[:2] + ["y", 96, 5, 44], PULL[:3] + [96, 5, 38],
                     PULL[:3] + [288, 5, 44], PULL[:3] + [350, 5, 44], ["runner", *PULL[1:]],
                     ["bar", "cap", *PULL[2:]], PULL[:3] + [0, 5, 44]):
            with self.subTest(pull=pull), self.assertRaises(ValueError):
                joinery.propose(self.raw, {"pulls": [pull]})
        for bad in ({"pending_slides": [["runner", "missing"]]}, {"pending_slides": [SLIDE, SLIDE]},
                    {"pending_slides": [["bar", "end"]]}, {"pending_slides": [[*SLIDE, 3]]},
                    {"pulls": [PULL, PULL]}, {"slide_holes": [SLIDE]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                joinery.propose(self.raw, bad)

    def test_pull_must_miss_an_unpiloted_screw_tip(self):
        raw = self.raw + b"""
[[extra_boards]]
id = "side"
role = "rail"
material = "ash"
origin_mm = [0, 19, 0]
size_mm = [16, 19, 38]
"""
        screw = ["side", "inner", "x-", 5, 8, 35, [[9.5, 19]]]
        source = joinery.propose(raw, {"screws": [screw]})["text"].encode()
        with self.assertRaisesRegex(ValueError, "intersects a screw path"):
            joinery.propose(source, {"pulls": [["bar", "inner", "x", 300, 5, 45]]})
        joinery.propose(source, {"pulls": [PULL]})

    def test_vertical_pair_and_pending_only(self):
        result = joinery.propose(self.raw, {"pending_slides": [SLIDE]})
        job = wood.parse(tomllib.loads(result["text"]))
        original = wood.parse(tomllib.loads(self.raw.decode()))
        self.assertEqual(job.operations, original.operations)
        self.assertEqual(job.hardware, original.hardware)
        vertical = {"pulls": [["bar", "inner", "z", 22, 4, 45]]}
        job = wood.parse(tomllib.loads(joinery.propose(self.raw, vertical)["text"]))
        self.assertEqual([h.at for h in job.hardware if h.kind == "handle-bolt"],
                         [(180, 38, 8), (180, 38, 30)])
