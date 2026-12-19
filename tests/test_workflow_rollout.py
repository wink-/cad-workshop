"""Tests for staged dual-engine rollout integration in part workflow, stack API, and CLI."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from workshop import adapters, core, rollout, stack
from workshop.parts import catalog, design, geometry, workflow


def _make_part_project(root: Path, name: str = "demo_spacer") -> Path:
    folder = root / "projects" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.toml").write_text(
        design.starter(name, "spacer", "M4"), encoding="utf8"
    )
    return folder


def _parse_stack_cli(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="cad")
    sub = parser.add_subparsers(dest="command", required=True)
    stack.register(sub)
    return parser.parse_args(argv)


def _record_passes(home: Path, backend_id: str, count: int) -> None:
    for idx in range(count):
        rollout.record_proof(
            home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id=backend_id,
            stage="shadow",
            passed=True,
            fallback_used=False,
            max_bbox_delta_mm=0.0,
            volume_delta_pct=0.0,
            incumbent_ms=10.0,
            candidate_ms=8.0,
            case_name=f"case_{idx}",
        )


def _fake_candidate_copy(backend_id: str, folder: Path, nominal, printable) -> dict:
    geometry.export(folder, nominal, printable)
    return {
        "backend": backend_id,
        "elapsed_ms": 12.5,
        "files": ["model.step", "print.3mf", "print.stl"],
    }


def _fake_candidate_fail_with_partial(
    _backend_id: str, folder: Path, _nominal, _printable
) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "model.step").write_text("partial", encoding="utf8")
    (folder / "print.3mf").write_text("partial", encoding="utf8")
    (folder / "print.stl").write_text("partial", encoding="utf8")
    raise RuntimeError(f"boom near {Path.home() / 'secret' / 'part.step'}")


class WorkflowRolloutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.folder = _make_part_project(self.home)
        self._patch_root = patch.object(core, "data_root", return_value=self.home)
        self._patch_root.start()

    def tearDown(self) -> None:
        self._patch_root.stop()
        self._tmp.cleanup()

    def test_incumbent_stage_unchanged_and_creates_no_rollout_file(self) -> None:
        dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        self.assertNotIn("rollout", report)
        self.assertFalse((self.home / ".cad" / rollout.ROLLOUT_FILE).exists())
        disk_report = json.loads((dest / "checks.json").read_text(encoding="utf8"))
        self.assertNotIn("rollout", disk_report)
        val_dest, val_report, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)
        self.assertNotIn("rollout", val_report)

    def test_shadow_passing_records_parity_proof_and_validates(self) -> None:
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="shadow",
            rationale="Start shadow trial",
        )
        with patch.object(
            adapters, "export_part_with_adapter", side_effect=_fake_candidate_copy
        ) as mock_export:
            dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        self.assertEqual(mock_export.call_count, 1)
        self.assertEqual(mock_export.call_args.args[0], "solidcraft")

        meta = report["rollout"]
        self.assertEqual(meta["slot"], "brep_kernel")
        self.assertEqual(meta["stage"], "shadow")
        self.assertEqual(meta["backend"], "build123d")
        self.assertEqual(meta["shadow_backend"], "solidcraft")
        self.assertTrue(meta["shadow_parity"]["passed"])
        self.assertEqual(meta["shadow_parity"]["max_bbox_delta_mm"], 0.0)
        self.assertEqual(meta["shadow_parity"]["volume_delta_pct"], 0.0)
        self.assertEqual(meta["shadow_parity"]["error"], "")

        state = rollout.get_slot(self.home, "brep_kernel", "build123d")
        self.assertEqual(state["proof_summary"]["passes"], 1)
        self.assertEqual(state["proof_summary"]["failures"], 0)
        self.assertEqual(state["proofs"][-1]["stage"], "shadow")
        self.assertEqual(state["proofs"][-1]["case_name"], self.folder.name)

        val_dest, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)

    def test_shadow_candidate_failure_preserves_incumbent_build_and_redacts_path(self) -> None:
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="shadow",
        )
        with patch.object(
            adapters,
            "export_part_with_adapter",
            side_effect=_fake_candidate_fail_with_partial,
        ):
            dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)

        meta = report["rollout"]
        self.assertEqual(meta["stage"], "shadow")
        self.assertEqual(meta["backend"], "build123d")
        self.assertFalse(meta["shadow_parity"]["passed"])
        self.assertNotIn(str(Path.home()), meta["shadow_parity"]["error"])
        self.assertIn("boom near", meta["shadow_parity"]["error"])

        state = rollout.get_slot(self.home, "brep_kernel", "build123d")
        self.assertEqual(state["proof_summary"]["failures"], 1)
        self.assertFalse(state["proofs"][-1]["passed"])
        self.assertFalse(state["proofs"][-1]["fallback_used"])
        self.assertNotIn(str(Path.home()), state["proofs"][-1]["error"])

        val_dest, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)

    def test_canary_passing_uses_candidate_and_validates(self) -> None:
        _record_passes(self.home, "solidcraft", 1)
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="canary",
        )
        with patch.object(
            adapters, "export_part_with_adapter", side_effect=_fake_candidate_copy
        ) as mock_export:
            dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        self.assertEqual(mock_export.call_count, 1)
        self.assertEqual(
            report["rollout"],
            {
                "slot": "brep_kernel",
                "stage": "canary",
                "backend": "solidcraft",
                "fallback_used": False,
            },
        )
        state = rollout.get_slot(self.home, "brep_kernel", "build123d")
        self.assertEqual(state["proof_summary"]["passes"], 2)
        self.assertEqual(state["proofs"][-1]["stage"], "canary")
        self.assertEqual(state["proofs"][-1]["candidate_ms"], 12.5)

        val_dest, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)

    def test_canary_failure_falls_back_to_build123d_and_validates(self) -> None:
        _record_passes(self.home, "solidcraft", 1)
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="canary",
        )
        with patch.object(
            adapters,
            "export_part_with_adapter",
            side_effect=_fake_candidate_fail_with_partial,
        ):
            dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)

        meta = report["rollout"]
        self.assertEqual(meta["slot"], "brep_kernel")
        self.assertEqual(meta["stage"], "canary")
        self.assertEqual(meta["backend"], "build123d")
        self.assertEqual(meta["attempted_backend"], "solidcraft")
        self.assertTrue(meta["fallback_used"])
        self.assertNotIn(str(Path.home()), meta["fallback_reason"])
        self.assertIn("boom near", meta["fallback_reason"])

        state = rollout.get_slot(self.home, "brep_kernel", "build123d")
        self.assertEqual(state["proof_summary"]["fallbacks"], 1)
        self.assertEqual(state["proof_summary"]["consecutive_passes"], 0)
        self.assertTrue(state["proofs"][-1]["fallback_used"])
        self.assertFalse(state["proofs"][-1]["passed"])
        self.assertIsNotNone(state["proofs"][-1]["incumbent_ms"])
        self.assertNotIn(str(Path.home()), state["proofs"][-1]["error"])

        val_dest, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)

    def test_failed_canary_and_fallback_reset_promotion_without_publishing(self) -> None:
        _record_passes(self.home, "solidcraft", rollout.REQUIRED_PROOF_PASSES)
        rollout.set_stage(
            self.home, slot="brep_kernel", incumbent_id="build123d",
            backend_id="solidcraft", stage="canary",
        )
        with (
            patch.object(adapters, "export_part_with_adapter", side_effect=_fake_candidate_fail_with_partial),
            patch.object(workflow.geometry, "export", side_effect=ValueError("invalid geometry")),
            self.assertRaisesRegex(ValueError, "Fallback failed.*invalid geometry"),
        ):
            workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        self.assertFalse(list((self.folder / "out").glob("build-*")))
        state = rollout.get_slot(self.home, "brep_kernel", "build123d")
        self.assertFalse(state["proof_summary"]["ready_to_promote"])
        self.assertEqual(state["proof_summary"]["consecutive_passes"], 0)
        self.assertIn("invalid geometry", state["proofs"][-1]["error"])
        self.assertIn("boom near", state["proofs"][-1]["error"])

    def test_promoted_passing_and_failure_hints_rollback(self) -> None:
        _record_passes(self.home, "solidcraft", rollout.REQUIRED_PROOF_PASSES)
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="promoted",
        )
        with patch.object(
            adapters, "export_part_with_adapter", side_effect=_fake_candidate_copy
        ):
            dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        self.assertEqual(
            report["rollout"],
            {
                "slot": "brep_kernel",
                "stage": "promoted",
                "backend": "solidcraft",
                "fallback_used": False,
            },
        )
        val_dest, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)

        with patch.object(
            adapters,
            "export_part_with_adapter",
            side_effect=_fake_candidate_fail_with_partial,
        ):
            with self.assertRaises(ValueError) as ctx:
                workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        msg = str(ctx.exception)
        self.assertIn("cad stack rollout rollback brep_kernel", msg)
        self.assertNotIn(str(Path.home()), msg)

        state = rollout.get_slot(self.home, "brep_kernel", "build123d")
        self.assertEqual(state["proofs"][-1]["stage"], "promoted")
        self.assertFalse(state["proofs"][-1]["passed"])
        self.assertFalse(state["proofs"][-1]["fallback_used"])

    def test_validate_rejects_corrupted_rollout_metadata(self) -> None:
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="shadow",
        )
        with patch.object(
            adapters, "export_part_with_adapter", side_effect=_fake_candidate_copy
        ):
            dest, _ = workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        checks_path = dest / "checks.json"
        data = json.loads(checks_path.read_text(encoding="utf8"))
        original = data["rollout"]
        for meta in (
            {"slot": "other", "stage": "shadow"},
            {"slot": "brep_kernel", "stage": "shadow"},
            {**original, "shadow_backend": "other"},
            {**original, "shadow_parity": {**original["shadow_parity"], "volume_delta_pct": 10}},
            {**original, "proof_not_recorded": {}},
            dict(slot="brep_kernel", stage="canary", backend="build123d", fallback_used=False),
            dict(slot="brep_kernel", stage="promoted", backend="solidcraft", fallback_used=True),
        ):
            with self.subTest(meta=meta), self.assertRaisesRegex(ValueError, "engine record"):
                data["rollout"] = meta
                checks_path.write_text(json.dumps(data, indent=2), encoding="utf8")
                workflow.validate(self.folder)

    def test_out_of_workspace_build_stays_on_incumbent_and_never_records(self) -> None:
        _record_passes(self.home, "solidcraft", 1)
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="canary",
        )
        before_count = len(rollout.get_slot(self.home, "brep_kernel", "build123d")["proofs"])
        with tempfile.TemporaryDirectory() as other_tmp:
            external_folder = _make_part_project(Path(other_tmp).resolve(), "external_spacer")
            with patch.object(
                adapters,
                "export_part_with_adapter",
                side_effect=AssertionError("candidate must not run outside workspace"),
            ):
                dest, report = workflow.build(external_folder, catalog.DEFAULT_PROFILE)
            self.assertNotIn("rollout", report)
            val_dest, val_report, *_ = workflow.validate(external_folder)
            self.assertEqual(val_dest, dest)
            self.assertNotIn("rollout", val_report)
        after_count = len(rollout.get_slot(self.home, "brep_kernel", "build123d")["proofs"])
        self.assertEqual(after_count, before_count)

    def test_session_scopes_rollout_to_session_home_in_demo_mode(self) -> None:
        from workshop import machine
        from workshop.app import Session

        _record_passes(self.home, "solidcraft", 1)
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="canary",
        )
        before_count = len(rollout.get_slot(self.home, "brep_kernel", "build123d")["proofs"])
        with tempfile.TemporaryDirectory() as demo_tmp:
            demo_home = Path(demo_tmp).resolve()
            demo_folder = _make_part_project(demo_home, "demo_part")
            session = Session(demo_home, machine.defaults(), demo=True)
            with patch.object(
                adapters,
                "export_part_with_adapter",
                side_effect=AssertionError("demo session must not inherit personal canary"),
            ):
                built_in_demo = {}
                with rollout.active_home(session.home):
                    _, built_in_demo = workflow.build(demo_folder, catalog.DEFAULT_PROFILE)
            self.assertNotIn("rollout", built_in_demo)
            self.assertFalse((demo_home / ".cad" / rollout.ROLLOUT_FILE).exists())
        after_count = len(rollout.get_slot(self.home, "brep_kernel", "build123d")["proofs"])
        self.assertEqual(after_count, before_count)

    def test_proof_write_failure_never_breaks_build(self) -> None:
        _record_passes(self.home, "solidcraft", 1)
        rollout.set_stage(
            self.home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id="solidcraft",
            stage="canary",
        )
        with (
            patch.object(adapters, "export_part_with_adapter", side_effect=_fake_candidate_copy),
            patch.object(
                rollout,
                "record_proof",
                side_effect=ValueError("Failed to write rollout state file (.cad/stack_rollouts.json)"),
            ),
        ):
            dest, report = workflow.build(self.folder, catalog.DEFAULT_PROFILE)
        self.assertIn("rollout", report)
        self.assertEqual(report["rollout"]["backend"], "solidcraft")
        self.assertIn("Failed to write rollout state file", report["rollout"]["proof_not_recorded"])
        val_dest, val_report, *_ = workflow.validate(self.folder)
        self.assertEqual(val_dest, dest)
        self.assertIn("proof_not_recorded", val_report["rollout"])


class StackRolloutApiAndCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_overview_includes_rollouts_and_adapters_zero_subprocess(self) -> None:
        def _boom(*_a, **_kw):
            raise AssertionError("subprocess must not be launched")

        with (
            patch.object(subprocess, "run", side_effect=_boom),
            patch.object(subprocess, "Popen", side_effect=_boom),
            patch.object(subprocess, "check_output", side_effect=_boom),
        ):
            out = stack.overview(self.home)

        self.assertIn("rollouts", out)
        self.assertIn("adapters", out)
        self.assertEqual(out["rollouts"]["brep_kernel"]["stage"], "incumbent")
        self.assertEqual(out["rollouts"]["mesh_compiler"]["stage"], "incumbent")
        ids = {item["id"] for item in out["adapters"]}
        self.assertTrue({"build123d", "solidcraft", "openscad", "sculta"} <= ids)
        self.assertFalse((self.home / ".cad" / rollout.ROLLOUT_FILE).exists())

    def test_dispatch_rollout_actions_and_validation_guards(self) -> None:
        status_all = stack.dispatch(
            self.home, {"op": "stack-benchmarks", "action": "rollout_status"}
        )
        self.assertIn("brep_kernel", status_all["rollouts"])
        self.assertIn("mesh_compiler", status_all["rollouts"])

        status_one = stack.dispatch(
            self.home,
            {"op": "stack-benchmarks", "action": "rollout_status", "slot": "brep_kernel"},
        )
        self.assertEqual(list(status_one["rollouts"]), ["brep_kernel"])
        self.assertTrue(all(a["slot"] == "brep_kernel" for a in status_one["adapters"]))

        updated = stack.dispatch(
            self.home,
            {
                "op": "stack-benchmarks",
                "action": "rollout_set",
                "slot": "brep_kernel",
                "backend_id": "solidcraft",
                "stage": "shadow",
                "rationale": "Begin parity check",
            },
        )
        self.assertEqual(updated["stage"], "shadow")
        self.assertEqual(updated["backend_id"], "solidcraft")

        rolled = stack.dispatch(
            self.home,
            {
                "op": "stack-benchmarks",
                "action": "rollout_rollback",
                "slot": "brep_kernel",
                "rationale": "Revert test",
            },
        )
        self.assertEqual(rolled["stage"], "incumbent")
        self.assertEqual(rolled["backend_id"], "build123d")

        # Reject unknown slot, unknown backend, and extra path keys
        bad_payloads = [
            {"op": "stack-benchmarks", "action": "rollout_status", "slot": "unknown_slot"},
            {"op": "stack-benchmarks", "action": "rollout_status", "slot": None},
            {"op": "stack-benchmarks", "action": "rollout_status", "path": "C:/evil"},
            {
                "op": "stack-benchmarks",
                "action": "rollout_set",
                "slot": "brep_kernel",
                "backend_id": "not_registered",
                "stage": "shadow",
            },
            {
                "op": "stack-benchmarks",
                "action": "rollout_set",
                "slot": "unknown_slot",
                "backend_id": "solidcraft",
                "stage": "shadow",
            },
            {
                "op": "stack-benchmarks",
                "action": "rollout_set",
                "slot": "brep_kernel",
                "backend_id": "solidcraft",
                "stage": "shadow",
                "executable": "C:/evil.exe",
            },
            {
                "op": "stack-benchmarks",
                "action": "rollout_rollback",
                "slot": "brep_kernel",
                "path": "C:/evil",
            },
            {
                "op": "stack-benchmarks",
                "action": "rollout_rollback",
                "slot": "bad_slot",
            },
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    stack.dispatch(self.home, payload)

    def test_studio_proof_only_accepts_a_registered_candidate_and_fixed_fixture(self):
        request = dict(op="stack-benchmarks", action="rollout_prove",
                       slot="mesh_compiler", backend_id="sculta")
        with patch.object(adapters, "prove_mesh_compiler", return_value={
            "passed": True, "max_bbox_delta_mm": 0, "volume_delta_pct": 0,
            "comparison_basis": "analytical_vs_candidate",
        }) as test:
            for extra in ({"executable": "other"}, {"source": "box(1,2,3)"},
                          {"force": True}, {"stage": "promoted"}, {"slot": "renderer"},
                          {"backend_id": "openscad"}, {"backend_id": "custom"}):
                with self.assertRaises(ValueError):
                    stack.dispatch(self.home, request | extra)
            test.assert_not_called()
            result = stack.dispatch(self.home, request, demo=True)
            test.assert_called_once_with("sculta")
        self.assertTrue(result["passed"])
        self.assertEqual(result["rollout"]["stage"], "incumbent")
        self.assertEqual(result["rollout"]["proof_summary"]["passes"], 1)

    def test_demo_isolation_does_not_write_personal_cad_dir(self) -> None:
        with tempfile.TemporaryDirectory() as personal_tmp, tempfile.TemporaryDirectory() as demo_tmp:
            personal_home = Path(personal_tmp).resolve()
            demo_home = Path(demo_tmp).resolve()
            with patch.object(core, "data_root", return_value=personal_home):
                stack.dispatch(
                    demo_home,
                    {
                        "op": "stack-benchmarks",
                        "action": "rollout_set",
                        "slot": "brep_kernel",
                        "backend_id": "solidcraft",
                        "stage": "shadow",
                    },
                    demo=True,
                )
            self.assertFalse((personal_home / ".cad" / rollout.ROLLOUT_FILE).exists())
            self.assertTrue((demo_home / ".cad" / rollout.ROLLOUT_FILE).is_file())

    def test_cli_rollout_status_set_prove_and_rollback(self) -> None:
        with patch.object(core, "data_root", return_value=self.home):
            # status
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = stack.run(_parse_stack_cli(["stack", "rollout", "status", "--json"]))
            self.assertEqual(rc, 0)
            status_out = json.loads(buf.getvalue())
            self.assertEqual(status_out["rollouts"]["brep_kernel"]["stage"], "incumbent")

            # set -> shadow
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = stack.run(
                    _parse_stack_cli(
                        [
                            "stack",
                            "rollout",
                            "set",
                            "brep_kernel",
                            "--backend",
                            "solidcraft",
                            "--stage",
                            "shadow",
                            "--rationale",
                            "CLI test",
                            "--json",
                        ]
                    )
                )
            self.assertEqual(rc, 0)
            set_out = json.loads(buf.getvalue())
            self.assertEqual(set_out["stage"], "shadow")

            # prove (mocked candidate copying incumbent export for fast deterministic test)
            buf = io.StringIO()
            orig_export = adapters.export_part_with_adapter

            def _mock_export(backend_id: str, folder: Path, nominal, printed) -> dict:
                if backend_id == "solidcraft":
                    return _fake_candidate_copy(backend_id, folder, nominal, printed)
                return orig_export(backend_id, folder, nominal, printed)

            with (
                patch.object(adapters, "export_part_with_adapter", side_effect=_mock_export),
                redirect_stdout(buf),
            ):
                rc = stack.run(
                    _parse_stack_cli(
                        [
                            "stack",
                            "rollout",
                            "prove",
                            "brep_kernel",
                            "--backend",
                            "solidcraft",
                            "--json",
                        ]
                    )
                )
            self.assertEqual(rc, 0)
            prove_out = json.loads(buf.getvalue())
            self.assertEqual(prove_out["case_name"], "synthetic_plate_m4")
            self.assertTrue(prove_out["comparison"]["passed"])
            self.assertTrue(prove_out["passed"])
            self.assertEqual(prove_out["comparison_basis"], "incumbent_vs_candidate")
            self.assertEqual(prove_out["incumbent_id"], "build123d")
            self.assertEqual(prove_out["rollout"]["proof_summary"]["passes"], 1)

            # prove unsupported slot raises ValueError
            with self.assertRaises(ValueError):
                stack.run(
                    _parse_stack_cli(
                        [
                            "stack",
                            "rollout",
                            "prove",
                            "renderer",
                            "--backend",
                            "blender",
                            "--json",
                        ]
                    )
                )

            # rollback
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = stack.run(
                    _parse_stack_cli(
                        [
                            "stack",
                            "rollout",
                            "rollback",
                            "brep_kernel",
                            "--rationale",
                            "Done testing",
                            "--json",
                        ]
                    )
                )
            self.assertEqual(rc, 0)
            rb_out = json.loads(buf.getvalue())
            self.assertEqual(rb_out["stage"], "incumbent")
            self.assertEqual(rb_out["backend_id"], "build123d")
            # Proof history preserved across rollback
            self.assertEqual(len(rb_out["proofs"]), 1)

    def test_failed_proof_has_nonzero_exit_code_and_preserves_evidence(self):
        with patch.object(core, "data_root", return_value=self.home):
            with self.assertRaisesRegex(ValueError, "candidate backend"):
                stack._rollout_prove(self.home, "brep_kernel", "build123d")
            for slot, backend in (("brep_kernel", "solidcraft"), ("mesh_compiler", "sculta")):
                output = io.StringIO()
                with (
                    patch.object(getattr(adapters, backend), "find_cli", return_value=None),
                    redirect_stdout(output),
                ):
                    code = stack.run(_parse_stack_cli([
                        "stack", "rollout", "prove", slot, "--backend", backend, "--json",
                    ]))
                self.assertNotEqual(code, 0)
                result = json.loads(output.getvalue())
                self.assertFalse(result["passed"])
                self.assertTrue(result["error"])
                self.assertEqual(result["rollout"]["proof_summary"]["failures"], 1)


if __name__ == "__main__":
    unittest.main()
