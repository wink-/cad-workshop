"""Offline unit tests for Google AI Ultra cloud GPU studio and simulation workflows."""

import hashlib
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import cv2
import numpy as np

from tests import fixtures
from workshop import __main__, cloud_gpu, cloud_watchdog, core
from workshop.lab import station, studio
from workshop.review import records


def _png_bytes(width, height, variant):
    img = np.zeros((height, width, 3), dtype=np.uint8)
    xs = np.linspace(0, 255, width, dtype=np.uint8)
    ys = np.linspace(0, 255, height, dtype=np.uint8)
    grid_x, grid_y = np.meshgrid(xs, ys)
    if variant == "first":
        img[:, :, 0] = grid_x
        img[:, :, 1] = grid_y
        img[:, :, 2] = (grid_x // 2 + grid_y // 2)
    else:
        img[:, :, 0] = 255 - grid_x
        img[:, :, 1] = 255 - grid_y
        img[:, :, 2] = 220 - (grid_x // 3)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _blank_png_bytes(width, height):
    img = np.full((height, width, 3), 128, dtype=np.uint8)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _build_result_zip(
    dest_zip: Path,
    *,
    scene: dict,
    expected: dict,
    device: str = "OPTIX",
    size: list[int] | None = None,
    samples: int | None = None,
    log_override: str | None = None,
    telemetry_override: dict | None = None,
    live_sha_override: str | None = None,
    blank_first: bool = False,
    tamper_member: str | None = None,
):
    size = list(station.SIZE) if size is None else size
    samples = station.SAMPLES if samples is None else samples
    live_sha = live_sha_override or records.sha(cloud_gpu.canonical_live_bytes(scene))
    blend_bytes = b"BLENDER-v403-SYNTHETIC-CLOUD-TEST"
    source_sha = records.sha(blend_bytes)

    first_png = (
        _blank_png_bytes(size[0], size[1])
        if blank_first
        else _png_bytes(size[0], size[1], "first")
    )
    warm_png = _png_bytes(size[0], size[1], "warm")

    gpu_info = {"gpu": "NVIDIA L4", "vram_mib": 23034, "driver": "550.90.07"}
    gpu_model = "NVIDIA L4"
    identity = f"{device}_NVIDIA L4_0"

    cycles_log = log_override or (
        "STEP startup\n"
        "STEP open\n"
        "STEP first_render\n"
        f"   | Path tracing on: {gpu_model} ({device}) [{identity}]\n"
        f"   | Rendered {samples} samples in 0.42 seconds\n"
        "STEP edit\n"
        "STEP save\n"
        "STEP warm_render\n"
        f"   | Path tracing on: {gpu_model} ({device}) [{identity}]\n"
        f"   | Rendered {samples} samples in 0.21 seconds\n"
        "STEP disturb\n"
        "STEP invalid_camera\n"
        "STEP restore\n"
        "STEP recovered\n"
        "STEP reopen\n"
        "STEP inspect\n"
        "STEP shutdown\n"
    )

    scene_objects = {}
    for obj_id, spec in expected.items():
        scene_objects[obj_id] = {
            "material": spec["material"],
            "vertices": spec["vertices"],
            "faces": spec["faces"],
            "bounds": list(spec["bounds"]),
        }

    telemetry = (
        telemetry_override
        if telemetry_override is not None
        else {
            "first_render": {
                "source": "nvidia-smi",
                "busy_pct": 88,
                "used_mib": 1420,
                "samples": 4,
            },
            "warm_render": {
                "source": "nvidia-smi",
                "busy_pct": 81,
                "used_mib": 1420,
                "samples": 3,
            },
        }
    )

    receipt = {
        "engine": "blender",
        "version": "5.2.3",
        "status": "complete",
        "ms": {
            "startup": 120.0,
            "open": 80.0,
            "first_render": 420.0,
            "edit": 5.0,
            "save": 35.0,
            "warm_render": 210.0,
            "disturb": 2.0,
            "invalid_camera": 1.0,
            "restore": 40.0,
            "recovered": 1.0,
            "reopen": 45.0,
            "inspect": 15.0,
            "shutdown": 25.0,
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
    process = {
        "exit": 0,
        "wall_s": 1.25,
        "source_sha256": source_sha,
    }

    payloads = {
        "gpu.json": json.dumps(gpu_info).encode("utf8"),
        "source.blend": blend_bytes,
        "first.png": first_png,
        "warm.png": warm_png,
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
    if tamper_member:
        payloads[tamper_member] = payloads[tamper_member] + b"tampered"

    with ZipFile(dest_zip, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest).encode("utf8"))
        for name, data in payloads.items():
            zf.writestr(name, data)


def _build_sim_result_zip(
    dest_zip: Path,
    *,
    design_bytes: bytes,
    study_bytes: bytes,
    study: str = "structural",
    native: bool = False,
    results_data: dict | None = None,
    tamper_member: str | None = None,
    design_sha_override: str | None = None,
    study_sha_override: str | None = None,
    unsafe_member: str | None = None,
):
    results_payload = (
        results_data
        if results_data is not None
        else {
            "engine": "beam",
            "study": study,
            "native": native,
            "metrics": {"max_deflection_mm": 0.042, "max_stress_mpa": 18.5},
            "checks": {"yield": True, "deflection": True},
        }
    )
    payloads = {
        "results.json": json.dumps(results_payload).encode("utf8"),
        "report.md": f"# {study} simulation\n".encode("utf8"),
    }
    manifest = {
        "schema": cloud_gpu.SIM_RESULT_SCHEMA,
        "study": study,
        "native": native,
        "design_sha256": design_sha_override or records.sha(design_bytes),
        "study_sha256": study_sha_override or records.sha(study_bytes),
        "files": {name: records.sha(data) for name, data in payloads.items()},
    }
    if tamper_member:
        payloads[tamper_member] = payloads[tamper_member] + b"tampered"
    with ZipFile(dest_zip, "w") as zf:
        zf.writestr("sim_manifest.json", json.dumps(manifest).encode("utf8"))
        for name, data in payloads.items():
            zf.writestr(name, data)
        if unsafe_member:
            zf.writestr(unsafe_member, b"unsafe")


class CloudGpuTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="cloud-gpu-tpl-")
        cls.addClassCleanup(tmp.cleanup)
        cls._tpl_projects = Path(tmp.name) / "projects"
        cls._plate_tpl = fixtures.copy_built(
            cls._tpl_projects, "part", "fixture", part="plate"
        )

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CAD_DISABLE_DESKTOP_NOTIFY": "1"}))
        tmp = TemporaryDirectory(prefix="cloud-gpu-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data_root = self.root / "data"
        self.projects = self.data_root / "projects"
        self.projects.mkdir(parents=True)
        import shutil

        self.plate = shutil.copytree(self._plate_tpl, self.projects / "fixture")
        self.out_dir = self.root / "out"

    def _run_cli(self, *argv):
        with (
            patch.object(core, "data_root", return_value=self.data_root),
            patch.object(sys, "argv", ["cad", *argv]),
            redirect_stdout(StringIO()) as buf,
        ):
            code = __main__.main()
        return code, json.loads(buf.getvalue())

    def test_status_is_offline_no_wsl_and_no_home_leaks(self):
        fake_cli = self.root / "colab.exe"
        fake_cli.write_text("stub", encoding="utf8")
        with (
            patch("subprocess.Popen", side_effect=AssertionError),
            patch("subprocess.run", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
            patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
        ):
            info = cloud_gpu.status()
        self.assertFalse(info["wsl_required"])
        self.assertTrue(info["tools"]["colab"]["available"])
        self.assertEqual(info["tools"]["colab"]["source"], "env")
        self.assertTrue(info["providers"]["colab"]["ready_for_direct_exec"])
        self.assertIn("L4", info["gpu_tiers"])
        self.assertEqual(info["workload_routing"]["core_brep_cad"]["impact"], "cpu_only")
        self.assertNotIn(str(self.root), json.dumps(info))

    def test_remote_studio_runner_compiles(self):
        self.assertEqual(cloud_gpu.DEFAULT_BLENDER_VERSION, "5.2.3")
        compile(cloud_gpu.REMOTE_STUDIO_RUNNER, "<remote_studio_runner>", "exec")

    def test_stage_studio_colab_and_gcp_batch(self):
        with patch.object(core, "data_root", return_value=self.data_root):
            colab_dest = self.out_dir / "staged-colab"
            colab_res = cloud_gpu.stage_studio(
                "fixture",
                provider="colab",
                gpu_tier="A100",
                device="OPTIX",
                size="1280x800",
                samples=64,
                high_mem=True,
                output=colab_dest,
            )
            self.assertFalse(colab_res["submitted"])
            self.assertTrue(colab_res["high_mem"])
            self.assertEqual(colab_res["size"], [1280, 800])
            self.assertEqual(colab_res["samples"], 64)
            nb = json.loads((colab_dest / "studio_gpu.ipynb").read_text(encoding="utf8"))
            self.assertEqual((nb["nbformat"], nb["nbformat_minor"]), (4, 5))
            for cell in nb["cells"]:
                if cell["cell_type"] == "code":
                    self.assertIsNone(cell["execution_count"])
                    self.assertEqual(cell["outputs"], [])
                    compile(cell["source"], "<studio_gpu_cell>", "exec")
            with ZipFile(colab_dest / "job_bundle.zip") as zf:
                names = set(zf.namelist())
                self.assertEqual(
                    names,
                    {
                        "live.json",
                        "job.json",
                        "live.py",
                        "lab_blender.py",
                        "lab_worker.py",
                        "bundle_manifest.json",
                    },
                )
                manifest = json.loads(zf.read("bundle_manifest.json"))
                self.assertEqual(manifest["schema"], cloud_gpu.BUNDLE_SCHEMA)
                for fname, digest in manifest["files"].items():
                    self.assertEqual(records.sha(zf.read(fname)), digest)

            batch_dest = self.out_dir / "staged-batch"
            batch_res = cloud_gpu.stage_studio(
                "fixture",
                provider="gcp-batch",
                gpu_tier="L4",
                device="CUDA",
                spot=True,
                output=batch_dest,
            )
            self.assertFalse(batch_res["submitted"])
            self.assertTrue(batch_res["spot"])
            batch_spec = json.loads((batch_dest / "batch.json").read_text(encoding="utf8"))
            policy = batch_spec["allocationPolicy"]["instances"][0]["policy"]
            self.assertEqual(policy["machineType"], "g2-standard-4")
            self.assertEqual(policy["provisioningModel"], "SPOT")
            self.assertEqual(
                policy["accelerators"], [{"type": "nvidia-l4", "count": "1"}]
            )
            self.assertTrue(batch_spec["allocationPolicy"]["instances"][0]["installGpuDrivers"])
            self.assertEqual(
                batch_spec["allocationPolicy"]["serviceAccount"]["email"],
                "SERVICE_ACCOUNT_EMAIL",
            )
            self.assertEqual(batch_spec["taskGroups"][0]["taskSpec"]["maxRetryCount"], 0)

    def test_verify_and_publish_studio_default_and_high_res(self):
        with patch.object(core, "data_root", return_value=self.data_root):
            _rec, _spec, scene, expected = studio.prepare_scene(self.plate)
            for label, size, samples in (
                ("default", None, None),
                ("hd", [1280, 800], 64),
            ):
                with self.subTest(label=label):
                    archive = self.root / f"result-{label}.zip"
                    _build_result_zip(
                        archive,
                        scene=scene,
                        expected=expected,
                        device="OPTIX",
                        size=size,
                        samples=samples,
                    )
                    dest = self.out_dir / f"published-{label}"
                    summary = cloud_gpu.verify_and_publish_studio(
                        "fixture",
                        archive,
                        provider="colab",
                        gpu_tier="L4",
                        runtime_stopped=True,
                        output=dest,
                    )
                    self.assertEqual(summary["execution"], "cloud")
                    self.assertTrue(all(summary["checks"].values()))
                    self.assertTrue((dest / "studio.blend").is_file())
                    self.assertTrue((dest / "hero.png").is_file())
                    self.assertTrue((dest / "detail.png").is_file())
                    checks = json.loads((dest / "checks.json").read_text(encoding="utf8"))
                    self.assertEqual(checks["execution"], "cloud")
                    self.assertEqual(checks["cloud"]["gpu_tier"], "L4")
                    self.assertTrue(checks["cloud"]["runtime_stopped"])
            # Sub-second GPU renders may capture busy_pct=0 while still recording used_mib>0 and samples>0
            fast_zip = self.root / "result-fast-gpu.zip"
            _build_result_zip(
                fast_zip,
                scene=scene,
                expected=expected,
                device="OPTIX",
                telemetry_override={
                    "first_render": {"source": "nvidia-smi", "busy_pct": 0, "used_mib": 1420, "samples": 1},
                    "warm_render": {"source": "nvidia-smi", "busy_pct": 0, "used_mib": 1420, "samples": 1},
                },
            )
            fast_dest = self.out_dir / "published-fast-gpu"
            fast_summary = cloud_gpu.verify_and_publish_studio(
                "fixture", fast_zip, provider="colab", gpu_tier="T4", runtime_stopped=True, output=fast_dest
            )
            self.assertTrue(fast_summary["checks"]["gpu_telemetry"])
            self.assertFalse((self.data_root / ".cad" / "render.json").exists())

    def test_verify_and_publish_rejects_tampering_fallback_and_unsafe_paths(self):
        with patch.object(core, "data_root", return_value=self.data_root):
            _rec, _spec, scene, expected = studio.prepare_scene(self.plate)

            # 1. CPU fallback in cycles.log
            fallback_zip = self.root / "fallback.zip"
            _build_result_zip(
                fallback_zip,
                scene=scene,
                expected=expected,
                log_override="STEP first_render\n | Path tracing on: CPU (CPU) [CPU]\n",
            )
            with self.assertRaisesRegex(ValueError, r"\(backend\).*expected=OPTIX/24.*report='CPU \(CPU\) \[CPU\]'"):
                cloud_gpu.verify_and_publish_studio("fixture", fallback_zip)

            # 2. Missing GPU telemetry
            no_telem_zip = self.root / "notelem.zip"
            _build_result_zip(
                no_telem_zip,
                scene=scene,
                expected=expected,
                telemetry_override={
                    "first_render": {"source": "nvidia-smi", "busy_pct": 0, "used_mib": 0, "samples": 0},
                    "warm_render": {"source": "nvidia-smi", "busy_pct": 0, "used_mib": 0, "samples": 0},
                },
            )
            with self.assertRaisesRegex(ValueError, "telemetry"):
                cloud_gpu.verify_and_publish_studio("fixture", no_telem_zip)

            # 3. Mismatched live_sha256
            stale_zip = self.root / "stale.zip"
            _build_result_zip(
                stale_zip,
                scene=scene,
                expected=expected,
                live_sha_override="0" * 64,
            )
            with self.assertRaisesRegex(ValueError, "checked scene digest"):
                cloud_gpu.verify_and_publish_studio("fixture", stale_zip)

            # 4. Tampered archive member
            tampered_zip = self.root / "tampered.zip"
            _build_result_zip(
                tampered_zip,
                scene=scene,
                expected=expected,
                tamper_member="first.png",
            )
            with self.assertRaisesRegex(ValueError, "integrity"):
                cloud_gpu.verify_and_publish_studio("fixture", tampered_zip)

            # 5. Blank image
            blank_zip = self.root / "blank.zip"
            _build_result_zip(blank_zip, scene=scene, expected=expected, blank_first=True)
            with self.assertRaises(ValueError):
                cloud_gpu.verify_and_publish_studio("fixture", blank_zip)

            # 6. Path traversal archive
            evil_zip = self.root / "evil.zip"
            with ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.txt", "bad")
            with self.assertRaisesRegex(ValueError, "Unsafe member"):
                cloud_gpu.verify_and_publish_studio("fixture", evil_zip)

            # 7. Concurrent design edit during verification
            valid_zip = self.root / "valid.zip"
            _build_result_zip(valid_zip, scene=scene, expected=expected)
            design_path = self.plate / "design.toml"
            orig_read = records.read

            def mutate_on_second_call(folder, revision=None):
                res = orig_read(folder, revision)
                design_path.write_bytes(design_path.read_bytes() + b"\n# concurrent edit")
                return res

            with (
                patch.object(records, "read", side_effect=mutate_on_second_call),
                self.assertRaisesRegex(ValueError, "Design.*changed"),
            ):
                cloud_gpu.verify_and_publish_studio("fixture", valid_zip)

    def test_execute_colab_studio_lifecycle_and_guaranteed_stop(self):
        with patch.object(core, "data_root", return_value=self.data_root):
            _rec, _spec, scene, expected = studio.prepare_scene(self.plate)
            fake_cli = self.root / "colab.exe"
            fake_cli.write_text("stub", encoding="utf8")

            calls = []

            def fake_run(cmd, **_kwargs):
                calls.append(cmd)
                sub = cmd[2]
                if sub == "download":
                    _build_result_zip(
                        Path(cmd[-1]),
                        scene=scene,
                        expected=expected,
                        device="OPTIX",
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

            with (
                patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
                patch("subprocess.run", side_effect=fake_run),
            ):
                summary = cloud_gpu.execute_colab_studio(
                    "fixture",
                    gpu_tier="L4",
                    device="OPTIX",
                    output=self.out_dir / "colab-live",
                )
            self.assertEqual([c[2] for c in calls], ["new", "upload", "exec", "download", "stop"])
            self.assertTrue(summary["runtime_stopped"])
            self.assertEqual(summary["provider"], "colab")
            self.assertTrue((self.out_dir / "colab-live" / "hero.png").is_file())

            # Guaranteed stop even when exec times out
            calls.clear()

            def fail_on_exec(cmd, **_kwargs):
                calls.append(cmd)
                if cmd[2] == "exec":
                    raise subprocess.TimeoutExpired(cmd, 900)
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with (
                patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
                patch("subprocess.run", side_effect=fail_on_exec),
                self.assertRaises(subprocess.TimeoutExpired),
            ):
                cloud_gpu.execute_colab_studio("fixture", gpu_tier="T4")
            self.assertEqual([c[2] for c in calls], ["new", "upload", "exec", "stop"])

            # Clear error when CLI is missing
            with (
                patch.dict(os.environ, {}, clear=False),
                patch.object(cloud_gpu, "locate_tool", return_value=(None, None)),
                self.assertRaisesRegex(ValueError, "uv tool install google-colab-cli"),
            ):
                cloud_gpu.execute_colab_studio("fixture")

    def test_stage_simulation_cpu_primary_and_missing_study_error(self):
        with patch.object(core, "data_root", return_value=self.data_root):
            with self.assertRaisesRegex(ValueError, "--init"):
                cloud_gpu.stage_simulation(
                    "fixture",
                    study="structural",
                    provider="gcp-batch",
                    output=self.out_dir / "missing-sim",
                )
            src_dir = self.plate / "src"
            src_dir.mkdir(exist_ok=True)
            (src_dir / "structural.toml").write_bytes(
                (core.ROOT / "examples/simulation/structural.toml").read_bytes()
            )
            dest = self.out_dir / "sim-batch"
            res = cloud_gpu.stage_simulation(
                "fixture",
                study="structural",
                provider="gcp-batch",
                compute="CPU",
                native=True,
                output=dest,
            )
            self.assertFalse(res["submitted"])
            self.assertEqual(res["solver_compute_class"], "cpu_primary")
            self.assertTrue((dest / "sim_bundle.zip").is_file())
            self.assertTrue((dest / "batch.json").is_file())

    def test_cli_dispatch_cloud_status_lab_and_jobs(self):
        with patch.dict(os.environ, {}, clear=False):
            code, st1 = self._run_cli("lab", "cloud-status", "--json")
            self.assertEqual(code, 0)
            code, st2 = self._run_cli("jobs", "cloud-gpu", "status", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(st1["wsl_required"], False)
            self.assertEqual(st1, st2)

        staged = self.out_dir / "cli-stage"
        code, res = self._run_cli(
            "lab",
            "studio",
            "fixture",
            "--cloud",
            "colab",
            "--gpu",
            "L4",
            "--stage-only",
            "--output",
            str(staged),
            "--json",
        )
        self.assertEqual(code, 0)
        self.assertFalse(res["submitted"])
        self.assertTrue((staged / "studio_gpu.ipynb").is_file())

        _rec, _spec, scene, expected = studio.prepare_scene(self.plate)
        result_zip = self.root / "cli-import.zip"
        _build_result_zip(result_zip, scene=scene, expected=expected, device="CUDA")
        imported = self.out_dir / "cli-imported"
        code, imp_res = self._run_cli(
            "lab",
            "studio",
            "fixture",
            "--import-cloud",
            str(result_zip),
            "--output",
            str(imported),
            "--json",
        )
        self.assertEqual(code, 0)
        self.assertEqual(imp_res["device"], "CUDA")
        self.assertTrue((imported / "hero.png").is_file())

        src_dir = self.plate / "src"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "structural.toml").write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )
        sim_dest = self.out_dir / "cli-sim"
        code, sim_res = self._run_cli(
            "jobs",
            "cloud-gpu",
            "sim",
            "fixture",
            "--study",
            "structural",
            "--provider",
            "colab",
            "--output",
            str(sim_dest),
            "--json",
        )
        self.assertEqual(code, 0)
        self.assertFalse(sim_res["submitted"])
        self.assertTrue((sim_dest / "sim_cloud.ipynb").is_file())

    def test_run_colab_retry_lock_config_passthrough_and_path_scrubbing(self):
        cfg_path = str(self.root / "custom-colab-config.json")
        fake_cli = self.root / "colab.exe"
        seen_cmds = []

        def fake_run_retry(cmd, **_kwargs):
            seen_cmds.append(list(cmd))
            if len(seen_cmds) == 1:
                return subprocess.CompletedProcess(
                    cmd,
                    1,
                    stdout="",
                    stderr=r"[WinError 5] Access is denied: 'C:\Us" + r"ers\alice\AppData\Local\colab\sessions.json.lock'",
                )
            if len(seen_cmds) == 2:
                return subprocess.CompletedProcess(
                    cmd,
                    1,
                    stdout="",
                    stderr="Failed to lock database: sessions.json.lock busy",
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with (
            patch.dict(os.environ, {"CAD_COLAB_CONFIG": cfg_path}),
            patch("subprocess.run", side_effect=fake_run_retry),
            patch("time.sleep") as mock_sleep,
        ):
            proc = cloud_gpu._run_colab(fake_cli, "oauth2", ["new", "-s", "s1"], retries=3)

        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(seen_cmds), 3)
        self.assertEqual(
            seen_cmds[0],
            [str(fake_cli), "--auth=oauth2", "--config", cfg_path, "new", "-s", "s1"],
        )
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [0.4, 0.8])

        # Exhausting lock retries raises ValueError and scrubs local Windows & POSIX user paths
        exhaust_cmds = []

        def always_locked(cmd, **_kwargs):
            exhaust_cmds.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr=(
                    r"PermissionError: [WinError 5] C:\Us"
                    + r"ers\alice\AppData\Local\sessions.json.lock "
                    + "and /Us"
                    + "ers/alice/private/token.json and /ho"
                    + "me/bob/.config/colab"
                ),
            )

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("subprocess.run", side_effect=always_locked),
            patch("time.sleep") as mock_sleep_exhaust,
            self.assertRaises(ValueError) as ctx,
        ):
            os.environ.pop("CAD_COLAB_CONFIG", None)
            cloud_gpu._run_colab(fake_cli, "oauth2", ["exec", "-s", "s1"], retries=2)

        self.assertEqual(len(exhaust_cmds), 3)
        self.assertEqual(
            [c.args[0] for c in mock_sleep_exhaust.call_args_list], [0.4, 0.8]
        )
        msg = str(ctx.exception)
        self.assertNotIn("alice", msg)
        self.assertNotIn("bob", msg)
        self.assertNotIn(r"C:\Users", msg)
        self.assertNotIn("/Us" + "ers/alice", msg)
        self.assertNotIn("/ho" + "me/bob", msg)
        self.assertIn("<path>", msg)

    def test_prune_failed_archives_keeps_five_newest_zips(self):
        failed_dir = self.data_root / ".cad" / "cloud_failed"
        failed_dir.mkdir(parents=True)
        for idx in range(8):
            zp = failed_dir / f"cad-studio-0{idx}.zip"
            zp.write_bytes(b"zip")
            mtime = 1_700_000_000 + idx * 10
            os.utime(zp, (mtime, mtime))
        keep_note = failed_dir / "notes.txt"
        keep_note.write_text("keep", encoding="utf8")

        cloud_gpu._prune_failed_archives(failed_dir, keep=5)
        remaining = sorted(p.name for p in failed_dir.glob("*.zip"))
        self.assertEqual(
            remaining,
            [
                "cad-studio-03.zip",
                "cad-studio-04.zip",
                "cad-studio-05.zip",
                "cad-studio-06.zip",
                "cad-studio-07.zip",
            ],
        )
        self.assertTrue(keep_note.is_file())

        # _save_failed_archive copies a new zip and keeps total <= 5
        newest_src = self.root / "bad-result.zip"
        newest_src.write_bytes(b"bad-zip")
        with patch.object(core, "data_root", return_value=self.data_root):
            cloud_gpu._save_failed_archive(newest_src, "cad-studio-newest")
        after_save = sorted(p.name for p in failed_dir.glob("*.zip"))
        self.assertEqual(len(after_save), 5)
        self.assertIn("cad-studio-newest.zip", after_save)
        self.assertNotIn("cad-studio-03.zip", after_save)

    def test_colab_usage_parsing_and_status_makes_no_subprocess_or_socket_calls(self):
        fake_cli = self.root / "colab.exe"
        fake_cli.write_text("stub", encoding="utf8")
        usage_stdout = (
            "Colab account usage\n"
            "Current balance: 1400.00 compute units\n"
            "Usage rate: 0.00/hr\n"
            "Active assignments: 0\n"
        )

        # status() must remain 100% offline with zero subprocess or socket calls
        with (
            patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
            patch("subprocess.Popen", side_effect=AssertionError("status must not Popen")),
            patch("subprocess.run", side_effect=AssertionError("status must not run")),
            patch("socket.socket", side_effect=AssertionError("status must not socket")),
        ):
            st = cloud_gpu.status()
        self.assertTrue(st["tools"]["colab"]["available"])

        seen = []

        def fake_usage_run(cmd, **_kwargs):
            seen.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout=usage_stdout, stderr="")

        with (
            patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
            patch("subprocess.run", side_effect=fake_usage_run),
        ):
            usage = cloud_gpu.colab_usage(auth="oauth2")
            rc, cli_usage = self._run_cli("jobs", "cloud-gpu", "usage", "--json")

        self.assertEqual(
            usage,
            {
                "available": True,
                "balance_cu": 1400.0,
                "usage_rate_per_hr": 0.0,
                "active_assignments": 0,
            },
        )
        self.assertEqual(rc, 0)
        self.assertEqual(cli_usage, usage)
        self.assertEqual(seen[0][-1], "usage")

    def test_remote_sim_runner_compiles_and_verify_and_publish_simulation(self):
        compile(cloud_gpu.REMOTE_SIM_RUNNER, "<remote_sim_runner>", "exec")

        src_dir = self.plate / "src"
        src_dir.mkdir(exist_ok=True)
        study_path = src_dir / "structural.toml"
        study_path.write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )
        design_bytes = (self.plate / "design.toml").read_bytes()
        study_bytes = study_path.read_bytes()

        with patch.object(core, "data_root", return_value=self.data_root):
            valid_zip = self.root / "sim-valid.zip"
            _build_sim_result_zip(
                valid_zip,
                design_bytes=design_bytes,
                study_bytes=study_bytes,
                study="structural",
                native=False,
            )
            dest = self.out_dir / "sim-published"
            summary = cloud_gpu.verify_and_publish_simulation(
                "fixture",
                valid_zip,
                study="structural",
                provider="colab",
                compute="CPU",
                runtime_stopped=True,
                output=dest,
            )
            self.assertEqual(summary["execution"], "cloud")
            self.assertEqual(summary["study"], "structural")
            self.assertEqual(summary["solver_compute_class"], "cpu_primary")
            self.assertTrue(summary["runtime_stopped"])
            self.assertTrue((dest / "results.json").is_file())
            self.assertTrue((dest / "cloud_meta.json").is_file())
            meta = json.loads((dest / "cloud_meta.json").read_text(encoding="utf8"))
            self.assertEqual(meta["schema"], cloud_gpu.SIM_RESULT_SCHEMA)
            self.assertEqual(meta["design_sha256"], records.sha(design_bytes))
            self.assertEqual(meta["study_sha256"], records.sha(study_bytes))

            # CLI import-sim publishes cleanly
            cli_out = self.out_dir / "sim-cli-import"
            rc, cli_res = self._run_cli(
                "jobs",
                "cloud-gpu",
                "import-sim",
                "fixture",
                "--study",
                "structural",
                "--archive",
                str(valid_zip),
                "--provider",
                "gcp-batch",
                "--compute",
                "CPU",
                "--output",
                str(cli_out),
                "--json",
            )
            self.assertEqual(rc, 0)
            self.assertEqual(cli_res["provider"], "gcp-batch")
            self.assertTrue((cli_out / "cloud_meta.json").is_file())

            # 1. Tampered digest
            tampered_zip = self.root / "sim-tampered.zip"
            _build_sim_result_zip(
                tampered_zip,
                design_bytes=design_bytes,
                study_bytes=study_bytes,
                tamper_member="results.json",
            )
            with self.assertRaisesRegex(ValueError, "integrity check failed"):
                cloud_gpu.verify_and_publish_simulation(
                    "fixture", tampered_zip, study="structural"
                )

            # 2. Stale design_sha256
            stale_design_zip = self.root / "sim-stale-design.zip"
            _build_sim_result_zip(
                stale_design_zip,
                design_bytes=design_bytes,
                study_bytes=study_bytes,
                design_sha_override="0" * 64,
            )
            with self.assertRaisesRegex(ValueError, "design.toml"):
                cloud_gpu.verify_and_publish_simulation(
                    "fixture", stale_design_zip, study="structural"
                )

            # 3. Stale study_sha256
            stale_study_zip = self.root / "sim-stale-study.zip"
            _build_sim_result_zip(
                stale_study_zip,
                design_bytes=design_bytes,
                study_bytes=study_bytes,
                study_sha_override="1" * 64,
            )
            with self.assertRaisesRegex(ValueError, r"src/structural\.toml"):
                cloud_gpu.verify_and_publish_simulation(
                    "fixture", stale_study_zip, study="structural"
                )

            # 4. Path traversal
            traversal_zip = self.root / "sim-traversal.zip"
            _build_sim_result_zip(
                traversal_zip,
                design_bytes=design_bytes,
                study_bytes=study_bytes,
                unsafe_member="../escape.txt",
            )
            with self.assertRaisesRegex(ValueError, "Unsafe member"):
                cloud_gpu.verify_and_publish_simulation(
                    "fixture", traversal_zip, study="structural"
                )

            # 5. Oversize archive
            with (
                patch.object(cloud_gpu, "MAX_ARCHIVE_BYTES", 10),
                self.assertRaisesRegex(ValueError, "exceeds size bounds"),
            ):
                cloud_gpu.verify_and_publish_simulation(
                    "fixture", valid_zip, study="structural"
                )

    def test_execute_colab_simulation_monitored_lifecycle_and_guaranteed_stop(self):
        src_dir = self.plate / "src"
        src_dir.mkdir(exist_ok=True)
        study_path = src_dir / "structural.toml"
        study_path.write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )
        design_bytes = (self.plate / "design.toml").read_bytes()
        study_bytes = study_path.read_bytes()

        fake_cli = self.root / "colab.exe"
        fake_cli.write_text("stub", encoding="utf8")
        events = []

        def fake_run_colab(_exe, _auth, args, timeout=60):
            events.append(args[0])
            if args[0] == "download":
                _build_sim_result_zip(
                    Path(args[-1]),
                    design_bytes=design_bytes,
                    study_bytes=study_bytes,
                    study="structural",
                    native=False,
                )
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")

        def fake_monitored(cmd, **kwargs):
            self.assertEqual(cmd[0], str(fake_cli))
            self.assertIn("exec", cmd)
            events.append("exec")
            if kwargs.get("on_heartbeat"):
                kwargs["on_heartbeat"]("simulate", {"stage": "simulate"})
            return {
                "status": "succeeded",
                "returncode": 0,
                "elapsed_s": 1.2,
                "last_stage": "complete",
                "stdout_tail": "",
            }

        with (
            patch.object(core, "data_root", return_value=self.data_root),
            patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_run_colab),
            patch.object(
                cloud_watchdog, "run_monitored_command", side_effect=fake_monitored
            ),
        ):
            dest = self.out_dir / "sim-monitored"
            summary = cloud_gpu.execute_colab_simulation_monitored(
                "fixture",
                study="structural",
                compute="CPU",
                output=dest,
            )

        self.assertEqual(events, ["new", "upload", "exec", "download", "stop"])
        self.assertTrue(summary["runtime_stopped"])
        self.assertEqual(summary["provider"], "colab")
        self.assertTrue((dest / "cloud_meta.json").is_file())
        self.assertTrue((dest / "results.json").is_file())

        # Guaranteed stop even when monitored exec times out
        events.clear()

        def fail_monitored(cmd, **_kwargs):
            events.append("exec")
            return {
                "status": "timed_out",
                "returncode": -1,
                "elapsed_s": 900.0,
                "last_stage": "simulate",
                "stdout_tail": "",
            }

        with (
            patch.object(core, "data_root", return_value=self.data_root),
            patch.dict(os.environ, {"CAD_COLAB_CLI": str(fake_cli)}),
            patch.object(cloud_gpu, "_run_colab", side_effect=fake_run_colab),
            patch.object(
                cloud_watchdog, "run_monitored_command", side_effect=fail_monitored
            ),
            self.assertRaises(TimeoutError),
        ):
            cloud_gpu.execute_colab_simulation_monitored(
                "fixture", study="structural", compute="CPU"
            )
        self.assertEqual(events, ["new", "upload", "exec", "stop"])

    def test_submit_gcp_batch_studio_and_simulation(self):
        fake_gcloud = self.root / "gcloud.exe"
        fake_gcloud.write_text("stub", encoding="utf8")
        src_dir = self.plate / "src"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "structural.toml").write_bytes(
            (core.ROOT / "examples/simulation/structural.toml").read_bytes()
        )

        recorded_cmds = []

        def fake_gcloud_run(cmd, **_kwargs):
            recorded_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        sa_email = "batch-runner" + "@cad-batch-proj.iam.gserviceaccount.com"
        with (
            patch.object(core, "data_root", return_value=self.data_root),
            patch.dict(os.environ, {"CAD_GCLOUD_CLI": str(fake_gcloud)}),
            patch("subprocess.run", side_effect=fake_gcloud_run),
        ):
            studio_res = cloud_gpu.submit_gcp_batch(
                "fixture",
                gcp_project="cad-batch-proj",
                region="us-central1",
                bucket="gs://cad-private-bucket",
                service_account=sa_email,
                task="studio_render",
                gpu_tier="L4",
                device="OPTIX",
            )
            sim_res = cloud_gpu.submit_gcp_batch(
                "fixture",
                gcp_project="cad-batch-proj",
                region="us-central1",
                bucket="cad-private-bucket",
                service_account=sa_email,
                task="simulation",
                study="structural",
                compute="CPU",
            )

        self.assertTrue(studio_res["submitted"])
        self.assertEqual(studio_res["provider"], "gcp-batch")
        self.assertTrue(studio_res["batch_job_id"].startswith("cad-studio-"))
        self.assertEqual(
            studio_res["gcs_output_uri"],
            f"gs://cad-private-bucket/cad-workshop/{studio_res['batch_job_id']}/cad_result.zip",
        )
        self.assertTrue(sim_res["submitted"])
        self.assertTrue(sim_res["batch_job_id"].startswith("cad-sim-"))
        self.assertEqual(
            sim_res["gcs_output_uri"],
            f"gs://cad-private-bucket/cad-workshop/{sim_res['batch_job_id']}/cad_sim_result.zip",
        )
        self.assertEqual(len(recorded_cmds), 4)
        self.assertEqual(recorded_cmds[0][1:3], ["storage", "cp"])
        self.assertEqual(recorded_cmds[1][1:4], ["batch", "jobs", "submit"])
        self.assertEqual(recorded_cmds[2][1:3], ["storage", "cp"])
        self.assertEqual(recorded_cmds[3][1:4], ["batch", "jobs", "submit"])
