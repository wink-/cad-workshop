"""Project contracts, regression handling and the isolated correction loop."""

import json
import shutil
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests import fixtures
from workshop import backup, handoff, intent, machine, sync
from workshop.app import Session
from workshop.benchmark import feedback, results, suite
from workshop.review import records


class RuleTests(TestCase):
    def test_side_clearance(self):
        rule = {
            "gap": {
                "terms": {"width": 0.5, "wall": -1},
                "offset": -45,
                "target": 2.6,
                "tolerance": 0.001,
            }
        }
        self.assertTrue(intent.assess({"width": 100, "wall": 2.4}, rule)["ok"])
        miss = intent.assess({"width": 92, "wall": 2.4}, rule)
        self.assertFalse(miss["ok"])
        self.assertAlmostEqual(miss["checks"][0]["observed"], -1.4)
        self.assertIn("required", miss["corrections"][0])

    def test_limits(self):
        self.assertTrue(
            intent.assess({"a": 2, "b": 0}, {"a": {"min": 2}, "b": {"max": 0}})["ok"]
        )
        self.assertFalse(intent.assess({"a": 1}, {"a": {"min": 2, "max": 3}})["ok"])

    def test_correction_distinguishes_close_measurements(self):
        problem = intent.assess({"width": 123.456789}, {"width": 123.456788})
        self.assertIn("123.456789, required 123.456788", problem["corrections"][0])

    def test_rules_fail_closed(self):
        for rule in (
            {},
            {"a": True},
            {"b": 1},
            {"a": {"tolerance": 0.5}},
            {"a": {"min": 5, "max": -1}},
            {"a": {"target": 1, "tolerance": -1}},
            {"a": {"min": 0, "target": 1}},
            {"a": {"terms": {"b": 1}, "target": 2}},
            {"a": {"code": "x", "target": 2}},
            {"a": float("nan")},
        ):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                intent.assess({"a": 1}, rule)
        for data in (b"[]", b'{"x":1,"x":2}', b'{"x":NaN}', b" " * (intent.LIMIT + 1)):
            with self.assertRaises(ValueError):
                intent.decode(data)

    def test_duplicate_target(self):
        with self.assertRaises(ValueError):
            intent.assignments(["width=80", "width=82"])


class ProjectTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template = TemporaryDirectory()
        cls.addClassCleanup(cls._template.cleanup)
        cls._root = Path(cls._template.name)
        fixtures.copy_built(cls._root / "projects", "part", "fixture", part="plate")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.s = Session(self.home, machine.defaults(), demo=True)
        shutil.copytree(self._root / "projects", self.s.projects)
        self.folder = self.s.projects / "fixture"
        self.p = self.ask("project", name="fixture")
        self.record = records.read(self.folder)

    def ask(self, op, p=None, **opts):
        p = p or {}
        return self.s.dispatch(
            {
                **{
                    k: p[k]
                    for k in ("name", "sha", "revision", "digest", "intent_sha")
                    if k in p
                },
                "op": op,
                **opts,
            }
        )

    def test_gate_and_recovery(self):
        values = self.ask("intent-list", self.p)
        self.assertAlmostEqual(values["step.x_mm"], 80)
        self.assertIn("source.dimensions.pitch_x_mm", values)
        p = self.ask(
            "intent-create",
            self.p,
            targets={"step.x_mm": 92, "source.dimensions.pitch_x_mm": 60},
        )
        self.assertFalse(p["intent"]["ok"])
        self.assertEqual(p["status"], "Review")
        before = (self.folder / "design.toml").read_bytes()
        bad = {"dimensions.width_mm": "91"}
        preview = self.ask("preview", p, changes=bad)
        self.assertFalse(preview["intent"]["ok"])
        with self.assertRaisesRegex(ValueError, "Correction required"):
            self.ask("save", p, changes=bad, preview=preview["preview"])
        with self.assertRaisesRegex(ValueError, "Correction required"):
            handoff.release(self.folder)
        r = self.ask("intent-propose", p, variables=["dimensions.width_mm"])
        self.assertTrue(r["ok"])
        self.assertEqual(float(r["changes"]["dimensions.width_mm"]), 92)
        self.assertEqual((self.folder / "design.toml").read_bytes(), before)
        self.assertEqual(len(records.history(self.folder)), 1)
        edit = r["changes"]
        preview = self.ask("preview", p, changes=edit)
        self.assertTrue(preview["intent"]["ok"])
        saved = self.ask("save", p, changes=edit, preview=preview["preview"])
        self.assertTrue(saved["intent"]["ok"])
        result = handoff.release(self.folder)
        self.assertEqual(result["manifest"]["intent_sha256"], p["intent_sha"])
        with self.assertRaisesRegex(ValueError, "Correction required"):
            self.ask("restore", saved, base=p["revision"], baseline=p["digest"])

    def test_unknown_parameters_and_immutable_contract(self):
        with self.assertRaises(ValueError):
            intent.create(self.record, {"missing": 1}, [])
        spec = intent.create(self.record, {"step.x_mm": 80}, ["step.y_mm"])
        with self.assertRaises(FileExistsError):
            intent.create(self.record, {"step.x_mm": 1}, [])
        with self.assertRaisesRegex(ValueError, "Requirements changed"):
            self.ask("validate", self.p)
        self.assertIn(
            self.folder / "intent.json", list(backup.inputs(self.folder, False))
        )
        self.assertTrue(sync.portable("intent.json"))
        for key in ("units", "kind", "project"):
            with self.subTest(key), self.assertRaises(ValueError):
                intent.evaluate(self.record, {**spec, key: "different"})

    def test_impossible_and_edited_requirements(self):
        p = self.ask("intent-create", self.p, targets={"step.z_mm": 6})
        report = self.ask("intent-propose", p, variables=["dimensions.width_mm"])
        self.assertFalse(report["ok"])
        self.assertFalse(report["changes"])
        with self.assertRaises(ValueError):
            self.ask("intent-propose", p, variables=["name"])
        changes = {"dimensions.height_mm": "6"}
        preview = self.ask("preview", p, changes=changes)
        (self.folder / "intent.json").write_text('{"schema":1}')
        with self.assertRaisesRegex(ValueError, "Requirements changed"):
            self.ask("save", p, changes=changes, preview=preview["preview"])
        with self.assertRaises(ValueError):
            handoff.release(self.folder)


class FeedbackTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {k: v.decode() for k, v in suite.contents().items()}

    def test_challenges(self):
        with fixtures.cached_benchmark_builds():
            valid = results.control()
            self.assertTrue(feedback.request(valid, self.files)["ok"])
            bad = deepcopy(valid)
            a = bad["answers"]
            a["plate"]["pitch_x_mm"] = 60
            a["enclosure"]["width"] = 92
            a["plan"]["doors.D2.width"] = 36
            a["shed"]["pitch"] = 6
            a["cabinet"]["top"] = a["cabinet"]["bottom"]
            a["audit"]["width_mm"] = [80, 80]
            issues = feedback.request(bad, self.files)
        for case in issues["cases"].values():
            self.assertFalse(case["ok"])
            self.assertTrue(case["corrections"])
        self.assertNotIn("takeoff.csv", json.dumps(issues))

    def test_partial_revision_does_not_displace_success(self):
        first = results.control()
        proposed = deepcopy(first)
        proposed["trial"] = "second"
        first["answers"]["audit"] = {}
        first["answers"]["cabinet"] = None
        proposed["answers"]["plate"] = None
        proposed["answers"]["cabinet"] = None
        with fixtures.cached_benchmark_builds():
            changed, log = feedback.revise(first, proposed, self.files)
        self.assertFalse(log["ok"])
        self.assertEqual(log["cases"]["cabinet"]["decision"], "unresolved")
        self.assertEqual(log["cases"]["audit"]["decision"], "corrected")
        self.assertEqual(changed["answers"]["plate"], first["answers"]["plate"])
        self.assertEqual(first["answers"]["audit"], {})
        proposed["model"] = "different"
        with self.assertRaises(ValueError):
            feedback.revise(first, proposed, self.files)

    def test_invalid_trial(self):
        for case in ("plate", "enclosure", "shed", "cabinet", "plan", "audit"):
            self.assertFalse(feedback.inspect(case, None, self.files)["ok"])
