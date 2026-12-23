"""Round trips from local design prompts to checked stock, and targeted edits."""
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from workshop import machine, wood
from workshop.app import Session, dimensions, inspection
from workshop.intelligence import agent, designer
from workshop.wood.types import Job, Piece, Wing


class InspectionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="inspection tests ")
        self.addCleanup(tmp.cleanup)
        self.session = Session(Path(tmp.name), machine.defaults(), demo=True)
        self.session.projects.mkdir(parents=True)

    def test_named_fields_keep_comments_and_restrict_assistant(self):
        raw = (
            'kind = "wood"\r\nunits = "in"\r\n'
            '[[extra_boards]]\r\nid = "rail-one"\r\n'
            'size_in = [16, 2.5, 0.75] # finished\r\norigin_in = [0, 1, 2]\r\n'
            '[[extra_boards]]\r\nid = "rail-two"\r\n'
            'size_in = ["=depth", 2.5, 0.75]\r\norigin_in = [1, 1, 2]\r\n'
        ).encode()
        data = tomllib.loads(raw.decode())
        rec = SimpleNamespace(kind="wood", data=data, files={"design.toml": raw})
        info = inspection.selected_context({"units":"in", "parameters":{"width_in":90}}, rec, "rail-one")
        self.assertEqual(len(info["parameters"]), 6)
        result = agent.offline_reply("set width to 15.5", project_info=info)
        key = "extra_boards.rail-one.width_in"
        self.assertEqual(result["changes"], {key: "15.5"})
        self.assertEqual(dimensions.change(raw, key, "15.5"), raw.replace(b"[16,", b"[15.5,"))
        self.assertNotIn("extra_boards.rail-two.width_in", dimensions.stock_values(raw, data))
        for bad in ("inf", "1, 2", "1e999"):
            with self.assertRaises(ValueError):
                dimensions.change(raw, key, bad)
        with self.assertRaises(ValueError):
            inspection.selected_context({}, rec, "missing")

    def test_prompt_to_checked_packet(self):
        def prompt(text, **extra):
            return self.session.dispatch(dict(op="designer", action="prompt", engine="offline",
                                              mode="grounded3d", message=text, **extra))
        draft = prompt("Plywood wall cabinet, 28 inches wide by 13 inches deep by "
                       "33 inches high with one hinged door and two adjustable shelves")
        self.assertEqual(draft["spec"]["case_doors"], 1)
        self.assertFalse(draft["spec"]["prop"])
        self.assertEqual([a["phase"] for a in draft["activity"]],
                         ["design", "stock", "sketch", "sequence"])
        self.assertFalse(list(self.session.projects.iterdir()))
        revised = prompt("Move the hinge to the right side.", spec=draft["spec"])
        self.assertNotEqual(draft["concept"]["id"], revised["concept"]["id"])
        study = revised["preview_meshes"][0]["draftStudy"]
        self.assertEqual(study["id"], revised["concept"]["id"])
        self.assertIn("right-hinged", revised["reply"])
        self.assertIn("Hinges on the right", study["questions"][0])
        self.assertNotIn("Which side", study["questions"][0])
        with self.assertRaisesRegex(ValueError, "No hinge change"):
            prompt("Move the hinge to the right side.", spec=revised["spec"])
        door, first, second = study["scenarios"]
        self.assertEqual(door["degrees"], 90)
        self.assertEqual(first["after"], ["case-door-right"])
        self.assertEqual(second["offset"], [0, 0, 32])
        self.assertEqual(len(study["pieces"]), 8)
        create = dict(op="designer", action="promote", spec=revised["spec"], units="in",
                      name="wall-unit", create_only=True)
        saved = self.session.dispatch(create)["project"]
        with self.assertRaisesRegex(ValueError, "in use"):
            self.session.dispatch(create)
        identity = {k:saved[k] for k in ("name", "revision", "sha", "digest", "intent_sha")}
        checked = self.session.dispatch(dict(op="mesh", inspect=True, **identity))["inspection"]
        self.assertEqual(study["scenarios"], checked["scenarios"])
        self.assertEqual(study["pieces"], checked["pieces"])
        self.session.dispatch(dict(op="cut", **identity))
        guide = self.session.dispatch(dict(op="packet", **identity))["guide"]
        self.assertEqual(guide["digest"], saved["digest"])
        self.assertCountEqual(study["pieces"], [c["id"] for b in guide["boards"] for c in b["cuts"]])
        self.assertEqual(len([p for p in guide["parts"] if p["role"]=="shelf"]), 2)
        for axis, inches in enumerate((28,13,33)):
            self.assertAlmostEqual(max(p["origin"][axis]+p["size"][axis] for p in guide["parts"]),
                                   inches * 25.4, places=4)

    def test_hinge_revision_mirrors_fittings_cups_and_swing(self):
        spec = designer.interpret_prompt(
            "Using 3D Builds, design a small plywood wall cabinet with one hinged door "
            "and one adjustable shelf, 24 inches wide by 12 inches deep by 30 inches high."
        )["spec"]
        changed = designer.interpret_prompt("Move the hinge to the right side.", spec)["spec"]
        self.assertEqual(changed, {**spec, "hinge_side": "right"})
        self.assertEqual(designer.interpret_prompt("Hinge the door on the left.", changed)["spec"], spec)
        for text in ("Put the hinges on the right", "Move the hinge from left to right"):
            self.assertEqual(designer.interpret_prompt(text, spec)["spec"], changed)
        for s, side, direction in ((spec, "left", -1), (changed, "right", 1)):
            preview = designer.preview_spec(s)
            job = wood.parse(tomllib.loads(preview["toml_preview"]))
            leaf, = [p for p in job.pieces if p.role == "door"]
            self.assertEqual(leaf.id, "case-door-" + side)
            cups = [op for op in job.operations if op.kind == "hinge-cup"]
            self.assertEqual(len(cups), 2)
            self.assertTrue(all(direction * (op.uv[0] - leaf.size[0]/2) > 0 for op in cups))
            meshes = preview["meshes"]
            for kind, sign in (("hinge", direction), ("handle", -direction)):
                ids = {h.id for h in job.hardware if h.kind == kind}
                found = [m for m in meshes if m["id"] in ids]
                self.assertEqual(len(found), 2 if kind == "hinge" else 1)
                for mesh in found:
                    self.assertTrue(all(sign * (point[0]-s["width_mm"]/2) > 0 for point in mesh["points"]))
            swing = inspection.model_info(job, meshes)["scenarios"][0]
            self.assertEqual(swing["degrees"], 90 * direction)
            self.assertIn(leaf.id, swing["members"])
            for cup in cups:
                key = cup.id.removesuffix("-cup")
                self.assertIn(key, swing["members"])
                mesh = next(m for m in meshes if m["id"] == key)
                self.assertTrue(mesh["hingeCup"])
                xs, ys, zs = zip(*mesh["points"])
                self.assertAlmostEqual(max(xs) - min(xs), cup.size[0])
                self.assertAlmostEqual((max(xs) + min(xs))/2, leaf.origin[0] + cup.uv[0])
                self.assertAlmostEqual((max(zs) + min(zs))/2, leaf.origin[2] + cup.uv[1])
                self.assertAlmostEqual(max(ys), leaf.origin[1] + leaf.size[1])
                self.assertAlmostEqual(min(ys), max(ys) - cup.depth)

    def test_no_pin_motion_without_matching_drilling(self):
        spec = designer.interpret_prompt("A cabinet with two doors and one shelf")["spec"]
        job = wood.parse(tomllib.loads(designer.compile_for_wood("example", spec)))
        scenarios = list(inspection._scenarios(job))
        self.assertEqual([s["kind"] for s in scenarios], ["door","door","shelf"])
        self.assertEqual(len(scenarios[-1]["after"]), 2)
        job.operations.remove(next(o for o in job.operations if o.kind == "pin-hole"))
        self.assertFalse(any(s["kind"] == "shelf" for s in inspection._scenarios(job)))

    def test_folding_axis_and_unrelated_parts(self):
        part = Piece("extension", (0,0,0), (110,300,20), "oak")
        wing = Wing("fold", part.id, None, "x-", (0,0,0), 80)
        job = Job([part], [], [], [], wings=[wing])
        scenario, = list(inspection._scenarios(job))
        self.assertEqual(scenario["members"], ["extension"])
        self.assertEqual(scenario["pivot"], (0,0,20))
        self.assertEqual(scenario["degrees"], -80)
        self.assertEqual(inspection.model_info(job, [])["scenarios"], [])
