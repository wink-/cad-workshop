"""Tests for project-manage (duplicate, rename, archive) and project-source APIs."""

import json
import shutil
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core, machine
from workshop.app import Session, auth, projects
from workshop.review import records


def _guard(info):
    fields = {k: info[k] for k in ("name", "sha", "revision") if k in info}
    if info.get("digest"):
        fields["digest"] = info["digest"]
    if info.get("intent_sha") is not None:
        fields["intent_sha"] = info["intent_sha"]
    return fields


class ProjectLifecycleAndSourceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="lifecycle tpl ")
        cls.addClassCleanup(tmp.cleanup)
        cls._tpl_root = Path(tmp.name).resolve() / "projects"
        cls._plate_tpl = fixtures.copy_built(
            cls._tpl_root, "part", "plate-src", part="plate"
        )

    def setUp(self):
        tmp = TemporaryDirectory(prefix="lifecycle ws ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.session.event_hub = auth.EventHub()
        self.session.projects.mkdir(parents=True)
        self.plate_dir = shutil.copytree(
            self._plate_tpl, self.session.projects / "plate-src"
        )
        self.plate = projects.describe(self.plate_dir)

    def _dispatch(self, **payload):
        return self.session.dispatch(payload)

    def _make_assembly(self, name="mesh-asm"):
        folder = self.session.projects / name
        (folder / "src").mkdir(parents=True)
        (folder / "src" / "assembly.json").write_text(
            json.dumps({"name": name, "parts": []}), encoding="utf8"
        )
        return folder

    def test_duplicate_copies_allowed_files_excludes_out_and_concept_and_builds(self):
        (self.plate_dir / "notes").mkdir()
        (self.plate_dir / "notes" / "memo.txt").write_text("keep me", encoding="utf8")
        (self.plate_dir / "concept").mkdir()
        (self.plate_dir / "concept" / "draft.png").write_bytes(b"skip")
        (self.plate_dir / "src" / "extra.txt").write_text("src-data", encoding="utf8")
        (self.plate_dir / "references" / "ref.txt").write_text("ref-data", encoding="utf8")
        raw = (self.plate_dir / "design.toml").read_text(encoding="utf8")
        commented = "# Keep header comment\n" + raw
        (self.plate_dir / "design.toml").write_text(commented, encoding="utf8")
        projects.build(self.plate_dir, self.session.config)

        q = self.session.event_hub.subscribe()
        try:
            res = self._dispatch(
                op="project-manage",
                action="duplicate",
                name="plate-src",
                new_name="plate-copy",
            )
            ev = q.get(timeout=2)
        finally:
            self.session.event_hub.unsubscribe(q)

        self.assertEqual(ev["type"], "workspace_changed")
        self.assertEqual(ev["payload"]["action"], "duplicate")
        proj = res["project"]
        self.assertEqual(proj["name"], "plate-copy")
        self.assertEqual(proj["status"], "Current")

        dest = self.session.projects / "plate-copy"
        dest_text = (dest / "design.toml").read_text(encoding="utf8")
        self.assertIn("# Keep header comment", dest_text)
        self.assertEqual(tomllib.loads(dest_text)["name"], "plate-copy")
        self.assertEqual((dest / "notes" / "memo.txt").read_text(encoding="utf8"), "keep me")
        self.assertEqual((dest / "src" / "extra.txt").read_text(encoding="utf8"), "src-data")
        self.assertEqual((dest / "references" / "ref.txt").read_text(encoding="utf8"), "ref-data")
        self.assertFalse((dest / "concept").exists())
        self.assertEqual(len(proj["revisions"]), 1)

    def test_duplicate_unbuilt_stays_unbuilt(self):
        core.new_project("part", "draft-one", self.session.projects, part="spacer")
        res = self._dispatch(
            op="project-manage",
            action="duplicate",
            name="draft-one",
            new_name="draft-two",
        )
        self.assertEqual(res["project"]["name"], "draft-two")
        self.assertEqual(res["project"]["status"], "Unbuilt")
        self.assertEqual(res["project"]["revisions"], [])

    def test_rename_archives_prior_out_rebuilds_and_updates_name(self):
        q = self.session.event_hub.subscribe()
        try:
            res = self._dispatch(
                op="project-manage",
                action="rename",
                name="plate-src",
                new_name="plate-renamed",
            )
            ev = q.get(timeout=2)
        finally:
            self.session.event_hub.unsubscribe(q)

        self.assertEqual(ev["type"], "workspace_changed")
        self.assertEqual(ev["payload"]["action"], "rename")
        self.assertEqual(res["old_name"], "plate-src")
        self.assertEqual(res["project"]["name"], "plate-renamed")
        self.assertEqual(res["project"]["status"], "Current")
        self.assertFalse((self.session.projects / "plate-src").exists())

        dest = self.session.projects / "plate-renamed"
        self.assertEqual(tomllib.loads((dest / "design.toml").read_text(encoding="utf8"))["name"], "plate-renamed")
        rec = records.read(dest)
        self.assertEqual(rec.report["project"], "plate-renamed")

        archive_root = self.home / ".cad" / "archive"
        archived = list(archive_root.glob("plate-src-renamed-*"))
        self.assertEqual(len(archived), 1)
        self.assertTrue((archived[0] / "out").is_dir())

    def test_archive_moves_regular_and_assembly_projects_non_destructively(self):
        self._make_assembly("mesh-asm")

        q = self.session.event_hub.subscribe()
        try:
            r1 = self._dispatch(op="project-manage", action="archive", name="plate-src")
            ev1 = q.get(timeout=2)
            r2 = self._dispatch(op="project-manage", action="archive", name="mesh-asm")
            ev2 = q.get(timeout=2)
        finally:
            self.session.event_hub.unsubscribe(q)

        self.assertEqual(ev1["type"], "workspace_changed")
        self.assertEqual(ev2["type"], "workspace_changed")
        self.assertEqual(r1["archived"], "plate-src")
        self.assertEqual(r2["archived"], "mesh-asm")
        self.assertFalse((self.session.projects / "plate-src").exists())
        self.assertFalse((self.session.projects / "mesh-asm").exists())

        archive_root = self.home / ".cad" / "archive"
        self.assertTrue((archive_root / r1["archive_name"] / "design.toml").is_file())
        self.assertTrue((archive_root / r2["archive_name"] / "src" / "assembly.json").is_file())

    def test_manage_rejects_invalid_names_collisions_and_assembly_copy_rename(self):
        self._make_assembly("mesh-asm")
        core.new_project("part", "existing", self.session.projects, part="spacer")

        for bad in (
            dict(action="duplicate", name="plate-src", new_name="BAD NAME"),
            dict(action="duplicate", name="plate-src", new_name="existing"),
            dict(action="duplicate", name="plate-src", new_name="plate-src"),
            dict(action="duplicate", name="mesh-asm", new_name="mesh-copy"),
            dict(action="rename", name="plate-src", new_name="../escape"),
            dict(action="rename", name="plate-src", new_name="existing"),
            dict(action="rename", name="mesh-asm", new_name="mesh-new"),
            dict(action="archive", name="nonexistent"),
            dict(action="archive", name="../escape"),
            dict(action="delete", name="plate-src"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self._dispatch(op="project-manage", **bad)

    def test_project_manage_demo_isolation_uses_session_home(self):
        other_real = self.home / "real-workspace"
        other_real.mkdir()
        with patch.object(core, "data_root", return_value=other_real):
            res = self._dispatch(op="project-manage", action="archive", name="plate-src")
        self.assertTrue((self.home / ".cad" / "archive" / res["archive_name"]).is_dir())
        self.assertFalse((other_real / ".cad").exists())

    def test_source_read_preview_save_and_guards(self):
        read_res = self._dispatch(
            op="project-source",
            action="read",
            **_guard(self.plate),
        )
        self.assertTrue(read_res["editable"])
        self.assertEqual(read_res["sha"], self.plate["sha"])
        self.assertIn('name = "plate-src"', read_res["text"])

        updated_text = read_res["text"].replace("width_mm = 80", "width_mm = 94", 1)
        self.assertNotEqual(updated_text, read_res["text"])

        prev = self._dispatch(
            op="project-source",
            action="preview",
            text=updated_text,
            **_guard(self.plate),
        )
        self.assertEqual(prev["metrics"]["envelope_mm"], [94, 50, 5])
        self.assertIn("<svg", prev["drawing"])
        self.assertTrue(prev["mesh"])
        # Source file untouched by preview
        self.assertEqual(
            (self.plate_dir / "design.toml").read_bytes().decode("utf-8-sig"),
            read_res["text"],
        )

        # Save with wrong preview hash is rejected
        with self.assertRaisesRegex(ValueError, "Preview"):
            self._dispatch(
                op="project-source",
                action="save",
                text=updated_text,
                preview="0" * 64,
                **_guard(self.plate),
            )

        q = self.session.event_hub.subscribe()
        try:
            saved = self._dispatch(
                op="project-source",
                action="save",
                text=updated_text,
                preview=prev["preview"],
                **_guard(self.plate),
            )
            ev = q.get(timeout=2)
        finally:
            self.session.event_hub.unsubscribe(q)

        self.assertEqual(ev["type"], "workspace_changed")
        self.assertEqual(ev["payload"]["action"], "save")
        self.assertEqual(saved["status"], "Current")
        self.assertEqual(saved["metrics"]["envelope_mm"], [94, 50, 5])
        self.assertEqual(len(saved["revisions"]), 2)

        # Stale sha guard rejected
        with self.assertRaisesRegex(ValueError, "changed"):
            self._dispatch(
                op="project-source",
                action="read",
                **_guard(self.plate),
            )

    def test_source_rejects_invalid_toml_mismatched_name_kind_and_oversize(self):
        base_text = (self.plate_dir / "design.toml").read_text(encoding="utf8")
        for label, bad_text in (
            ("invalid toml", "name = [broken"),
            ("wrong name", base_text.replace('name = "plate-src"', 'name = "other"')),
            ("wrong kind", base_text.replace('kind = "part"', 'kind = "plan"')),
            ("oversize", base_text + "\n#" + ("a" * (256 * 1024 + 1))),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                self._dispatch(
                    op="project-source",
                    action="preview",
                    text=bad_text,
                    **_guard(self.plate),
                )

    def test_source_read_works_for_unbuilt_project(self):
        folder = core.new_project("part", "unbuilt-part", self.session.projects, part="plate")
        info = projects.describe(folder)
        self.assertEqual(info["status"], "Unbuilt")
        res = self._dispatch(
            op="project-source",
            action="read",
            name=info["name"],
            sha=info["sha"],
            revision=info["revision"],
        )
        self.assertTrue(res["editable"])
        self.assertIn('name = "unbuilt-part"', res["text"])
