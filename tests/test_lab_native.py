"""Synthetic Windows Baku protocol checks. No local engine or GPU needed."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from workshop import lab
from workshop.lab import authoring, campaign, fixtures, handoff, native, score, stock, telemetry
from workshop.lab import native_worker as worker
from workshop.review.records import file_sha


class Boundary(TestCase):
    def test_explicit_backend_and_independent_kit(self):
        parser = argparse.ArgumentParser()
        lab.register(parser.add_subparsers())
        opts = ["lab", "native", "--kit", "fork.zip", "--output", "trial"]
        args = parser.parse_args([*opts, "--backend", "hiprt"])
        self.assertEqual((args.scene, args.repeats, args.compare_denoise), ("workbench", 1, False))
        with patch("sys.stderr"):
            for extra in ([], ["--backend", "cpu"], ["--backend", "hip", "--scene", "project"],
                          ["--backend", "hip", "--wsl-distro", "linux"]):
                with self.assertRaises(SystemExit):
                    parser.parse_args(opts + extra)
        with TemporaryDirectory() as tmp, patch("subprocess.Popen") as launch:
            path = Path(tmp) / "fork.zip"
            path.write_bytes(b"other release")
            with self.assertRaisesRegex(ValueError, "pinned"), worker.portable(path):
                self.fail("Opened the wrong build")
            launch.assert_not_called()

    def test_preferences_and_platform_precede_launch(self):
        for system, mode in [("Windows", "CPU"), ("Linux", "auto")]:
            with (patch("platform.system", return_value=system),
                  patch("platform.machine", return_value="AMD64"),
                  patch.object(native.hardware, "settings", return_value={"mode": mode}),
                  patch.object(worker, "portable") as portable):
                with self.assertRaises(ValueError):
                    native.run(None, None, "workbench", "hip")
                portable.assert_not_called()

    def test_env_is_private_and_mode_is_explicit(self):
        with (patch.object(Path, "mkdir"),
              patch.dict(os.environ, {"SYSTEMROOT": "system", "BAKU_HIPRT": "other",
                                      "CAD_WORKSPACE": "private", "HOME": "private",
                                      "API_KEY": "private", "PATH": "private"}, clear=True)):
            root = Path("session")
            for rt in (True, False):
                env = worker.environment(root, Path("engine/bin/ba.exe"), rt)
                self.assertEqual(env["BAKU_HIPRT"], str(int(rt)))
                self.assertEqual(env["BAKU_HIPRT_TRACE"], "1")
                self.assertNotIn("private", str(env))
                self.assertTrue(Path(env["BAKU_RUNTIME_DIR"]).is_relative_to(root))
                self.assertEqual(os.environ["BAKU_HIPRT"], "other")

    def test_rotating_matched_trials(self):
        jobs = native.plan("all", "compare", 3, False, True)
        self.assertEqual(tuple(jobs), fixtures.CASES)
        for runs in jobs.values():
            self.assertEqual(len(runs), 18)
            self.assertEqual({runs[i][1] for i in range(0, 18, 6)}, set(native.MODES))
            for i in range(0, 18, 2):
                self.assertEqual(runs[i][1], runs[i + 1][1])
                self.assertNotEqual(runs[i][2], runs[i + 1][2])
        for args in [("workbench", "hip", 1, False, True), ("garage", "hip", 1, True, False),
                     ("all", "hip", 1, True, False), ("workbench", "hip", 0, False, False),
                     ("../other", "hip", 1, False, False), ("workbench", "compare", 1, True, True)]:
            with self.assertRaises(ValueError):
                native.plan(*args)

    def test_counter_windows_exclude_crossing_samples(self):
        counter = telemetry.Monitor(1)
        counter._rows = [(0, 20, 100, 99), (20, 30, 50, 10), (30, 40, None, 12),
                         (40, 50, 10, 11), (50, 60, 100, 99)]
        row = counter.summary(10, 50)
        self.assertEqual((row["mean_busy"], row["busy_samples"], row["used_mib"]), (30, 2, 12))
        self.assertIsNone(counter.summary(30, 40)["mean_busy"])

    def test_paired_medians_use_the_same_setting_and_round(self):
        runs, quality = {}, {}
        pair = dict(min_ssim=0.99, max_mae=0.2)
        for i, (s, t, raw) in enumerate([(90, 80, 60), (40, 30, 10), (20, 10, 9)], 1):
            for mode, total in (("stock", s), ("hip", t), ("stock-raw", raw), ("hip-raw", raw)):
                key = f"{i}-{mode}"
                runs[key] = dict(seconds=total, frames=2, mean_gpu_pct=20, peak_vram_mib=600)
                quality[key] = {"stock": pair} if mode.startswith("hip") else {}
        report = dict(status="passed", baku="test", engine="test", stock="test", options={},
                      cases=dict(workbench=dict(runs=runs, quality=quality)))
        table = native.summary(report)["summary"]["workbench"]
        self.assertEqual(table["hip"]["median_s"], 30)
        self.assertEqual(table["hip"]["paired_change_pct"], -25)
        self.assertEqual(table["hip-raw"]["paired_change_pct"], 0)
        self.assertEqual(table["hip"]["paired_denoise_cost_s"], 20)


class Replay(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "enclosure"
        self.folder = self.case / "model"
        self.dest = self.case / "1-hiprt"
        self.out = self.dest / "hip"
        self.folder.mkdir(parents=True)
        self.out.mkdir(parents=True)
        control = self.root / "control"
        control.mkdir()
        test = dict(ok=True, preview_ms=12, iteration_ms=9)
        campaign.write(control / "probe.json", dict(version="5.3.1", tests=dict(CPU=test, HIP=test)))
        live = dict(revision="enclosure", units="mm", objects=[
            dict(id="test", points=[[0, 0, 0], [30, 0, 0], [0, 30, 0]], faces=[[0, 1, 2]])])
        campaign.write(self.folder / "live.json", live)
        campaign.write(self.folder / "plan.json", authoring.plan(live))
        expected = fixtures.target(live)
        expected["test"]["transform"] = score.IDENTITY
        campaign.write(self.folder / "scene.json", dict(camera="Hero", units="METRIC", objects=expected))
        campaign.write(self.folder / "readback.json", dict(
            size=handoff.SIZE, samples=64, version="5.3.1", parts=1, vertices=3, triangles=1,
            plan_sha256=file_sha(self.folder / "plan.json"), materials=1, max_vertex_error_mm=0))
        (self.folder / "source.blend").write_bytes(b"synthetic")
        self.receipt = dict(version="5.3.0", source_sha256=file_sha(self.folder / "source.blend"),
                            rt=True, settings=worker.expected_settings(False, True), pid=100,
                            ms=dict(startup=650, open=40), telemetry={})
        self.rows = []
        for i, v in enumerate(stock.VIEWS):
            self.receipt["ms"][v + "_render"] = 2000
            self.receipt["telemetry"][v + "_render"] = dict(
                samples=5, busy_pct=90, mean_busy=25, busy_samples=4, used_mib=600,
                source="windows-pdh-pid")
            frame = dict(camera=("Hero", "Detail")[i], frame=1, engine="CYCLES", file_format="PNG",
                         width=1920, height=1080, samples=64, device="HIP", warnings=[],
                         stats=dict(is_blank=False))
            self.rows.append(dict(view=v, pid=100, frame=frame))
            png = np.zeros((1080, 1920), np.uint8)
            png[:, :960] = 195
            (self.out / (v + ".png")).write_bytes(cv2.imencode(".png", 255 - png if i else png)[1])
        (self.out / "renderer.log").write_bytes(b"BAKU_HIPRT_DISPATCH gfx123 256\n")
        self.save()

    def save(self):
        (self.dest / "test.renderer-100.log").write_bytes((self.out / "renderer.log").read_bytes())
        campaign.write(self.out / "receipt.json", self.receipt)
        (self.out / "frames.jsonl").write_text("\n".join(map(json.dumps, self.rows)))
        campaign.write(self.dest / "trial.json", dict(files=stock.digests(self.out)))
        case = dict(example=authoring.PINS["enclosure"], model=stock.digests(self.folder),
                    runs={"1-hiprt": file_sha(self.dest / "trial.json")})
        options = dict(scene="enclosure", backend="hiprt", repeats=1, animation=False, compare_denoise=False)
        campaign.write(self.root / "native.json", dict(
            protocol=native.PROTOCOL, archive=worker.ARCHIVE, options=options,
            probe=file_sha(self.root / "control/probe.json"), cases=dict(enclosure=case)))

    def test_offline_replay_and_changed_frame(self):
        with patch("subprocess.Popen") as proc:
            result = native.assess(self.root)
            self.assertEqual(result["cases"]["enclosure"]["runs"]["1-hiprt"]["seconds"], 4)
            proc.assert_not_called()
        (self.out / "warm.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            native.assess(self.root)

    def test_reject_changed_result_or_missing_scene(self):
        campaign.write(self.root / "summary.json", {"status": "passed"})
        with self.assertRaisesRegex(ValueError, "Changed native"):
            native.assess(self.root)
        manifest = self.root / "native.json"
        info = json.loads(manifest.read_bytes())
        info["options"]["scene"] = "all"
        campaign.write(manifest, info)
        with self.assertRaisesRegex(ValueError, "Incomplete native"):
            native.assess(self.root)

    def test_motion_receipt_requires_frame_and_exact_settings(self):
        frame = self.rows[0]["frame"] | dict(width=1280, height=720, frame=82, samples=24)
        worker.check_frame(frame, "frame_0082", 82, True)
        with self.assertRaisesRegex(ValueError, "frame"):
            worker.check_frame(frame, "frame_0083", 83, True)

    def test_reject_missing_dispatch_or_counters(self):
        self.receipt["telemetry"]["first_render"]["mean_busy"] = 0
        self.save()
        with self.assertRaisesRegex(ValueError, "GPU counters"):
            native.assess(self.root)
        (self.out / "renderer.log").write_bytes(b"Requested HIP RT")
        self.save()
        with self.assertRaisesRegex(ValueError, "dispatch"):
            native.assess(self.root)

    def test_dispatch_trace_belongs_to_the_checked_process(self):
        (self.dest / "other.renderer-101.log").write_bytes(b"BAKU_HIPRT_DISPATCH gfx123 256")
        with self.assertRaisesRegex(ValueError, "mixed Baku"):
            native.assess(self.root)

    def test_trace_cannot_hide_fallback_and_plain_hip_cannot_claim_rt(self):
        path = self.out / "renderer.log"
        digest = file_sha(path)
        with self.assertRaisesRegex(ValueError, "dispatch"):
            native.dispatch_proof(self.out, self.receipt, digest, False)
        path.write_bytes(path.read_bytes() + b"falling back to CPU\n")
        self.save()
        with self.assertRaisesRegex(ValueError, "Fallback"):
            native.assess(self.root)

    def test_reject_cpu_fallback_changed_denoising_or_worker_restart(self):
        for change in ({"device": "CPU"}, {"warnings": ["fallback"]},
                       {"device_fallback_reason": "HIP unavailable"}, {"samples": 24},
                       {"camera": "Hero"}, {"stats": {"is_blank": True}}):
            with patch.dict(self.rows[1]["frame"], change):
                self.save()
                with self.assertRaisesRegex(ValueError, "frame"):
                    native.assess(self.root)
        self.rows[1]["pid"] = 101
        self.save()
        with self.assertRaisesRegex(ValueError, "Mixed Baku"):
            native.assess(self.root)
        self.receipt["settings"]["denoise"] = False
        self.save()
        with self.assertRaisesRegex(ValueError, "configuration"):
            native.assess(self.root)
