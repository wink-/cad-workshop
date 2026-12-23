"""Synthetic face-to-face wood joints in the checked Design workflow."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import cutting, packet, wood
from workshop.app import joinery, projects
from workshop.intelligence import agent
from workshop.review import records


SOURCE = b"""name = "frame"
kind = "wood"
family = "bench"
frame = "explicit"
material = "ash"
currency = "USD"
units = "mm"
width_mm = 400
depth_mm = 100
height_mm = 200
thickness_mm = 19

[[extra_boards]]
id = "rail"
role = "rail"
material = "ash"
origin_mm = [0, 0, 0]
size_mm = [362, 19, 38]

[[pocket_holes]]
id = "right"
piece = "rail"
face = "y+"
edge = "x+"
count = 2  # Keep this note

[[extra_boards]]
id = "end"
role = "leg"
material = "ash"
origin_mm = [362, 0, 0]
size_mm = [38, 38, 181]

[[extra_boards]]
id = "cap"
role = "top"
material = "ash"
origin_mm = [0, 0, 181]
size_mm = [400, 100, 19]
"""
SCREW = ["cap", "end", "z+", 5, 8, 35, [[381, 19]], [3, 15]]
PLAN = {"pockets": {"right": [19]}, "screws": [SCREW]}


class JoineryTests(TestCase):
    def test_guarded_preview_save_and_guide(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "frame"
            (p / "out").mkdir(parents=True)
            (p / "src").mkdir()
            master = p / "design.toml"
            master.write_bytes(SOURCE)
            wood.build(p)
            initial = records.read(p)
            info = projects.describe(p)
            codes = {f["code"]: f for f in info["findings"]}
            self.assertIn("NARROW_POCKET_HOLE_PAIR", codes)
            # The setback is 38.1 mm, farther from 25.4 than the opposite face.
            # Only the declared x+ mating edge points at the leg.
            self.assertEqual(codes["UNFASTENED_WOOD_PART"]["evidence"]["pieces"], ["cap"])
            info["joinery"] = joinery.context(initial)
            response = agent.parse_reply(json.dumps({"joinery": PLAN}), info)
            request = {k: info[k] for k in ("name", "sha", "revision", "digest", "intent_sha")}
            proposal = joinery.propose(projects.guard(p, request), response["joinery"])
            self.assertIn("offsets_mm = [19]  # Keep this note", proposal["text"])
            request["text"] = proposal["text"]
            preview = projects.preview_source(p, request, {})
            self.assertEqual(master.read_bytes(), SOURCE)
            self.assertEqual([a["code"] for a in preview["findings"]], ["CONCEPT_ONLY"])
            with self.assertRaisesRegex(ValueError, "Preview these exact changes"):
                projects.save_source(p, dict(request, preview="stale"), {})
            saved = projects.save_source(p, dict(request, preview=preview["preview"]), {})
            self.assertNotEqual(saved["digest"], initial.digest)
            with self.assertRaisesRegex(ValueError, "Project changed"):
                projects.guard(p, request)
            _, report = wood.validate(p)
            self.assertEqual(report["checks"]["verified_operations"], 3)
            cutting.build(p)
            cutting.validate(p)
            guide = packet._build_guide(packet.collect(p))
            parts = {r["id"]: r for r in guide["parts"]}
            self.assertEqual(parts["cap"]["connections"], parts["end"]["connections"])
            self.assertEqual(parts["cap"]["connections"][0]["quantity"], 1)
            self.assertEqual(parts["cap"]["ops"][0]["depth"], 19)
            self.assertEqual(parts["end"]["ops"][0]["face"], "z+")
            self.assertEqual(parts["end"]["ops"][0]["uv"], (19, 19))
            self.assertEqual(parts["end"]["ops"][0]["depth"], 15)
            self.assertEqual(parts["cap"]["hardware"][0]["length"], 35)

    def test_reject_invalid_joints_and_protect_saved_stock(self):
        for i, value in [(0, 'cap"\n[[extra_boards]]'), (1, "missing"), (1, "cap"),
                         (2, "z-"), (3, float("nan")), (4, True), (5, 19), (5, 201),
                         (6, [[30, 30]]), (6, [[381, 19], [382, 20]]),
                         (7, [6, 15]), (7, [3, 182])]:
            screw = SCREW.copy()
            screw[i] = value
            with self.subTest(i=i, value=value), self.assertRaises(ValueError):
                joinery.propose(SOURCE, {"screws": [screw]})
        for plan in [{}, {"pockets": {"right": [0]}}, {"pockets": {"bad": [5]}},
                     {"pockets": {"right": [True]}}, {"width_mm": 5}, {"screws": [SCREW, SCREW]}]:
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                joinery.propose(SOURCE, plan)

    def test_no_chat_edits_outside_scope_or_mixed_with_dimensions(self):
        raw = json.dumps({"reply": "proposal", "joinery": PLAN})
        self.assertNotIn("joinery", agent.parse_reply(raw, {"parameters": {}}))
        mixed = json.dumps({"changes": {"width_mm": 999}, "joinery": PLAN})
        response = agent.parse_reply(mixed, {"joinery": True, "parameters": {"width_mm": 400}})
        self.assertNotIn("joinery", response)
        self.assertNotIn("changes", response)
