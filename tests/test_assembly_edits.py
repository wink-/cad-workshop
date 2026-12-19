"""Synthetic two-bay enclosure, real mesh processing, no model or compiler needed."""

import copy
import json
import re
import shutil
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workshop import core, machine
from workshop.adapters import sculta as sculta_adapter
from workshop.app import (
    Session,
    assembly_edits,
    edit_plan,
    enclosure,
    mesh_assembly,
    projects,
)
from workshop.intelligence import edit_providers
from workshop.review.records import sha


def boxes(intervals, depth, height):
    triangles = []
    for a, b in intervals:
        points = [
            (x, y, z)
            for z in (0, height)
            for x, y in ((a, 0), (b, 0), (b, depth), (a, depth))
        ]
        for i, j, k, last in (
            (3, 2, 1, 0),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ):
            for t in ((i, j, k), (i, k, last)):
                triangles.append(
                    struct.pack("<12x9f2x", *(v for idx in t for v in points[idx]))
                )
    return b" " * 80 + struct.pack("<I", len(triangles)) + b"".join(triangles)


def solids(count=5, height=40):
    slots = [4 + i * 40 / (count - 1) for i in range(count)]
    return [
        boxes([(0, 5)], 5, 3),
        *[boxes([(0, 60)], 10, height - 4)] * 2,
        *[boxes([(0, 60)], height - 4, 2)] * 2,
        boxes([(0, 60)], 10, 4),
        boxes(
            list(zip([0] + [s + 2 for s in slots], slots + [60], strict=True)), 10, 4
        ),
    ]


def compile_fixture(source, names):
    count, height = map(float, re.findall(rb"[\d.]+", source)[:2])
    parts = solids(int(count), height)
    return {name: parts[int(name[-1])] for name in names}


