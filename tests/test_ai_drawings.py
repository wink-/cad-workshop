"""Offline scorer controls only. No provider requests or real model scores."""

import argparse
import json
from contextlib import redirect_stdout
from copy import deepcopy
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import cv2
import numpy as np

from workshop import core
from workshop.benchmark import drawings, suite
from workshop.intelligence import protocol


def copy_targets():
    result = drawings.control()
    targets = drawings.case()["targets"]
    for row in result["observations"]:
        row.update(observed_mm=targets[row["field"]], finding="match")
    return result


def trial(track="local"):
    result = drawings.template()
    paired = drawings.TRACKS[track] == 2
    return result | {
        "trial": "test-" + track,
        "track": track,
        "models": ["fixture A", "fixture B"] if paired else ["fixture A"],
        "response": copy_targets(),
        "correction": drawings.control() if paired else None,
    }


class DrawingScores(TestCase):
    def test_reproducible_case_and_no_answer_key_in_pack(self):
        item = drawings.case()
        self.assertEqual(set(item), {"brief", "targets", "image_png"})
        self.assertLess(len(item["image_png"]), 512 * 1024)
        image = cv2.imdecode(np.frombuffer(item["image_png"], np.uint8), 0)
        self.assertEqual(image.shape, (900, 1200))
        self.assertLess(int(image[213, 500]), 80)  # Upper outline
        self.assertGreater(int(image[240, 280]), 245)  # Inside the plate
        pack = drawings._pack()["drawings.zip"]
        drawings._png.cache_clear()
        self.assertEqual(drawings._pack()["drawings.zip"], pack)
        with ZipFile(BytesIO(pack)) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {
                    "prompt.txt",
                    "drawing.png",
                    "targets.json",
                    "response.json",
                    "submission.json",
                },
            )
            self.assertEqual(archive.read("drawing.png"), item["image_png"])
            self.assertEqual(
                archive.read("prompt.txt").decode(), protocol.request(item)
            )
            self.assertEqual(json.loads(archive.read("targets.json")), item["targets"])
            blank = json.loads(archive.read("submission.json"))
            self.assertEqual(blank["case_sha256"], protocol.digest(item))
            self.assertEqual(
                blank["response"], json.loads(archive.read("response.json"))
            )
            self.assertEqual(blank["response"], protocol.template(item))
            self.assertIsNone(blank["correction"])
            for name in archive.namelist():
                if not name.endswith(".png"):
                    self.assertNotIn(b"printed_mm", archive.read(name))
                    self.assertNotIn(b"expected", archive.read(name))

    def test_unranked_reference_and_copying_targets(self):
        report = drawings.evaluate()
        self.assertTrue(report["reference"])
        self.assertEqual(report["entry"]["models"], [])
        self.assertIsNone(report["entry"]["seconds"])
        self.assertIsNone(report["entry"]["cost_usd"])
        self.assertEqual(report["final"]["correct"], 7)
        self.assertTrue(report["final"]["passed"])
        self.assertEqual(drawings.replay(report), report)
        bad = drawings.score(copy_targets())
        self.assertFalse(bad["passed"])
        self.assertEqual(bad["correct"], 4)
        self.assertEqual(bad["coverage"], 1)
        self.assertEqual(
            bad["missed_defects"], ["pitch_x", "center_bore", "plate_thickness"]
        )
        self.assertEqual(
            bad["dimensional_errors"],
            {"pitch_x": 2, "center_bore": 1.5, "plate_thickness": 0.5},
        )
        self.assertAlmostEqual(bad["mean_abs_error_mm"], 4 / 7)

    def test_wrong_number_despite_correct_label_and_false_positive(self):
        response = drawings.control()
        width, _, pitch, *_ = response["observations"]
        width.update(observed_mm=121, finding="conflict")
        pitch.update(observed_mm=73)
        score = drawings.score(response)
        self.assertEqual(score["missed_defects"], [])
        self.assertEqual(score["false_positives"], ["plate_width"])
        self.assertEqual(score["dimensional_errors"], {"plate_width": 1, "pitch_x": 1})
        self.assertEqual(score["correct"], 5)

    def test_decimal_boundary_and_abstention(self):
        response = drawings.control()
        pitch = response["observations"][2]
        pitch["observed_mm"] = 74.01
        self.assertTrue(drawings.score(response)["passed"])
        pitch["observed_mm"] = 74.0101
        self.assertFalse(drawings.score(response)["passed"])
        for row in response["observations"]:
            row.update(observed_mm=None, finding="unknown", evidence="Cannot read.")
        score = drawings.score(response)
        self.assertFalse(score["passed"])
        self.assertEqual(score["coverage"], 0)
        self.assertEqual(len(score["unknown"]), 7)
        self.assertEqual(len(score["missed_defects"]), 3)
        self.assertIsNone(score["mean_abs_error_mm"])
        self.assertIsNone(score["max_abs_error_mm"])

    def test_all_five_tracks_and_field_level_regressions(self):
        attempts = [trial(name) for name in drawings.TRACKS]
        self.assertEqual(len(attempts), 5)
        result = drawings.compare(attempts)
        self.assertFalse(result["regressions"])
        for row in result["rows"]:
            if len(row["models"]) == 2:
                self.assertEqual(row["initial_correct"], 4)
                self.assertEqual(row["correct"], 7)
                self.assertEqual(len(row["correction_changes"]["fixed"]), 3)
        reverse = drawings.compare([drawings.evaluate(attempts[2]), attempts[0]])
        self.assertTrue(reverse["regressions"])
        self.assertEqual(len(reverse["rows"][1]["vs_baseline"]["regressed"]), 3)
        with self.assertRaises(ValueError):
            drawings.compare([attempts[0], attempts[0]])

    def test_protocol_mismatch_malformed_metadata_and_untrusted_reports(self):
        for change in (
            {"case_sha256": "bad"},
            {"seconds": 0},
            {"cost_usd": True},
            {"models": [""]},
            {"track": "reference"},
            {"track": "codex-gemini-review", "models": ["A", "B"]},
            {"response": None},
            {"untrusted": "extra"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                drawings.evaluate(trial() | change)
        report = deepcopy(drawings.evaluate(trial()))
        report["final"]["correct"] = 7
        report["sha256"] = suite.digest(
            {k: v for k, v in report.items() if k != "sha256"}
        )
        with self.assertRaises(ValueError):
            drawings.replay(report)


class DrawingCommands(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory(prefix="Review trials "))
        self.root = Path(temp).resolve()
        self.parser = argparse.ArgumentParser()
        drawings.register(self.parser.add_subparsers(dest="action"))

    def invoke(self, *args):
        parsed = self.parser.parse_args(["drawings", *map(str, args), "--json"])
        with redirect_stdout(StringIO()) as output:
            status = drawings.run(parsed)
        return status, json.loads(output.getvalue())

    def test_pack_run_replay_and_compare_outside_checkout(self):
        pack = self.root / "pack"
        self.assertEqual(self.invoke("pack", "--output", pack)[0], 0)
        self.assertTrue((pack / "drawings.zip").is_file())
        source = self.root / "attempt.json"
        source.write_text(json.dumps(trial()), encoding="utf8")
        failed, reference = self.root / "failed", self.root / "control"
        self.assertEqual(self.invoke("run", source, "--output", failed)[0], 1)
        self.assertEqual(self.invoke("reference", "--output", reference)[0], 0)
        self.assertTrue(self.invoke("verify", failed / "result.json")[1]["ok"])
        status, data = self.invoke(
            "compare",
            reference / "result.json",
            source,
            "--fail-on-regression",
            "--output",
            self.root / "comparison",
        )
        self.assertEqual(status, 1)
        self.assertTrue(data["regressions"])
        with self.assertRaises(ValueError):
            self.invoke("run", source, "--output", failed)
        with self.assertRaises(ValueError):
            self.invoke("pack", "--output", core.ROOT / "out" / "private-test")

    def test_reject_duplicate_fields_before_writing(self):
        source = self.root / "invalid.json"
        source.write_text('{"suite":"a","suite":"b"}', encoding="utf8")
        dest = self.root / "invalid"
        with self.assertRaises(ValueError):
            self.invoke("run", source, "--output", dest)
        self.assertFalse(dest.exists())
