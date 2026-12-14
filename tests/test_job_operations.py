"""Disposable job fixtures. No user settings, worker, renderer or native solver."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import capabilities, core, intent, machine, simulation
from workshop.app import projects
from workshop.jobs import operations, queue
from workshop.lab import devices, hardware, inventory, studio
from workshop.parts import catalog
from workshop.review import records


def job(task, **opts):
    return {
        "task": task,
        "project": "fixture",
        "study": "structural" if task == "simulation" else None,
        "native": False,
        "cpu": False,
        "ram_mib": None,
        "vram_mib": None,
        "disk_mib": None,
        **opts,
    }


class JobOperations(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="Local jobs ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.enterClassContext(patch("workshop.workspace.home", return_value=cls.root))
        cls.master = fixtures.copy_built(cls.root, "part", "fixture", part="plate")
        cls.revision = records.read(cls.master).directory.name
        simulation.project_run(cls.master, "structural", init=True)

    def setUp(self):
        tmp = TemporaryDirectory(dir=self.root)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.folder = shutil.copytree(self.master, self.home / "projects" / "fixture")
        self.out = self.folder / "out"
        self.source = self.folder / "design.toml"
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.enterContext(patch.object(machine, "SETTINGS", self.home / "machine.json"))

    def execute(self, spec, renderer=None):
        guard = operations.capture(spec)
        self.assertNotIn(str(self.home), json.dumps(guard))
        self.assertNotIn("generic-pla", json.dumps(guard))
        result = operations.execute(spec, json.loads(json.dumps(guard)), renderer)
        queue.receipt(result)
        checks = self.out / result["output"] / "checks.json"
        self.assertEqual(result["digest"], records.sha(checks.read_bytes()))
        self.assertEqual(result["renderer"], renderer)
        return result

    def test_build_changed_master_keeps_source_and_past_revision(self):
        edited = self.source.read_bytes() + b"\n# reviewed edit\n"
        self.source.write_bytes(edited)
        result = self.execute(job("build"))
        self.assertEqual(result["revision"], records.read(self.folder).directory.name)
        self.assertEqual(result["output"], result["revision"])
        self.assertNotEqual(result["output"], self.revision)
        self.assertTrue((self.out / self.revision).is_dir())
        self.assertEqual(self.source.read_bytes(), edited)

    def test_intent_failure_never_publishes(self):
        intent.create(records.read(self.folder), {"step.x_mm": 10}, [])
        for task in ("simulation", "build", "render"):
            with (
                self.subTest(task=task),
                self.assertRaisesRegex(ValueError, "Correction"),
            ):
                self.execute(job(task))
        self.assertEqual(list(self.out.iterdir()), [self.out / self.revision])

    def test_recheck_design_brief_and_intent_before_work(self):
        spec = job("build")
        guard = operations.capture(spec)
        with patch.object(projects, "build") as run:
            for key in ("brief.md", "design.toml", "intent.json"):
                path = self.folder / key
                raw = path.read_bytes() if path.exists() else b""
                path.write_bytes(raw + (b"\n" if raw else b"{}"))
                with self.subTest(key=key), self.assertRaises(operations.Stale):
                    operations.execute(spec, guard, None)
                if raw:
                    path.write_bytes(raw)
            run.assert_not_called()

    def test_printer_change_stales_build(self):
        spec = job("build")
        guard = operations.capture(spec)
        current = catalog.profile_path("generic-pla")
        copy = self.home / "profiles" / "local" / "copy.toml"
        copy.parent.mkdir(parents=True)
        shutil.copyfile(current, copy)
        machine.save(machine.defaults() | {"printer": "copy"})
        with (
            patch.object(catalog, "profile_path", return_value=copy),
            self.assertRaises(operations.Stale),
        ):
            operations.execute(spec, guard, None)

    def test_mid_build_change_does_not_publish(self):
        build = projects.build

        def edit_after_build(*args):
            path = build(*args)
            self.source.write_bytes(self.source.read_bytes() + b"\n")
            return path

        with (
            patch.object(projects, "build", side_effect=edit_after_build),
            self.assertRaises(operations.Stale),
        ):
            self.execute(job("build"))
        self.assertEqual(list(self.out.iterdir()), [self.out / self.revision])

    def test_screen_uses_exact_checked_revision_and_settings(self):
        result = self.execute(job("simulation"))
        self.assertEqual(result["revision"], self.revision)
        verified = simulation.project_run(self.folder, "structural", check=True)
        self.assertEqual(self.out / result["output"], Path(verified["file"]).parent)

    def test_native_failure_never_falls_back_to_screen(self):
        with (
            patch.object(simulation, "study_run", side_effect=OSError) as run,
            self.assertRaises(OSError),
        ):
            self.execute(job("simulation", native=True))
        run.assert_called_once()
        self.assertIs(run.call_args.args[3], True)
        self.assertEqual(list(self.out.iterdir()), [self.out / self.revision])

    def test_reject_study_change_and_rebuild_before_solver(self):
        spec = job("simulation")
        guard = operations.capture(spec)
        settings = self.folder / "src" / "structural.toml"
        raw = settings.read_bytes()
        with patch.object(simulation, "study_run") as run:
            settings.write_bytes(raw + b"\n")
            with self.assertRaises(operations.Stale):
                operations.execute(spec, guard, None)
            settings.write_bytes(raw)
            shutil.copytree(
                self.out / self.revision, self.out / "build-99990101-010101-000000Z"
            )
            with self.assertRaises(operations.Stale):
                operations.execute(spec, guard, None)
            run.assert_not_called()

    def test_unknown_registry_entry_and_linked_input(self):
        with self.assertRaises(ValueError):
            operations.capture(job("simulation", study="../script"))
        try:
            (self.home / "extra-file").hardlink_to(self.source)
        except OSError:
            self.skipTest("Hard links unavailable")
        with self.assertRaises(ValueError):
            operations.capture(job("build"))

    def render_stub(self, mode="auto"):
        saved = {
            "mode": mode,
            "fingerprint": "station",
            "engines": ["CYCLES"],
            "devices": {"HIP": ["GPU"]},
            "tests": {
                "HIP": {"ok": True, "preview_ms": 1, "iteration_ms": 2},
                "CPU": {"ok": True, "preview_ms": 3, "iteration_ms": 4},
            },
        }
        self.enterContext(patch.object(capabilities, "automatic"))
        self.enterContext(patch.object(devices, "executable", return_value=self.home))
        self.enterContext(patch.object(inventory, "discover", return_value={}))
        self.enterContext(patch.object(hardware, "fingerprint", return_value="station"))
        self.enterContext(patch.object(hardware, "settings", return_value=saved))
        return saved

    def test_explicit_cpu_uses_checked_studio_without_switching_policy(self):
        saved = self.render_stub()

        def trial(root, expected, blender_dir, exe, device, sandbox):
            self.assertEqual(device, "CPU")
            (root / "source.blend").write_bytes(b"test")
            (root / "result").mkdir()
            for view in ("first", "warm"):
                (root / "result" / (view + ".png")).write_bytes(b"test")
            return {"device": device, "checks": {}}

        with patch.object(studio, "_trial", side_effect=trial) as run:
            result = self.execute(job("render", cpu=True), "CPU")
        run.assert_called_once()
        self.assertEqual(result["revision"], self.revision)
        self.assertEqual(saved["mode"], "auto")
        self.assertFalse(machine.render_settings().exists())

    def test_render_stale_proof_and_disallowed_selection_never_run(self):
        saved = self.render_stub("CPU")
        with patch.object(studio, "_trial") as run:
            with self.assertRaises(ValueError):
                studio.render_checked(self.home, {}, None, approved="HIP")
            saved["mode"] = "auto"
            with self.assertRaises(ValueError):
                studio.render_checked(self.home, {}, None, approved="CPU")
            saved["tests"]["CPU"]["ok"] = False
            with self.assertRaises(ValueError):
                studio.render_checked(
                    self.home, {}, None, approved="CPU", force_cpu=True
                )
            saved["fingerprint"] = "other"
            with self.assertRaises(ValueError):
                studio.render_checked(self.home, {}, None, approved="HIP")
            run.assert_not_called()

    def test_wrong_device_is_a_failure_without_retry(self):
        self.render_stub()
        with (
            patch.object(studio, "_trial", return_value={"device": "CPU"}) as run,
            self.assertRaises(ValueError),
        ):
            studio.render_checked(self.home, {}, None, approved="HIP")
        run.assert_called_once()

    def test_render_policy_changes_before_publication(self):
        saved = self.render_stub()
        with (
            patch.object(
                hardware, "settings", side_effect=[saved, saved | {"mode": "CPU"}]
            ),
            patch.object(studio, "_trial", return_value={"device": "HIP"}),
            self.assertRaisesRegex(ValueError, "settings changed"),
        ):
            studio.render_checked(self.home, {}, None, approved="HIP")
