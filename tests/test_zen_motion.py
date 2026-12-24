"""Synthetic motion, isolation, interface and promotion regression cases."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import math

from workshop import core, machine
from workshop.app import Session, mesh_assembly
from workshop.review import server
from workshop.zen import motion, folding, video, store, service


class Motion(TestCase):
    def test_parallel_and_interference(self):
        a = folding.folding()
        r = motion.study(a, 901)
        self.assertTrue(r["passed"])
        self.assertEqual(r["closure_error_mm"], 0)
        self.assertAlmostEqual(r["tool_margin"]["margin_mm"], 33.237, places=3)
        poses = motion.frames(a)
        self.assertEqual(poses["fixed"][0], poses["fixed"][-1])
        self.assertAlmostEqual(poses["tray4"][-1][2], -46.25 * 25.4)
        enlarged = motion.study(folding.folding({"tool_height": 25}))
        self.assertFalse(enlarged["passed"])
        self.assertTrue(
            any("planer" in [i["a"], i["b"]] for i in enlarged["intervals"])
        )
        a["joints"][1]["degrees"] = 75
        self.assertGreater(motion.study(a)["closure_error_mm"], 1)

    def test_mid_travel_collision_missed_by_endpoints(self):
        moving = {
            "id": "sled",
            "joint": "slide",
            "size": [20, 20, 20],
            "center": [0, 0, 10],
        }
        obstacle = {
            "id": "stop",
            "joint": "ground",
            "size": [10, 10, 10],
            "center": [50, 0, 10],
        }
        a = {
            "joints": [{"id": "slide", "type": "slider", "travel": [100, 0, 0]}],
            "parts": [moving, obstacle],
        }
        self.assertTrue(motion.study(a, 2)["passed"])
        report = motion.study(a, 101)
        self.assertFalse(report["passed"])
        self.assertEqual(report["intervals"][0]["start"], 0.36)
        self.assertEqual(report["intervals"][0]["end"], 0.64)

    def test_parent_and_limits(self):
        m = folding.sample()
        t = motion.frames(m)["door"][-1]
        self.assertAlmostEqual(t[0], 260)
        self.assertAlmostEqual(t[3], math.pi / 2)
        self.assertTrue(motion.study(m)["passed"])
        for steps in (0, 1, True, 99999):
            with self.assertRaises(ValueError):
                motion.study(m, steps)
        for bad in (
            {"parent": "door"},
            {"travel": [0, float("nan"), 1]},
            {"type": "script"},
        ):
            m = folding.sample()
            m["joints"][0].update(bad)
            with self.assertRaises(ValueError):
                motion.check(m)

    def test_spoken_and_shared_units(self):
        video_text = "[1:12] Mark an inch and 3/4 in.\n[2:12] Cut 30 in wide by\n[2:15] 20 and 1/2. Make a second 30 by 22.\n[3:43] 12 by 20."
        rows = video.analyze(video_text)["dimensions"]
        self.assertEqual([i["mm"] for i in rows], [44.45, 762, 520.7, 558.8])
        self.assertEqual([i["unit_inferred"] for i in rows], [False, False, True, True])
        self.assertEqual(rows[-1]["seconds"], 135)
        self.assertEqual(len(video.analyze("Cut 50 mm by 30 cm.")["dimensions"]), 2)

    def test_caption_candidates(self):
        r = video.analyze(
            "[0:10] Cut 21 and 3/4 inches.\n[0:11] Pivot the moving shelf.\n[0:16] Slide by 80 mm.",
            "https://youtu.be/abcdefghijk?t=3",
        )
        self.assertEqual([i["mm"] for i in r["dimensions"]], [552.45, 80])
        self.assertTrue(r["sequence"])
        self.assertEqual(r["relationships"][0]["joint"], "hinge")
        self.assertEqual(r["dimensions"][0]["status"], "candidate")
        self.assertEqual(
            video.analyze("00:03:25,300 --> 00:03:27,100\nAttach 3/8 inch bolt")[
                "dimensions"
            ][0]["seconds"],
            205,
        )
        split = video.analyze(
            "[1:20] Rip to 9 and\n[1:24] 1/4 inches.\n[1:26] Drill a 10 mm hole."
        )
        self.assertEqual([r["mm"] for r in split["dimensions"]], [234.95, 10])
        with self.assertRaises(ValueError):
            video.analyze("bad", "http://invalid.test")


class Draft(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ws = self.enterContext(
            patch.object(core, "data_root", return_value=self.home)
        )
        self.mcp = server.Server(studio=True, designer=True)
        self.app = Session(self.home, machine.defaults())
        self.d = {"name": "fixture"}

    def call(self, action, **args):
        values = self.d | args
        if action in ("status", "create"):
            values.pop("digest", None)
        response = self.mcp.call("designer_" + action, values)
        self.assertFalse(response.get("isError"), response["content"][0]["text"][:200])
        result = json.loads(response["content"][0]["text"])
        self.d["digest"] = result["digest"]
        return result

    def test_permissions_and_conflicts(self):
        ro = server.Server(studio=True)
        self.assertNotIn("designer_create", ro.tools)
        self.assertNotIn("designer_accept", self.mcp.tools)
        with self.assertRaises(ValueError):
            server.Server("fixture", studio=True, designer=True)
        self.call("create", kind="folding")
        old = dict(self.d)
        self.call("revise", parameters={"tool_height": 25})
        self.assertTrue(
            self.mcp.call("designer_revise", old | {"parameters": {"foot": 24}})[
                "isError"
            ]
        )
        self.assertTrue(self.mcp.call("designer_promote", self.d)["isError"])
        self.assertFalse((self.home / "projects").exists())
        self.call("restore", revision=old["digest"])
        self.assertTrue(self.call("study")["study"]["passed"])
        self.assertEqual(len(self.call("status")["history"]), 3)
        self.ws.return_value = self.home / "other"
        self.assertTrue(self.mcp.call("designer_list", {})["isError"])

    def test_read_during_build(self):
        self.call("create", kind="folding")
        stamp = store.stamp(self.home)
        self.call("revise", parameters={"tool_height": 25})
        self.assertNotEqual(stamp, store.stamp(self.home))
        path = store.folder(self.home, "fixture")
        with store.lock(path):
            state = self.app.dispatch(
                {"op": "zen-draft", "action": "status", "name": "fixture"}
            )
            self.assertEqual(state["parameters"]["tool_height"], 25)
            self.assertIn("frames", self.call("preview", geometry=True))
            self.assertTrue(
                self.mcp.call("designer_pose", self.d | {"position": 0})["isError"]
            )
            self.assertFalse(self.call("study")["study"]["passed"])

    def test_local_reference(self):
        import base64
        import io
        from PIL import Image

        raw = io.BytesIO()
        Image.new("RGB", (120, 80), (36, 78, 95)).save(raw, "PNG")
        self.call("create", kind="wood")
        data = "data:image/png;base64," + base64.b64encode(raw.getvalue()).decode(
            "ascii"
        )
        self.call(
            "intake",
            filename="frame.png",
            mime_type="image/png",
            data_url=data,
            seconds=4.5,
            adopt=True,
        )
        self.assertEqual(self.call("status")["references"][0]["seconds"], 4.5)
        images = self.app.dispatch(
            {"op": "zen-draft", "action": "thumbnails", **self.d}
        )["images"]
        self.assertTrue(images[0].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("designer_thumbnails", self.mcp.tools)
        self.call("video", transcript="[02:23] Cut to 36 inches long.")
        self.call("revise", bindings={"width_mm": "d1"})
        spec = self.call("status")["spec"]
        self.assertEqual(spec["width_mm"], 914.4)
        self.assertEqual(
            spec["dimension_provenance"]["width_mm"]["provenance"], "estimated"
        )
        self.assertTrue(
            self.mcp.call(
                "designer_revise", self.d | {"bindings": {"invalid_mm": "d1"}}
            )["isError"]
        )

    def test_three_views_create_one_revision(self):
        import base64
        import io
        from PIL import Image

        def view(color):
            raw = io.BytesIO()
            Image.new("RGB", (140, 80), color).save(raw, "PNG")
            return dict(
                filename="image.png",
                mime_type="image/png",
                data_url="data:image/png;base64,"
                + base64.b64encode(raw.getvalue()).decode("ascii"),
            )

        self.call("create", kind="folding")
        response = self.call(
            "intake",
            **view("tan"),
            additional_references=[view("green"), view("orange")],
        )
        self.assertEqual(len(response["intake_ids"]), 3)
        status = self.call("status")
        self.assertEqual(len(status["references"]), 3)
        self.assertEqual(len(status["history"]), 2)
        self.assertEqual(
            len(
                self.app.dispatch(
                    {"op": "zen-draft", "action": "thumbnails", **self.d}
                )["images"]
            ),
            3,
        )
        self.call("restore", revision=status["parent"])
        self.assertEqual(self.call("status")["references"], [])

    def test_handoff(self):
        self.call("create", kind="folding")
        self.call(
            "video",
            transcript="[00:10] Cut to 23 and 7/8 inches. Swing around the pivot.",
        )
        self.call("revise", bindings={"foot": "d1"})
        self.call("revise", parameters=self.call("status")["parameters"])
        self.call("pose", position=0.75)
        ui = self.app.dispatch(
            {"op": "zen-draft", "action": "status", "name": "fixture"}
        )
        self.assertEqual(ui["position"], 0.75)
        self.assertEqual(ui["parameters"]["foot"], 23.875)
        self.assertEqual(ui["evidence"]["foot"]["status"], "inferred")
        proof = self.call("promote")["proof"]
        self.assertEqual(proof["exports"]["end"]["size_mm"], [2343.15, 952.5, 1371.6])
        self.assertFalse((self.home / "projects" / "fixture").exists())
        self.assertTrue(self.call("instructions")["guide"])
        cmd = {"op": "zen-draft", "action": "accept", **self.d}
        self.app.dispatch(cmd)
        self.assertEqual(
            mesh_assembly.validate(self.home / "projects" / "fixture")["digest"],
            proof["mesh_digest"],
        )
        with self.assertRaises(ValueError):
            self.app.dispatch(cmd)
        blob = self.app.dispatch(
            {"op": "zen-draft", "action": "download", "pose": "start", **self.d}
        )
        self.assertIn(b"ISO-10303-21", blob[:128])
        checks = (
            store.folder(self.home, "fixture")
            / "checks"
            / self.call("status")["prepared"]
        )
        (checks / "check.json").write_text("{}", encoding="utf8")
        self.assertTrue(self.mcp.call("designer_instructions", self.d)["isError"])

    def test_static_design(self):
        self.call("create", kind="part")
        self.call("revise", dimensions={"width_mm": 91})
        self.assertGreater(self.call("preview")["mesh_count"], 0)
        self.call("promote")
        self.assertTrue(self.call("instructions")["guide"])
        self.app.dispatch({"op": "zen-draft", "action": "accept", **self.d})
        self.assertTrue((self.home / "projects" / "fixture" / "design.toml").is_file())

    def test_wood_program_stages_without_master_and_preserves_units_on_accept(self):
        from workshop.intelligence._designer.review import is_program_source
        from workshop.intelligence.designer import spec_from_project
        from workshop.wood.program import WoodProgram

        p = WoodProgram(units="in", material="ash", params={"width": 20})
        p.board("post", (0, 0, 0), (2, 2, 12), count=2, end=("=width-2", 0, 0))
        p.board("cap", (0, 0, 12), ("=width", 2, 1))
        self.call("create", kind="wood", spec=p.spec("Pair of posts"))
        self.call("revise", dimensions={"width_mm": 558.8})
        self.assertEqual(self.call("preview")["mesh_count"], 3)
        self.call("promote")
        target = self.home / "projects" / "fixture"
        self.assertFalse(target.exists())
        self.assertTrue(self.call("instructions")["guide"])
        self.app.dispatch({"op": "zen-draft", "action": "accept", **self.d})
        spec = spec_from_project(target)
        self.assertTrue(is_program_source(target))
        self.assertEqual(spec["units"], "in")
        self.assertAlmostEqual(spec["wood_program"]["params"]["width"], 22)
        self.assertIn('units = "in"', (target / "design.toml").read_text(encoding="utf-8"))

    def test_create_rejects_empty_and_invalid_name(self):
        (self.home / "projects").mkdir(parents=True, exist_ok=True)
        for bad in ("", "   "):
            with self.assertRaisesRegex(ValueError, r"^Enter a draft name\.$"):
                service.run(self.home, "create", {"name": bad, "kind": "folding"})
        with self.assertRaisesRegex(ValueError, "portable project name"):
            service.run(self.home, "create", {"name": "../escape", "kind": "folding"})
