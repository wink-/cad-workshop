"""Tests for Studio Shop Packet endpoints, payload sanitization, and nested STATIC safety."""

import json
import threading
import tomllib
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import core, cutting, machine, packet, wood
from workshop.app import Server, Session


class StudioPacketTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="studio packet ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.session.projects.mkdir(parents=True)

    def _ask(self, op, p=None, **params):
        args = {k: p[k] for k in ("name", "revision", "sha", "digest", "intent_sha") if p and k in p}
        return self.session.dispatch({**args, **params, "op": op})

    def test_packet_payload_wood_with_keepouts_cutting_and_privacy(self):
        folder = self.session.projects / "shop-bench"
        folder.mkdir()
        (folder / "design.toml").write_text(
            "\n".join(
                [
                    'name = "shop-bench"',
                    'kind = "wood"',
                    'family = "workbench"',
                    'units = "in"',
                    'currency = "USD"',
                    'material = "birch-ply"',
                    'width_in = "=w"',
                    "depth_in = 24",
                    'height_in = "=h"',
                    "thickness_in = 0.75",
                    "",
                    "[params]",
                    "w = 36",
                    'half_w = "=w / 2"',
                    "h = 30",
                    "",
                    "[frame]",
                    'material = "spf"',
                    "thickness_in = 1.5",
                    "width_in = 3.5",
                    "inset_in = 1.5",
                    'bays = ["shelves"]',
                    "top_sections = 1",
                    "lower_rail_z_in = 4",
                    "",
                    "[case]",
                    "shelves = 1",
                    "",
                    "[[keepouts]]",
                    'id = "saw_zone"',
                    'label = "Mitre saw swing"',
                    'mode = "deployed"',
                    "origin_mm = [200, 150, 1200]",
                    "size_mm = [200, 200, 150]",
                ]
            )
            + "\n",
            encoding="utf8",
        )
        (folder / "brief.md").write_text(
            "# Shop Bench\n\n<script>alert('xss')</script>\n", encoding="utf8"
        )
        wood.build(folder)
        cutting.build(folder)

        p = self._ask("project", name="shop-bench")
        payload = self._ask("packet", p)

        self.assertEqual(payload["project"]["name"], "shop-bench")
        self.assertEqual(payload["project"]["kind"], "wood")
        self.assertEqual(payload["project"]["revision"], p["revision"])
        self.assertIn(payload["project"]["units"], ("in", "mm"))
        self.assertIsInstance(payload["project"]["updated"], float)
        self.assertTrue(payload["project"]["title"])

        self.assertIn("<svg", payload["review_svg"])
        self.assertNotIn("<script", payload["review_svg"].lower())

        tables = payload["tables"]
        self.assertIsInstance(tables["panels"], list)
        self.assertIsInstance(tables["cut_list"], list)
        self.assertTrue(tables["panels"] or tables["cut_list"])
        self.assertIsInstance(tables["hardware"], list)
        self.assertEqual(len(tables["keepouts"]), 1)
        self.assertEqual(tables["keepouts"][0]["id"], "saw_zone")
        self.assertEqual(tables["keepouts"][0]["mode"], "deployed")
        self.assertGreaterEqual(len(tables["checklist"]), 1)
        self.assertEqual(set(tables["checklist"][0]), {"id", "label", "detail"})

        self.assertTrue(payload["params"]["editable"])
        self.assertGreaterEqual(len(payload["params"]["base_params"]), 1)
        self.assertGreaterEqual(len(payload["params"]["derived_params"]), 1)

        self.assertEqual(
            payload["views"],
            {
                "model.html": True,
                "assembly.html": True,
                "cutting.html": True,
                "labels.html": True,
                "shop-packet.html": True,
            },
        )

        serialized = json.dumps(payload, ensure_ascii=True)
        self.assertNotIn(str(self.home), serialized)
        privacy.verify_text(serialized.encode("utf8"))

    def test_packet_payload_part_and_unbuilt_and_xss_sanitization(self):
        unbuilt_folder = core.new_project("part", "unbuilt-plate", self.session.projects, part="plate")
        unbuilt = self._ask("project", name="unbuilt-plate")
        with self.assertRaisesRegex(ValueError, "Build this project first"):
            self._ask("packet", unbuilt)
        with self.assertRaisesRegex(ValueError, "Build this project first"):
            self._ask("packet-html", unbuilt, file="shop-packet.html")

        part_folder = fixtures.copy_built(self.session.projects, "part", "part-plate", part="plate")
        p = self._ask("project", name="part-plate")
        payload = self._ask("packet", p)

        self.assertEqual(payload["project"]["name"], "part-plate")
        self.assertEqual(payload["project"]["kind"], "part")
        self.assertIn("<svg", payload["review_svg"])
        self.assertEqual(payload["tables"]["panels"], [])
        self.assertEqual(payload["tables"]["cut_list"], [])
        self.assertGreaterEqual(len(payload["tables"]["hardware"]), 1)
        self.assertIn("target_mm", payload["tables"]["hardware"][0])
        self.assertEqual(payload["tables"]["keepouts"], [])
        self.assertGreaterEqual(len(payload["tables"]["checklist"]), 1)
        self.assertFalse(payload["params"]["editable"])
        self.assertEqual(
            payload["views"],
            {
                "model.html": False,
                "assembly.html": False,
                "cutting.html": False,
                "labels.html": False,
                "shop-packet.html": True,
            },
        )

        # Verify XSS vectors inside SVG are stripped by packet_payload.
        bundle = packet.collect(part_folder)
        dirty_svg = self.home / "dirty.svg"
        dirty_svg.write_text(
            '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">'
            '<script>alert(2)</script><a href="javascript:alert(3)"><rect width="10" height="10"/></a></svg>',
            encoding="utf8",
        )
        bundle["allowed_files"] = dict(bundle["allowed_files"], **{"review.svg": dirty_svg})
        sanitized = packet.packet_payload(part_folder, bundle=bundle)
        self.assertIn("<svg", sanitized["review_svg"])
        self.assertNotIn("<script", sanitized["review_svg"].lower())
        self.assertNotIn("onload=", sanitized["review_svg"].lower())
        self.assertNotIn("javascript:", sanitized["review_svg"].lower())

        # Remove unused warning
        self.assertTrue(unbuilt_folder.is_dir())

    def test_packet_html_allowlist_and_loopback_headers(self):
        folder = core.new_project("wood", "html-bench", self.session.projects, family="bench")
        wood.build(folder)
        p = self._ask("project", name="html-bench")

        asm = self._ask("packet-html", p, file="assembly.html")
        self.assertEqual(asm["file"], "assembly.html")
        self.assertIn("Assembly Guide", asm["html"])

        shop = self._ask("packet-html", p, file="shop-packet.html")
        self.assertEqual(shop["file"], "shop-packet.html")
        self.assertIn("Full Shop Packet", shop["html"])

        # Cutting has not been built yet, so cutting.html is unavailable.
        with self.assertRaisesRegex(ValueError, "not available"):
            self._ask("packet-html", p, file="cutting.html")

        for bad in (
            "../design.toml",
            "..\\design.toml",
            "index.html",
            "checks.json",
            "panels.csv",
            "/assembly.html",
            "",
        ):
            with self.assertRaises(ValueError):
                packet.packet_html(folder, bad)
            with self.assertRaises(ValueError):
                self._ask("packet-html", p, file=bad)

        # Verify HTTP POST /api preserves Bearer, Origin, Host, and CSP headers.
        with Server(self.session) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection(srv.host, timeout=10)
                try:
                    body = json.dumps(
                        {
                            "op": "packet",
                            "name": p["name"],
                            "sha": p["sha"],
                            "revision": p["revision"],
                            "digest": p["digest"],
                        }
                    )
                    conn.request(
                        "POST",
                        "/api",
                        body,
                        headers={
                            "Authorization": "Bearer " + self.session.secret,
                            "Origin": "http://" + srv.host,
                            "Content-Type": "application/json",
                        },
                    )
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    csp = resp.getheader("Content-Security-Policy", "")
                    self.assertIn("default-src 'none'", csp)
                    self.assertIn("frame-ancestors 'none'", csp)
                    data = json.loads(resp.read().decode("utf8"))
                    self.assertEqual(data["project"]["name"], "html-bench")
                finally:
                    conn.close()
            finally:
                srv.shutdown()
                thread.join(timeout=5)

    def test_static_nested_path_resolution_safety(self):
        import workshop.app as app_mod

        with TemporaryDirectory(prefix="static root ") as tmp:
            base = Path(tmp).resolve()
            app_dir = base / "app"
            js_dir = app_dir / "js"
            js_dir.mkdir(parents=True)
            (app_dir / "index.html").write_bytes(b"<html>ok</html>")
            (js_dir / "api.js").write_bytes(b"export const ok = 1;\n")
            outside = base / "secret.txt"
            outside.write_text("TOP_SECRET", encoding="utf8")

            fake_static = {
                "/": ("index.html", "text/html"),
                "/js/api.js": ("js/api.js", "text/javascript"),
                "/bad-rel": ("../secret.txt", "text/plain"),
                "/bad-abs": (str(outside), "text/plain"),
            }
            link_path = app_dir / "escape.js"
            try:
                link_path.symlink_to(outside)
                fake_static["/bad-link"] = ("escape.js", "text/javascript")
            except OSError:
                pass

            with (
                patch.object(app_mod, "STATIC", fake_static),
                patch.object(app_mod, "__file__", str(app_dir / "__init__.py")),
                Server(self.session) as srv,
            ):
                thread = threading.Thread(target=srv.serve_forever, daemon=True)
                thread.start()
                try:
                    def get(path):
                        conn = HTTPConnection(srv.host, timeout=10)
                        try:
                            conn.request("GET", path, headers={"Host": srv.host})
                            res = conn.getresponse()
                            return res.status, res.getheader("Content-Type", ""), res.read()
                        finally:
                            conn.close()

                    status, ctype, body = get("/js/api.js")
                    self.assertEqual(status, 200)
                    self.assertIn("text/javascript", ctype)
                    self.assertEqual(body, b"export const ok = 1;\n")

                    for bad_path in ("/bad-rel", "/bad-abs", "/bad-link", "/../secret.txt", "/missing.js"):
                        st, _, b = get(bad_path)
                        self.assertEqual(st, 404, bad_path)
                        self.assertNotIn(b"TOP_SECRET", b)
                finally:
                    srv.shutdown()
                    thread.join(timeout=5)