class AssemblyEdits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls._template_root = Path(tmp.name) / "fixture"
        src = cls._template_root / "src"
        src.mkdir(parents=True)
        manifest = dict(
            name="fixture",
            title="Private title",
            revision="b" * 40,
            bed_mm=[100, 100],
            size_mm=[120, 12, 40],
            parts=[],
        )
        for i, (role, raw) in enumerate(zip(enclosure.ROLES, solids(), strict=True)):
            filename = f"part{i}.stl"
            (src / filename).write_bytes(raw)
            y, z, axes = {
                "lid": (10, 40, [1, -2, -3]),
                "panel": (12, 0, [1, -3, 2]),
            }.get(role, (0, 0, [1, 2, 3]))
            manifest["parts"].append(
                dict(
                    file=filename,
                    label=f"Part {i}",
                    role=role,
                    sha256=sha(raw),
                    offset=[60 if i % 2 == 0 else 0, y, z],
                    explode=[0, 0, 10],
                    axes=axes,
                )
            )
        data = json.dumps(manifest).encode()
        (src / "assembly.json").write_bytes(data)
        (src / "master.scad").write_bytes(b"// Original")
        cls._profile = dict(
            master="master.scad",
            source_sha=sha(b"// Original"),
            manifest_sha=sha(data),
            selectors=[f"part{i}" for i in range(7)],
            template="n=@vent_count@;h=@height_mm@;l=@lid_mm@;w=@vent_width_mm@;",
            limits=dict(
                height_mm=[40, 90],
                lid_mm=[4, 8],
                vent_count=[3, 15],
                vent_width_mm=[2, 5],
            ),
            defaults=dict(height_mm=40, lid_mm=4, vent_count=5, vent_width_mm=2),
            vent_span_mm=40,
            min_web_mm=1,
            min_base_mm=36,
            vent_origin=[4, 4],
        )
        (src / "edit-profile.json").write_bytes(json.dumps(cls._profile).encode())
        mesh_assembly.build(cls._template_root)

    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(core, "data_root", return_value=home))
        self.root = home / "projects" / "fixture"
        self.src = self.root / "src"
        shutil.copytree(self._template_root, self.root)
        self.profile = copy.deepcopy(self._profile)
        self.compiler = self.enterContext(
            patch.object(
                enclosure.scad_runtime, "compile_parts", side_effect=compile_fixture
            )
        )
        self.send = self.enterContext(
            patch.object(edit_providers, "generate", return_value='{"vent_count":6}')
        )
        self.session = Session(home, machine.defaults())
        self.refresh()

    def refresh(self):
        info = projects.projects(self.root.parent)[0]
        self.scope = {key: info[key] for key in assembly_edits.IDENTITY}
        return info

    def call(self, action, **kwargs):
        return self.session.dispatch(
            dict(self.scope, op="assembly-edit", action=action, **kwargs)
        )

    def plan(self, message="add 1 vent", previous=None, provider="offline"):
        return self.call(
            "prepare",
            message=message,
            provider=provider,
            model=edit_providers.MODELS.get(provider, ""),
            previous=previous,
        )

    def test_project_start_is_a_name_in_the_authenticated_dashboard(self):
        with self.assertRaises(ValueError):
            Session(self.root.parent.parent, machine.defaults(), project="../fixture")
        session = Session(
            self.root.parent.parent, machine.defaults(), project="fixture"
        )
        self.assertEqual(
            session.dispatch({"op": "dashboard"})["start_project"], "fixture"
        )

    def test_real_mesh_follow_up_approval_restore_and_stale_tokens(self):
        original = self.scope.copy()
        first = self.plan()
        self.assertEqual(first["changed"], ["Part 6"])
        self.assertEqual(first["checks"]["overlap"], {})
        self.assertEqual(first["checks"]["web_mm"], 6)
        second = self.plan("Make the enclosure 12 mm taller", first["token"])
        self.assertEqual(second["info"]["size_mm"], [120, 12, 52])
        self.assertEqual(second["values"]["vent_count"], 6)
        self.assertFalse((self.root / "revisions").exists())
        with self.assertRaises(ValueError):
            self.call("approve", token=first["token"])
        self.assertEqual(self.call("approve", token=second["token"]), {"version": 1})
        with self.assertRaises(ValueError):
            self.call("approve", token=second["token"])
        self.assertEqual(self.refresh()["edit_version"], 1)
        self.assertEqual(self.scope["digest"], second["info"]["digest"])
        source = self.session.dispatch(
            dict(self.scope, op="assembly-file", file="master.scad")
        )
        self.assertTrue(source.startswith(b"n=6;h=52"))
        prior = self.call("restore", version=0)
        self.assertEqual(prior["info"]["digest"], original["digest"])
        self.call("approve", token=prior["token"])
        self.assertEqual(self.refresh()["edit_version"], 2)
        self.assertEqual(self.scope["digest"], original["digest"])
        self.assertNotEqual(self.scope["edit_id"], original["edit_id"])
        with self.assertRaises(ValueError):
            self.session.dispatch(dict(original, op="assembly-validate"))
        self.assertEqual(self.compiler.call_count, 2)
        self.send.assert_not_called()

    def test_cloud_consent_is_exact_single_use_and_revision_bound(self):
        prompt = self.plan(provider="openai")
        self.send.assert_not_called()
        for private in ("master.scad", "fixture", "Private title", "part6", "/src/"):
            self.assertNotIn(private, prompt["prompt"])
        with self.assertRaises(ValueError):
            self.call("confirm", challenge=prompt["challenge"], model="other")
        preview = self.call("confirm", challenge=prompt["challenge"])
        self.send.assert_called_once_with("openai", prompt["model"], prompt["prompt"])
        with self.assertRaises(ValueError):
            self.call("confirm", challenge=prompt["challenge"])
        self.call("reject", token=preview["token"])
        with self.assertRaises(ValueError):
            self.call("approve", token=preview["token"])
        self.assertFalse((self.root / "revisions").exists())
        self.assertIsNone(self.session.edit_preview)
        self.assertIsNone(self.session.edit_consent)

    def test_saved_choice_and_override_are_separate_from_consent(self):
        with patch.object(enclosure.scad_runtime, "status", return_value={"ready": True}):
            self.session.dispatch(dict(
                op="settings", action="set",
                patch={"ai_roles.enclosure_edit": {"engine": "gemini", "model": "gemini-3.6-flash"}},
            ))
            options = self.call("options")
            self.assertEqual(options["provider"], "gemini")
            item = next(p for p in options["providers"] if p["id"] == "gemini")
            self.assertEqual(item["model"], "gemini-3.6-flash")
            prompt = self.call(
                "prepare",
                provider="openai",
                model="gpt-5-nano",
                message="6 vents",
                previous=None,
            )
            self.send.assert_not_called()
            self.assertEqual(prompt["model"], "gpt-5-nano")
            self.assertEqual(self.call("options")["provider"], "gemini")
            self.session.dispatch(dict(
                op="settings", action="set",
                patch={"ai_roles.enclosure_edit": {"engine": "offline"}},
            ))
            preview = self.call("confirm", challenge=prompt["challenge"])
            self.send.assert_called_once_with("openai", "gpt-5-nano", prompt["prompt"])
            self.assertEqual(preview["planner"], "openai/gpt-5-nano")
            self.assertEqual(self.call("options")["provider"], "offline")
            with self.assertRaises(ValueError):
                self.call(
                    "prepare",
                    provider="gemini",
                    model="gpt-5-nano",
                    message="6 vents",
                    previous=None,
                )

    def test_missing_saved_cli_requires_explicit_alternative(self):
        self.session.dispatch(dict(
            op="settings", action="set",
            patch={"ai_roles.enclosure_edit": {"engine": "ollama", "model": "example:small"}},
        ))
        with patch.object(edit_providers.shutil, "which", return_value=None), \
                patch.object(enclosure.scad_runtime, "status", return_value={"ready": True}):
            options = self.call("options")
            self.assertEqual(options["provider"], "ollama")
            self.assertFalse(next(p["ready"] for p in options["providers"] if p["id"] == "ollama"))
            with self.assertRaisesRegex(ValueError, "available provider"):
                self.call("prepare", provider="ollama", model="example:small",
                          message="add 1 vent", previous=None)
        self.assertIsNone(self.session.edit_consent)
        self.send.assert_not_called()

    def test_failure_preserves_previous_preview_and_never_retries(self):
        preview = self.plan()
        for raw in (
            '{"vent_count":15}',
            '{"height_mm":40,"height_mm":70}',
            '{"code":"cube(1);"}',
            '{"height_mm":true}',
            '{"lid_mm":null}',
            '{"height_mm":1e999}',
            '{"vent_count":6.5}',
        ):
            self.send.return_value = raw
            prompt = self.plan("change it", preview["token"], "gemini")
            with self.assertRaises(ValueError):
                self.call("confirm", challenge=prompt["challenge"])
            with self.assertRaises(ValueError):
                self.call("confirm", challenge=prompt["challenge"])
        self.assertEqual(self.send.call_count, 7)
        self.compiler.side_effect = ValueError("Failed")
        with self.assertRaises(ValueError):
            self.plan("10 mm taller", preview["token"])
        self.call("reject", token=preview["token"])
        self.assertFalse((self.root / "revisions").exists())

    def test_tamper_detection_and_staging_failure(self):
        proposal = self.plan()
        packed = self.session.edit_preview["files"]
        packed[Path("src/part6.stl")] = b"changed"
        with self.assertRaises(ValueError):
            self.call("approve", token=proposal["token"])
        self.assertFalse(list((self.root / "revisions").iterdir()))
        (self.src / "master.scad").write_bytes(b"// Edited elsewhere")
        with self.assertRaises(ValueError):
            self.call("approve", token=proposal["token"])

    def test_expired_prompt_and_demo_refuse_model_access(self):
        prompt = self.plan(provider="anthropic")
        with (
            patch.object(assembly_edits.time, "monotonic", return_value=1e20),
            self.assertRaises(ValueError),
        ):
            self.call("confirm", challenge=prompt["challenge"])
        self.session.demo = True
        with self.assertRaises(ValueError):
            self.plan(provider="openai")
        self.send.assert_not_called()

    def test_cancel_invalidates_only_the_displayed_payload(self):
        first = self.plan(provider="openai")
        second = self.plan(provider="gemini")
        self.call("cancel", challenge=first["challenge"])
        self.assertEqual(self.session.edit_consent["challenge"], second["challenge"])
        self.call("cancel", challenge=second["challenge"])
        with self.assertRaises(ValueError):
            self.call("confirm", challenge=second["challenge"])
        self.send.assert_not_called()

    def test_new_interference_blocks_preview(self):
        with patch.object(
            enclosure, "_interference", side_effect=[({}, 14), ({"2/6": 2}, 14)]
        ):
            with self.assertRaisesRegex(ValueError, "increased a sampled"):
                self.plan()
        self.assertIsNone(self.session.edit_preview)

    def test_profile_change_blocks_a_previously_confirmable_prompt(self):
        prompt = self.plan(provider="openai")
        self.profile["limits"]["height_mm"][1] -= 1
        (self.src / "edit-profile.json").write_text(json.dumps(self.profile))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("confirm", challenge=prompt["challenge"])
        self.send.assert_not_called()

    def test_wrong_mesh_is_not_a_success(self):
        self.compiler.side_effect = lambda source, names: {names[0]: solids()[-1]}
        with self.assertRaisesRegex(ValueError, "vent openings"):
            self.plan()
        self.assertIsNone(self.session.edit_preview)

    def test_explicit_commands_and_bounds(self):
        values = self.profile["defaults"]
        self.assertEqual(
            edit_plan.offline(
                "Make it 20mm taller and add ventilation slots above the Raspberry Pi",
                values,
            ),
            {"height_mm": 60, "vent_count": 6},
        )
        self.assertEqual(
            edit_plan.offline(
                "Round the outside corners and make the lid easier to remove", values
            ),
            {"corner_mm": 2, "grip_mm": 2},
        )
        for instruction in (
            "move power connector to the rear",
            "8.5 vents",
            "20 mm taller and hide the screws",
            "10 mm shorter",
            "2.2234 mm taller",
            "6 vents and 7 vents",
        ):
            with self.assertRaises(ValueError):
                self.plan(instruction)
        self.compiler.assert_not_called()
        self.assertEqual(
            edit_plan.target(self.profile, values, {"lid_mm": 6})["height_mm"], 42
        )


