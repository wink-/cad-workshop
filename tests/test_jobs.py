"""Plan and recover queues with real transactions, disposable workspaces and stub workers."""

import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, intent, machine
from workshop.jobs import operations, planning, queue, runner, worker
from workshop.review import server


def spec(task="build", project="plate", **options):
    return (
        dict(
            task=task,
            project=project,
            study=None,
            native=False,
            cpu=False,
            ram_mib=2000,
            disk_mib=100,
            vram_mib=None,
        )
        | options
    )


def observe():
    return {
        "inventory": {
            "cpu": {"physical_cores": 8},
            "software": {"blender": {"installed": True}},
        },
        "capabilities": {
            "reference": True,
            "runtime": True,
            "selected": "HIP",
            "mode": "auto",
            "store": "current",
            "verified": ["CPU", "HIP"],
            "render_failures": [],
            "tested_studies": ["structural/core"],
        },
        "benchmarks": {"items": []},
    }, {
        "cpu_percent": 10,
        "ram_available_mib": 9000,
        "ram_used_percent": 20,
        "disk_free_mib": 16000,
        "temp_free_mib": 4000,
        "project_free_mib": 6000,
        "gpu_free_mib": 5000,
        "gpu_used_percent": 13,
    }


def receipt(spec, guard, renderer):
    return {
        "output": "build-1Z",
        "revision": "build-1Z",
        "renderer": renderer,
        "digest": "a" * 64,
    }


class QueueTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="queue tests # ")))
        self.settings = root / ".cad/machine.json"
        self.enterContext(patch.object(machine, "SETTINGS", self.settings))
        self.home = self.enterContext(
            patch.object(core, "data_root", return_value=root)
        )
        self.capture = self.enterContext(
            patch.object(
                operations,
                "capture",
                side_effect=lambda s: {
                    "request_sha256": intent.digest(s),
                    "source_sha256": "a" * 64,
                },
            )
        )
        self.execute = self.enterContext(
            patch.object(operations, "execute", side_effect=receipt)
        )
        self.observe = self.enterContext(
            patch.object(planning, "observe", side_effect=observe)
        )
        # Execute the same claim and completion protocol without using real CAD.
        self.launch = self.enterContext(
            patch.object(runner, "launch", side_effect=worker.work)
        )
        self.db = self.settings.with_name("jobs.sqlite3")

    def add(self, *args, **kwargs):
        return queue.add(spec(*args, **kwargs))["id"]

    def test_reads_do_not_create_files_or_load_a_project(self):
        self.assertFalse(queue.listing()["items"])
        self.assertFalse(runner.plan()["start"])
        self.assertFalse(self.db.exists())
        self.observe.assert_not_called()
        self.capture.assert_not_called()

    def test_invalid_task_and_options_rejected_before_capture(self):
        invalid = [
            spec("shell"),
            spec("simulation"),
            spec(study="energy"),
            spec(native=True),
            spec(project="../other"),
            spec(cpu=True),
            spec(vram_mib=500),
            spec("render", cpu=True, vram_mib=300),
            spec("simulation", study="arbitrary"),
            spec("build", command="arbitrary"),
            spec(ram_mib=True),
            spec(disk_mib=-3),
        ]
        for candidate in invalid:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                queue.add(candidate)
        self.capture.assert_not_called()
        self.assertFalse(self.db.exists())

    def test_read_only_plan_and_workspace_binding(self):
        job = self.add()
        before = self.db.read_bytes()
        self.assertEqual(runner.plan(job)["start"][0]["id"], job)
        self.assertEqual(queue.show(job)["status"], "queued")
        self.assertEqual(self.db.read_bytes(), before)
        self.home.return_value = self.settings.parent
        self.assertEqual(queue.listing()["items"], [])
        for action in (queue.show, queue.cancel, runner.dispatch):
            with self.assertRaises(ValueError):
                action(job)
        self.execute.assert_not_called()

    def test_wave_budgets_and_single_writer(self):
        first, same = self.add(), self.add()
        other = self.add(project="other")
        no_estimate = self.add(project="unknown", disk_mib=None)
        result = runner.dispatch(parallel=3)
        self.assertTrue(result["ok"])
        self.assertEqual(result["waves"], [[first, other], [same], [no_estimate]])
        self.assertEqual(self.observe.call_count, 3)
        self.assertEqual(queue.listing()["counts"], {"succeeded": 4})
        self.assertEqual(queue.show(other)["receipt"]["digest"], "a" * 64)

    def test_unknown_size_is_serial_and_storage_is_shared(self):
        one = self.add(ram_mib=None)
        two = self.add(project="second", disk_mib=2500)
        three = self.add(project="third", disk_mib=2500)
        self.assertEqual(runner.dispatch(parallel=8)["waves"], [[one], [two], [three]])

    def test_blocked_never_spins_reconsider_on_next_pass(self):
        job = self.add("render", vram_mib=5000)
        more = self.add(project="independent")
        result = runner.dispatch(parallel=4)
        self.assertFalse(result["ok"])
        self.assertEqual(result["waves"], [[more]])
        self.assertEqual(queue.show(job)["status"], "blocked")
        self.assertEqual(self.observe.call_count, 1)
        data, live = observe()
        live["gpu_free_mib"] = 8000
        self.observe.side_effect = lambda: (data, live)
        result = runner.dispatch(job)
        self.assertTrue(result["ok"])
        self.assertEqual(result["items"][0]["receipt"]["renderer"], "HIP")
        with self.assertRaises(ValueError):
            runner.dispatch(job)

    def test_render_pressure_and_controlled_cpu_retry(self):
        job = self.add("render", vram_mib=6000)
        runner.dispatch()
        self.assertEqual(queue.cancel(job)["status"], "cancelled")
        cpu = queue.retry(job, cpu=True)
        self.assertEqual(cpu["retry_of"], job)
        self.assertIsNone(cpu["vram_mib"])
        result = runner.dispatch()
        self.assertEqual(result["items"][0]["receipt"]["renderer"], "CPU")
        self.assertFalse(machine.render_settings().exists())
        self.assertEqual(queue.show(job)["status"], "cancelled")
        with self.assertRaises(ValueError):
            queue.retry(job, cpu=True)

    def test_unverified_renderer_or_solver_stays_blocked(self):
        data, live = observe()
        data["capabilities"]["verified"] = ["CPU"]
        self.observe.side_effect = lambda: (data, live)
        gpu = self.add("render")
        study = self.add("simulation", study="structural", native=True)
        screen = self.add("simulation", study="structural")
        result = runner.dispatch(parallel=3)
        self.assertEqual(result["waves"], [[screen]])
        self.assertEqual(
            [queue.show(k)["status"] for k in (gpu, study)], ["blocked", "blocked"]
        )
        self.execute.assert_called_once()

    def test_no_false_success_or_raw_messages(self):
        for error in (
            ValueError("private details"),
            operations.Stale("private details"),
        ):
            self.execute.side_effect = error
            job = self.add()
            self.assertFalse(runner.dispatch()["ok"])
            row = queue.show(job)
            self.assertEqual(row["status"], "failed")
            self.assertNotIn("private details", str(row))
            self.assertIsNone(row["receipt"])
        self.capture.side_effect = lambda s: {"source_sha256": "changed"}
        with self.assertRaisesRegex(ValueError, "Inputs changed"):
            queue.retry(job)

    def test_renderer_receipt_must_match(self):
        job = self.add("render")
        self.execute.side_effect = lambda *args: receipt(None, None, "CPU")
        self.assertFalse(runner.dispatch(job)["ok"])
        self.assertIsNone(queue.show(job)["receipt"])

    def test_cannot_double_claim_cancel_running_or_steal_dispatcher(self):
        job = self.add()
        scope = queue.workspace()
        with runner.lease(scope) as token:
            with self.assertRaises(ValueError), runner.lease(scope):
                pass
            wave = runner.plan()
            self.assertEqual(runner.claim(token, wave), [job])
            self.assertEqual(runner.claim(token, wave), [])
            with self.assertRaises(ValueError):
                queue.cancel(job)
            with self.assertRaises(ValueError):
                runner.recover()
            self.assertEqual(worker.work(token, job), 0)
            with self.assertRaises(ValueError):
                worker.work(token, job)
        self.execute.assert_called_once()

    def test_cancel_during_observation_wins(self):
        job = self.add()

        def cancel():
            queue.cancel(job)
            return observe()

        self.observe.side_effect = cancel
        self.assertFalse(runner.dispatch(job)["ok"])
        self.execute.assert_not_called()
        self.assertEqual(queue.show(job)["status"], "cancelled")

    def test_orphan_recovery_is_manual_and_checks_process_birth(self):
        job = self.add()
        with runner.lease(queue.workspace()) as token:
            runner.claim(token, runner.plan())
        with queue.connect(write=True) as db:
            db.execute("UPDATE dispatcher SET birth=0")
            db.execute(
                "UPDATE jobs SET worker=?, birth=?",
                (os.getpid(), runner.psutil.Process().create_time()),
            )
        with self.assertRaisesRegex(ValueError, "worker"):
            runner.recover()
        with queue.connect(write=True) as db:
            db.execute("UPDATE jobs SET birth=0")
        self.assertEqual(runner.recover(), {"interrupted": [job]})
        self.assertEqual(queue.show(job)["status"], "interrupted")
        self.assertFalse(runner.dispatch()["waves"])
        with self.assertRaises(ValueError):
            worker.work(token, job)
        retry = queue.retry(job)
        self.assertTrue(runner.dispatch(retry["id"])["ok"])
        self.assertEqual(queue.show(job)["status"], "interrupted")

    def test_process_return_code_is_insufficient(self):
        job = self.add()
        self.launch.side_effect = self.launch_original
        with patch.object(runner.subprocess, "run") as process:
            self.assertFalse(runner.dispatch(job)["ok"])
        command = process.call_args.args[0]
        self.assertIn("workshop.jobs.worker", command)
        self.assertNotIn("plate", command)
        self.assertEqual(queue.show(job)["status"], "interrupted")

    launch_original = staticmethod(runner.launch)

    def test_no_job_rebinding_or_unrelated_database(self):
        self.add()
        with queue.connect(write=True) as db:
            db.execute("UPDATE jobs SET spec=?", (json.dumps(spec(project="other")),))
        with self.assertRaises(ValueError):
            runner.dispatch()
        self.execute.assert_not_called()
        with self.assertRaises(sqlite3.Error), queue.connect() as db:
            db.execute("UPDATE jobs SET project='other'")
        with queue.connect(write=True) as db:
            db.execute("PRAGMA user_version=7")
        original = self.db.read_bytes()
        with self.assertRaises(ValueError):
            queue.listing()
        self.assertEqual(self.db.read_bytes(), original)

    def test_mcp_scoped_opt_in_no_controls_or_machine_information(self):
        self.add(project="other")
        job = self.add()
        self.assertNotIn("list_jobs", server.Server("plate").tools)
        enabled = server.Server("plate", jobs=True)
        self.assertTrue(enabled.tools["list_jobs"]["annotations"]["readOnlyHint"])
        self.assertEqual(
            server.config("plate", jobs=True)["mcpServers"]["cad-plate"]["args"][-1],
            "--allow-jobs",
        )
        with patch.object(server.records, "project"):
            reply = enabled.call("list_jobs", {})
            self.assertFalse(reply["isError"])
            self.assertIn(job, str(reply))
            for key in ("other", "renderer", "sha256", "mib", "receipt"):
                self.assertNotIn(key, str(reply))
            self.assertTrue(enabled.call("list_jobs", {"id": job})["isError"])
            self.assertTrue(enabled.call("cancel_job", {})["isError"])
