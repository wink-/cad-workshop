"""Station state is local. Measurements guide decisions and never authorize a GPU."""

import json
import os
import sqlite3
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import capabilities as cap, intent, machine, resources, simulation
from workshop.__main__ import main
from workshop.capabilities import history, station, store
from workshop.lab import devices, hardware, inventory, studio


def doctor():
    return {
        "ok": True,
        "freecad": "26.3.0",
        "checks": [
            {"check": k, "status": "ok", "detail": "private directory"}
            for k in ("python", "environment", "dependency lock", "CAD round trip")
        ],
    }


class StoreTests(TestCase):
    def setUp(self):
        work = self.enterContext(TemporaryDirectory(prefix="machine test # "))
        self.root = Path(work)
        self.enterContext(
            patch.object(machine, "SETTINGS", self.root / ".cad/machine.json")
        )
        self.enterContext(patch.object(os, "environ", os.environ.copy()))
        self.exe = self.root / "private blender"
        self.exe.write_bytes(b"synthetic")
        self.paths = {
            "blender": str(self.exe),
            "freecad": str(self.exe),
            "ollama": None,
            "prusaslicer": None,
        }
        self.enterContext(patch.object(station, "programs", return_value=self.paths))
        self.enterContext(patch.object(devices, "executable", return_value=self.exe))
        self.enterContext(
            patch.object(station, "local_models", return_value={"manifests": None})
        )
        self.enterContext(patch.object(resources, "features", return_value={}))
        self.info = {
            "os": "Windows",
            "cpu": {"model": "Private CPU", "physical_cores": 8},
            "ram": {"total_mib": 16000, "available_mib": 1234},
            "gpus": [{"driver": "1", "model": "Private card", "vram_mib": 8192}],
            "vulkan": {"devices": []},
        }
        self.enterContext(patch.object(inventory, "discover", return_value=self.info))
        self.live = {
            "cpu_percent": 25,
            "ram_available_mib": 8000,
            "ram_used_percent": 50,
            "disk_free_mib": 60000,
            "temp_free_mib": 3000,
            "gpu_free_mib": 5000,
            "gpu_used_percent": 12,
        }
        self.enterContext(patch.object(resources, "sample", return_value=self.live))
        self.signature = hardware.fingerprint(self.info, self.exe)
        self.saved = {
            "mode": "auto",
            "fingerprint": self.signature,
            "version": "5.1.0",
            "verified_at": "2026-01-01T00:00:00+00:00",
            "engines": ["CYCLES", "BLENDER_EEVEE", "private"],
            "devices": {"HIP": ["Private card"], "CUDA": ["Untested"]},
            "tests": {
                "CPU": {"ok": True, "preview_ms": 50, "iteration_ms": 40},
                "HIP": {"ok": True, "preview_ms": 18, "iteration_ms": 9},
            },
            "vulkan_test": {"ok": True, "backend": "VULKAN"},
        }

    def save(self):
        machine.write_local(machine.render_settings(), self.saved)

    def invoke(self, *args):
        output = StringIO()
        with (
            patch.object(sys, "argv", ["cad", *args]),
            redirect_stdout(output),
            redirect_stderr(StringIO()),
        ):
            code = main()
        self.assertFalse(code)
        return json.loads(output.getvalue())

    def test_missing_store_and_read_only_queries(self):
        self.assertEqual(cap.read("capabilities")["store"], "missing")
        self.assertEqual(cap.read("benchmarks")["items"], [])
        self.assertIsNone(cap.read("recommend", task="render")["renderer"])
        self.assertFalse(store.path().parent.exists())
        self.save()
        self.assertEqual(cap.read("recommend", task="render")["renderer"], "HIP")
        self.assertFalse(store.path().exists())
        cap.refresh(doctor())
        before = store.path().read_bytes()
        for action in cap.ACTIONS:
            data = cap.read(
                action, **({"task": "render"} if action == "recommend" else {})
            )
            self.assertNotIn(str(self.root), str(data))
        self.assertEqual(store.path().read_bytes(), before)
        self.assertNotIn(b"private directory", before)
        self.assertNotIn(b"private blender", before)
        self.assertNotIn(b"available_mib", before)

    def test_cli_refresh_inventory_and_report(self):
        self.save()
        with patch("workshop.core.doctor", return_value=doctor()):
            state = self.invoke("machine", "refresh", "--json")
        self.assertTrue(state["runtime"] and state["reference"])
        self.assertEqual(state["verified"], ["CPU", "HIP"])
        self.assertIn("CUDA", state["enumerated"])
        facts = self.invoke("machine", "inventory")
        self.assertEqual(facts["software"]["freecad"]["version"], "26.3.0")
        self.assertEqual(self.invoke("machine", "capabilities"), state)
        self.assertEqual(self.invoke("machine", "resources"), self.live)
        self.assertEqual(len(self.invoke("machine", "benchmarks")["items"]), 2)
        self.assertEqual(
            self.invoke("machine", "recommend", "build", "--ram-mib", "2000")[
                "max_jobs"
            ],
            3,
        )
        self.assertTrue(self.invoke("machine", "limitations")["items"])
        report = self.invoke("machine", "report", "--save", "--json")
        (path,) = (machine.SETTINGS.parent / "reports").glob("*.json")
        self.assertEqual(report, json.loads(path.read_text()))
        self.assertEqual(report["cycles_verified"], ["CPU", "HIP"])
        for private in (
            "Private",
            "private",
            "fingerprint",
            "2026-",
            "driver",
            "RAM",
            "MiB",
            "8192",
            "version",
        ):
            self.assertNotIn(private, str(report))

    def test_lost_history_requires_review_even_with_independent_gpu_proof(self):
        self.save()
        store.path().write_bytes(b"invalid")
        self.assertEqual(cap.read("recommend", task="render")["status"], "check")
        self.assertEqual(cap.read("capabilities")["verified"], ["CPU", "HIP"])

    def test_live_changes_and_requalification(self):
        self.save()
        cap.refresh(doctor())
        self.info["ram"]["available_mib"] = 567
        self.assertEqual(cap.refresh()["store"], "current")
        self.assertEqual(len(cap.read("benchmarks")["items"]), 2)
        self.info["gpus"][0]["driver"] = "2"
        state = cap.read("capabilities")
        self.assertEqual(state["store"], "stale")
        self.assertFalse(state["current"] or state["reference"])
        self.assertEqual(state["verified"], [])
        self.assertFalse(any(row["current"] for row in cap.read("benchmarks")["items"]))
        self.assertIsNone(cap.read("recommend", task="preview")["renderer"])
        self.invoke("machine", "inventory")
        self.assertEqual(cap.read("capabilities")["store"], "current")
        self.info["gpus"][0]["driver"] = "1"
        cap.refresh(doctor())
        self.paths["ollama"] = str(self.exe)
        self.assertFalse(cap.read("capabilities")["runtime"])
        self.assertTrue(cap.read("capabilities")["current"])
        self.exe.write_bytes(b"different executable")
        self.assertFalse(cap.read("capabilities")["current"])

    def test_preference_and_unverified_gpu(self):
        self.save()
        self.assertEqual(
            cap.read("recommend", task="preview")["renderer"], "EEVEE Vulkan"
        )
        hardware.preference("CPU")
        for task in ("render", "preview"):
            self.assertEqual(cap.read("recommend", task=task)["renderer"], "CPU")
        self.saved["tests"]["HIP"]["ok"] = False
        self.saved["vulkan_test"] = {"ok": False}
        self.save()
        cap.refresh()
        state = cap.read("capabilities")
        self.assertEqual(state["verified"], ["CPU"])
        self.assertEqual(state["failed"], ["HIP"])
        self.assertTrue(state["vulkan_failed"])
        self.assertEqual(cap.read("recommend", task="preview")["renderer"], "CPU")
        self.assertEqual(sum(r["ok"] for r in cap.read("benchmarks")["items"]), 1)
        self.saved["tests"]["HIP"]["ok"] = True
        self.saved["tests"]["CPU"]["ok"] = False
        self.save()
        self.assertEqual(cap.read("capabilities")["verified"], [])
        self.assertIsNone(cap.read("recommend", task="render")["renderer"])

    def test_rollback_and_unavailable_store(self):
        with self.assertRaises(ValueError), store.connect(write=True) as db:
            store.event(db, "station", "render", "CPU", False)
            raise ValueError("interrupted")
        with store.connect(write=True) as db:
            self.assertEqual(store.latest(db, "station", "render"), {})
            db.execute("PRAGMA user_version=99")
        preserved = store.path().read_bytes()
        self.assertEqual(cap.read("capabilities")["store"], "unavailable")
        with self.assertRaises(ValueError):
            cap.refresh()
        self.assertEqual(store.path().read_bytes(), preserved)
        store.path().write_bytes(b"unknown local file")
        self.assertEqual(cap.read("capabilities")["store"], "unavailable")
        with self.assertRaises(ValueError):
            cap.refresh()
        self.assertEqual(store.path().read_bytes(), b"unknown local file")

    def test_refuses_hardlinked_store_and_sidecar(self):
        cap.refresh()
        before = store.path().read_bytes()
        extra = self.root / "unrelated"
        extra.hardlink_to(store.path())
        with self.assertRaises(ValueError):
            cap.refresh()
        self.assertEqual(cap.read("capabilities")["store"], "unavailable")
        extra.unlink()
        sidecar = store.path().with_name(store.path().name + "-journal")
        sidecar.hardlink_to(self.exe)
        with self.assertRaises(ValueError):
            cap.refresh()
        self.assertEqual(store.path().read_bytes(), before)
        self.assertEqual(self.exe.read_bytes(), b"synthetic")

    def test_database_never_selects_gpu_or_echoes_arbitrary_strings(self):
        self.save()
        cap.refresh()
        machine.write_local(machine.render_settings(), {"mode": "auto"})
        with store.connect(write=True) as db:
            db.execute("UPDATE trials SET backend = 'private location'")
        view = cap.overview()
        self.assertEqual(view["capabilities"]["store"], "unavailable")
        self.assertNotIn("private location", str(view))
        self.assertIsNone(view["recommend"]["renderer"])
        with redirect_stderr(StringIO()):
            cap.automatic(
                lambda: (_ for _ in ()).throw(sqlite3.OperationalError("private"))
            )

    def test_resources_bound_parallelism_and_never_execute(self):
        self.save()
        cap.refresh(doctor())
        for name in cap.TASKS:
            result = cap.read("recommend", task=name)
            self.assertEqual(result["max_jobs"], 1)
            self.assertEqual(result["task"], name)
        for key in ("ram_mib", "vram_mib", "disk_mib"):
            for bad in (True, -1, 0, 1.2, "8", 2**31):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    cap.read("recommend", task="build", **{key: bad})
        with self.assertRaises(ValueError):
            cap.read("recommend", task="baku")
        with self.assertRaises(ValueError):
            cap.read("refresh")
        build = cap.read("recommend", task="build", ram_mib=500, disk_mib=1000)
        self.assertEqual(build["max_jobs"], 2)
        for key in ("ram_mib", "vram_mib", "disk_mib"):
            plan = cap.read("recommend", task="render", **{key: 9000})
            self.assertEqual((plan["status"], plan["max_jobs"]), ("wait", 0))
            self.assertEqual(plan["renderer"], "HIP")
            self.assertEqual(hardware.settings()["mode"], "auto")
        self.live["gpu_free_mib"] = None
        self.assertEqual(cap.read("recommend", task="render")["status"], "check")
        self.live["cpu_percent"] = 100
        self.assertEqual(cap.read("recommend", task="build")["status"], "wait")

    def test_operation_failure_and_recovery_without_project_data(self):
        self.save()
        with (
            patch.object(studio, "_trial", side_effect=ValueError("private file")),
            self.assertRaises(ValueError),
        ):
            studio.render_checked(self.root, {}, None)
        self.assertEqual(cap.read("capabilities")["render_failures"], ["HIP"])
        self.assertEqual(cap.read("recommend", task="render")["status"], "check")
        with patch.object(studio, "_trial", return_value={"device": "HIP"}):
            studio.render_checked(self.root, {}, None)
        self.assertEqual(cap.read("capabilities")["render_failures"], [])
        self.assertNotIn(b"private file", store.path().read_bytes())
        with (
            patch.object(simulation, "example", side_effect=ValueError("private")),
            self.assertRaises(ValueError),
        ):
            self.invoke(
                "example", "simulation", "--study", "thermal", "--native", "--json"
            )
        self.assertIn("thermal/native", cap.read("capabilities")["failed_studies"])
        with patch.object(
            simulation, "example", return_value={"studies": [{"study": "thermal"}]}
        ):
            self.invoke(
                "example", "simulation", "--study", "thermal", "--native", "--json"
            )
        self.assertIn("thermal/native", cap.read("capabilities")["tested_studies"])
        self.assertNotIn("thermal/native", cap.read("capabilities")["failed_studies"])

    def test_replay_binding_summaries_and_deduplication(self):
        self.save()
        evidence = self.root / "synthetic"
        evidence.mkdir()
        report = {
            "device": "HIP",
            "created": self.saved["verified_at"],
            "inventory": self.info,
            "blender_sha256": devices.binary_digest(self.exe),
            "drivers": devices.driver_digests(),
        }
        result = {
            "device": "HIP",
            "status": "passed",
            "passed_pairs": 8,
            "requested_pairs": 8,
            "manifest_sha256": intent.digest(report),
            "summary": {
                "iteration": {"CPU": 100, "HIP": 40, "paired_change_pct": -60},
                "preview": {"HIP": 50},
            },
            "pairs": [
                {"ok": True, "HIP": {"metrics": {"rss_mib": 800, "used_mib": 2500}}}
            ],
        }
        (evidence / "campaign.json").write_text(json.dumps(report))
        with patch.object(devices, "assess", return_value=result) as replay:
            for _ in range(2):
                row = self.invoke("machine", "record", str(evidence), "--json")
            self.assertEqual(replay.call_count, 2)
        self.assertEqual(row["peak_vram_mib"], 2500)
        self.assertEqual(len(cap.read("benchmarks")["items"]), 1)
        self.live["gpu_free_mib"] = 2400
        plan = cap.read("recommend", task="render")
        self.assertEqual(plan["status"], "wait")
        self.assertIn("60.00% less time", str(plan["reasons"]))
        self.assertNotIn("Start with one job", str(plan["next_steps"]))
        with patch.object(devices, "driver_digests", return_value={}):
            self.assertFalse(cap.read("benchmarks")["items"][0]["current"])
            with self.assertRaises(ValueError):
                history.campaign(evidence, result)
        self.exe.write_bytes(b"upgraded")
        with self.assertRaises(ValueError):
            history.campaign(evidence, result)
        with self.assertRaises(ValueError):
            history.campaign(evidence, result | {"manifest_sha256": "forged"})
