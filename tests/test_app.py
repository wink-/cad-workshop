"""End-to-end local application tests with throwaway private workspace data."""

import copy
import shutil
import threading
import tomllib
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core, machine
from workshop.app import Server, Session, assistant, dimensions, services
from workshop.review import records


class AppTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="workshop app tpl ")
        cls.addClassCleanup(tmp.cleanup)
        template_home = Path(tmp.name).resolve()
        unbuilt_home = template_home / "unbuilt"
        unbuilt_session = Session(unbuilt_home, machine.defaults(), demo=True)
        unbuilt_session.projects.mkdir(parents=True)
        core.new_project("part", "fixture", unbuilt_session.projects, part="plate")
        cls._unbuilt = copy.deepcopy(
            unbuilt_session.dispatch({"op": "project", "name": "fixture"})
        )
        cls._template = fixtures.copy_built(
            template_home / "projects", "part", "fixture", part="plate"
        )

    def setUp(self):
        tmp = TemporaryDirectory(prefix="workshop app ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.s = Session(self.home, machine.defaults(), demo=True)
        self.s.projects.mkdir()
        self.folder = shutil.copytree(self._template, self.s.projects / "fixture")
        self.source = self.folder / "design.toml"
        self.unbuilt = copy.deepcopy(self._unbuilt)
        self.p = self.ask("project", name="fixture")

    def ask(self, op, p=None, **params):
        args = {k: p[k] for k in ("name", "revision", "sha", "digest") if p and k in p}
        return self.s.dispatch({**args, **params, "op": op})

    def test_dashboard_and_mesh(self):
        self.assertEqual(self.unbuilt["status"], "Unbuilt")
        self.assertEqual(self.p["metrics"]["envelope_mm"], [80, 50, 5])
        self.assertGreater(len(self.ask("mesh", self.p)["mesh"][0]["faces"]), 100)
        self.assertIn("review", self.ask("dashboard")["skills"])
        self.assertEqual(self.ask("validate", self.p)["revision"], self.p["revision"])
        self.assertIn(b"<svg", self.ask("file", self.p, file="review.svg"))
        with self.assertRaises(ValueError):
            self.ask("file", self.p, file="../design.toml")
        with self.assertRaises(ValueError):
            self.ask("project", name="../fixture")
        with self.assertRaises(FileExistsError):
            self.ask("new", name="fixture", kind="part")

    def test_preview_save_compare_and_restore(self):
        before = self.source.read_bytes()
        changes = self.ask("chat", self.p, message="set width to 90")["changes"]
        result = self.ask("preview", self.p, changes=changes)
        self.assertEqual(result["metrics"]["envelope_mm"], [90, 50, 5])
        self.assertEqual(before, self.source.read_bytes())
        self.assertEqual(records.history(self.folder), [self.p["revision"]])
        with self.assertRaisesRegex(ValueError, "Preview"):
            self.ask(
                "save",
                self.p,
                changes={"dimensions.width_mm": "92"},
                preview=result["preview"],
            )
        saved = self.ask("save", self.p, changes=changes, preview=result["preview"])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.ask("save", self.p, changes=changes, preview=result["preview"])
        diff = self.ask("compare", saved, base=self.p["revision"])["diff"]
        self.assertEqual(diff["metrics"]["width_mm"], {"before": 80, "after": 90})
        with self.assertRaisesRegex(ValueError, "Compare"):
            self.ask("restore", saved, base=self.p["revision"], baseline="other")
        restored = self.ask(
            "restore",
            saved,
            base=self.p["revision"],
            baseline=diff["before"]["record_sha256"],
        )
        self.assertEqual(restored["revisions"][:-1], saved["revisions"])
        self.assertEqual(before, self.source.read_bytes())
        self.ask("validate", restored)

    def test_conflicts_and_invalid_dimensions(self):
        before = self.source.read_bytes()
        for key, value in [
            ("dimensions.width_mm", "2"),
            ("dimensions.width_mm", "nan"),
            ("name", "9"),
            ("dimensions.height_mm", "2\nx = 2"),
        ]:
            with self.assertRaises(ValueError):
                self.ask("preview", self.p, changes={key: value})
        self.assertEqual(before, self.source.read_bytes())
        self.assertEqual(records.history(self.folder), [self.p["revision"]])
        self.source.write_bytes(before + b"\n# changed elsewhere")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.ask("preview", self.p, changes={"dimensions.width_mm": "92"})
        self.assertEqual(self.ask("dashboard")["projects"][0]["status"], "Rebuild")

    def test_replace_error_keeps_original_revision(self):
        original = self.source.read_bytes()
        changes = {"dimensions.width_mm": "85"}
        preview = self.ask("preview", self.p, changes=changes)["preview"]
        with (
            patch("workshop.app.projects.os.replace", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            self.ask("save", self.p, changes=changes, preview=preview)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(records.history(self.folder), [self.p["revision"]])

    def test_modified_export_is_rejected(self):
        (self.folder / "out" / self.p["revision"] / "review.svg").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "Modified"):
            self.ask("file", self.p, file="review.svg")
        with self.assertRaises(ValueError):
            self.ask("mesh", self.p)

    def test_linked_output_rejected_before_build(self):
        outside = self.home / "other"
        outside.mkdir()
        new = self.ask("new", name="alias", kind="part")
        fixtures.link_path(self.s.projects / "alias" / "out", outside)
        with self.assertRaises(ValueError):
            self.ask("build", new)
        self.assertFalse(list(outside.iterdir()))

    def test_drawing_and_opening_edit(self):
        start = self.ask("new", kind="plan", name="studio", units="in")
        plan = self.ask("build", start)
        self.assertIn("doors.D1.width", plan["parameters"])
        self.assertEqual(self.ask("sheet", plan, file="plan.pdf", page=0)["count"], 1)
        self.assertRaises(ValueError, self.ask, "sheet", plan, file="plan.pdf", page=-1)
        with self.assertRaises(ValueError):
            self.ask("chat", plan, message="set width to 34")
        changes = self.ask("chat", plan, message="set doors.D1.width to 34")["changes"]
        result = self.ask("preview", plan, changes=changes)
        self.assertIn("<svg", result["drawing"])
        self.assertEqual(result["mesh"], [])
        self.assertEqual(self.ask("project", name="studio")["sha"], plan["sha"])

    def test_catalog_and_process(self):
        stock = self.ask("materials")
        self.assertTrue(stock["lots"])
        self.assertEqual(
            self.ask("estimate", self.p, currency="USD")["lines"][0]["quantity"], 4
        )
        self.assertEqual(self.ask("materials")["lots"], stock["lots"])
        self.assertFalse((self.home / ".cad/catalog.sqlite3").exists())
        for area, key in (("manufacturing", "fdm"), ("simulation", "structural")):
            args = {"area": area, "key": key}
            self.assertIn(key, self.ask("options", self.p, area=area)["keys"])
            info = self.ask("process", self.p, **args, action="init")
            with self.assertRaises(FileExistsError):
                self.ask("process", self.p, **args, action="init")
            with self.assertRaises(ValueError):
                self.ask("process", self.p, **args, settings="unreviewed", action="run")
            result = self.ask(
                "process", self.p, **args, settings=info["sha"], action="run"
            )["result"]
            self.assertEqual(self.p["revision"], result["revision"])
            if area == "manufacturing":
                data = self.ask(
                    "process",
                    self.p,
                    **args,
                    settings=info["sha"],
                    action="package",
                    archive=result["archive_sha256"],
                )
                self.assertEqual(records.sha(data), result["archive_sha256"])
        with self.assertRaises(ValueError):
            self.ask(
                "process",
                self.p,
                area="simulation",
                key="../outside",
                action="settings",
            )

    def test_conversation_is_read_only(self):
        with patch.object(assistant, "HTTPConnection") as conn:
            answer = self.ask("chat", self.p, message="What are the dimensions?")
            self.assertIn("dimensions.width_mm = 80", answer["text"])
            conn.assert_not_called()
            self.s.model = "local"
            with patch("workshop.capabilities.read") as read:
                read.return_value = {
                    "status": "check",
                    "max_jobs": 1,
                    "reasons": ["Use CPU mode."],
                    "next_steps": [],
                }
                plan = self.ask("chat", self.p, message="machine recommend render")
                self.assertTrue(plan["local"])
                self.assertIn("Use CPU mode", plan["text"])
                self.ask("chat", self.p, message="machine recommend render", skills=[])
                self.ask("chat", self.p, message="machine recommend unknown")
                read.assert_called_once_with("recommend", task="render")
                conn.assert_not_called()
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"message":{"content":"set width to 81"}}'
            answer = self.ask(
                "chat", self.p, message="What should I change?", skills=["parts"]
            )
            self.assertNotIn("changes", answer)
            request = conn.return_value.request.call_args.args
            self.assertEqual(request[:2], ("POST", "/api/chat"))
            self.assertNotIn(str(self.home), request[2])
            self.assertEqual(self.ask("project", name="fixture")["sha"], self.p["sha"])

    def test_loopback_session(self):
        with Server(self.s) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:

                def request(path="/api", method="POST", **headers):
                    conn = HTTPConnection(server.host, timeout=10)
                    try:
                        conn.request(
                            method,
                            path,
                            '{"op":"dashboard"}',
                            headers={
                                "Authorization": "Bearer " + self.s.secret,
                                "Origin": "http://" + server.host,
                                "Content-Type": "application/json",
                                **headers,
                            },
                        )
                        res = conn.getresponse()
                        return res.status, res.read()
                    finally:
                        conn.close()

                self.assertEqual(server.server_address[0], "127.0.0.1")
                for headers in (
                    {"Authorization": ""},
                    {"Origin": "null"},
                    {"Host": "example.invalid"},
                ):
                    self.assertEqual(request(**headers)[0], 403)
                self.assertEqual(request(**{"Content-Type": "text/plain"})[0], 400)
                self.assertEqual(request("/../design.toml", "GET")[0], 404)
                for path in (
                    "/",
                    "/?tab=settings",
                    "/?tab=keys",
                    "/?tab=zen&project=test-part&stage=build",
                    "/app.js",
                    "/viewer.js",
                    "/style.css",
                    "/zen.css",
                    "/js/agent.js",
                    "/js/api.js",
                    "/js/cart-motion.js",
                    "/js/cart-collisions.js",
                    "/cart-motion.css",
                    "/js/engines.js",
                    "/js/settings.js",
                    "/js/shared.js",
                    "/js/table.js",
                    "/js/turns.js",
                    "/js/ui.js",
                    "/js/views/benchmarks.js",
                    "/js/views/cloud-gpu.js",
                    "/js/views/design.js",
                    "/js/views/engineering.js",
                    "/js/views/fleet.js",
                    "/js/views/home.js",
                    "/js/views/motion.js",
                    "/motion.css",
                    "/js/views/packet.js",
                    "/js/views/settings-view.js",
                    "/js/views/zen.js",
                    "/js/views/zen-calibration.js",
                    "/js/views/zen-design.js",
                    "/js/views/zen-engine-dialog.js",
                    "/js/views/zen-fff.js",
                    "/js/views/zen-instructions.js",
                    "/js/views/zen-intake.js",
                    "/js/views/zen-state.js",
                ):
                    status, body = request(path, "GET")
                    self.assertEqual(status, 200)
                    self.assertNotIn(self.s.secret.encode(), body)
                self.assertEqual(request()[0], 200)
            finally:
                server.shutdown()
                thread.join(5)


class AppHelpers(TestCase):
    def test_component_edit_preserves_rest(self):
        raw = (
            (core.ROOT / "examples/architecture/garage.toml")
            .read_bytes()
            .replace(b"\r\n", b"\n")
            .replace(b"\n", b"\r\n")
        )
        result = dimensions.change(raw, "levels.loft.height_mm", "2400")
        self.assertEqual(
            result, raw.replace(b"height_mm = 2438.4", b"height_mm = 2400", 1)
        )
        self.assertEqual(tomllib.loads(result.decode())["levels"][0]["height_mm"], 2848)

    def test_fleet_reports(self):
        sample = {
            "schema": 1,
            "system": "Linux",
            "python": "3.12",
            "ok": True,
            "release": "0.15.0",
            "lock_sha256": "0" * 64,
            "engine_sha256": "1" * 64,
            "measurements": {"width": 12},
            "checks": {
                k: "ok"
                for k in (
                    "CAD round trip",
                    "dependency lock",
                    "environment",
                    "system",
                    "python",
                    "printer profile",
                )
            },
        }
        self.assertTrue(services.compare_reports([sample, sample])["ok"])
        other = dict(sample, release="0.14.5")
        self.assertEqual(
            services.compare_reports([sample, other])["differences"], ["release"]
        )
        self.assertRaises(ValueError, services.compare_reports, [sample, {}])

    def test_projects_surfaces_check_files_error(self):
        from workshop.app import projects as app_projects

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = root / "folder-a"
            broken.mkdir()
            (broken / "design.toml").write_text(
                'name = "other-name"\nkind = "part"\n', encoding="utf-8"
            )
            listed = app_projects.projects(root)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["status"], "Check files")
            self.assertIn("error", listed[0])
            self.assertIn("match", listed[0]["error"].lower())
