"""Positive and negative controls for the local CAD benchmark."""

import argparse
import contextlib
import io
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from tests import fixtures
from workshop import benchmark
from workshop.benchmark import grader, report, results, suite
from workshop.benchmark.desk import Desk


def faults():
    entry = results.control()
    entry.update(
        agent="Synthetic faults",
        model="Regression fixture",
        skill="Safety checks",
        trial="Test",
    )
    a = entry["answers"]
    a["plate"]["pitch_x_mm"] = 70
    a["enclosure"]["edge"] = 11
    a["plan"]["doors.D2.width"] = 34
    a["shed"]["takeoff"]["Floor deck"][1] = 16
    a["cabinet"]["right"] = a["cabinet"]["left"]
    del a["audit"]["corner_mm"]
    return entry


def trial(run, label, seconds=900, cost=3):
    # Fixture labels and test budgets are never recorded as model observations.
    candidate = deepcopy(run)
    candidate["reference"] = False
    candidate["entry"].update(
        agent=label,
        model="Test only",
        skill="Test",
        trial="1",
        seconds=seconds,
        cost_usd=cost,
    )
    return results.seal(candidate)


class BenchmarkTests(TestCase):
    @classmethod
    def setUpClass(cls):
        with fixtures.cached_benchmark_builds():
            cls.good = results.evaluate()
            cls.bad = results.evaluate(faults())

    def test_verified_control(self):
        results.verify(self.good)
        self.assertEqual(self.good["summary"]["technical"], 70)
        self.assertIsNone(self.good["summary"]["overall"])
        self.assertFalse(self.good["summary"]["qualified"])
        self.assertEqual(len(self.good["summary"]["passed"]), 6)
        checks = [c for case in self.good["cases"].values() for c in case["checks"]]
        self.assertEqual(len(checks), 102)
        self.assertTrue(all(c["passed"] for c in checks))
        self.assertIn("Unranked positive control", report.card(self.good))

    def test_six_distinct_defects_and_compare(self):
        results.verify(self.bad)
        self.assertEqual(self.bad["summary"]["passed"], [])
        comparison = results.compare([self.good, self.bad])
        self.assertTrue(comparison["regressions"])
        found = comparison["rows"][1]["changes"]
        for key, match in zip(
            suite.TASKS,
            (
                "X centers",
                "PCB mounting",
                "D2 width",
                "Floor deck",
                "Kerf conflicts",
                "corner_mm",
            ),
        ):
            self.assertTrue(any(match in s for s in found[key]["regressed"]), key)
        reverse = results.compare([self.bad, self.good])
        self.assertFalse(reverse["regressions"])
        self.assertIn("Kerf conflicts", report.comparison(reverse))
        self.assertEqual(comparison["ranked_indices"], [])

    def test_all_criteria_and_complete_trials_only(self):
        a = trial(self.good, "A", 1200, 4)
        self.assertIsNone(a["summary"]["overall"])
        scores = dict.fromkeys(suite.TASKS, 3)
        first = results.review(a, scores)
        self.assertEqual(
            first["summary"]["points"],
            {
                "accuracy": 40,
                "manufacturability": 30,
                "visual": 9,
                "time": 7.5,
                "cost": 3.75,
            },
        )
        self.assertEqual(first["summary"]["overall"], 90.25)
        self.assertIsNone(a["ratings"])
        self.assertNotEqual(a["sha256"], first["sha256"])
        second = results.review(
            trial(self.good, "B", 900, 0), dict.fromkeys(suite.TASKS, 5)
        )
        tied = results.review(
            trial(self.good, "C", 900, 0), dict.fromkeys(suite.TASKS, 5)
        )
        failing = results.review(
            trial(self.bad, "D", 20, 0), dict.fromkeys(suite.TASKS, 5)
        )
        diff = results.compare([self.good, first, second, tied, failing])
        self.assertEqual([r["rank"] for r in diff["rows"]], [None, 3, 1, 1, None])
        self.assertEqual(second["summary"]["overall"], 100)
        for key in ("cost_usd", "seconds"):
            unknown = deepcopy(second)
            unknown["entry"][key] = None
            self.assertIsNone(results.seal(unknown)["summary"]["overall"])

    def test_drawing_review_and_html_escape(self):
        a = trial(self.good, '<script>alert("agent")</script>')
        a["entry"]["captions"]["plan"] = "<iframe>"
        a = results.seal(a)
        anon = report.card(a, True)
        self.assertNotIn("agent", anon)
        self.assertIn("&lt;iframe&gt;", anon)
        self.assertNotIn("<script>", report.card(a))
        self.assertEqual(anon.count("data:image/svg+xml;base64,"), 6)
        for value in (None, False, 6, -1, 1.5):
            with self.assertRaises(ValueError):
                results.review(a, dict.fromkeys(suite.TASKS, value))
        with self.assertRaises(ValueError):
            results.review(self.good, dict.fromkeys(suite.TASKS, 4))

    def test_incompatible_or_tampered_report(self):
        for key in ("protocol", "sha256", "ratings", "summary"):
            modified = deepcopy(self.good)
            modified[key] = "changed"
            with self.assertRaises(ValueError):
                results.compare([self.good, modified])
        with self.assertRaises(ValueError):
            results.compare([self.good, self.good])
        forged = deepcopy(self.good)
        forged["cases"]["plate"]["checks"][0]["passed"] = False
        with self.assertRaises(ValueError):
            results.verify(results.seal(forged))

    def test_repeat_and_evidence_drift(self):
        with patch.object(results, "evaluate", return_value=self.good):
            self.assertTrue(results.replay(self.good)["ok"])
            modified = deepcopy(self.good)
            modified["cases"]["audit"]["drawing"] = modified["cases"]["plate"][
                "drawing"
            ]
            self.assertEqual(
                results.replay(results.seal(modified))["changed_cases"], ["audit"]
            )

    def test_browser_round_trip_and_isolation(self):
        desk = Desk()
        desk.add(self.good)
        payload = desk.handle({"action": "json", "id": self.good["sha256"]})
        desk.handle({"action": "clear"})
        result = desk.handle({"action": "load", "text": payload.decode()})
        self.assertEqual(self.good, result)
        self.assertEqual(len(desk.handle({"action": "catalog"})["runs"]), 1)
        self.assertEqual(Desk().handle({"action": "catalog"})["runs"], [])
        with self.assertRaises(ValueError):
            desk.handle({"action": "show", "id": "../anything"})

    def test_cli_gate_and_immutable_destination(self):
        with TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            base = Path(tmp)
            paths = []
            for label, r in [("before", self.good), ("after", self.bad)]:
                file = base / (label + ".json")
                file.write_bytes(suite.canonical(r))
                paths.append(file)
            args = argparse.Namespace(
                action="compare",
                output=base / "report",
                json=False,
                inputs=paths,
                fail_on_regression=True,
            )
            self.assertEqual(benchmark.run(args), 1)
            self.assertTrue((args.output / "comparison.json").exists())
            with self.assertRaisesRegex(ValueError, "unused"):
                benchmark.run(args)
            paths[1].write_text('{"report":"wrong","scores":{}}')
            args.action = "review"
            with self.assertRaisesRegex(ValueError, "another report"):
                benchmark.run(args)

    def test_invalid_case_retained(self):
        entry = trial(self.good, "No answer")["entry"]
        entry["answers"] = dict.fromkeys(suite.TASKS)
        result = results.evaluate(entry)
        results.verify(result)
        self.assertEqual(result["summary"]["technical"], 0)
        self.assertTrue(all("error" in c for c in result["cases"].values()))
        with self.assertRaises(ValueError):
            results.review(result, dict.fromkeys(suite.TASKS, 2))


