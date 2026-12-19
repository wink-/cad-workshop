"""Unit tests for the persistent 4-stage dual-engine rollout controller."""

from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests import fixtures
from workshop import rollout


class TestRolloutController(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rollout_file(self) -> Path:
        return self.home / ".cad" / rollout.ROLLOUT_FILE

    def _record_pass(
        self,
        *,
        slot: str = "mesh_compiler",
        incumbent_id: str = "openscad",
        backend_id: str = "sculta",
        stage: str = "shadow",
        fallback_used: bool = False,
        passed: bool = True,
        case_name: str = "box",
    ) -> dict:
        return rollout.record_proof(
            self.home,
            slot=slot,
            incumbent_id=incumbent_id,
            backend_id=backend_id,
            stage=stage,
            passed=passed,
            fallback_used=fallback_used,
            max_bbox_delta_mm=0.01,
            volume_delta_pct=0.02,
            incumbent_ms=100.0,
            candidate_ms=40.0,
            case_name=case_name,
        )

    def test_simultaneous_proofs_preserve_each_case(self):
        cases = [f"trial-{index}" for index in range(24)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda name: self._record_pass(case_name=name), cases))
        state = rollout.get_slot(self.home, "mesh_compiler", "openscad")
        self.assertCountEqual([p["case_name"] for p in state["proofs"]], cases)

    def test_defaults_do_not_create_files(self) -> None:
        state = rollout.get_slot(self.home, "mesh_compiler", "openscad")
        self.assertEqual(state["slot"], "mesh_compiler")
        self.assertEqual(state["incumbent_id"], "openscad")
        self.assertEqual(state["backend_id"], "openscad")
        self.assertEqual(state["stage"], "incumbent")
        self.assertEqual(state["rationale"], "")
        self.assertIsNone(state["updated_at"])
        self.assertEqual(state["history"], [])
        self.assertEqual(state["proofs"], [])
        self.assertEqual(
            state["proof_summary"],
            {
                "passes": 0,
                "failures": 0,
                "fallbacks": 0,
                "consecutive_passes": 0,
                "required_passes": rollout.REQUIRED_PROOF_PASSES,
                "ready_to_promote": False,
                "last_proof": None,
            },
        )
        self.assertFalse((self.home / ".cad").exists())

        all_state = rollout.status_all(
            self.home,
            slot_defaults={"mesh_compiler": "openscad", "renderer": "blender"},
        )
        self.assertEqual(set(all_state), {"mesh_compiler", "renderer"})
        self.assertEqual(all_state["renderer"]["incumbent_id"], "blender")
        self.assertFalse((self.home / ".cad").exists())

        blank = rollout.get_slot(self.home, "mesh_compiler")
        self.assertEqual(blank["incumbent_id"], "")
        self.assertFalse((self.home / ".cad").exists())

    def test_full_lifecycle(self) -> None:
        # incumbent -> shadow
        s1 = rollout.set_stage(
            self.home,
            slot="mesh_compiler",
            incumbent_id="openscad",
            backend_id="sculta",
            stage="shadow",
            rationale="Start shadow verification",
        )
        self.assertEqual(s1["stage"], "shadow")
        self.assertEqual(s1["backend_id"], "sculta")
        self.assertTrue(self._rollout_file().exists())

        # Record 1 pass -> canary
        p1 = self._record_pass(stage="shadow", case_name="case-1")
        self.assertEqual(p1["proof_summary"]["passes"], 1)
        self.assertEqual(p1["proof_summary"]["consecutive_passes"], 1)
        self.assertFalse(p1["proof_summary"]["ready_to_promote"])

        s2 = rollout.set_stage(
            self.home,
            slot="mesh_compiler",
            incumbent_id="openscad",
            backend_id="sculta",
            stage="canary",
            rationale="First proof passed",
        )
        self.assertEqual(s2["stage"], "canary")

        # Record 2 more passes -> promoted
        self._record_pass(stage="canary", case_name="case-2")
        p3 = self._record_pass(stage="canary", case_name="case-3")
        self.assertEqual(p3["proof_summary"]["consecutive_passes"], 3)
        self.assertTrue(p3["proof_summary"]["ready_to_promote"])

        s3 = rollout.set_stage(
            self.home,
            slot="mesh_compiler",
            incumbent_id="openscad",
            backend_id="sculta",
            stage="promoted",
            rationale="Three consecutive clean passes",
        )
        self.assertEqual(s3["stage"], "promoted")
        self.assertEqual(s3["backend_id"], "sculta")
        self.assertEqual(
            [h["to_stage"] for h in s3["history"]],
            ["shadow", "canary", "promoted"],
        )
        self.assertEqual(s3["history"][0]["from_stage"], "incumbent")
        self.assertEqual(s3["history"][1]["from_stage"], "shadow")
        self.assertEqual(s3["history"][2]["from_stage"], "canary")
        self.assertTrue(all(h["forced"] is False for h in s3["history"]))

    def test_guardrail_rejections(self) -> None:
        # canary from incumbent with 0 passes
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="canary",
            )

        # canary from shadow with 0 passes
        rollout.set_stage(
            self.home,
            slot="mesh_compiler",
            incumbent_id="openscad",
            backend_id="sculta",
            stage="shadow",
        )
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="canary",
            )

        # promoted with only 2 passes
        self._record_pass(stage="shadow", case_name="case-1")
        self._record_pass(stage="shadow", case_name="case-2")
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="promoted",
            )

        # active stage cannot target incumbent
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="openscad",
                stage="shadow",
            )

    def test_force_override(self) -> None:
        state = rollout.set_stage(
            self.home,
            slot="mesh_compiler",
            incumbent_id="openscad",
            backend_id="sculta",
            stage="promoted",
            rationale="Operator override",
            force=True,
        )
        self.assertEqual(state["stage"], "promoted")
        self.assertTrue(state["history"][-1]["forced"])
        self.assertEqual(state["proof_summary"]["consecutive_passes"], 0)
        self.assertFalse(state["proof_summary"]["ready_to_promote"])

    def test_consecutive_pass_reset_on_failure_and_fallback(self) -> None:
        self._record_pass(case_name="p1")
        self._record_pass(case_name="p2")

        # Failure resets consecutive count
        after_fail = self._record_pass(passed=False, case_name="fail-1")
        self.assertEqual(after_fail["proof_summary"]["passes"], 2)
        self.assertEqual(after_fail["proof_summary"]["failures"], 1)
        self.assertEqual(after_fail["proof_summary"]["consecutive_passes"], 0)

        # Two clean passes, then a fallback (even with passed=True) resets count
        self._record_pass(case_name="p3")
        self._record_pass(case_name="p4")
        after_fb = self._record_pass(passed=True, fallback_used=True, case_name="fb-1")
        self.assertEqual(after_fb["proof_summary"]["passes"], 4)
        self.assertEqual(after_fb["proof_summary"]["fallbacks"], 1)
        self.assertEqual(after_fb["proof_summary"]["consecutive_passes"], 0)
        self.assertFalse(after_fb["proof_summary"]["ready_to_promote"])

        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="promoted",
            )

        # Three clean passes after fallback satisfy promotion
        self._record_pass(case_name="p5")
        self._record_pass(case_name="p6")
        ready = self._record_pass(case_name="p7")
        self.assertEqual(ready["proof_summary"]["consecutive_passes"], 3)
        self.assertTrue(ready["proof_summary"]["ready_to_promote"])

    def test_backend_switch_invalidates_prior_proofs(self) -> None:
        for i in range(3):
            self._record_pass(backend_id="sculta", case_name=f"s-{i}")

        # Different backend cannot enter canary or promoted on sculta's proofs
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="other-engine",
                stage="canary",
            )
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="other-engine",
                stage="promoted",
            )

        sw = rollout.set_stage(
            self.home,
            slot="mesh_compiler",
            incumbent_id="openscad",
            backend_id="other-engine",
            stage="shadow",
        )
        self.assertEqual(sw["backend_id"], "other-engine")
        self.assertEqual(sw["proof_summary"]["passes"], 0)
        self.assertEqual(sw["proof_summary"]["consecutive_passes"], 0)
        self.assertIsNone(sw["proof_summary"]["last_proof"])

    def test_rollback_from_every_stage_preserves_proofs(self) -> None:
        for i in range(3):
            self._record_pass(stage="shadow", case_name=f"r-{i}")

        for stage in ("incumbent", "shadow", "canary", "promoted"):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage=stage,
                force=(stage == "promoted"),
            )
            rolled = rollout.rollback(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                rationale=f"Rollback from {stage}",
            )
            self.assertEqual(rolled["stage"], "incumbent")
            self.assertEqual(rolled["backend_id"], "openscad")
            self.assertEqual(len(rolled["proofs"]), 3)
            self.assertEqual(rolled["proof_summary"]["passes"], 3)
            self.assertEqual(rolled["history"][-1]["from_stage"], stage)
            self.assertEqual(rolled["history"][-1]["to_stage"], "incumbent")

    def test_history_and_proof_caps(self) -> None:
        for i in range(rollout.MAX_PROOF_HISTORY + 10):
            self._record_pass(case_name=f"cap-{i}")
        for i in range(55):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="shadow" if i % 2 == 0 else "incumbent",
                rationale=f"step {i}",
            )
        state = rollout.get_slot(self.home, "mesh_compiler", "openscad")
        self.assertEqual(len(state["proofs"]), rollout.MAX_PROOF_HISTORY)
        self.assertEqual(state["proofs"][-1]["case_name"], "cap-59")
        self.assertEqual(len(state["history"]), 50)
        self.assertEqual(state["history"][-1]["rationale"], "step 54")

    def test_validation_rejects_bad_inputs(self) -> None:
        for bad_slot in ("", "../etc", "BadSlot", "a/b", "con", "a..b"):
            with self.assertRaises(ValueError):
                rollout.set_stage(
                    self.home,
                    slot=bad_slot,
                    incumbent_id="openscad",
                    backend_id="sculta",
                    stage="shadow",
                )
        for bad_id in ("", "../bin", "BadID", "a/b", "a..b", "nul"):
            with self.assertRaises(ValueError):
                rollout.set_stage(
                    self.home,
                    slot="mesh_compiler",
                    incumbent_id=bad_id,
                    backend_id="sculta",
                    stage="shadow",
                )
            with self.assertRaises(ValueError):
                rollout.set_stage(
                    self.home,
                    slot="mesh_compiler",
                    incumbent_id="openscad",
                    backend_id=bad_id,
                    stage="shadow",
                )
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="unknown",
            )
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="shadow",
                rationale="line1\nline2",
            )
        with self.assertRaises(ValueError):
            rollout.set_stage(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="shadow",
                rationale="x" * 501,
            )
        # bool-as-number and non-finite / negative floats
        for bad_num in (True, False, float("nan"), float("inf"), -0.1):
            with self.assertRaises(ValueError):
                rollout.record_proof(
                    self.home,
                    slot="mesh_compiler",
                    incumbent_id="openscad",
                    backend_id="sculta",
                    stage="shadow",
                    passed=True,
                    max_bbox_delta_mm=bad_num,  # type: ignore[arg-type]
                )
        with self.assertRaises(ValueError):
            rollout.record_proof(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="shadow",
                passed=1,  # type: ignore[arg-type]
            )
        with self.assertRaises(ValueError):
            rollout.record_proof(
                self.home,
                slot="mesh_compiler",
                incumbent_id="openscad",
                backend_id="sculta",
                stage="shadow",
                passed=True,
                error="bad\x00err",
            )

    def test_corrupt_json_and_duplicate_keys_no_path_leak(self) -> None:
        cad_dir = self.home / ".cad"
        cad_dir.mkdir(mode=0o700)
        target = self._rollout_file()

        payloads = [
            "{not-json",
            '{"version": 1, "slots": {}, "slots": {}}',
            '{"version": 1, "slots": {"mesh_compiler": NaN}}',
            json.dumps({"version": 2, "slots": {}}),
            json.dumps({"version": 1, "slots": {"mesh_compiler": {}}}),
        ]
        for raw in payloads:
            target.write_text(raw, encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                rollout.status_all(self.home)
            self.assertNotIn(str(self.home), str(ctx.exception))
            self.assertNotIn(self.home.name, str(ctx.exception))

    def test_linked_file_rejected_without_path_leak(self) -> None:
        cad_dir = self.home / ".cad"
        cad_dir.mkdir(mode=0o700)
        decoy = self.home / "decoy.json"
        decoy.write_text('{"version": 1, "slots": {}}', encoding="utf-8")
        target = self._rollout_file()
        fixtures.link_path(target, decoy)
        with self.assertRaises(ValueError) as ctx:
            rollout.get_slot(self.home, "mesh_compiler", "openscad")
        self.assertNotIn(str(self.home), str(ctx.exception))
        self.assertNotIn(self.home.name, str(ctx.exception))

    def test_linked_cad_dir_rejected_without_path_leak(self) -> None:
        real_dir = self.home / "real_cad"
        real_dir.mkdir(mode=0o700)
        cad_dir = self.home / ".cad"
        fixtures.link_path(cad_dir, real_dir)
        with self.assertRaises(ValueError) as ctx:
            rollout.status_all(self.home)
        self.assertNotIn(str(self.home), str(ctx.exception))
        self.assertNotIn(self.home.name, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
