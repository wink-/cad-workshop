"""Tests for cloud GPU watchdog math, approval-gated cloud_jobs lifecycle, MCP tools, and Web Studio dispatch."""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import cv2
import numpy as np

from setup import privacy
from tests import fixtures
from workshop import __main__, cloud_gpu, cloud_jobs, cloud_watchdog, core, machine
from workshop.app import Session
from workshop.lab import station, studio
from workshop.review import records, server


def _synthetic_png(width, height, seed=0):
    img = np.zeros((height, width, 3), dtype=np.uint8)
    xs = np.linspace(0, 255, width, dtype=np.uint8)
    ys = np.linspace(0, 255, height, dtype=np.uint8)
    gx, gy = np.meshgrid(xs, ys)
    img[:, :, 0] = ((gx.astype(np.uint16) + seed) % 256).astype(np.uint8)
    img[:, :, 1] = gy
    img[:, :, 2] = ((gx.astype(np.uint16) // 2 + gy.astype(np.uint16) // 2) % 256).astype(np.uint8)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _write_valid_studio_zip(
    dest_zip: Path,
    *,
    scene: dict,
    expected: dict,
    device: str = "OPTIX",
    size: list[int] | None = None,
    samples: int | None = None,
):
    size = list(station.SIZE) if size is None else list(size)
    samples = station.SAMPLES if samples is None else int(samples)
    live_sha = records.sha(cloud_gpu.canonical_live_bytes(scene))
    blend_bytes = b"BLENDER-v403-WATCHDOG-SYNTHETIC"
    source_sha = records.sha(blend_bytes)

    gpu_info = {"gpu": "NVIDIA L4", "vram_mib": 23034, "driver": "550.90.07"}
    gpu_model = gpu_info["gpu"]
    identity = f"{device}_{gpu_model}_0"
    cycles_log = (
        "STEP startup\n"
        "STEP open\n"
        "STEP first_render\n"
        f"   | Path tracing on: {gpu_model} ({device}) [{identity}]\n"
        f"   | Rendered {samples} samples in 0.40 seconds\n"
        "STEP edit\n"
        "STEP save\n"
        "STEP warm_render\n"
        f"   | Path tracing on: {gpu_model} ({device}) [{identity}]\n"
        f"   | Rendered {samples} samples in 0.20 seconds\n"
        "STEP disturb\n"
        "STEP invalid_camera\n"
        "STEP restore\n"
        "STEP recovered\n"
        "STEP reopen\n"
        "STEP inspect\n"
        "STEP shutdown\n"
    )
    scene_objects = {
        obj_id: {
            "material": spec["material"],
            "vertices": spec["vertices"],
            "faces": spec["faces"],
            "bounds": list(spec["bounds"]),
        }
        for obj_id, spec in expected.items()
    }
    telemetry = {
        "first_render": {
            "source": "nvidia-smi",
            "busy_pct": 87,
            "used_mib": 1400,
            "samples": 4,
        },
        "warm_render": {
            "source": "nvidia-smi",
            "busy_pct": 82,
            "used_mib": 1400,
            "samples": 3,
        },
    }
    receipt = {
        "engine": "blender",
        "version": "5.2.3",
        "status": "complete",
        "ms": {
            "startup": 100.0,
            "open": 80.0,
            "first_render": 400.0,
            "edit": 5.0,
            "save": 30.0,
            "warm_render": 200.0,
            "disturb": 2.0,
            "invalid_camera": 1.0,
            "restore": 40.0,
            "recovered": 1.0,
            "reopen": 40.0,
            "inspect": 15.0,
            "shutdown": 20.0,
        },
        "peak_rss_kib": 262144,
        "system_used_mib": 2048,
        "first": {"device": device, "samples": samples, "selected": [gpu_model]},
        "warm": {"device": device, "samples": samples, "selected": [gpu_model]},
        "edit": "Detail",
        "changed": "Hero",
        "recovered": "Detail",
        "rejected": True,
        "scene": {
            "camera": "Detail",
            "units": "METRIC",
            "objects": scene_objects,
        },
        "telemetry": telemetry,
    }
    process = {"exit": 0, "wall_s": 1.1, "source_sha256": source_sha}
    payloads = {
        "gpu.json": json.dumps(gpu_info).encode("utf8"),
        "source.blend": blend_bytes,
        "first.png": _synthetic_png(size[0], size[1], 0),
        "warm.png": _synthetic_png(size[0], size[1], 40),
        "cycles.log": cycles_log.encode("utf8"),
        "receipt.json": json.dumps(receipt).encode("utf8"),
        "process.json": json.dumps(process).encode("utf8"),
    }
    manifest = {
        "schema": cloud_gpu.RESULT_SCHEMA,
        "live_sha256": live_sha,
        "source_sha256": source_sha,
        "device": device,
        "size": size,
        "samples": samples,
        "blender_version": "5.2.3",
        "files": {name: records.sha(data) for name, data in payloads.items()},
    }
    with ZipFile(dest_zip, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest).encode("utf8"))
        for name, data in payloads.items():
            zf.writestr(name, data)


def _write_valid_sim_zip(
    dest_zip: Path,
    *,
    design_bytes: bytes,
    study_bytes: bytes,
    study: str = "structural",
    native: bool = False,
):
    results_payload = {
        "engine": "beam",
        "study": study,
        "native": native,
        "metrics": {"max_deflection_mm": 0.031, "max_stress_mpa": 14.2},
        "checks": {"yield": True, "deflection": True},
    }
    payloads = {
        "results.json": json.dumps(results_payload).encode("utf8"),
    }
    manifest = {
        "schema": cloud_gpu.SIM_RESULT_SCHEMA,
        "study": study,
        "native": native,
        "design_sha256": records.sha(design_bytes),
        "study_sha256": records.sha(study_bytes),
        "files": {name: records.sha(data) for name, data in payloads.items()},
    }
    with ZipFile(dest_zip, "w") as zf:
        zf.writestr("sim_manifest.json", json.dumps(manifest).encode("utf8"))
        for name, data in payloads.items():
            zf.writestr(name, data)


def _make_scaled_clock(scale: float, *, start_after_ready: bool = False):
    """Thread-safe monotonic clock that scales elapsed real time for fast subprocess tests."""
    lock = threading.Lock()
    state = {"t0": time.monotonic(), "armed": not start_after_ready}

    def arm():
        with lock:
            if not state["armed"]:
                state["t0"] = time.monotonic()
                state["armed"] = True

    def clock():
        with lock:
            if not state["armed"]:
                return 0.0
            return (time.monotonic() - state["t0"]) * scale

    return clock, arm


class CloudWatchdogTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CAD_DISABLE_DESKTOP_NOTIFY": "1"}))

    def test_estimate_expected_seconds_defaults_and_scaling(self):
        self.assertEqual(cloud_watchdog.estimate_expected_seconds("studio_render"), 180)
        self.assertEqual(
            cloud_watchdog.estimate_expected_seconds(
                "studio_render", gpu_tier="L4", size=[640, 400], samples=24
            ),
            180,
        )
        self.assertEqual(
            cloud_watchdog.estimate_expected_seconds("simulation", native=True), 900
        )
        self.assertEqual(
            cloud_watchdog.estimate_expected_seconds("simulation", native=False), 180
        )
        large_t4 = cloud_watchdog.estimate_expected_seconds(
            "studio_render", gpu_tier="T4", size="1920x1080", samples=64
        )
        large_h100 = cloud_watchdog.estimate_expected_seconds(
            "studio_render", gpu_tier="H100", size="1920x1080", samples=64
        )
        self.assertGreater(large_t4, large_h100)
        self.assertLessEqual(large_t4, 3600)
        self.assertGreaterEqual(large_h100, 180)

        with self.assertRaises(ValueError):
            cloud_watchdog.estimate_expected_seconds("unknown")
        with self.assertRaises(ValueError):
            cloud_watchdog.estimate_expected_seconds("studio_render", gpu_tier="V100")
        with self.assertRaises(ValueError):
            cloud_watchdog.estimate_expected_seconds("studio_render", size="641x400")
        with self.assertRaises(ValueError):
            cloud_watchdog.estimate_expected_seconds("studio_render", samples=4)

    def test_compute_watchdog_policy_and_adaptive_overrun_levels(self):
        # 3m expected (180s) at 6m (360s) -> notice, notify=False
        short_policy = cloud_watchdog.compute_watchdog_policy(180)
        self.assertEqual(
            short_policy,
            {
                "expected_s": 180,
                "notice_s": 300,
                "warn_s": 480,
                "critical_s": 660,
                "hard_timeout_s": 900,
                "heartbeat_timeout_s": 180,
            },
        )
        at_6m = cloud_watchdog.evaluate_overrun(360, short_policy)
        self.assertEqual(at_6m["level"], "notice")
        self.assertFalse(at_6m["notify"])
        self.assertEqual(at_6m["ratio"], 2.0)

        # 15m expected (900s) at 30m (1800s) -> critical, notify=True
        long_policy = cloud_watchdog.compute_watchdog_policy(900)
        self.assertEqual(
            long_policy,
            {
                "expected_s": 900,
                "notice_s": 1350,
                "warn_s": 1440,
                "critical_s": 1710,
                "hard_timeout_s": 2025,
                "heartbeat_timeout_s": 360,
            },
        )
        at_30m = cloud_watchdog.evaluate_overrun(1800, long_policy)
        self.assertEqual(at_30m["level"], "critical")
        self.assertTrue(at_30m["notify"])

        # Progression none -> notice -> warning -> critical -> hard_timeout
        expected_levels = [
            (0, "none", False),
            (299.9, "none", False),
            (300, "notice", False),
            (479.9, "notice", False),
            (480, "warning", True),
            (659.9, "warning", True),
            (660, "critical", True),
            (899.9, "critical", True),
            (900, "hard_timeout", True),
            (1200, "hard_timeout", True),
        ]
        for elapsed, level, notify in expected_levels:
            with self.subTest(elapsed=elapsed):
                ev = cloud_watchdog.evaluate_overrun(elapsed, short_policy)
                self.assertEqual(ev["level"], level)
                self.assertIs(ev["notify"], notify)

        with self.assertRaises(ValueError):
            cloud_watchdog.compute_watchdog_policy(59)
        with self.assertRaises(ValueError):
            cloud_watchdog.compute_watchdog_policy(180, heartbeat_timeout_s=20)
        with self.assertRaises(ValueError):
            cloud_watchdog.evaluate_overrun(float("nan"), short_policy)

    def test_notify_user_disabled_desktop_toast_logs_stderr_only(self):
        stderr_buf = io.StringIO()
        with (
            patch("sys.stderr", stderr_buf),
            patch("subprocess.Popen", side_effect=AssertionError("toast must be disabled")),
        ):
            res = cloud_watchdog.notify_user("abc123def456", "critical", "Overrun alert")
        self.assertTrue(res["stderr_logged"])
        self.assertFalse(res["desktop_notified"])
        self.assertIn("abc123def456", stderr_buf.getvalue())
        self.assertIn("severity=critical", stderr_buf.getvalue())

    def test_run_monitored_command_normal_completion_and_heartbeats(self):
        policy = cloud_watchdog.compute_watchdog_policy(180)
        script = (
            "import json, sys, time\n"
            "print('booting', flush=True)\n"
            "for st in ('init', 'first_render', 'complete'):\n"
            "    print('CAD-HEARTBEAT ' + json.dumps({'stage': st, 'vram_mib': 1024}), flush=True)\n"
            "    time.sleep(0.02)\n"
        )
        heartbeats = []
        alerts = []
        res = cloud_watchdog.run_monitored_command(
            [sys.executable, "-u", "-c", script],
            policy=policy,
            on_heartbeat=lambda stage, payload: heartbeats.append((stage, payload)),
            on_alert=lambda kind, sev, msg: alerts.append((kind, sev, msg)),
            poll_interval_s=0.02,
        )
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(res["last_stage"], "complete")
        self.assertEqual([h[0] for h in heartbeats], ["init", "first_render", "complete"])
        self.assertEqual(alerts, [])
        self.assertIn("booting", res["stdout_tail"])

    def test_run_monitored_command_kills_hung_process_on_silence(self):
        policy = cloud_watchdog.compute_watchdog_policy(
            180, hard_timeout_s=600, heartbeat_timeout_s=30
        )
        clock, arm = _make_scaled_clock(400.0, start_after_ready=True)
        script = (
            "import json, time\n"
            "print('CAD-HEARTBEAT ' + json.dumps({'stage': 'stalled_step'}), flush=True)\n"
            "time.sleep(10)\n"
        )
        alerts = []
        res = cloud_watchdog.run_monitored_command(
            [sys.executable, "-u", "-c", script],
            policy=policy,
            on_heartbeat=lambda _st, _pl: arm(),
            on_alert=lambda kind, sev, msg: alerts.append((kind, sev, msg)),
            poll_interval_s=0.01,
            clock=clock,
        )
        self.assertEqual(res["status"], "hung_killed")
        self.assertEqual(res["last_stage"], "stalled_step")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "hung_killed")
        self.assertEqual(alerts[0][1], "critical")

    def test_run_monitored_command_kills_at_hard_timeout_even_with_heartbeats(self):
        policy = cloud_watchdog.compute_watchdog_policy(
            60, hard_timeout_s=180, heartbeat_timeout_s=120
        )
        clock, arm = _make_scaled_clock(400.0, start_after_ready=True)
        script = (
            "import json, time\n"
            "for i in range(200):\n"
            "    print('CAD-HEARTBEAT ' + json.dumps({'stage': 'render', 'tick': i}), flush=True)\n"
            "    time.sleep(0.025)\n"
        )
        alerts = []
        res = cloud_watchdog.run_monitored_command(
            [sys.executable, "-u", "-c", script],
            policy=policy,
            on_heartbeat=lambda _st, _pl: arm(),
            on_alert=lambda kind, sev, msg: alerts.append((kind, sev, msg)),
            poll_interval_s=0.01,
            clock=clock,
        )
        self.assertEqual(res["status"], "timed_out")
        self.assertEqual(res["last_stage"], "render")
        kinds = [a[0] for a in alerts]
        self.assertIn("hard_timeout_killed", kinds)
        self.assertEqual(kinds.count("hard_timeout_killed"), 1)

    def test_run_monitored_command_single_fire_warning_and_critical_alerts(self):
        # expected=60 -> notice=180, warn=360, critical=540, hard=1200, heartbeat=300
        policy = cloud_watchdog.compute_watchdog_policy(
            60, hard_timeout_s=1200, heartbeat_timeout_s=300
        )
        clock, arm = _make_scaled_clock(1200.0, start_after_ready=True)
        script = (
            "import json, time\n"
            "for i in range(18):\n"
            "    print('CAD-HEARTBEAT ' + json.dumps({'stage': 'warm_render', 'i': i}), flush=True)\n"
            "    time.sleep(0.03)\n"
        )
        alerts = []
        res = cloud_watchdog.run_monitored_command(
            [sys.executable, "-u", "-c", script],
            policy=policy,
            on_heartbeat=lambda _st, _pl: arm(),
            on_alert=lambda kind, sev, msg: alerts.append((kind, sev, msg)),
            poll_interval_s=0.01,
            clock=clock,
        )
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(
            [(k, s) for k, s, _m in alerts],
            [("overrun_warning", "warning"), ("overrun_critical", "critical")],
        )


