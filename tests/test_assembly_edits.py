"""Synthetic two-bay enclosure, real mesh processing, no model or compiler needed."""

import json
import re
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workshop import core, machine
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
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(core, "data_root", return_value=home))
        self.session = Session(home, machine.defaults())
        self.root = home / "projects" / "fixture"
        self.src = self.root / "src"
        self.src.mkdir(parents=True)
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
            (self.src / filename).write_bytes(raw)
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
        (self.src / "assembly.json").write_bytes(data)
        (self.src / "master.scad").write_bytes(b"// Original")
        self.profile = dict(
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
        (self.src / "edit-profile.json").write_bytes(json.dumps(self.profile).encode())
        mesh_assembly.build(self.root)
        self.compiler = self.enterContext(
            patch.object(
                enclosure.scad_runtime, "compile_parts", side_effect=compile_fixture
            )
        )
        self.send = self.enterContext(
            patch.object(edit_providers, "generate", return_value='{"vent_count":6}')
        )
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
        with (
            patch.object(
                machine, "SETTINGS", self.root.parent.parent / ".cad" / "machine.json"
            ),
            patch.object(
                enclosure.scad_runtime, "status", return_value={"ready": True}
            ),
        ):
            self.session.dispatch(
                dict(
                    op="ai-settings",
                    action="save",
                    provider="gemini",
                    model="gemini-3.6-flash",
                )
            )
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
            preview = self.call("confirm", challenge=prompt["challenge"])
            self.send.assert_called_once_with("openai", "gpt-5-nano", prompt["prompt"])
            self.assertEqual(preview["planner"], "openai/gpt-5-nano")
            self.assertEqual(self.call("options")["provider"], "gemini")
            with self.assertRaises(ValueError):
                self.call(
                    "prepare",
                    provider="gemini",
                    model="gpt-5-nano",
                    message="6 vents",
                    previous=None,
                )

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
