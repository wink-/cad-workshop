"""Synthetic, independent output tests for tool evaluation."""

import json
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests import fixtures
from workshop import vet
from workshop.benchmark import results, write


class ToolTrials(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "candidate.bin"
        self.bin.write_bytes(b"synthetic, never executed")

    def prepare(self, track):
        files = vet.issue("Candidate", "1", track, self.bin)
        self.folder = write(files, "test", self.root / "Test folder")
        self.path = self.folder / "candidate.json"
        self.card = files["candidate.json"]
        if track != "benchmark":
            _, _, goals = vet.fixture(track)
            self.good = {
                **files["observations.json"],
                "measurements": goals,
                "trial": "one",
            }

    def sign_off_fixture(self):
        self.card.update(
            source="https://example.org/release",
            license="MIT",
            scope="Synthetic fixture only",
            evidence="Test only",
            rollback="Discard test environment",
            review=dict.fromkeys(vet.QUESTIONS, True),
        )
        self.path.write_text(json.dumps(self.card))

    def save(self, entry, name):
        path = self.root / name
        path.write_text(json.dumps(entry))
        return path

    def review(self, *entries):
        inputs = [self.save(e, f"trial{i}.json") for i, e in enumerate(entries)]
        return vet.evaluate(self.path, self.bin, inputs)

    def test_step_repetition_and_expiry(self):
        self.prepare("step")
        _, _, mutated = vet.fixture("step")
        mutated["solids"] = 99
        self.assertEqual(vet.fixture("step")[2]["solids"], 1)
        with self.assertRaises(ValueError):
            vet.fixture("unknown")
        self.assertGreater(self.good["measurements"]["volume_mm3"], 0)
        second = {**self.good, "trial": "two"}
        self.assertEqual(self.review(self.good, second)["status"], "pending")
        self.sign_off_fixture()
        self.assertEqual(self.review(self.good)["status"], "pending")
        self.assertEqual(self.review(self.good, second)["status"], "ready_for_review")
        self.card["issued"] = (
            date.today() - timedelta(days=vet.REVIEW_DAYS)
        ).isoformat()
        self.sign_off_fixture()
        self.assertEqual(self.review(self.good, second)["status"], "blocked")

    def test_dxf_wrong_units(self):
        self.prepare("dxf")
        second = deepcopy(self.good)
        second.update(trial="<bad>")
        second["measurements"]["millimeters_per_unit"] = 25.4
        self.sign_off_fixture()
        decision = self.review(self.good, second)
        self.assertEqual(decision["status"], "blocked")
        self.assertFalse(decision["trials"][1]["ok"])
        self.assertNotIn("<bad>", vet.render(decision))
        self.assertIn("millimeters_per_unit", vet.render(decision))

    def test_changed_fixture_and_artifact(self):
        self.prepare("dxf")
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.review(self.good, self.good)
        with self.assertRaisesRegex(ValueError, "another tool"):
            self.review({**self.good, "artifact_sha256": "a" * 64})
        (self.folder / "plan.dxf").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "calibration file"):
            self.review(self.good)
        self.bin.write_bytes(b"upgrade")
        with self.assertRaisesRegex(ValueError, "Candidate bytes"):
            self.review(self.good)

    def test_policy_and_bounds(self):
        self.prepare("benchmark")
        self.sign_off_fixture()
        self.card["review"]["offline"] = False
        blocked, _, _ = vet.policy(self.card)
        self.assertIn(vet.QUESTIONS["offline"], blocked)
        self.card["review"]["offline"] = "yes"
        with self.assertRaises(ValueError):
            vet.policy(self.card)
        self.sign_off_fixture()
        for source in [
            "file:///tmp/app",
            "https://tester@localhost",
            "https://example.org/?s=secret",
        ]:
            with self.assertRaises(ValueError):
                vet.policy({**self.card, "source": source})
        with self.assertRaises(ValueError):
            self.review()
        with self.assertRaises(ValueError):
            self.review(*([{}] * 9))

    def test_benchmark_rebuild_and_regression(self):
        self.prepare("benchmark")
        base = results.control()
        base.update(
            trial="baseline", model="fixture", agent="fixture", skill="previous"
        )
        new = deepcopy(base)
        new.update(trial="candidate", skill="updated")
        new["answers"]["audit"] = {}
        baseline = self.save(base, "base.json")
        path = self.save(new, "candidate-1.json")
        with fixtures.cached_benchmark_builds():
            with self.assertRaisesRegex(ValueError, "expected candidate"):
                vet.evaluate(self.path, self.bin, [path], baseline)
            self.card["participant"] = {k: new[k] for k in ("model", "agent", "skill")}
            self.sign_off_fixture()
            decision = vet.evaluate(self.path, self.bin, [path], baseline)
        self.assertEqual(decision["status"], "blocked")
        self.assertLess(decision["trials"][0]["delta"], 0)
        self.assertTrue(decision["trials"][0]["changes"]["audit"]["regressed"])
        self.assertIn("Lost baseline", vet.render(decision))