class ProtocolTests(TestCase):
    def test_portable_challenges(self):
        self.assertEqual(suite.pack(), suite.pack())
        with ZipFile(io.BytesIO(suite.pack())) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()), set(suite.contents()))
            self.assertEqual(
                len([name for name in z.namelist() if name.endswith(".toml")]), 8
            )
            item = json.loads(z.read("submission.json"))
            self.assertIsNone(item["answers"]["plate"]["width_mm"])
            self.assertNotIn("pitch_x_mm", item["answers"]["audit"])
            self.assertNotIn("result.json", z.namelist())
            self.assertEqual(len(z.read("panels.csv").splitlines()), 9)

    def test_untrusted_payloads(self):
        for raw in (b'{"x":true,"x":1}', b'{"time":NaN}', b"[]", b"x" * 65537):
            with self.assertRaises(ValueError):
                results.decode(raw)
        for key, value in [
            ("seconds", False),
            ("seconds", 0),
            ("cost_usd", -1),
            ("agent", ""),
            ("agent", "too\nlong"),
            ("suite", "different"),
            ("path", "/tmp"),
        ]:
            data = results.control()
            data[key] = value
            with self.assertRaises(ValueError):
                results.validate(data)
        for value in (True, 1e50, -1, "2\nunits = 3", "../../file.py", []):
            data = deepcopy(suite.CONTROL["plate"])
            data["width_mm"] = value
            with self.assertRaises(ValueError):
                grader.source("plate", data, suite.sources()["plate"])

    def test_extra_audit_finding_fails(self):
        import tomllib
        from types import SimpleNamespace

        evidence = grader.Evidence()
        answer = {**suite.CONTROL["audit"], "depth_mm": [50, 50]}
        grader.audit(
            evidence,
            SimpleNamespace(data=tomllib.loads(suite.sources()["audit"].decode())),
            answer,
        )
        self.assertEqual(sum(not c["passed"] for c in evidence.checks), 2)

    def test_submission_limit_and_omitted_tasks(self):
        a = results.control()
        del a["answers"]["shed"]
        with self.assertRaisesRegex(ValueError, "six challenges"):
            results.evaluate(a)
        self.assertFalse(grader.matches(0, False))
        self.assertTrue(grader.matches(5.001, 5))
        self.assertFalse(grader.matches(5.01, 5))

    def test_evaluate_per_call_cache_isolation(self):
        fake = {
            "checks": [
                {
                    "axis": "accuracy",
                    "label": "Mock check",
                    "actual": 1,
                    "expected": 1,
                    "passed": True,
                }
            ],
            "source_sha256": "0" * 64,
            "drawing": "PHN2Zy8+",
        }
        cache = {}
        with patch.object(grader, "grade", side_effect=lambda *_: deepcopy(fake)) as mocked:
            first = results.evaluate(results.control(), _cache=cache)
            self.assertEqual(mocked.call_count, 6)
            first["cases"]["plate"]["checks"][0]["label"] = "mutated"
            other = results.control()
            other["answers"]["audit"] = {}
            second = results.evaluate(other, _cache=cache)
            self.assertEqual(mocked.call_count, 7)
            self.assertEqual(second["cases"]["plate"]["checks"][0]["label"], "Mock check")
            results.evaluate(results.control())
            self.assertEqual(mocked.call_count, 13)