class CloudJobsLifecycleAndCLITests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="cloud-jobs-tpl-")
        cls.addClassCleanup(tmp.cleanup)
        cls._tpl_projects = Path(tmp.name) / "projects"
        cls._plate_tpl = fixtures.copy_built(
            cls._tpl_projects, "part", "fixture", part="plate"
        )

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CAD_DISABLE_DESKTOP_NOTIFY": "1"}))
        tmp = TemporaryDirectory(prefix="cloud-jobs-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data_root = self.root / "data"
        self.projects = self.data_root / "projects"
        self.projects.mkdir(parents=True)
        self.plate = shutil.copytree(self._plate_tpl, self.projects / "fixture")
        self.settings = self.data_root / ".cad" / "machine.json"
        self.enterContext(patch.object(core, "data_root", return_value=self.data_root))
        self.enterContext(patch.object(machine, "SETTINGS", self.settings))
        self.db_path = self.settings.with_name("cloud_jobs.sqlite3")

    def _run_cli(self, *argv):
        with (
            patch.object(sys, "argv", ["cad", *argv]),
            redirect_stdout(StringIO()) as buf,
        ):
            code = __main__.main()
        return code, json.loads(buf.getvalue())

    def test_reads_do_not_create_db_and_propose_strips_code_in_listing(self):
        self.assertEqual(cloud_jobs.listing(), {"items": [], "counts": {}})
        self.assertEqual(
            cloud_jobs.alerts(), {"items": [], "unacknowledged": 0, "count": 0}
        )
        self.assertFalse(self.db_path.exists())

        proposed = cloud_jobs.propose("fixture", requested_by="ai")
        self.assertEqual(proposed["status"], "pending_approval")
        self.assertEqual(proposed["requested_by"], "ai")
        self.assertTrue(proposed["human_action_required"])
        self.assertTrue(proposed["approval_code"])
        self.assertEqual(proposed["expected_s"], 180)
        self.assertEqual(proposed["notice_s"], 300)

        listed = cloud_jobs.listing()
        self.assertEqual(len(listed["items"]), 1)
        self.assertIsNone(listed["items"][0]["approval_code"])
        self.assertEqual(listed["counts"], {"pending_approval": 1})

        listed_with_code = cloud_jobs.listing(include_approval_code=True)
        self.assertEqual(
            listed_with_code["items"][0]["approval_code"], proposed["approval_code"]
        )

    def test_approve_guards_and_run_approved_refuses_unapproved_states(self):
        job = cloud_jobs.propose("fixture", requested_by="ai")
        job_id = job["job_id"]
        code = job["approval_code"]

        with self.assertRaisesRegex(ValueError, "only approved jobs"):
            cloud_jobs.run_approved(job_id)

        with self.assertRaisesRegex(ValueError, "Invalid approval code"):
            cloud_jobs.approve(job_id, approval_code="00000000", approved_by="human-cli")

        for bad_approver in ("ai", " AI ", ""):
            with self.subTest(approver=bad_approver):
                with self.assertRaisesRegex(ValueError, "human approval"):
                    cloud_jobs.approve(
                        job_id, approval_code=code, approved_by=bad_approver
                    )

        # Reject and verify run_approved refuses rejected state.
        rejected = cloud_jobs.reject(job_id, reason="Do not spend credits")
        self.assertEqual(rejected["status"], "rejected")
        with self.assertRaisesRegex(ValueError, "only approved jobs"):
            cloud_jobs.run_approved(job_id)

        # Cancelled job is also refused by run_approved.
        job_cancel = cloud_jobs.propose("fixture")
        cancelled = cloud_jobs.kill_job(job_cancel["job_id"], reason="Cancelled")
        self.assertEqual(cancelled["status"], "cancelled")
        with self.assertRaisesRegex(ValueError, "only approved jobs"):
            cloud_jobs.run_approved(job_cancel["job_id"])

        # Changing design.toml after proposal blocks approval (both unbuilt and rebuilt).
        job2 = cloud_jobs.propose("fixture")
        design_path = self.plate / "design.toml"
        design_path.write_text(
            design_path.read_text(encoding="utf8") + "\n# modified after proposal\n",
            encoding="utf8",
        )
        with self.assertRaisesRegex(ValueError, "Design changed"):
            cloud_jobs.approve(
                job2["job_id"],
                approval_code=job2["approval_code"],
                approved_by="human-cli",
            )
        core.workflow("part").build(self.plate, "generic-pla")
        with self.assertRaisesRegex(ValueError, "changed since proposal"):
            cloud_jobs.approve(
                job2["job_id"],
                approval_code=job2["approval_code"],
                approved_by="human-cli",
            )

        # Fresh proposal on updated design approves cleanly.
        job3 = cloud_jobs.propose("fixture")
        approved = cloud_jobs.approve(
            job3["job_id"],
            approval_code=job3["approval_code"],
            approved_by="human-cli",
        )
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["approved_by"], "human-cli")
        self.assertIsNone(approved["approval_code"])
        self.assertFalse(approved["human_action_required"])

    def test_run_approved_monitored_colab_success_and_guaranteed_stop(self):
        job = cloud_jobs.propose("fixture", requested_by="ai", gpu_tier="L4")
        approved = cloud_jobs.approve(
            job["job_id"], approval_code=job["approval_code"], approved_by="human-cli"
        )
        self.assertEqual(approved["status"], "approved")

        _rec, _spec, scene, expected = studio.prepare_scene(self.plate, False, False)
        fake_colab = self.root / "colab.exe"
        fake_colab.write_text("stub", encoding="utf8")
        colab_calls = []
        hb_script = (
            "import json\n"
            "for st in ('init', 'first_render', 'warm_render', 'complete'):\n"
            "    print('CAD-HEARTBEAT ' + json.dumps({'stage': st}), flush=True)\n"
        )

        def fake_run_colab(_exe, _auth, colab_args, timeout=60):
            colab_calls.append(list(colab_args))
            if colab_args[0] == "download":
                _write_valid_studio_zip(
                    Path(colab_args[-1]), scene=scene, expected=expected
                )
            return None

        real_monitored = cloud_watchdog.run_monitored_command

        def wrapped_monitored(cmd, **kwargs):
            self.assertEqual(cmd[0], str(fake_colab))
            return real_monitored(
                [sys.executable, "-u", "-c", hb_script],
                policy=kwargs["policy"],
                on_heartbeat=kwargs.get("on_heartbeat"),
                on_alert=kwargs.get("on_alert"),
                poll_interval_s=0.01,
            )

        with (
            patch.object(cloud_gpu, "locate_tool", return_value=(fake_colab, "env")),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_run_colab),
            patch.object(
                cloud_watchdog, "run_monitored_command", side_effect=wrapped_monitored
            ),
        ):
            res = cloud_jobs.run_approved(job["job_id"])

        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(res["progress_stage"], "complete")
        self.assertFalse(res["session_active"])
        self.assertTrue(res["receipt"]["runtime_stopped"])
        self.assertEqual(res["receipt"]["watchdog"]["last_stage"], "complete")
        out_dir = Path(res["output_directory"])
        self.assertTrue((out_dir / "hero.png").is_file())
        self.assertTrue((out_dir / "detail.png").is_file())
        self.assertTrue((out_dir / "studio.blend").is_file())
        self.assertTrue((out_dir / "checks.json").is_file())
        verbs = [c[0] for c in colab_calls]
        self.assertEqual(verbs, ["new", "upload", "download", "stop"])

    def test_run_approved_hung_and_timeout_always_stop_colab_and_alert(self):
        fake_colab = self.root / "colab.exe"
        fake_colab.write_text("stub", encoding="utf8")

        # 1) Hung process killed on heartbeat silence -> colab stop still called
        hung_job = cloud_jobs.propose(
            "fixture", expected_s=60, hard_timeout_s=600, heartbeat_timeout_s=30
        )
        cloud_jobs.approve(
            hung_job["job_id"], approval_code=hung_job["approval_code"]
        )
        hung_calls = []

        def fake_colab_hung(_exe, _auth, colab_args, timeout=60):
            hung_calls.append(list(colab_args))
            return None

        real_monitored = cloud_watchdog.run_monitored_command

        def run_hung(_cmd, **kwargs):
            clock, arm = _make_scaled_clock(400.0, start_after_ready=True)
            script = (
                "import json, time\n"
                "print('CAD-HEARTBEAT ' + json.dumps({'stage': 'first_render'}), flush=True)\n"
                "time.sleep(10)\n"
            )
            orig_hb = kwargs.get("on_heartbeat")

            def on_hb(st, pl):
                arm()
                if orig_hb:
                    orig_hb(st, pl)

            return real_monitored(
                [sys.executable, "-u", "-c", script],
                policy=kwargs["policy"],
                on_heartbeat=on_hb,
                on_alert=kwargs.get("on_alert"),
                poll_interval_s=0.01,
                clock=clock,
            )

        with (
            patch.object(cloud_gpu, "locate_tool", return_value=(fake_colab, "env")),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_colab_hung),
            patch.object(cloud_watchdog, "run_monitored_command", side_effect=run_hung),
            self.assertRaises(RuntimeError),
        ):
            cloud_jobs.run_approved(hung_job["job_id"])

        self.assertEqual([c[0] for c in hung_calls], ["new", "upload", "stop"])
        shown_hung = cloud_jobs.show(hung_job["job_id"])
        self.assertEqual(shown_hung["status"], "hung_killed")
        self.assertFalse(shown_hung["session_active"])
        self.assertTrue(any(a["kind"] == "hung_killed" for a in shown_hung["alerts"]))

        # 2) Hard timeout kill -> colab stop still called
        to_job = cloud_jobs.propose(
            "fixture", expected_s=60, hard_timeout_s=180, heartbeat_timeout_s=120
        )
        cloud_jobs.approve(to_job["job_id"], approval_code=to_job["approval_code"])
        to_calls = []

        def fake_colab_to(_exe, _auth, colab_args, timeout=60):
            to_calls.append(list(colab_args))
            return None

        def run_timeout(_cmd, **kwargs):
            clock, arm = _make_scaled_clock(400.0, start_after_ready=True)
            script = (
                "import json, time\n"
                "for _ in range(200):\n"
                "    print('CAD-HEARTBEAT ' + json.dumps({'stage': 'warm_render'}), flush=True)\n"
                "    time.sleep(0.025)\n"
            )
            orig_hb = kwargs.get("on_heartbeat")

            def on_hb(st, pl):
                arm()
                if orig_hb:
                    orig_hb(st, pl)

            return real_monitored(
                [sys.executable, "-u", "-c", script],
                policy=kwargs["policy"],
                on_heartbeat=on_hb,
                on_alert=kwargs.get("on_alert"),
                poll_interval_s=0.01,
                clock=clock,
            )

        with (
            patch.object(cloud_gpu, "locate_tool", return_value=(fake_colab, "env")),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_colab_to),
            patch.object(
                cloud_watchdog, "run_monitored_command", side_effect=run_timeout
            ),
            self.assertRaises(TimeoutError),
        ):
            cloud_jobs.run_approved(to_job["job_id"])

        self.assertEqual([c[0] for c in to_calls], ["new", "upload", "stop"])
        shown_to = cloud_jobs.show(to_job["job_id"])
        self.assertEqual(shown_to["status"], "timed_out")
        self.assertFalse(shown_to["session_active"])
        self.assertTrue(
            any(a["kind"] == "hard_timeout_killed" for a in shown_to["alerts"])
        )

    def test_kill_sweep_alerts_and_ack_lifecycle(self):
        j_run = cloud_jobs.propose("fixture")
        j_stale = cloud_jobs.propose(
            "fixture", expected_s=60, hard_timeout_s=300, heartbeat_timeout_s=60
        )
        j_linger = cloud_jobs.propose("fixture")

        # Mark jobs directly in SQLite to simulate an active running session and lingering sessions.
        base_epoch = 1_700_000_000.0
        with cloud_jobs.connect(write=True) as db:
            db.execute(
                "UPDATE cloud_jobs SET status='running', session_id='cad-studio-run1', "
                "session_active=1, started_epoch=?, last_heartbeat_epoch=? WHERE id=?",
                (base_epoch, base_epoch, j_run["job_id"]),
            )
            db.execute(
                "UPDATE cloud_jobs SET status='running', session_id='cad-studio-stale1', "
                "session_active=1, started_epoch=?, last_heartbeat_epoch=? WHERE id=?",
                (base_epoch - 120, base_epoch - 120, j_stale["job_id"]),
            )
            db.execute(
                "UPDATE cloud_jobs SET status='failed', session_id='cad-studio-ling1', "
                "session_active=1 WHERE id=?",
                (j_linger["job_id"],),
            )

        fake_colab = self.root / "colab.exe"
        fake_colab.write_text("stub", encoding="utf8")
        stopped_args = []

        def fake_run_colab(_exe, _auth, args, timeout=60):
            stopped_args.append(list(args))

        with (
            patch.object(cloud_gpu, "locate_tool", return_value=(fake_colab, "env")),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_run_colab),
        ):
            killed = cloud_jobs.kill_job(j_run["job_id"], reason="Operator abort")
            swept = cloud_jobs.sweep_lingering(now_epoch=base_epoch)

        self.assertEqual(killed["status"], "cancelled")
        self.assertFalse(killed["session_active"])
        self.assertIn(["stop", "-s", "cad-studio-run1"], stopped_args)
        self.assertEqual(
            set(swept["stopped_sessions"]),
            {"cad-studio-stale1", "cad-studio-ling1"},
        )
        self.assertEqual(swept["errors"], [])
        self.assertEqual(cloud_jobs.show(j_stale["job_id"])["status"], "hung_killed")
        self.assertFalse(cloud_jobs.show(j_linger["job_id"])["session_active"])

        all_alerts = cloud_jobs.alerts(unacknowledged_only=True)
        self.assertEqual(all_alerts["count"], 3)
        self.assertEqual(all_alerts["unacknowledged"], 3)

        first_id = all_alerts["items"][0]["id"]
        ack_one = cloud_jobs.ack_alert(first_id)
        self.assertEqual(ack_one, {"acknowledged": 1, "unacknowledged": 2})

        ack_rest = cloud_jobs.ack_alert(ack_all=True)
        self.assertEqual(ack_rest, {"acknowledged": 2, "unacknowledged": 0})
        self.assertEqual(cloud_jobs.alerts(unacknowledged_only=True)["count"], 0)

    def test_cli_cloud_gpu_subcommands(self):
        rc, st = self._run_cli("jobs", "cloud-gpu", "status", "--json")
        self.assertEqual(rc, 0)
        self.assertIn("providers", st)

        rc, prop = self._run_cli(
            "jobs",
            "cloud-gpu",
            "propose",
            "fixture",
            "--requested-by",
            "ai",
            "--json",
        )
        self.assertEqual(rc, 0)
        jid = prop["job_id"]
        code = prop["approval_code"]
        self.assertEqual(prop["status"], "pending_approval")

        rc, listed = self._run_cli(
            "jobs", "cloud-gpu", "list", "--include-alerts", "--json"
        )
        self.assertEqual(rc, 0)
        self.assertIsNone(listed["items"][0]["approval_code"])

        rc, shown = self._run_cli("jobs", "cloud-gpu", "show", jid, "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(shown["job_id"], jid)

        rc, approved = self._run_cli(
            "jobs", "cloud-gpu", "approve", jid, "--code", code, "--json"
        )
        self.assertEqual(rc, 0)
        self.assertEqual(approved["status"], "approved")

        stage_out = self.root / "staged-cli"
        rc, staged = self._run_cli(
            "jobs",
            "cloud-gpu",
            "run",
            jid,
            "--stage-only",
            "--output",
            str(stage_out),
            "--json",
        )
        self.assertEqual(rc, 0)
        self.assertEqual(staged["status"], "staged")
        self.assertTrue((stage_out / "job_bundle.zip").is_file())
        self.assertTrue((stage_out / "run_cloud_studio.py").is_file())

        # Propose + reject, propose + kill, alerts, sweep
        rc, prop2 = self._run_cli("jobs", "cloud-gpu", "propose", "fixture", "--json")
        self.assertEqual(rc, 0)
        rc, rej = self._run_cli(
            "jobs", "cloud-gpu", "reject", prop2["job_id"], "--reason", "Skip", "--json"
        )
        self.assertEqual(rc, 0)
        self.assertEqual(rej["status"], "rejected")

        rc, prop3 = self._run_cli("jobs", "cloud-gpu", "propose", "fixture", "--json")
        self.assertEqual(rc, 0)
        rc, killed = self._run_cli("jobs", "cloud-gpu", "kill", prop3["job_id"], "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(killed["status"], "cancelled")

        rc, al = self._run_cli("jobs", "cloud-gpu", "alerts", "--unacked", "--json")
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(al["unacknowledged"], 1)

        rc, acked = self._run_cli("jobs", "cloud-gpu", "alerts", "--ack-all", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(acked["unacknowledged"], 0)

        rc, sw = self._run_cli("jobs", "cloud-gpu", "sweep", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(sw["swept"], [])

    def test_colab_oauth_redaction_and_immediate_failure_alert(self):
        oauth_err = (
            "Please visit this URL to authorize this application: "
            "https://accounts.google.com/o/oauth2/auth?response_type=code"
            "&code_challenge=SECRET_CHALLENGE&state=SECRET_STATE"
        )
        fake_proc = subprocess.CompletedProcess(
            ["colab", "--auth=oauth2", "new"], 1, stdout="", stderr=oauth_err
        )
        with (
            patch("subprocess.run", return_value=fake_proc),
            self.assertRaisesRegex(ValueError, "Google Colab CLI is not signed in") as ctx,
        ):
            cloud_gpu._run_colab(Path("colab"), "oauth2", ["new", "-s", "s1"])
        self.assertNotIn("accounts.google.com", str(ctx.exception))
        self.assertNotIn("SECRET_CHALLENGE", str(ctx.exception))

        # Generic non-OAuth URL strips query parameters cleanly
        url_proc = subprocess.CompletedProcess(
            ["colab", "--auth=oauth2", "new"],
            1,
            stdout="",
            stderr="Request failed at https://example.com/api/v1?token=SECRET_TOKEN",
        )
        with (
            patch("subprocess.run", return_value=url_proc),
            self.assertRaisesRegex(ValueError, r"https://example\.com/api/v1\?\[redacted\]") as ctx2,
        ):
            cloud_gpu._run_colab(Path("colab"), "oauth2", ["new", "-s", "s1"])
        self.assertNotIn("SECRET_TOKEN", str(ctx2.exception))

        # Immediate failure in run_approved records an unacknowledged 'failed' alert
        prop = cloud_jobs.propose("fixture", gpu_tier="T4", requested_by="ai")
        cloud_jobs.approve(prop["job_id"], approval_code=prop["approval_code"], approved_by="human-cli")
        with (
            patch.object(
                cloud_gpu,
                "execute_colab_studio_monitored",
                side_effect=ValueError("Google Colab CLI is not signed in."),
            ),
            self.assertRaisesRegex(ValueError, "not signed in"),
        ):
            cloud_jobs.run_approved(prop["job_id"])

        shown = cloud_jobs.show(prop["job_id"])
        self.assertEqual(shown["status"], "failed")
        al = cloud_jobs.alerts(unacknowledged_only=True, job_id=prop["job_id"])
        self.assertEqual(al["count"], 1)
        self.assertEqual(al["items"][0]["kind"], "failed")
        self.assertEqual(al["items"][0]["severity"], "warning")
        self.assertIn("not signed in", al["items"][0]["message"])

    def test_run_approved_live_colab_simulation_and_guaranteed_stop(self):
        src_dir = self.plate / "src"
        src_dir.mkdir(exist_ok=True)
        study_path = src_dir / "structural.toml"
        study_path.write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )
        design_bytes = (self.plate / "design.toml").read_bytes()
        study_bytes = study_path.read_bytes()

        job = cloud_jobs.propose(
            "fixture",
            task="simulation",
            study="structural",
            provider="colab",
            compute="CPU",
            requested_by="ai",
        )
        approved = cloud_jobs.approve(
            job["job_id"], approval_code=job["approval_code"], approved_by="human-cli"
        )
        self.assertEqual(approved["status"], "approved")

        fake_colab = self.root / "colab.exe"
        fake_colab.write_text("stub", encoding="utf8")
        colab_calls = []
        hb_script = (
            "import json\n"
            "for st in ('init', 'setup_workshop', 'simulate', 'complete'):\n"
            "    print('CAD-HEARTBEAT ' + json.dumps({'stage': st}), flush=True)\n"
        )

        def fake_run_colab(_exe, _auth, colab_args, timeout=60):
            colab_calls.append(list(colab_args))
            if colab_args[0] == "download":
                _write_valid_sim_zip(
                    Path(colab_args[-1]),
                    design_bytes=design_bytes,
                    study_bytes=study_bytes,
                    study="structural",
                    native=False,
                )
            return None

        real_monitored = cloud_watchdog.run_monitored_command

        def wrapped_monitored(cmd, **kwargs):
            self.assertEqual(cmd[0], str(fake_colab))
            return real_monitored(
                [sys.executable, "-u", "-c", hb_script],
                policy=kwargs["policy"],
                on_heartbeat=kwargs.get("on_heartbeat"),
                on_alert=kwargs.get("on_alert"),
                poll_interval_s=0.01,
            )

        with (
            patch.object(cloud_gpu, "locate_tool", return_value=(fake_colab, "env")),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_run_colab),
            patch.object(
                cloud_watchdog, "run_monitored_command", side_effect=wrapped_monitored
            ),
        ):
            res = cloud_jobs.run_approved(job["job_id"])

        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(res["progress_stage"], "complete")
        self.assertFalse(res["session_active"])
        self.assertTrue(res["receipt"]["runtime_stopped"])
        self.assertEqual(res["receipt"]["study"], "structural")
        self.assertEqual([c[0] for c in colab_calls], ["new", "upload", "download", "stop"])
        out_dir = Path(res["output_directory"])
        self.assertTrue((out_dir / "cloud_meta.json").is_file())
        self.assertTrue((out_dir / "results.json").is_file())

    def test_run_approved_gcp_batch_partial_flags_rejected_and_all_four_submitted(self):
        job = cloud_jobs.propose(
            "fixture", task="studio_render", provider="gcp-batch", gpu_tier="L4"
        )
        cloud_jobs.approve(
            job["job_id"], approval_code=job["approval_code"], approved_by="human-cli"
        )

        # Partial --gcp-* flags fail cleanly before mutating status
        for kwargs in (
            {"gcp_project": "proj-1"},
            {"gcp_project": "proj-1", "gcp_region": "us-central1"},
            {
                "gcp_project": "proj-1",
                "gcp_region": "us-central1",
                "gcp_bucket": "my-bucket",
            },
        ):
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaisesRegex(ValueError, "requires all 4 options"),
            ):
                cloud_jobs.run_approved(job["job_id"], **kwargs)
            self.assertEqual(cloud_jobs.show(job["job_id"])["status"], "approved")

        # Colab job refuses --gcp-* flags
        colab_job = cloud_jobs.propose("fixture", provider="colab", gpu_tier="T4")
        cloud_jobs.approve(
            colab_job["job_id"],
            approval_code=colab_job["approval_code"],
            approved_by="human-cli",
        )
        sa_email = "sa" + "@proj-1.iam.gserviceaccount.com"
        with self.assertRaisesRegex(ValueError, "only apply to gcp-batch"):
            cloud_jobs.run_approved(
                colab_job["job_id"],
                gcp_project="proj-1",
                gcp_region="us-central1",
                gcp_bucket="my-bucket",
                gcp_service_account=sa_email,
            )

        # All 4 GCP flags transition approved -> submitted
        fake_gcloud = self.root / "gcloud.exe"
        fake_gcloud.write_text("stub", encoding="utf8")
        gcloud_cmds = []

        def fake_gcloud_run(cmd, **_kwargs):
            gcloud_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with (
            patch.dict(os.environ, {"CAD_GCLOUD_CLI": str(fake_gcloud)}),
            patch("subprocess.run", side_effect=fake_gcloud_run),
        ):
            submitted = cloud_jobs.run_approved(
                job["job_id"],
                gcp_project="proj-1",
                gcp_region="us-central1",
                gcp_bucket="my-bucket",
                gcp_service_account=sa_email,
            )

        self.assertEqual(submitted["status"], "submitted")
        self.assertFalse(submitted["session_active"])
        self.assertTrue(submitted["receipt"]["submitted"])
        self.assertEqual(submitted["session_id"], submitted["receipt"]["batch_job_id"])
        self.assertTrue(submitted["receipt"]["batch_job_id"].startswith("cad-studio-"))
        self.assertIn("gs://my-bucket/", submitted["receipt"]["gcs_output_uri"])
        self.assertIn("gcloud batch jobs describe", submitted["receipt"]["status_cmd"])
        self.assertIn("import-studio", submitted["receipt"]["download_cmd"])
        self.assertEqual(len(gcloud_cmds), 2)

        # CLI path with all 4 --gcp-* flags on a simulation gcp-batch job
        src_dir = self.plate / "src"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "structural.toml").write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )
        sim_job = cloud_jobs.propose(
            "fixture",
            task="simulation",
            study="structural",
            provider="gcp-batch",
            compute="CPU",
        )
        cloud_jobs.approve(
            sim_job["job_id"],
            approval_code=sim_job["approval_code"],
            approved_by="human-cli",
        )
        with (
            patch.dict(os.environ, {"CAD_GCLOUD_CLI": str(fake_gcloud)}),
            patch("subprocess.run", side_effect=fake_gcloud_run),
        ):
            rc, cli_sub = self._run_cli(
                "jobs",
                "cloud-gpu",
                "run",
                sim_job["job_id"],
                "--gcp-project",
                "proj-1",
                "--gcp-region",
                "us-central1",
                "--gcp-bucket",
                "my-bucket",
                "--gcp-service-account",
                sa_email,
                "--json",
            )
        self.assertEqual(rc, 0)
        self.assertEqual(cli_sub["status"], "submitted")
        self.assertTrue(cli_sub["receipt"]["batch_job_id"].startswith("cad-sim-"))


class CloudGpuMCPTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="cloud-mcp-tpl-")
        cls.addClassCleanup(tmp.cleanup)
        cls._tpl_projects = Path(tmp.name) / "projects"
        cls._plate_tpl = fixtures.copy_built(
            cls._tpl_projects, "part", "fixture", part="plate"
        )
        cls._second_tpl = fixtures.copy_built(
            cls._tpl_projects, "part", "other-part", part="plate"
        )

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CAD_DISABLE_DESKTOP_NOTIFY": "1"}))
        tmp = TemporaryDirectory(prefix="cloud-mcp-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data_root = self.root / "data"
        self.projects = self.data_root / "projects"
        self.projects.mkdir(parents=True)
        shutil.copytree(self._plate_tpl, self.projects / "fixture")
        shutil.copytree(self._second_tpl, self.projects / "other-part")
        self.settings = self.data_root / ".cad" / "machine.json"
        self.root_patch = self.enterContext(
            patch.object(core, "data_root", return_value=self.data_root)
        )
        self.enterContext(patch.object(machine, "SETTINGS", self.settings))

    def _unpack(self, reply):
        self.assertFalse(reply["isError"], reply)
        return json.loads(reply["content"][0]["text"])

    def test_default_studio_excludes_cloud_gpu_tools_and_config_opt_in(self):
        default_studio = server.Server(studio=True)
        default_proj = server.Server("fixture")
        for tool_name in server.CLOUD_GPU_TOOLS:
            self.assertNotIn(tool_name, default_studio.tools)
            self.assertNotIn(tool_name, default_proj.tools)

        cfg_default = server.config(studio=True)
        self.assertNotIn(
            "--allow-cloud-gpu", cfg_default["mcpServers"]["cad-workshop"]["args"]
        )
        cfg_optin = server.config(studio=True, cloud_gpu=True)
        self.assertIn(
            "--allow-cloud-gpu", cfg_optin["mcpServers"]["cad-workshop"]["args"]
        )

    def test_studio_and_project_cloud_gpu_tools_never_expose_approval_or_exec(self):
        forbidden = (
            "approve",
            "reject",
            "run",
            "kill",
            "sweep",
            "approve_cloud_job",
            "reject_cloud_job",
            "run_cloud_job",
            "kill_cloud_job",
            "sweep_cloud_jobs",
            "ack_alert",
        )
        studio_srv = server.Server(studio=True, cloud_gpu=True)
        proj_srv = server.Server("fixture", cloud_gpu=True)

        for srv in (studio_srv, proj_srv):
            for expected_tool in server.CLOUD_GPU_TOOLS:
                self.assertIn(expected_tool, srv.tools)
            for bad in forbidden:
                self.assertNotIn(bad, srv.tools)
            self.assertTrue(
                srv.tools["cloud_gpu_status"]["annotations"]["readOnlyHint"]
            )
            self.assertTrue(srv.tools["list_cloud_jobs"]["annotations"]["readOnlyHint"])
            self.assertTrue(
                srv.tools["cloud_job_alerts"]["annotations"]["readOnlyHint"]
            )
            self.assertFalse(
                srv.tools["propose_cloud_job"]["annotations"]["readOnlyHint"]
            )
            self.assertFalse(
                srv.tools["propose_cloud_job"]["annotations"]["destructiveHint"]
            )
            self.assertFalse(
                srv.tools["propose_cloud_job"]["annotations"]["openWorldHint"]
            )

        self.assertIn("project", studio_srv.tools["propose_cloud_job"]["inputSchema"]["required"])
        self.assertNotIn(
            "project", proj_srv.tools["propose_cloud_job"]["inputSchema"]["properties"]
        )
        self.assertNotIn(
            "project", proj_srv.tools["list_cloud_jobs"]["inputSchema"]["properties"]
        )

        # Studio propose -> requested_by="ai", approval_code shown to user, stripped from list_cloud_jobs
        st = self._unpack(studio_srv.call("cloud_gpu_status", {}))
        self.assertIn("providers", st)

        prop_studio = self._unpack(
            studio_srv.call("propose_cloud_job", {"project": "fixture", "gpu_tier": "L4"})
        )
        self.assertEqual(prop_studio["status"], "pending_approval")
        self.assertEqual(prop_studio["requested_by"], "ai")
        self.assertTrue(prop_studio["human_action_required"])
        self.assertTrue(prop_studio["approval_code"])
        self.assertIn("cli_approve", prop_studio["human_instructions"])

        # Project-scoped server creates job bound to "fixture" and hides other projects
        other_job = cloud_jobs.propose("other-part", requested_by="human")
        with cloud_jobs.connect(write=True) as db:
            cloud_jobs._insert_alert(
                db,
                cloud_jobs.queue.workspace(),
                other_job["job_id"],
                "warning",
                "overrun_warning",
                "Other project alert",
            )
            cloud_jobs._insert_alert(
                db,
                cloud_jobs.queue.workspace(),
                prop_studio["job_id"],
                "warning",
                "overrun_warning",
                "Fixture alert",
            )

        listed_studio = self._unpack(studio_srv.call("list_cloud_jobs", {}))
        self.assertEqual(len(listed_studio["items"]), 2)
        for item in listed_studio["items"]:
            self.assertNotIn("approval_code", item)

        listed_proj = self._unpack(proj_srv.call("list_cloud_jobs", {}))
        self.assertEqual(
            {item["project"] for item in listed_proj["items"]}, {"fixture"}
        )
        for item in listed_proj["items"]:
            self.assertNotIn("approval_code", item)
        self.assertEqual(
            [a["job_id"] for a in listed_proj["alerts"]], [prop_studio["job_id"]]
        )

        proj_alerts = self._unpack(proj_srv.call("cloud_job_alerts", {}))
        self.assertEqual(
            [a["job_id"] for a in proj_alerts["items"]], [prop_studio["job_id"]]
        )

        prop_proj = self._unpack(
            proj_srv.call("propose_cloud_job", {"gpu_tier": "T4"})
        )
        self.assertEqual(prop_proj["project"], "fixture")
        self.assertEqual(prop_proj["requested_by"], "ai")

        wire = json.dumps([st, prop_studio, listed_studio, listed_proj, proj_alerts, prop_proj])
        self.assertNotIn(str(self.root), wire)
        privacy.verify_text(wire.encode("utf8"))

        # Workspace switch guard blocks calls.
        other_ws = self.root / "other-ws"
        other_ws.mkdir()
        self.root_patch.return_value = other_ws
        blocked = studio_srv.call("list_cloud_jobs", {})
        self.assertTrue(blocked["isError"])
        self.assertIn("Workspace changed", str(blocked))


class CloudJobsWebStudioTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="cloud-app-tpl-")
        cls.addClassCleanup(tmp.cleanup)
        cls._tpl_projects = Path(tmp.name) / "projects"
        cls._plate_tpl = fixtures.copy_built(
            cls._tpl_projects, "part", "fixture", part="plate"
        )

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CAD_DISABLE_DESKTOP_NOTIFY": "1"}))
        tmp = TemporaryDirectory(prefix="cloud-app-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data_root = self.root / "data"
        self.projects = self.data_root / "projects"
        self.projects.mkdir(parents=True)
        shutil.copytree(self._plate_tpl, self.projects / "fixture")
        self.settings = self.data_root / ".cad" / "machine.json"
        self.root_patch = self.enterContext(
            patch.object(core, "data_root", return_value=self.data_root)
        )
        self.enterContext(patch.object(machine, "SETTINGS", self.settings))

    def test_demo_mode_read_only_and_rejects_mutations(self):
        demo = Session(self.data_root, machine.defaults(), demo=True)
        for action in ("status", "list", "alerts"):
            res = demo.dispatch({"op": "cloud-jobs", "action": action})
            self.assertEqual(
                res,
                {
                    "demo": True,
                    "items": [],
                    "counts": {},
                    "alerts": [],
                    "unacknowledged_alerts": 0,
                },
            )
        self.assertFalse(self.settings.with_name("cloud_jobs.sqlite3").exists())

        for payload in (
            {"action": "propose", "project": "fixture"},
            {"action": "approve", "job_id": "0" * 12, "approval_code": "abcd1234"},
            {"action": "reject", "job_id": "0" * 12},
            {"action": "run", "job_id": "0" * 12},
            {"action": "kill", "job_id": "0" * 12},
            {"action": "sweep"},
            {"action": "ack-alert", "ack_all": True},
        ):
            with (
                self.subTest(payload=payload),
                self.assertRaisesRegex(ValueError, "personal session"),
            ):
                demo.dispatch({"op": "cloud-jobs", **payload})

    def test_personal_session_dispatch_lifecycle_and_strict_guards(self):
        sess = Session(self.data_root, machine.defaults(), demo=False)

        # Strict key checks
        with self.assertRaisesRegex(ValueError, "extra options"):
            sess.dispatch({"op": "cloud-jobs", "action": "status", "extra": 1})
        with self.assertRaisesRegex(ValueError, "Unexpected cloud job proposal"):
            sess.dispatch(
                {
                    "op": "cloud-jobs",
                    "action": "propose",
                    "project": "fixture",
                    "requested_by": "ai",
                }
            )
        with self.assertRaisesRegex(ValueError, "approval options"):
            sess.dispatch(
                {
                    "op": "cloud-jobs",
                    "action": "approve",
                    "job_id": "0" * 12,
                    "approval_code": "12345678",
                    "approved_by": "ai",
                }
            )
        with self.assertRaisesRegex(ValueError, "sweep accepts no extra"):
            sess.dispatch({"op": "cloud-jobs", "action": "sweep", "force": True})

        # status
        st = sess.dispatch({"op": "cloud-jobs", "action": "status"})
        self.assertFalse(st["demo"])
        self.assertIn("providers", st)

        # propose -> list -> approve -> run (background thread)
        prop = sess.dispatch(
            {
                "op": "cloud-jobs",
                "action": "propose",
                "project": "fixture",
                "provider": "colab",
                "gpu_tier": "L4",
                "expected_minutes": 4,
            }
        )["job"]
        self.assertEqual(prop["status"], "pending_approval")
        self.assertEqual(prop["requested_by"], "human")
        self.assertEqual(prop["expected_s"], 240)
        self.assertTrue(prop["approval_code"])

        listed = sess.dispatch(
            {"op": "cloud-jobs", "action": "list", "project": "fixture"}
        )
        self.assertEqual(listed["items"][0]["approval_code"], prop["approval_code"])

        approved = sess.dispatch(
            {
                "op": "cloud-jobs",
                "action": "approve",
                "job_id": prop["job_id"],
                "approval_code": prop["approval_code"],
            }
        )["job"]
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["approved_by"], "human-studio")
        self.assertIsNone(approved["approval_code"])

        started = sess.dispatch(
            {
                "op": "cloud-jobs",
                "action": "run",
                "job_id": prop["job_id"],
                "force_stage_only": True,
            }
        )
        self.assertTrue(started["started"])
        sess.cloud_runs[prop["job_id"]].join(timeout=15)
        self.assertFalse(sess.cloud_runs[prop["job_id"]].is_alive())
        after_run = cloud_jobs.show(prop["job_id"])
        self.assertEqual(after_run["status"], "staged")

        # reject, kill, sweep, alerts, ack-alert
        p_rej = sess.dispatch(
            {"op": "cloud-jobs", "action": "propose", "project": "fixture"}
        )["job"]
        rej = sess.dispatch(
            {
                "op": "cloud-jobs",
                "action": "reject",
                "job_id": p_rej["job_id"],
                "reason": "Too expensive",
            }
        )["job"]
        self.assertEqual(rej["status"], "rejected")

        p_kill = sess.dispatch(
            {"op": "cloud-jobs", "action": "propose", "project": "fixture"}
        )["job"]
        killed = sess.dispatch(
            {
                "op": "cloud-jobs",
                "action": "kill",
                "job_id": p_kill["job_id"],
                "reason": "Stop",
            }
        )["job"]
        self.assertEqual(killed["status"], "cancelled")

        alerts_res = sess.dispatch(
            {"op": "cloud-jobs", "action": "alerts", "unacknowledged_only": True}
        )
        self.assertGreaterEqual(alerts_res["unacknowledged"], 1)
        ack_res = sess.dispatch(
            {"op": "cloud-jobs", "action": "ack-alert", "ack_all": True}
        )
        self.assertEqual(ack_res["unacknowledged"], 0)

        sweep_res = sess.dispatch({"op": "cloud-jobs", "action": "sweep"})
        self.assertEqual(sweep_res["swept"], [])

        # Workspace switch guard blocks dispatch
        other_ws = self.root / "other-ws"
        other_ws.mkdir()
        self.root_patch.return_value = other_ws
        with self.assertRaisesRegex(ValueError, "Workspace changed"):
            sess.dispatch({"op": "cloud-jobs", "action": "list"})

    def test_usage_and_preview_dispatch_actions(self):
        demo = Session(self.data_root, machine.defaults(), demo=True)
        with patch.object(
            cloud_gpu, "colab_usage", side_effect=AssertionError("demo must not call colab_usage")
        ):
            self.assertEqual(
                demo.dispatch({"op": "cloud-jobs", "action": "usage"}),
                {"demo": True, "available": False},
            )
        with self.assertRaisesRegex(ValueError, "personal session"):
            demo.dispatch({"op": "cloud-jobs", "action": "preview", "job_id": "0" * 12})

        sess = Session(self.data_root, machine.defaults(), demo=False)
        with self.assertRaisesRegex(ValueError, "usage options"):
            sess.dispatch({"op": "cloud-jobs", "action": "usage", "extra": 1})
        with self.assertRaisesRegex(ValueError, "auth mode"):
            sess.dispatch({"op": "cloud-jobs", "action": "usage", "auth": "bogus"})

        with patch.object(
            cloud_gpu,
            "colab_usage",
            return_value={
                "available": True,
                "balance_cu": 1400.0,
                "usage_rate_per_hr": 0.0,
                "active_assignments": 0,
            },
        ):
            usg = sess.dispatch({"op": "cloud-jobs", "action": "usage"})
        self.assertEqual(
            usg,
            {
                "available": True,
                "balance_cu": 1400.0,
                "usage_rate_per_hr": 0.0,
                "active_assignments": 0,
            },
        )

        # Error from colab_usage returns available=False with path scrubbed
        with patch.object(
            cloud_gpu,
            "colab_usage",
            side_effect=ValueError(r"CLI failed at C:\Us" + r"ers\alice\AppData\Local\colab"),
        ):
            usg_err = sess.dispatch({"op": "cloud-jobs", "action": "usage"})
        self.assertFalse(usg_err["available"])
        self.assertNotIn("alice", usg_err["error"])
        self.assertNotIn(r"C:\Users", usg_err["error"])

        # Preview: valid succeeded studio_render job
        prop = cloud_jobs.propose("fixture", provider="colab", gpu_tier="L4")
        cloud_jobs.approve(
            prop["job_id"], approval_code=prop["approval_code"], approved_by="human-studio"
        )
        out_name = "studio-cloud-20261216-120000-000001Z"
        out_dir = self.data_root / "projects" / "fixture" / "out" / out_name
        out_dir.mkdir(parents=True)
        (out_dir / "hero.png").write_bytes(_synthetic_png(64, 48, 1))
        (out_dir / "detail.png").write_bytes(_synthetic_png(64, 48, 2))
        (out_dir / "checks.json").write_text(
            json.dumps(
                {
                    "device": "OPTIX",
                    "checks": {"backend": True, "gpu_telemetry": True},
                    "metrics": {"first_render": 420.0, "warm_render": 210.0, "used_mib": 1420},
                    "cloud": {
                        "gpu_info": {"gpu": "NVIDIA L4", "vram_mib": 23034, "driver": "550.90.07"},
                        "device": "OPTIX",
                        "size": [640, 400],
                        "samples": 24,
                    },
                }
            ),
            encoding="utf8",
        )
        with cloud_jobs.connect(write=True) as db:
            db.execute(
                "UPDATE cloud_jobs SET status='succeeded', receipt=? WHERE id=?",
                (json.dumps({"output_name": out_name, "device": "OPTIX"}), prop["job_id"]),
            )

        preview = sess.dispatch(
            {"op": "cloud-jobs", "action": "preview", "job_id": prop["job_id"]}
        )
        self.assertEqual(preview["job_id"], prop["job_id"])
        self.assertEqual(preview["project"], "fixture")
        self.assertEqual(preview["output_name"], out_name)
        self.assertTrue(preview["hero_data_url"].startswith("data:image/png;base64,"))
        self.assertTrue(preview["detail_data_url"].startswith("data:image/png;base64,"))
        self.assertEqual(preview["device"], "OPTIX")
        self.assertEqual(preview["gpu_info"]["gpu"], "NVIDIA L4")
        self.assertEqual(preview["checks"], {"backend": True, "gpu_telemetry": True})

        # Preview rejects extra options, non-succeeded jobs, simulation jobs, and unsafe output_name
        with self.assertRaisesRegex(ValueError, "preview options"):
            sess.dispatch(
                {"op": "cloud-jobs", "action": "preview", "job_id": prop["job_id"], "extra": 1}
            )

        pending = cloud_jobs.propose("fixture")
        with self.assertRaisesRegex(ValueError, "succeeded studio render"):
            sess.dispatch({"op": "cloud-jobs", "action": "preview", "job_id": pending["job_id"]})

        src_dir = self.data_root / "projects" / "fixture" / "src"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "structural.toml").write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )
        sim_job = cloud_jobs.propose("fixture", task="simulation", study="structural")
        with cloud_jobs.connect(write=True) as db:
            db.execute(
                "UPDATE cloud_jobs SET status='succeeded', receipt=? WHERE id=?",
                (json.dumps({"output_name": out_name}), sim_job["job_id"]),
            )
        with self.assertRaisesRegex(ValueError, "succeeded studio render"):
            sess.dispatch({"op": "cloud-jobs", "action": "preview", "job_id": sim_job["job_id"]})

        for bad_out in ("../escape", "studio-cloud-bad", ""):
            with cloud_jobs.connect(write=True) as db:
                db.execute(
                    "UPDATE cloud_jobs SET receipt=? WHERE id=?",
                    (json.dumps({"output_name": bad_out}), prop["job_id"]),
                )
            with (
                self.subTest(bad_out=bad_out),
                self.assertRaisesRegex(ValueError, "not available"),
            ):
                sess.dispatch(
                    {"op": "cloud-jobs", "action": "preview", "job_id": prop["job_id"]}
                )
