"""Unit tests for the software stack inventory and benchmark ledger (workshop.stack)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from workshop import core, machine, stack, vet
from workshop.app import Session


def _payload(**overrides):
    data = {
        "op": "stack-benchmarks",
        "action": "record",
        "slot": "mesh_compiler",
        "incumbent_id": "openscad",
        "candidate_name": "Sculta",
        "candidate_version": "0.4.7",
        "candidate_license": "Apache-2.0",
        "source_url": "https://example.org/sculta/releases/v0.4.7",
        "tested_on": date.today().isoformat(),
        "evidence_kind": "vet_decision",
        "evidence_sha256": "b" * 64,
        "notes": "Synthetic mesh compile trial",
        "metrics": {
            "tolerance_pass": True,
            "max_error_mm": 0.0004,
            "incumbent_runtime_ms": 1200.0,
            "candidate_runtime_ms": 420.0,
            "incumbent_memory_mib": 320.0,
            "candidate_memory_mib": 140.0,
            "feature_parity_pct": 98.0,
            "regression_count": 0,
            "repeat_count": 3,
        },
        "policy": dict.fromkeys(vet.QUESTIONS, True),
    }
    for key, value in overrides.items():
        if key in ("metrics", "policy") and isinstance(value, dict):
            data[key] = {**data[key], **value}
        else:
            data[key] = value
    return data


def _vet_decision(**overrides):
    today = date.today().isoformat()
    candidate = {
        "schema": 1,
        "name": "Sculta",
        "version": "0.4.7",
        "track": "step",
        "artifact_sha256": "a" * 64,
        "fixture_sha256": "c" * 64,
        "protocol": "d" * 64,
        "issued": today,
        "source": "https://example.org/sculta/releases/v0.4.7",
        "license": "Apache-2.0",
        "scope": "Synthetic STEP test only",
        "rollback": "Remove disposable copy",
        "evidence": "Recorded locally",
        "review": dict.fromkeys(vet.QUESTIONS, True),
    }
    data = {
        "status": "ready_for_review",
        "candidate": candidate,
        "review_by": (date.today() + timedelta(days=vet.REVIEW_DAYS)).isoformat(),
        "blocked": [],
        "pending": [],
        "baseline_sha256": "d" * 64,
        "trials": [
            {
                "trial": "run-1",
                "input_sha256": "1" * 64,
                "ok": True,
                "checks": [
                    {"field": "solids", "observed": 1, "expected": "1", "passed": True},
                    {"field": "x_mm", "observed": 94.0004, "expected": "94 ± 0.001", "passed": True},
                    {"field": "y_mm", "observed": 50.0002, "expected": 50.0, "passed": True},
                    {"field": "clearance", "observed": 15.0, "expected": "min 10 and max 20", "passed": True},
                ],
            },
            {
                "trial": "run-2",
                "input_sha256": "2" * 64,
                "ok": True,
                "checks": [
                    {"field": "solids", "observed": 1, "expected": "1", "passed": True},
                    {"field": "x_mm", "observed": 93.9993, "expected": "94 ± 0.001", "passed": True},
                    {"field": "y_mm", "observed": 50.0, "expected": 50.0, "passed": True},
                ],
            },
        ],
        "scope": "Operator-supplied evidence.",
    }
    for key, value in overrides.items():
        if key == "candidate" and isinstance(value, dict):
            data["candidate"] = {**data["candidate"], **value}
        else:
            data[key] = value
    return data


def _lab_report(**overrides):
    today = date.today().isoformat()
    candidate = {
        "name": "Baku",
        "schema": 1,
        "track": "render",
        "version": "0.6.0",
        "artifact_sha256": "e" * 64,
        "protocol": "f" * 64,
        "fixture_sha256": "9" * 64,
        "issued": today,
        "source": "https://example.org/baku/releases/tag/v0.6.0",
        "license": "GPL-3.0-or-later",
        "scope": "External renderer only.",
        "rollback": "Retain stock Blender.",
        "evidence": "Signed release and receipts.",
        "review": dict.fromkeys(vet.QUESTIONS, True),
    }
    data = {
        "status": "ready_for_review",
        "recommendation": "Submit for review.",
        "blocked": [],
        "pending": [],
        "review_by": (date.today() + timedelta(days=vet.REVIEW_DAYS)).isoformat(),
        "candidate": candidate,
        "manifest_sha256": "7" * 64,
        "device": "CPU",
        "gpu": None,
        "requested_pairs": 4,
        "passed_pairs": 4,
        "summary": {
            "preview": {"blender": 2400.0, "baku": 1500.0, "paired_change_pct": -37.5},
            "iteration": {"blender": 1800.0, "baku": 900.0, "paired_change_pct": -50.0},
            "rss_mib": {"blender": 640.0, "baku": 480.0, "paired_change_pct": -25.0},
        },
        "by_case": {},
        "pairs": [
            {
                "case": "enclosure",
                "round": 1,
                "ok": True,
                "blender": {"ok": True, "geometry": {"max_error_mm": 0.0001}},
                "baku": {"ok": True, "geometry": {"max_error_mm": 0.0025}},
            },
            {
                "case": "shed",
                "round": 1,
                "ok": True,
                "blender": {"ok": True, "geometry": {"max_error_mm": 0.0}},
                "baku": {"ok": True, "geometry": {"max_error_mm": 0.0012}},
            },
        ],
    }
    for key, value in overrides.items():
        if key == "candidate" and isinstance(value, dict):
            data["candidate"] = {**data["candidate"], **value}
        else:
            data[key] = value
    return data


def _parse_stack_args(argv: list[str]):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    stack.register(sub)
    return parser.parse_args(argv)


class StackLedgerTests(unittest.TestCase):
    def test_inventory_zero_launch_and_skill_dirs(self):
        repo = Path(__file__).resolve().parents[1]
        skill_dirs = {p.name for p in (repo / ".agents" / "skills").iterdir() if p.is_dir()}

        def _boom(*_a, **_kw):
            raise AssertionError("subprocess must not be launched")

        with (
            patch.object(subprocess, "run", side_effect=_boom),
            patch.object(subprocess, "Popen", side_effect=_boom),
            patch.object(subprocess, "check_output", side_effect=_boom),
        ):
            inv = stack.inventory()

        self.assertEqual(len(inv["slots"]), 9)
        self.assertIn(("assembly", "solidcraft"), {(c["slot"], c["id"]) for c in inv["components"]})
        by_id = {c["id"]: c for c in inv["components"]}
        for cid in ("build123d", "openscad", "freecad", "blender", "kicad", "ngspice", "workshop-web-ui"):
            self.assertIn(cid, by_id)
        self.assertIn("2021.01", by_id["openscad"]["pinned_version"])
        self.assertIn("26.3", by_id["freecad"]["pinned_version"])
        self.assertEqual(by_id["ifcopenshell"]["license"], "LGPL-3.0-or-later")
        for comp in inv["components"]:
            self.assertTrue(comp["skills"])
            for skill in comp["skills"]:
                self.assertIn(skill, skill_dirs)

    def test_sql_row_tamper_detected_without_path_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            rec = stack.record_candidate(home, _payload())
            self.assertEqual(rec["status"], "superior_candidate")
            self.assertTrue(stack.verify(home)["ok"])

            db = home / ".cad" / stack.DB_NAME
            with closing(sqlite3.connect(db)) as con, con:
                row = con.execute("SELECT payload FROM journal WHERE seq = 1").fetchone()
                tampered = row[0].replace("Sculta", "Tamper")
                con.execute("UPDATE journal SET payload = ? WHERE seq = 1", (tampered,))

            ver = stack.verify(home)
            self.assertFalse(ver["ok"])
            self.assertTrue(ver["issues"])
            for issue in ver["issues"]:
                self.assertNotIn(str(home), issue)
            with self.assertRaises(ValueError) as ctx:
                stack.list_records(home)
            self.assertNotIn(str(home), str(ctx.exception))

    def test_header_tamper_detected_without_path_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            stack.record_candidate(home, _payload())
            db = home / ".cad" / stack.DB_NAME
            raw = bytearray(db.read_bytes())
            raw[:16] = b"CORRUPT_HEADER!!"
            db.write_bytes(bytes(raw))
            ver = stack.verify(home)
            self.assertFalse(ver["ok"])
            self.assertNotIn(str(home), " ".join(ver["issues"]))

    def test_corrupted_decide_event_rejected_by_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            rec = stack.record_candidate(home, _payload())
            db = home / ".cad" / stack.DB_NAME
            bad_events = [
                {"kind": "decide", "id": rec["id"], "decision": "maybe", "rationale": "x", "skill_reviewed": True, "time": "2026-12-18T00:00:00+00:00"},
                {"kind": "decide", "id": rec["id"], "decision": "adopted", "rationale": "   ", "skill_reviewed": True, "time": "2026-12-18T00:00:00+00:00"},
                {"kind": "decide", "id": rec["id"], "decision": "adopted", "rationale": "ok", "skill_reviewed": "yes", "time": "2026-12-18T00:00:00+00:00"},
                {"kind": "decide", "id": rec["id"], "decision": "adopted", "rationale": "ok", "skill_reviewed": True, "time": ""},
            ]
            with closing(sqlite3.connect(db)) as con:
                base_digest = con.execute("SELECT digest FROM journal WHERE seq = 1").fetchone()[0]
            for bad in bad_events:
                payload_str = json.dumps(bad, sort_keys=True, separators=(",", ":"))
                digest = hashlib.sha256(f"{base_digest}\n{payload_str}".encode("utf-8")).hexdigest()
                with closing(sqlite3.connect(db)) as con, con:
                    con.execute("DELETE FROM journal WHERE seq > 1")
                    con.execute(
                        "INSERT INTO journal(seq, payload, prev_digest, digest) VALUES (2, ?, ?, ?)",
                        (payload_str, base_digest, digest),
                    )
                ver = stack.verify(home)
                self.assertFalse(ver["ok"], msg=f"Should reject malformed decide event: {bad!r}")
                self.assertNotIn(str(home), " ".join(ver["issues"]))
                with self.assertRaises(ValueError) as ctx:
                    stack.list_records(home)
                self.assertNotIn(str(home), str(ctx.exception))

    def test_gate_priority_and_terminal_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            expired = stack.record_candidate(
                home,
                _payload(
                    tested_on=(date.today() - timedelta(days=90)).isoformat(),
                    metrics={"tolerance_pass": False, "repeat_count": 1},
                ),
            )
            self.assertEqual(expired["status"], "expired")

            blocked_and_pending = stack.record_candidate(
                home,
                _payload(
                    metrics={"regression_count": 1, "repeat_count": 1},
                    policy={"offline": None},
                ),
            )
            self.assertEqual(blocked_and_pending["status"], "blocked")

            comparable = stack.record_candidate(
                home,
                _payload(
                    metrics={
                        "candidate_runtime_ms": 1150.0,
                        "candidate_memory_mib": 300.0,
                        "feature_parity_pct": 94.0,
                        "repeat_count": 2,
                    }
                ),
            )
            self.assertEqual(comparable["status"], "comparable")

            superior = stack.record_candidate(home, _payload())
            self.assertEqual(superior["status"], "superior_candidate")

            with self.assertRaises(ValueError):
                stack.decide_candidate(
                    home,
                    {
                        "id": blocked_and_pending["id"],
                        "decision": "adopted",
                        "rationale": "nope",
                        "skill_reviewed": True,
                    },
                )
            with self.assertRaises(ValueError):
                stack.decide_candidate(
                    home,
                    {
                        "id": comparable["id"],
                        "decision": "adopted",
                        "rationale": "missing review",
                        "skill_reviewed": False,
                    },
                )

            rejected = stack.decide_candidate(
                home,
                {
                    "id": comparable["id"],
                    "decision": "rejected",
                    "rationale": "Insufficient speedup",
                    "skill_reviewed": False,
                },
            )
            self.assertEqual(rejected["status"], "rejected")
            with self.assertRaises(ValueError):
                stack.decide_candidate(
                    home,
                    {
                        "id": comparable["id"],
                        "decision": "adopted",
                        "rationale": "cannot re-adopt rejected",
                        "skill_reviewed": True,
                    },
                )

            adopted = stack.decide_candidate(
                home,
                {
                    "id": superior["id"],
                    "decision": "adopted",
                    "rationale": "Reviewed speedup and companion skill",
                    "skill_reviewed": True,
                },
            )
            self.assertEqual(adopted["status"], "adopted")
            with self.assertRaises(ValueError):
                stack.decide_candidate(
                    home,
                    {
                        "id": superior["id"],
                        "decision": "rejected",
                        "rationale": "cannot reject finalized adoption",
                        "skill_reviewed": False,
                    },
                )

    def test_input_guards_and_mismatched_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            session = Session(home, machine.defaults(), demo=True)
            invalid = [
                _payload(incumbent_id="blender"),
                _payload(metrics={"repeat_count": True}),
                _payload(metrics={"tolerance_pass": 1}),
                _payload(metrics={"feature_parity_pct": 101.0}),
                _payload(evidence_sha256="Z" * 64),
                _payload(evidence_kind="unknown_kind"),
                _payload(source_url="https://example.org/app#frag"),
                _payload(db_path="override.sqlite3"),
            ]
            for payload in invalid:
                with self.assertRaises(ValueError, msg=f"Should reject {payload!r}"):
                    session.dispatch(payload)
            with self.assertRaises(ValueError):
                stack._decode('{"a": 1, "a": 2}')

    def test_identical_rapid_records_get_unique_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            r1 = stack.record_candidate(home, _payload())
            r2 = stack.record_candidate(home, _payload())
            self.assertNotEqual(r1["id"], r2["id"])
            self.assertNotEqual(r1["digest"], r2["digest"])
            self.assertTrue(stack.verify(home)["ok"])

    def test_from_vet_passing_and_zero_subprocess(self):
        def _boom(*_a, **_kw):
            raise AssertionError("subprocess must not be launched")

        vet_data = _vet_decision()
        with (
            patch.object(subprocess, "run", side_effect=_boom),
            patch.object(subprocess, "Popen", side_effect=_boom),
            patch.object(subprocess, "check_output", side_effect=_boom),
        ):
            payload = stack.from_vet(
                vet_data,
                slot="mesh_compiler",
                incumbent_id="openscad",
                incumbent_runtime_ms=1200.0,
                candidate_runtime_ms=600.0,
                incumbent_memory_mib=300.0,
                candidate_memory_mib=180.0,
            )

        self.assertEqual(payload["evidence_kind"], "vet_decision")
        self.assertEqual(payload["evidence_sha256"], stack._sha256_text(stack._canonical(vet_data)))
        self.assertEqual(payload["metrics"]["tolerance_pass"], True)
        self.assertAlmostEqual(payload["metrics"]["max_error_mm"], 0.0007, places=7)
        self.assertEqual(payload["metrics"]["regression_count"], 0)
        self.assertEqual(payload["metrics"]["repeat_count"], 2)
        self.assertEqual(payload["metrics"]["feature_parity_pct"], 100.0)
        self.assertIn("vet step decision", payload["notes"])

        # Caller parity=0.0 override must be respected (not treated as falsy)
        overridden = stack.from_vet(
            vet_data,
            slot="mesh_compiler",
            incumbent_id="openscad",
            incumbent_runtime_ms=1200.0,
            candidate_runtime_ms=600.0,
            incumbent_memory_mib=300.0,
            candidate_memory_mib=180.0,
            feature_parity_pct=0.0,
            notes="Manual parity override",
        )
        self.assertEqual(overridden["metrics"]["feature_parity_pct"], 0.0)
        self.assertEqual(overridden["notes"], "Manual parity override")

    def test_from_vet_blocked_regressed_and_validation(self):
        # Benchmark track with regression + failed trial (no checks list)
        bench_data = _vet_decision(
            candidate={"track": "benchmark", "review": {**dict.fromkeys(vet.QUESTIONS, True), "offline": False}},
            blocked=["Lost baseline checks in run-1", "Failed acceptance checks in run-2"],
            trials=[
                {
                    "trial": "run-1",
                    "input_sha256": "1" * 64,
                    "ok": True,
                    "changes": {"part_plate": {"regressed": True}, "plan_room": {"regressed": False}},
                },
                {
                    "trial": "run-2",
                    "input_sha256": "2" * 64,
                    "ok": False,
                    "changes": {"part_plate": {"regressed": False}},
                },
            ],
        )
        payload = stack.from_vet(
            bench_data,
            slot="mesh_compiler",
            incumbent_id="openscad",
            incumbent_runtime_ms=1000.0,
            candidate_runtime_ms=500.0,
            incumbent_memory_mib=250.0,
            candidate_memory_mib=150.0,
        )
        self.assertFalse(payload["metrics"]["tolerance_pass"])
        self.assertEqual(payload["metrics"]["regression_count"], 2)
        self.assertEqual(payload["metrics"]["feature_parity_pct"], 0.0)
        self.assertEqual(payload["metrics"]["max_error_mm"], 0.0)
        with tempfile.TemporaryDirectory() as tmp:
            rec = stack.record_candidate(Path(tmp).resolve(), payload)
            self.assertEqual(rec["gate_status"], "blocked")

        # Partial check failure computes parity from passed / total checks
        partial_data = _vet_decision(
            trials=[
                {
                    "trial": "run-1",
                    "ok": False,
                    "checks": [
                        {"field": "x_mm", "observed": 94.005, "expected": "94 ± 0.001", "passed": False},
                        {"field": "y_mm", "observed": 50.0, "expected": "50 ± 0.001", "passed": True},
                    ],
                },
                {
                    "trial": "run-2",
                    "ok": True,
                    "checks": [
                        {"field": "x_mm", "observed": 94.0, "expected": "94 ± 0.001", "passed": True},
                        {"field": "y_mm", "observed": 50.0, "expected": "50 ± 0.001", "passed": True},
                    ],
                },
            ]
        )
        partial = stack.from_vet(
            partial_data,
            slot="mesh_compiler",
            incumbent_id="openscad",
            incumbent_runtime_ms=1000.0,
            candidate_runtime_ms=900.0,
            incumbent_memory_mib=250.0,
            candidate_memory_mib=240.0,
        )
        self.assertFalse(partial["metrics"]["tolerance_pass"])
        self.assertEqual(partial["metrics"]["regression_count"], 1)
        self.assertEqual(partial["metrics"]["feature_parity_pct"], 75.0)
        self.assertAlmostEqual(partial["metrics"]["max_error_mm"], 0.005, places=7)

        # Invalid vet structures
        for bad in (
            {**_vet_decision(), "trials": []},
            _vet_decision(candidate={"track": "render"}),
            _vet_decision(candidate={"artifact_sha256": "BAD"}),
            {**_vet_decision(), "blocked": "not-a-list"},
        ):
            with self.assertRaises(ValueError):
                stack.from_vet(
                    bad,
                    slot="mesh_compiler",
                    incumbent_id="openscad",
                    incumbent_runtime_ms=1000.0,
                    candidate_runtime_ms=500.0,
                    incumbent_memory_mib=250.0,
                    candidate_memory_mib=150.0,
                )

    def test_from_lab_passing_fallback_failed_and_validation(self):
        self.assertIn("lab_campaign", stack.EVIDENCE_KINDS)
        lab_data = _lab_report()
        payload = stack.from_lab(lab_data)
        self.assertEqual(payload["slot"], "renderer")
        self.assertEqual(payload["incumbent_id"], "blender")
        self.assertEqual(payload["evidence_kind"], "lab_campaign")
        self.assertEqual(payload["evidence_sha256"], lab_data["manifest_sha256"])
        self.assertTrue(payload["metrics"]["tolerance_pass"])
        self.assertEqual(payload["metrics"]["incumbent_runtime_ms"], 1800.0)
        self.assertEqual(payload["metrics"]["candidate_runtime_ms"], 900.0)
        self.assertEqual(payload["metrics"]["incumbent_memory_mib"], 640.0)
        self.assertEqual(payload["metrics"]["candidate_memory_mib"], 480.0)
        self.assertAlmostEqual(payload["metrics"]["max_error_mm"], 0.0025, places=7)
        self.assertEqual(payload["metrics"]["regression_count"], 0)
        self.assertEqual(payload["metrics"]["repeat_count"], 4)
        self.assertEqual(payload["metrics"]["feature_parity_pct"], 100.0)

        # Fallback to preview when iteration is missing
        preview_only = _lab_report(
            summary={
                "preview": {"blender": 2400.0, "baku": 1500.0, "paired_change_pct": -37.5},
                "rss_mib": {"blender": 640.0, "baku": 480.0, "paired_change_pct": -25.0},
            }
        )
        fb = stack.from_lab(preview_only)
        self.assertEqual(fb["metrics"]["incumbent_runtime_ms"], 2400.0)
        self.assertEqual(fb["metrics"]["candidate_runtime_ms"], 1500.0)

        # Failed pair marks tolerance_pass False, increments regression_count, lowers parity
        failed = _lab_report(passed_pairs=3, requested_pairs=4, blocked=["Inspect shed round 2."])
        fp = stack.from_lab(failed)
        self.assertFalse(fp["metrics"]["tolerance_pass"])
        self.assertEqual(fp["metrics"]["regression_count"], 1)
        self.assertEqual(fp["metrics"]["feature_parity_pct"], 75.0)
        with tempfile.TemporaryDirectory() as tmp:
            rec = stack.record_candidate(Path(tmp).resolve(), fp)
            self.assertEqual(rec["gate_status"], "blocked")

        # Invalid lab payloads
        for bad in (
            _lab_report(summary={}),
            _lab_report(passed_pairs=5, requested_pairs=4),
            _lab_report(summary={"iteration": {"blender": 10.0, "baku": 5.0}, "rss_mib": {"blender": 10.0}}),
            _lab_report(
                summary={
                    "iteration": {"blender": 10.0, "a": 5.0, "b": 4.0},
                    "rss_mib": {"blender": 10.0, "a": 5.0, "b": 4.0},
                }
            ),
        ):
            with self.assertRaises(ValueError):
                stack.from_lab(bad)

    def test_cli_record_importers_guards_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            home.mkdir()

            vet_file = root / "vet_decision.json"
            vet_file.write_text(json.dumps(_vet_decision()), encoding="utf-8")

            lab_file = root / "lab_decision.json"
            lab_file.write_text(json.dumps(_lab_report()), encoding="utf-8")

            direct_file = root / "direct.json"
            direct_file.write_text(json.dumps(_payload()), encoding="utf-8")

            dup_file = root / "dup.json"
            dup_file.write_text('{"candidate": {}, "candidate": {}}', encoding="utf-8")

            big_direct = root / "big_direct.json"
            big_direct.write_bytes(b" " * (stack.MAX_JSON_BYTES + 1))

            mid_vet = root / "mid_vet.json"
            padded_vet = json.dumps(_vet_decision())
            mid_vet.write_bytes(padded_vet.encode("utf-8") + b" " * (stack.MAX_JSON_BYTES + 100 - len(padded_vet)))

            big_report = root / "big_report.json"
            big_report.write_bytes(b" " * (stack.MAX_REPORT_BYTES + 1))

            def _run_cli(argv: list[str]) -> dict:
                args = _parse_stack_args(argv)
                buf = io.StringIO()
                with patch.object(core, "data_root", return_value=home), redirect_stdout(buf):
                    rc = stack.run(args)
                self.assertEqual(rc, 0)
                return json.loads(buf.getvalue())

            # --from-vet happy path
            r_vet = _run_cli([
                "stack", "record", str(vet_file), "--from-vet",
                "--slot", "mesh_compiler", "--incumbent", "openscad",
                "--incumbent-ms", "1200", "--candidate-ms", "480",
                "--incumbent-mib", "300", "--candidate-mib", "150",
                "--json",
            ])
            self.assertEqual(r_vet["evidence_kind"], "vet_decision")
            self.assertEqual(r_vet["status"], "superior_candidate")

            # --from-vet accepts report > 64 KiB and <= 1 MiB
            r_mid = _run_cli([
                "stack", "record", str(mid_vet), "--from-vet",
                "--slot", "mesh_compiler", "--incumbent", "openscad",
                "--incumbent-ms", "1200", "--candidate-ms", "480",
                "--incumbent-mib", "300", "--candidate-mib", "150",
            ])
            self.assertEqual(r_mid["evidence_kind"], "vet_decision")

            # --from-lab happy path
            r_lab = _run_cli(["stack", "record", str(lab_file), "--from-lab", "--json"])
            self.assertEqual(r_lab["evidence_kind"], "lab_campaign")
            self.assertEqual(r_lab["slot"], "renderer")
            self.assertEqual(r_lab["incumbent_id"], "blender")
            self.assertEqual(r_lab["status"], "superior_candidate")

            # Direct JSON still works unchanged
            r_dir = _run_cli(["stack", "record", str(direct_file), "--json"])
            self.assertEqual(r_dir["evidence_kind"], "vet_decision")

            # Verify persisted ledger integrity and count
            records = stack.list_records(home)
            self.assertEqual(len(records), 4)
            self.assertTrue(stack.verify(home)["ok"])

            # Mutually exclusive flags rejected by argparse
            with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
                with patch("sys.stderr", io.StringIO()):
                    _parse_stack_args(["stack", "record", str(vet_file), "--from-vet", "--from-lab"])

            # Missing required flags for --from-vet
            with self.assertRaises(ValueError):
                _run_cli(["stack", "record", str(vet_file), "--from-vet", "--slot", "mesh_compiler"])

            # Disallowed timing flags on --from-lab and direct JSON
            with self.assertRaises(ValueError):
                _run_cli(["stack", "record", str(lab_file), "--from-lab", "--incumbent-ms", "100"])
            with self.assertRaises(ValueError):
                _run_cli(["stack", "record", str(direct_file), "--slot", "mesh_compiler"])

            # Duplicate-key JSON rejected
            with self.assertRaises(ValueError):
                _run_cli([
                    "stack", "record", str(dup_file), "--from-vet",
                    "--slot", "mesh_compiler", "--incumbent", "openscad",
                    "--incumbent-ms", "100", "--candidate-ms", "50",
                    "--incumbent-mib", "100", "--candidate-mib", "50",
                ])
            with self.assertRaises(ValueError):
                _run_cli(["stack", "record", str(dup_file), "--from-lab"])

            # Oversized files rejected
            with self.assertRaises(ValueError):
                _run_cli(["stack", "record", str(big_direct)])
            with self.assertRaises(ValueError):
                _run_cli([
                    "stack", "record", str(big_report), "--from-vet",
                    "--slot", "mesh_compiler", "--incumbent", "openscad",
                    "--incumbent-ms", "100", "--candidate-ms", "50",
                    "--incumbent-mib", "100", "--candidate-mib", "50",
                ])
            with self.assertRaises(ValueError):
                _run_cli(["stack", "record", str(big_report), "--from-lab"])

    def test_adapter_adoption_mode_thresholds_and_legacy_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            home.mkdir()

            # 75% parity is comparable (not blocked) in adapter mode
            comp = stack.record_candidate(
                home,
                _payload(
                    adoption_mode="adapter",
                    metrics={
                        "candidate_runtime_ms": 1150.0,
                        "candidate_memory_mib": 300.0,
                        "feature_parity_pct": 75.0,
                        "repeat_count": 2,
                    },
                ),
            )
            self.assertEqual(comp["adoption_mode"], "adapter")
            self.assertEqual(comp["status"], "comparable")
            self.assertTrue(any(c["id"] == "adapter_handoff" for c in comp["checklist"]))

            # Below 60% parity is still blocked in adapter mode
            low_parity = stack.record_candidate(
                home,
                _payload(
                    adoption_mode="adapter",
                    metrics={"feature_parity_pct": 59.9},
                ),
            )
            self.assertEqual(low_parity["status"], "blocked")
            self.assertTrue(any("adapter floor" in r for r in low_parity["reasons"]))

            # 85% parity + 2.5x speedup + +50 MiB RAM (+100% relative, <= 128 MiB delta) -> superior_candidate
            sup = stack.record_candidate(
                home,
                _payload(
                    adoption_mode="adapter",
                    metrics={
                        "incumbent_runtime_ms": 1000.0,
                        "candidate_runtime_ms": 400.0,
                        "incumbent_memory_mib": 50.0,
                        "candidate_memory_mib": 100.0,
                        "feature_parity_pct": 85.0,
                    },
                ),
            )
            self.assertEqual(sup["status"], "superior_candidate")
            self.assertEqual(sup["comparison"]["memory_delta_mib"], 50.0)

            # Same 2.5x speedup but +200 MiB RAM delta -> comparable (exceeds 128 MiB allowance)
            big_mem = stack.record_candidate(
                home,
                _payload(
                    adoption_mode="adapter",
                    metrics={
                        "incumbent_runtime_ms": 1000.0,
                        "candidate_runtime_ms": 400.0,
                        "incumbent_memory_mib": 50.0,
                        "candidate_memory_mib": 250.0,
                        "feature_parity_pct": 85.0,
                    },
                ),
            )
            self.assertEqual(big_mem["status"], "comparable")
            self.assertEqual(big_mem["comparison"]["memory_delta_mib"], 200.0)

            # Hard invariants still block in adapter mode
            for bad_override in (
                {"metrics": {"tolerance_pass": False}},
                {"metrics": {"regression_count": 1}},
                {"policy": {"offline": False}},
            ):
                blocked = stack.record_candidate(home, _payload(adoption_mode="adapter", **bad_override))
                self.assertEqual(blocked["status"], "blocked")

            # Unreviewed policy stays pending
            pending = stack.record_candidate(
                home,
                _payload(
                    adoption_mode="adapter",
                    policy={"source_verified": None},
                ),
            )
            self.assertEqual(pending["status"], "pending")

            # Invalid adoption_mode rejected
            with self.assertRaises(ValueError):
                stack.record_candidate(home, _payload(adoption_mode="magic"))

            # CLI --mode adapter works for direct JSON, --from-vet, and --from-lab
            direct_file = root / "direct_mode.json"
            direct_file.write_text(json.dumps(_payload(metrics={"feature_parity_pct": 80.0})), encoding="utf-8")
            vet_file = root / "vet_mode.json"
            vet_file.write_text(json.dumps(_vet_decision()), encoding="utf-8")
            lab_file = root / "lab_mode.json"
            lab_file.write_text(json.dumps(_lab_report()), encoding="utf-8")

            def _run_cli(argv: list[str]) -> dict:
                args = _parse_stack_args(argv)
                buf = io.StringIO()
                with patch.object(core, "data_root", return_value=home), redirect_stdout(buf):
                    rc = stack.run(args)
                self.assertEqual(rc, 0)
                return json.loads(buf.getvalue())

            r_dir = _run_cli(["stack", "record", str(direct_file), "--mode", "adapter", "--json"])
            self.assertEqual(r_dir["adoption_mode"], "adapter")
            self.assertEqual(r_dir["status"], "superior_candidate")

            r_vet = _run_cli([
                "stack", "record", str(vet_file), "--from-vet", "--mode", "adapter",
                "--slot", "mesh_compiler", "--incumbent", "openscad",
                "--incumbent-ms", "1200", "--candidate-ms", "480",
                "--incumbent-mib", "300", "--candidate-mib", "150", "--json",
            ])
            self.assertEqual(r_vet["adoption_mode"], "adapter")

            r_lab = _run_cli(["stack", "record", str(lab_file), "--from-lab", "--mode", "adapter", "--json"])
            self.assertEqual(r_lab["adoption_mode"], "adapter")

            # Legacy journal row without adoption_mode replays cleanly as drop_in
            legacy_home = root / "legacy"
            legacy_home.mkdir()
            legacy_rec = stack.record_candidate(legacy_home, _payload())
            db = legacy_home / ".cad" / stack.DB_NAME
            with closing(sqlite3.connect(db)) as con, con:
                raw_payload = con.execute("SELECT payload FROM journal WHERE seq = 1").fetchone()[0]
                event = json.loads(raw_payload)
                event["data"].pop("adoption_mode", None)
                legacy_str = json.dumps(event, sort_keys=True, separators=(",", ":"))
                legacy_digest = hashlib.sha256(f"{stack.GENESIS}\n{legacy_str}".encode("utf-8")).hexdigest()
                con.execute("UPDATE journal SET payload = ?, digest = ? WHERE seq = 1", (legacy_str, legacy_digest))
            ver = stack.verify(legacy_home)
            self.assertTrue(ver["ok"], msg=f"Legacy replay failed: {ver}")
            replayed = stack.list_records(legacy_home)
            self.assertEqual(len(replayed), 1)
            self.assertEqual(replayed[0]["id"], legacy_rec["id"])
            self.assertEqual(replayed[0]["adoption_mode"], "drop_in")
            self.assertFalse(any(c["id"] == "adapter_handoff" for c in replayed[0]["checklist"]))


if __name__ == "__main__":
    unittest.main()
