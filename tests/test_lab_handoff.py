"""The handoff lab accepts one synthetic source and needs evidence from both processes."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from integrations import lab_sandbox
from setup import privacy
from workshop import core
from workshop.lab import authoring, campaign, fixtures, handoff, motion, release, score, stock
from workshop.review.records import sha


def fixture():
    return {
        "revision": "workbench",
        "units": "mm",
        "objects": [
            dict(id=f"board-{i}", role="top", points=[[0, 0, 0], [1000, 0, 0], [0, 2, 0]],
                 faces=[[0, 1, 2]], detail="omitted")
            for i in range(60)
        ],
    }


class Boundary(TestCase):
    def test_independent_pins_and_privacy(self):
        self.assertEqual(release.BENCH.version, "0.6.0")
        self.assertEqual(release.HANDOFF.version, "0.7.5")
        self.assertNotEqual(release.HANDOFF.package, release.PACKAGE)
        example = core.ROOT / "examples/wood/workbench.toml"
        self.assertEqual(sha(example.read_bytes()), handoff.EXAMPLE)
        for file in handoff.DRIVERS:
            self.assertTrue(privacy.path_ok("integrations/" + file))
            privacy.verify_text((core.ROOT / "integrations" / file).read_bytes())
        self.assertFalse(privacy.path_ok("integrations/out/unreviewed.js"))

    def test_isolation(self):
        cmd = lab_sandbox.authoring(Path("/test"))
        self.assertEqual(lab_sandbox.authoring(Path("/test"), True), [*cmd, "--animation"])
        for option in ("--unshare-all", "--clearenv", "--die-with-parent"):
            self.assertIn(option, cmd)
        for option in ("--dev-bind", "--share-net"):
            self.assertNotIn(option, cmd)
        self.assertEqual(cmd.count("--bind"), 1)
        self.assertEqual(cmd[cmd.index("/work") - 2], "--bind")
        for target in ("/driver", "/input", "/baku"):
            self.assertEqual(cmd[cmd.index(target) - 2], "--ro-bind")

    def test_invalid_kit_never_reaches_wsl(self):
        with TemporaryDirectory() as tmp, patch("subprocess.run") as invoke:
            with self.assertRaises(ValueError):
                handoff.author(Path(tmp), Path(tmp), fixture(), None)
            invoke.assert_not_called()

    def test_stage_only_fixed_mesh_fields(self):
        scene = fixture()
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            handoff.stage_mesh(scene, stage)
            data = json.loads((stage / "0.json").read_bytes())
            self.assertEqual(data["positions"][3], 1)
            self.assertEqual(data["indices"], [0, 1, 2])
            self.assertEqual(data["longest"], 0)
            self.assertNotIn("detail", data)
            for key, value in (("units", "m"), ("revision", "other"), ("objects", [])):
                with self.assertRaises(ValueError):
                    handoff.stage_mesh(scene | {key: value}, stage)


class Replay(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.arm = self.root / "baku"
        self.hip = self.root / "hip"
        self.folder = self.root / "workbench"
        for item in (self.arm, self.hip, self.folder):
            item.mkdir()
        scene = fixture()
        self.expected = fixtures.target(scene)
        self.candidate = {
            "cli": "ba 0.7.5 (fixture)", "version": "5.3.0", "sha256": sha(b"scene"),
            "scene": {
                "camera": "Hero", "units": "METRIC",
                "objects": {k: v | {"transform": score.IDENTITY} for k, v in self.expected.items()},
            },
        }
        self.stock = {
            "version": "5.3.1", "status": "complete", "engine": "blender",
            "peak_rss_kib": 10000, "system_used_mib": 2000,
            "ms": dict.fromkeys(("startup", "open", "first_render", "warm_render",
                                 "edit", "save", "restore", "inspect"), 10),
            "edit": "Detail", "changed": "Hero", "rejected": True, "recovered": "Detail",
            "scene": {"camera": "Detail", "units": "METRIC", "objects": self.expected},
            "telemetry": {},
        }
        log = ""
        for i, view in enumerate(stock.VIEWS):
            self.candidate[view] = {"device": "CPU", "samples": 24, "warnings": []}
            self.stock[view] = {"device": "HIP", "samples": 64, "selected": ["Test"]}
            self.stock["telemetry"][view + "_render"] = {
                "samples": 2, "busy_pct": 60, "used_mib": 100, "source": "windows-pdh-pid",
            }
            log += (f"STEP {view}_render\n| Path tracing on: Test (HIP) [HIP_Test_0]\n"
                    "| Rendered 64 samples in 1.1 seconds\n")
            for folder, (w, h) in ((self.arm, handoff.PREVIEW), (self.hip, handoff.SIZE)):
                frame = np.zeros((h, w, 3), np.uint8)
                frame[:, :w // 2] = 190
                png = cv2.imencode(".png", 255 - frame if i else frame)[1].tobytes()
                (folder / (view + ".png")).write_bytes(png)
        (self.hip / "cycles.log").write_text(log)
        campaign.write(self.hip / "process.json", {
            "source_sha256": sha(b"scene"), "wall_s": 1, "exit": 0,
        })
        campaign.write(self.folder / "live.json", scene)
        campaign.write(self.folder / "readback.json", {
            "size": handoff.SIZE, "samples": 64, "version": "5.3.1",
            "vertices": 180, "triangles": 60, "parts": 60, "max_vertex_error_mm": 0.0,
        })
        (self.arm / "saved.blend").write_bytes(b"scene")
        (self.folder / "source.blend").write_bytes(b"scene")
        self.save()

    def save(self):
        campaign.write(self.arm / "receipt.json", self.candidate)
        campaign.write(self.hip / "receipt.json", self.stock)
        campaign.write(self.root / "handoff.json", {
            "protocol": "workbench-hip-1", "kit": release.HANDOFF.digest,
            "example": handoff.EXAMPLE, "blend": sha(b"scene"),
            "mesh": sha((self.folder / "live.json").read_bytes()),
            "receipt": sha((self.arm / "receipt.json").read_bytes()),
            "readback": sha((self.folder / "readback.json").read_bytes()),
            "previews": {v: sha((self.arm / (v + ".png")).read_bytes()) for v in stock.VIEWS},
            "stock": stock.digests(self.hip),
        })

    def test_replay_and_source_substitution(self):
        with patch("subprocess.run") as invoke:
            self.assertEqual(handoff.assess(self.root)["status"], "passed")
            invoke.assert_not_called()
        (self.folder / "source.blend").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            handoff.assess(self.root)

    def test_planned_replay_checks_both_plan_copies_and_cpu_control(self):
        info = json.loads((self.root / "handoff.json").read_bytes())
        control = self.root / "control"
        control.mkdir()
        test = dict(ok=True, preview_ms=10, iteration_ms=8)
        campaign.write(control / "probe.json", {"tests": {"CPU": test, "HIP": test}})
        for folder in (self.arm, self.folder):
            campaign.write(folder / "plan.json", authoring.plan(fixture()))
        readback = self.folder / "readback.json"
        data = json.loads(readback.read_bytes())
        plan = sha((self.arm / "plan.json").read_bytes())
        campaign.write(readback, data | {"plan_sha256": plan, "materials": 1})
        info.update(protocol=handoff.STILLS, fixture="workbench", plan=plan,
                    readback=sha(readback.read_bytes()),
                    probe=sha((control / "probe.json").read_bytes()))
        campaign.write(self.root / "handoff.json", info)
        self.assertEqual(handoff.assess(self.root)["status"], "passed")
        (self.arm / "plan.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            handoff.assess(self.root)
        campaign.write(self.arm / "plan.json", authoring.plan(fixture()))
        campaign.write(control / "probe.json", {"tests": {"HIP": test}})
        info.update(probe=sha((control / "probe.json").read_bytes()))
        campaign.write(self.root / "handoff.json", info)
        with self.assertRaisesRegex(ValueError, "control"):
            handoff.assess(self.root)

    def test_reject_missing_activity_and_cpu_fallback(self):
        original = deepcopy(self.stock)
        self.stock["telemetry"]["warm_render"]["busy_pct"] = 0
        self.save()
        with self.assertRaisesRegex(ValueError, "HIP verification"):
            handoff.assess(self.root)
        self.stock = original
        with (self.hip / "cycles.log").open("a") as log:
            log.write("switching to CPU\n")
        self.save()
        with self.assertRaisesRegex(ValueError, "HIP verification"):
            handoff.assess(self.root)

    def test_reject_modified_published_copy(self):
        report = handoff.assess(self.root)
        final = self.root / "final"
        final.mkdir()
        (final / "workbench.blend").write_bytes(b"scene")
        for src, dst in (("first.png", "hero.png"), ("warm.png", "detail.png")):
            (final / dst).write_bytes((self.hip / src).read_bytes())
        campaign.write(final / "checks.json", report)
        self.assertEqual(handoff.assess(self.root), report)
        (final / "detail.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            handoff.assess(self.root)

    def test_reject_wrong_version_and_material(self):
        self.candidate["cli"] = "ba 0.6.0 (fixture)"
        self.save()
        with self.assertRaisesRegex(ValueError, "runtime"):
            handoff.assess(self.root)
        self.candidate["cli"] = "ba 0.7.5 (fixture)"
        self.candidate["scene"]["objects"]["board-0"]["material"] = "missing"
        self.save()
        with self.assertRaisesRegex(ValueError, "round trip"):
            handoff.assess(self.root)

    def test_different_preview_blocks_handoff(self):
        (self.arm / "first.png").write_bytes((self.arm / "warm.png").read_bytes())
        self.save()
        self.assertEqual(handoff.assess(self.root)["status"], "blocked")


class Animation(TestCase):
    def test_motion_contract(self):
        data = dict(frames=144, fps=24, moving_parts=14, max_corner_error_mm=0.0005,
                    controls=["Door left", "Door right", "Drawer 01", "Drawer 02"])
        motion.validate(data)
        for field, bad in (("frames", 143), ("fps", 30), ("moving_parts", 13),
                           ("controls", []), ("max_corner_error_mm", 0.011)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                motion.validate(data | {field: bad})

    def test_every_frame_needs_matching_hip_proof_and_activity(self):
        receipt = {"status": "complete", "engine": "blender", "telemetry": {}}
        log = ""
        for n in range(1, 145):
            key = f"frame_{n:04d}"
            receipt[key] = dict(frame=n, device="HIP", samples=24, selected=["Test"])
            receipt["telemetry"][key + "_render"] = dict(
                source="windows-pdh-pid", samples=3, busy_pct=58, used_mib=101)
            log += (f"STEP {key}_render\n| Path tracing on: Test (HIP) [HIP_Test_0]\n"
                    "| Rendered 24 samples in 0.4 seconds\n")
        motion.proof(receipt, log)
        for bad in (log.replace("frame_0071", "frame_0072"), log + "CPU fallback",
                    log.replace("Rendered 24", "Rendered 12", 1),
                    log.replace("Test (HIP) [HIP_Test_0]", "CPU [CPU]", 1)):
            with self.assertRaises(ValueError):
                motion.proof(receipt, bad)
        with self.assertRaises(ValueError):
            motion.proof(receipt | {"frame_0082": receipt["frame_0081"]}, log)
        receipt["telemetry"]["frame_0093_render"]["busy_pct"] = 0
        with self.assertRaises(ValueError):
            motion.proof(receipt, log)

    def test_replay_checks_the_actual_decoded_movie(self):
        closed = np.zeros((36, 64, 3), dtype=np.uint8)
        opened = closed.copy()
        opened[:, :12] = 120
        opened[:, -12:] = 205
        frames = [closed, opened, closed]
        with TemporaryDirectory() as tmp, patch.multiple(
            motion, FRAMES=(1, 82, 144), VIEWS=("a", "b", "c"), SIZE=[64, 36]
        ), patch.object(cv2, "VideoCapture") as decoder:
            root = Path(tmp)
            movie = b"testftyp"
            (root / motion.VIDEO).write_bytes(movie)
            hashes = {}
            for key, image in zip(motion.VIEWS, frames, strict=True):
                data = cv2.imencode(".png", image)[1].tobytes()
                (root / (key + ".png")).write_bytes(data)
                hashes[key + ".png"] = sha(data)
            player = decoder.return_value
            player.get.return_value = 24

            def check(images):
                player.read.side_effect = [(True, f) for f in images] + [(False, None)]
                return motion.check_video(root, root, hashes, sha(movie))

            self.assertEqual(check(frames)[1]["max_tile_mae"], 0)
            changed = opened.copy()
            changed[:2, :2] = 0
            for bad in (frames[:2], frames + [closed], [closed] * 3, [closed, changed, closed]):
                with self.assertRaises(ValueError):
                    check(bad)
            player.get.return_value = 25
            with self.assertRaises(ValueError):
                check(frames)
            (root / motion.VIDEO).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Changed evidence"):
                check(frames)