def sculta_fixture(config, values, names):
    """Stand-in for Sculta that returns the same exact meshes as compile_fixture."""
    parts = solids(int(values["vent_count"]), float(values["height_mm"]))
    return {name: parts[int(name[-1])] for name in names}


class MeshCompilerRollout(AssemblyEdits):
    """The enclosure editor honors the mesh_compiler rollout stage."""

    def stage(self, stage, *, templates=True):
        from workshop import rollout

        if templates:
            self.profile[enclosure.PIPE_TEMPLATE] = {
                s: f"{s} = box(1, 1, @height_mm@, z0=0)\n{s}\n" for s in self.profile["selectors"]
            }
            (self.src / "edit-profile.json").write_text(json.dumps(self.profile))
        home = self.session.home
        if stage != "incumbent":
            rollout.set_stage(
                home, slot="mesh_compiler", incumbent_id="openscad",
                backend_id="sculta", stage=stage, force=True,
            )
        self.refresh()
        return home

    def proofs(self):
        from workshop import rollout

        return rollout.get_slot(self.session.home, "mesh_compiler", "openscad")["proofs"]

    def test_mesh_rollout_incumbent_is_unchanged_and_template_keeps_fingerprint(self):
        before = enclosure.inputs(self.root)[0]["fingerprint"]
        self.stage("incumbent")
        self.assertEqual(enclosure.inputs(self.root)[0]["fingerprint"], before)
        with patch.object(enclosure, "_compile_sculta") as sculta:
            preview = self.plan()
        sculta.assert_not_called()
        self.assertNotIn("rollout", preview["checks"])
        self.assertEqual(self.compiler.call_count, 1)
        self.assertFalse((self.session.home / ".cad" / "stack_rollouts.json").exists())

    def test_mesh_rollout_shadow_records_parity_and_keeps_openscad(self):
        self.stage("shadow")
        with patch.object(enclosure, "_compile_sculta", side_effect=sculta_fixture):
            preview = self.plan()
        roll = preview["checks"]["rollout"]
        self.assertEqual((roll["stage"], roll["backend"]), ("shadow", "openscad"))
        self.assertTrue(roll["shadow_parity"]["passed"], roll["shadow_parity"])
        self.assertEqual(roll["shadow_parity"]["max_bbox_delta_mm"], 0.0)
        self.assertEqual(self.compiler.call_count, 1)
        self.assertTrue(self.proofs()[-1]["passed"])

    @unittest.skipUnless(sculta_adapter.find_cli(), "Sculta CLI not installed")
    def test_mesh_rollout_live_sculta_approval_and_restore(self):
        self.stage("canary", templates=False)
        wall = "@height_mm@-@lid_mm@"
        self.profile[enclosure.PIPE_TEMPLATE] = {
            f"part{i}": (
                f"p = extrude2d([(0,0),(60,0),(60,{depth}),(0,{depth})],0,{height},holes=[])\np\n"
            )
            for i, depth, height in ((1, 10, wall), (2, 10, wall), (3, wall, 2), (4, wall, 2))
        }
        (self.src / "edit-profile.json").write_text(json.dumps(self.profile))
        original = self.scope["digest"]
        preview = self.plan("10 mm taller")
        self.compiler.assert_not_called()
        self.assertEqual(preview["info"]["size_mm"], [120, 12, 50])
        self.assertEqual(preview["checks"]["rollout"]["backend"], "sculta")
        self.assertEqual(preview["checks"]["overlap"], {})
        self.assertTrue(self.proofs()[-1]["passed"])
        self.call("approve", token=preview["token"])
        self.refresh()
        self.assertEqual(self.scope["digest"], preview["info"]["digest"])
        prior = self.call("restore", version=0)
        self.call("approve", token=prior["token"])
        self.refresh()
        self.assertEqual(self.scope["digest"], original)

    def test_mesh_rollout_shadow_rejects_shifted_vents_of_equal_volume(self):
        self.stage("shadow")
        slots = [4.5 + i * 8 for i in range(6)]
        shifted = boxes(list(zip([0] + [x + 2 for x in slots], slots + [60])), 10, 4)
        with patch.object(enclosure, "_compile_sculta", return_value={"part6": shifted}):
            preview = self.plan()
        result = preview["checks"]["rollout"]["shadow_parity"]
        self.assertEqual(result["volume_delta_pct"], 0.0)
        self.assertEqual(result["max_bbox_delta_mm"], 0.0)
        self.assertFalse(result["passed"])
        self.assertIn("vent openings", result["error"])
        self.assertFalse(self.proofs()[-1]["passed"])
        self.assertEqual(preview["checks"]["rollout"]["backend"], "openscad")
        self.call("approve", token=preview["token"])
        self.refresh()
        self.assertEqual(self.scope["digest"], preview["info"]["digest"])

    def test_mesh_rollout_shadow_candidate_failure_never_breaks_edit(self):
        self.stage("shadow")
        with patch.object(enclosure, "_compile_sculta", side_effect=RuntimeError("boom")):
            preview = self.plan()
        self.assertEqual(preview["changed"], ["Part 6"])
        self.assertFalse(preview["checks"]["rollout"]["shadow_parity"]["passed"])
        self.assertFalse(self.proofs()[-1]["passed"])

    def test_mesh_rollout_shadow_without_template_is_skipped_not_failed(self):
        self.stage("shadow", templates=False)
        preview = self.plan()
        roll = preview["checks"]["rollout"]
        self.assertIn("no Sculta-Pipe template", roll["shadow_skipped"])
        self.assertTrue(any("Mesh compiler rollout" in w for w in preview["checks"]["warnings"]))
        self.assertEqual(self.proofs(), [])

    def test_mesh_rollout_canary_uses_sculta_then_falls_back_on_bad_mesh(self):
        self.stage("canary")
        with patch.object(enclosure, "_compile_sculta", side_effect=sculta_fixture):
            good = self.plan()
        self.assertEqual(good["checks"]["rollout"]["backend"], "sculta")
        self.assertEqual(self.compiler.call_count, 0)
        self.assertTrue(self.proofs()[-1]["passed"])
        self.call("reject", token=good["token"])

        wrong = lambda config, values, names: {names[0]: solids()[-1]}  # noqa: E731
        with patch.object(enclosure, "_compile_sculta", side_effect=wrong):
            fallback = self.plan("10 mm taller")
        roll = fallback["checks"]["rollout"]
        self.assertEqual(roll["backend"], "openscad")
        self.assertTrue(roll["fallback_used"])
        self.assertEqual(self.compiler.call_count, 1)
        self.assertTrue(self.proofs()[-1]["fallback_used"])
        self.call("approve", token=fallback["token"])  # fallback output is a valid version

    def test_mesh_rollout_missing_canary_resets_streak_even_if_fallback_fails(self):
        self.stage("canary", templates=False)
        preview = self.plan()
        self.assertTrue(preview["checks"]["rollout"]["fallback_used"])
        self.assertTrue(self.proofs()[-1]["fallback_used"])
        self.call("reject", token=preview["token"])
        self.compiler.side_effect = ValueError("compiler unavailable")
        with self.assertRaisesRegex(ValueError, "compiler unavailable"):
            self.plan()
        self.assertEqual(len(self.proofs()), 2)
        self.assertFalse(self.proofs()[-1]["passed"])

    def test_mesh_rollout_failed_proof_write_preserves_checked_preview(self):
        self.stage("shadow")
        with patch("workshop.rollout.record_proof", side_effect=ValueError("busy")), patch.object(
            enclosure, "_compile_sculta", side_effect=sculta_fixture
        ):
            preview = self.plan()
        checks = preview["checks"]
        self.assertEqual(checks["rollout"]["backend"], "openscad")
        self.assertIn("busy", checks["rollout"]["proof_not_recorded"])
        self.assertTrue(any("proof not recorded" in w for w in checks["warnings"]))

    def test_mesh_rollout_never_removes_an_existing_destination(self):
        home = self.stage("canary")
        config, data, _ = enclosure.inputs(self.root)
        values = dict(config["defaults"], vent_count=6)
        existing = self.root / "src" / "assembly.json"
        original = existing.read_bytes()
        with self.assertRaisesRegex(ValueError, "unused enclosure"):
            enclosure.rebuild(
                self.root, self.root, config, data, config["defaults"], values,
                mesh_assembly.validate(self.root), rollout_home=home,
            )
        self.assertEqual(existing.read_bytes(), original)
        self.compiler.assert_not_called()

    def test_mesh_rollout_promoted_requires_template_and_hints_rollback(self):
        self.stage("promoted", templates=False)
        with self.assertRaisesRegex(ValueError, "rollback mesh_compiler"):
            self.plan()
        self.assertFalse(self.proofs()[-1]["passed"])
        self.stage("promoted")
        with patch.object(enclosure, "_compile_sculta", side_effect=sculta_fixture):
            preview = self.plan()
        self.assertEqual(preview["checks"]["rollout"]["backend"], "sculta")
        self.assertEqual(self.compiler.call_count, 0)
        with patch.object(enclosure, "_compile_sculta", side_effect=RuntimeError("down")):
            with self.assertRaisesRegex(ValueError, "rollback mesh_compiler"):
                self.plan("10 mm taller", preview["token"])


# Reuse the fixture without re-running every inherited assembly test.
for _name in dir(AssemblyEdits):
    if _name.startswith("test_") and not _name.startswith("test_mesh_rollout"):
        setattr(MeshCompilerRollout, _name, None)
del _name
