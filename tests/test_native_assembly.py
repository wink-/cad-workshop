"""Native assembly routing, completeness and publication boundaries."""

import io
import json
import os
import subprocess
import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workshop.adapters import native_assembly as backend, solidcraft
from workshop.review import native_assembly as native, records


class AssemblyTests(unittest.TestCase):
    @unittest.skipUnless(solidcraft.find_assembly_cli(), "SolidCraft CLI unavailable")
    def test_bundled_example_requires_positive_control(self):
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(native.example(True), 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["passed"])
        self.assertEqual(result["solids"], 3)
        self.assertEqual({r["study"]: r["clear"] for r in result["motion"]},
                         {"Swing": True, "Overtravel": False})

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()
        self.cli = self.root / "cli"
        self.cli.write_bytes(b"test")
        self.master = self.src / "assembly.sc"
        self.joints = dict(joints=[{"id": 1}], errors=[], conflicts=[], floating=[])
        self.motion = dict(studies=[dict(name="Open", steps=8), dict(name="Fold", steps=4)])
        self.measure = dict(body_count=2, total=dict(open_bodies_skipped=0),
                            bodies=[dict(closed=True, volume_mm3=4)] * 2)
        self.static = dict(checked=2, budget_exceeded=False, count=0, interferences=[],
                           pairs_below_threshold=0, pairs_not_checked=0, skipped_pairs=0,
                           pairs_excluded=0, unchecked=[], truncated=False)
        self.response = [self.joints, self.motion, self.measure, self.static]
        self.clear = dict(study="Open", samples=9, steps=8, stopped_at=None, stopped_by_loop=None,
                          pairs=1, clear=True, collisions=[], truncated=False)

    def test_route_respects_both_sources_and_explicit_selection(self):
        args = Namespace(engine=None, study=None, all_studies=False, samples=None)
        self.assertFalse(native.selected(self.root, args))
        self.master.write_bytes(b"native")
        self.assertTrue(native.selected(self.root, args))
        (self.src / "assembly.toml").write_text("")
        with self.assertRaisesRegex(ValueError, "two assembly sources"):
            native.selected(self.root, args)
        args.engine = "solidcraft"
        self.assertTrue(native.selected(self.root, args))
        args.engine = "build123d"
        self.assertFalse(native.selected(self.root, args))
        args.study = "Fold"
        with self.assertRaises(ValueError):
            native.selected(self.root, args)
        args.engine = None
        self.assertTrue(native.selected(self.root, args))
        for args.samples in (1, 1001):
            with self.assertRaises(ValueError):
                native.selected(self.root, args)

    def test_assembly_override_never_changes_part_binary_or_falls_through(self):
        with patch.dict(os.environ, {solidcraft.ENV_CLI: str(self.cli),
                                    solidcraft.ASSEMBLY_ENV_CLI: str(self.master)}):
            self.assertIsNone(solidcraft.find_assembly_cli())
            self.master.write_bytes(b"other")
            self.assertEqual(solidcraft.find_assembly_cli(), self.master)
            self.assertEqual(solidcraft.find_cli(), self.cli)
        with patch.dict(os.environ, {solidcraft.ENV_CLI: "", solidcraft.ASSEMBLY_ENV_CLI: ""}), \
                patch("workshop.apps.ROOT", self.root):
            directory = self.root / ".cad" / "assembly"
            directory.mkdir(parents=True)
            self.assertIsNone(solidcraft.find_assembly_cli())
            exe = directory / ("solidcraft-cli.exe" if os.name == "nt" else "solidcraft-cli")
            exe.write_bytes(b"portable")
            self.assertEqual(solidcraft.find_assembly_cli(), exe)

    def test_queries_and_sample_counts(self):
        calls = []

        def run(cli, args, cwd, timeout):
            self.assertEqual(cli, self.cli)
            self.assertEqual(args[args.index("--param-check") + 1], "strict")
            commands = json.loads((cwd / args[1]).read_text())["commands"]
            calls.append(commands)
            reply = self.response if len(calls) == 1 else [
                self.clear if len(calls) == 2 else dict(self.clear, study="Fold", samples=5, steps=4)
            ]
            (cwd / args[args.index("--json-out") + 1]).write_text(json.dumps(reply))

        with patch.object(backend, "_run", side_effect=run):
            _, report = backend.check(self.cli, self.root, None, True, None)
        self.assertTrue(report["ok"])
        self.assertEqual([c["command"] for c in calls[0]],
                         ["joint.list", "motion.list", "inspect.measure", "inspect.interference"])
        self.assertEqual(calls[0][-1]["params"], {})
        self.assertEqual([c[0]["params"]["samples"] for c in calls[1:]], [9, 5])

    def test_partial_static_results_are_never_clear(self):
        for change in (dict(checked=1), dict(budget_exceeded=True), dict(unchecked=[1]),
                       dict(pairs_excluded=1), dict(truncated=True), dict(skipped_pairs=1),
                       dict(pairs_not_checked=1), dict(pairs_below_threshold=1), dict(count=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                backend._validate_static(self.joints, self.measure, self.static | change)
        for key in ("conflicts", "errors", "floating"):
            with self.assertRaises(ValueError):
                backend._validate_static(self.joints | {key: [1]}, self.measure, self.static)
        self.measure["bodies"][0]["closed"] = False
        with self.assertRaises(ValueError):
            backend._validate_static(self.joints, self.measure, self.static)

    def test_study_must_finish_even_if_stopped_at_zero(self):
        for change in (dict(samples=8), dict(stopped_at=0), dict(stopped_by_loop=True),
                       dict(checked_to=0), dict(unbuilt=[1]), dict(intended=[1]),
                       dict(study="Fold"), dict(pairs=0), dict(truncated=True), dict(clear=False),
                       dict(clear=False, collisions=[dict(not_measured="timeout")])):
            with self.subTest(change=change), patch.object(backend, "_query",
                    side_effect=[self.response, [self.clear | change]]), self.assertRaises(ValueError):
                backend.check(self.cli, self.root, "Open", False, None)
        with patch.object(backend, "_query", return_value=self.response), self.assertRaises(ValueError):
            backend.check(self.cli, self.root, "Unknown", False, None)

    def test_collisions_are_reported_and_fail_the_check(self):
        hit = dict(a="A", b="B", steps=[[0, 1]], volume_mm3=0.5, not_measured=None)
        conflict = dict(self.clear, samples=3, collisions=[hit], clear=False)
        with patch.object(backend, "_query", side_effect=[self.response, [conflict]]):
            _, report = backend.check(self.cli, self.root, "Open", False, 3)
            self.assertFalse(report["ok"])
            self.assertEqual(report["motion"][0]["collisions"], [hit])
        self.static.update(count=1, interferences=[hit])
        with patch.object(backend, "_query", return_value=self.response):
            _, report = backend.check(self.cli, self.root, None, False, None)
            self.assertFalse(report["ok"])

    def test_timeout_has_no_pass_or_path(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 1)):
            with self.assertRaisesRegex(ValueError, "timed out") as exc:
                backend.check(self.cli, self.root, None, False, None)
        self.assertNotIn("private", str(exc.exception))

    def test_snapshot_rechecked_before_publish(self):
        self.master.write_bytes(b"assembly")
        rec = records.Record(self.root, self.out / "build", dict(kind="part"), {}, {"design.toml": b"src"}, "a"*64)
        engine = dict(engine="solidcraft", engine_version="0.68.0", engine_sha256=backend.fingerprint(self.cli))

        def check(cli, cwd, *args):
            self.assertEqual((cwd / "assembly.sc").read_bytes(), b"assembly")
            (cwd / "assembly.step").write_bytes(b"step")
            return [], {"ok": True, "static": self.static, "body_count": 2, "joints": self.joints,
                        "joint_count": 1, "motion": [self.clear], "studies": {"Open": 8}}

        with patch.object(records, "read", return_value=rec), \
                patch.object(backend, "engine", return_value=(self.cli, engine)), \
                patch.object(backend, "check", side_effect=check), \
                patch.object(native, "_items", return_value=[]), \
                patch.object(native.model, "inspection_page", return_value="html") as page:
            self.assertEqual(native.latest(rec)["state"], "missing")
            result = native.inspect(self.root)
            output = Path(result["viewer"]).parent
            self.assertEqual(result["assembly_sha256"], records.sha(b"assembly"))
            self.assertEqual((output / "assembly.step").read_bytes(), b"step")
            self.assertTrue((output / "inspection.json").is_file())
            current = native.latest(rec)
            self.assertEqual(current["state"], "current")
            self.assertEqual(current["motion"], [dict(study="Open", samples=9, collisions=0)])
            (output / "assembly.step").write_bytes(b"altered")
            self.assertEqual(native.latest(rec)["state"], "invalid")
            (output / "assembly.step").write_bytes(b"step")
            other = records.Record(self.root, self.out / "later", rec.data, {}, rec.files, rec.digest)
            self.assertEqual(native.latest(other)["state"], "stale")

            def change(*args):
                self.master.write_bytes(b"changed")
                return "html"

            page.side_effect = change
            with self.assertRaisesRegex(ValueError, "changed"):
                native.inspect(self.root)
            self.assertEqual(list(self.out.iterdir()), [output])
            self.assertEqual(native.latest(rec)["state"], "stale")
