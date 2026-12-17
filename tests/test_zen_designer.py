"""Tests for Zen Visual Designer backend, wood geometry validation, photoreal APIs, and Studio endpoints."""

import base64
import json
import threading
import tomllib
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, machine, wood
from workshop.app import STATIC, Server, Session
from workshop.intelligence import designer, vault
from workshop.review import records
from workshop.wood import params as wood_params

_SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
_SAMPLE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


class _FakeReply:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self._buf = BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeHTTPSConn:
    def __init__(self, host: str, timeout: float = 0, *, recorder: list, reply: _FakeReply):
        self.host = host
        self.timeout = timeout
        self._recorder = recorder
        self._reply = reply

    def request(self, method: str, path: str, body=None, headers=None):
        self._recorder.append(
            {
                "host": self.host,
                "timeout": self.timeout,
                "method": method,
                "path": path,
                "body": body,
                "headers": dict(headers or {}),
            }
        )

    def getresponse(self):
        return self._reply

    def close(self):
        pass


class ZenDesignerUnitTests(TestCase):
    def test_multi_turn_tote_shelf_prompts(self):
        spec = designer.default_spec()
        self.assertEqual((spec["cols"], spec["rows"], spec["prop"]), (3, 3, "tote-27gal"))

        r1 = designer.interpret_prompt("Shelves for 27-gal black totes with yellow lids", spec)
        s1 = r1["spec"]
        self.assertEqual(s1["prop"], "tote-27gal")
        self.assertEqual(s1["appearance"]["frame_color"], "natural-birch")

        r2 = designer.interpret_prompt("Make it 4 wide and 2 tall", s1)
        s2 = r2["spec"]
        self.assertEqual((s2["cols"], s2["rows"]), (4, 2))

        r3 = designer.interpret_prompt("Paint it slate blue", s2)
        s3 = r3["spec"]
        self.assertEqual(s3["appearance"]["frame_color"], "slate-blue")
        self.assertEqual(s3["appearance"]["panel_color"], "slate-blue")

        r4 = designer.interpret_prompt("Paint the frame blue and shelves birch", s3)
        s4 = r4["spec"]
        self.assertEqual(s4["appearance"]["frame_color"], "blue")
        self.assertEqual(s4["appearance"]["panel_color"], "natural-birch")

        r5 = designer.interpret_prompt("Make it 72 inches wide and add heavy-duty casters", s4)
        s5 = r5["spec"]
        self.assertAlmostEqual(s5["width_mm"], 72.0 * 25.4, places=2)
        self.assertEqual(s5["cols"], 4)
        self.assertTrue(s5["casters"])

        r6 = designer.interpret_prompt("Switch to 9 totes in 17-gal size in garage family", s5)
        s6 = r6["spec"]
        self.assertEqual(s6["prop"], "tote-17gal")
        self.assertEqual((s6["cols"], s6["rows"]), (3, 3))
        self.assertEqual(s6["family"], "garage")

        r7 = designer.interpret_prompt("Make it unpainted with 12-gal totes", s6)
        s7 = r7["spec"]
        self.assertEqual(s7["prop"], "tote-12gal")
        self.assertEqual(s7["appearance"]["finish"], "natural")
        self.assertEqual(s7["appearance"]["frame_color"], "natural-birch")

    def test_compile_toml_and_wood_validate_zero_clashes(self):
        configs = [
            (1, 2, False, "natural-birch", "shelves"),
            (2, 3, False, "blue", "shelves"),
            (3, 3, True, "slate-blue", "garage"),
            (4, 2, False, "sage-green", "shelves"),
            (4, 3, True, "navy", "shelves"),
            (2, 2, True, "matte-black", "workbench"),
        ]
        with TemporaryDirectory(prefix="zen wood ") as tmp:
            root = Path(tmp)
            for idx, (cols, rows, casters, color, family) in enumerate(configs):
                with self.subTest(cols=cols, rows=rows, casters=casters, family=family):
                    spec = designer.default_spec()
                    spec.update(
                        cols=cols,
                        rows=rows,
                        casters=casters,
                        family=family,
                        appearance={
                            "frame_color": color,
                            "panel_color": color,
                            "accent_color": color,
                            "finish": "painted-satin",
                            "sheen": "satin",
                        },
                    )
                    canonical_toml = designer.compile_spec_to_toml("tote-rack", spec)
                    parsed_canonical = tomllib.loads(canonical_toml)
                    self.assertIn("appearance", parsed_canonical)
                    self.assertEqual(parsed_canonical["appearance"]["frame_color"], color)

                    proj_name = f"rack-{idx}"
                    folder = core.new_project("wood", proj_name, root, family=family)
                    (folder / "design.toml").write_text(
                        designer.compile_for_wood(proj_name, spec),
                        encoding="utf-8",
                    )
                    _, report = wood.build(folder)
                    _, val_report = wood.validate(folder)
                    self.assertEqual(report, val_report)
                    self.assertEqual(val_report["checks"]["clashes"], 0)
                    self.assertEqual(val_report["checks"]["keepout_clashes"], 0)
                    self.assertEqual(val_report["checks"]["keepouts"], cols * rows)

                    # Verify every tote keepout maintains >= 2 mm clearance from every wood piece.
                    job = wood.parse(wood_params.normalize(tomllib.loads((folder / "design.toml").read_text("utf-8"))))
                    self.assertEqual(len(job.keepouts), cols * rows)
                    for ko in job.keepouts:
                        kx0, ky0, kz0 = ko.origin
                        kx1, ky1, kz1 = kx0 + ko.size[0], ky0 + ko.size[1], kz0 + ko.size[2]
                        for piece in job.pieces:
                            px0, py0, pz0 = piece.origin
                            px1, py1, pz1 = px0 + piece.size[0], py0 + piece.size[1], pz0 + piece.size[2]
                            dx = max(px0 - kx1, kx0 - px1)
                            dy = max(py0 - ky1, ky0 - py1)
                            dz = max(pz0 - kz1, kz0 - pz1)
                            self.assertGreaterEqual(max(dx, dy, dz), 2.0 - 1e-3)

    def test_preview_spec_returns_meshes_and_metrics(self):
        spec = designer.default_spec()
        spec["appearance"]["frame_color"] = "cobalt-blue"
        res = designer.preview_spec(spec)
        self.assertGreater(len(res["meshes"]), 5)
        self.assertEqual(res["metrics"]["tote_count"], 9)
        self.assertGreaterEqual(res["metrics"]["side_clearance_mm"], 25.0)
        self.assertGreaterEqual(res["metrics"]["top_clearance_mm"], 45.0)
        self.assertIn("[appearance]", res["toml_preview"])

    def test_photoreal_gemini_and_openai_fresh_and_edits(self):
        spec = designer.default_spec()
        spec["appearance"]["frame_color"] = "blue"

        # Demo guard
        with self.assertRaisesRegex(ValueError, "without --demo"):
            designer.generate_photoreal("gemini", "Show in garage", spec, demo=True)

        # Gemini Nano Banana fresh + edit
        calls = []
        gemini_payload = json.dumps(
            {
                "steps": [
                    {"type": "thought", "content": []},
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": "Rendered studio view."},
                            {
                                "type": "image",
                                "mime_type": "image/jpeg",
                                "data": base64.b64encode(_SAMPLE_JPG).decode("ascii"),
                            },
                        ],
                    },
                ]
            }
        ).encode("utf-8")

        def make_gemini_conn(host, timeout=0):
            return _FakeHTTPSConn(host, timeout, recorder=calls, reply=_FakeReply(200, gemini_payload))

        with (
            patch.object(vault, "get", return_value="AIzaFakeTestKey123456"),
            patch("http.client.HTTPSConnection", side_effect=make_gemini_conn),
        ):
            res_fresh = designer.generate_photoreal(
                "gemini",
                "Render in sunlit garage",
                spec,
                model="gemini-nano-banana-3",
            )
            self.assertTrue(res_fresh["image_data_url"].startswith("data:image/jpeg;base64,"))
            self.assertEqual(res_fresh["model"], "gemini-nano-banana-3")
            self.assertEqual(calls[0]["host"], "generativelanguage.googleapis.com")
            self.assertEqual(calls[0]["path"], "/v1beta/interactions")
            self.assertEqual(calls[0]["timeout"], 90)
            self.assertEqual(calls[0]["headers"]["x-goog-api-key"], "AIzaFakeTestKey123456")
            self.assertEqual(calls[0]["headers"]["Api-Revision"], "2026-05-20")
            req_body = json.loads(calls[0]["body"].decode("utf-8"))
            self.assertFalse(req_body["store"])
            self.assertEqual(req_body["response_modalities"], ["text", "image"])
            self.assertEqual(req_body["response_format"]["aspect_ratio"], "16:9")
            self.assertEqual(len(req_body["input"]), 1)

            res_edit = designer.generate_photoreal(
                "gemini",
                "Add warm shop lighting",
                spec,
                previous_image_data_url=res_fresh["image_data_url"],
            )
            self.assertTrue(res_edit["image_data_url"].startswith("data:image/jpeg;base64,"))
            edit_body = json.loads(calls[1]["body"].decode("utf-8"))
            self.assertEqual(len(edit_body["input"]), 2)
            self.assertEqual(edit_body["input"][1]["type"], "image")

        # OpenAI Image fresh (JSON) + edit (multipart/form-data)
        openai_calls = []
        openai_payload = json.dumps(
            {
                "data": [
                    {
                        "b64_json": base64.b64encode(_SAMPLE_PNG).decode("ascii"),
                        "revised_prompt": "Crisp garage shelf",
                    }
                ]
            }
        ).encode("utf-8")

        def make_openai_conn(host, timeout=0):
            return _FakeHTTPSConn(host, timeout, recorder=openai_calls, reply=_FakeReply(200, openai_payload))

        with (
            patch.object(vault, "get", return_value="sk-proj-FakeOpenAIKey123456"),
            patch("http.client.HTTPSConnection", side_effect=make_openai_conn),
        ):
            o_fresh = designer.generate_photoreal("openai", "Modern workshop", spec)
            self.assertTrue(o_fresh["image_data_url"].startswith("data:image/png;base64,"))
            self.assertEqual(openai_calls[0]["path"], "/v1/images/generations")
            self.assertEqual(openai_calls[0]["headers"]["Content-Type"], "application/json")

            o_edit = designer.generate_photoreal(
                "openai",
                "Paint slate blue",
                spec,
                previous_image_data_url=o_fresh["image_data_url"],
            )
            self.assertTrue(o_edit["image_data_url"].startswith("data:image/png;base64,"))
            self.assertEqual(openai_calls[1]["path"], "/v1/images/edits")
            self.assertIn("multipart/form-data; boundary=", openai_calls[1]["headers"]["Content-Type"])
            self.assertIn(b'name="image"', openai_calls[1]["body"])

        # Never leak API key on upstream error
        def make_err_conn(host, timeout=0):
            return _FakeHTTPSConn(host, timeout, recorder=[], reply=_FakeReply(401, b"unauthorized"))

        with (
            patch.object(vault, "get", return_value="sk-proj-SecretNeverLeak"),
            patch("http.client.HTTPSConnection", side_effect=make_err_conn),
            self.assertRaises(ValueError) as err_ctx,
        ):
            designer.generate_photoreal("openai", "Test", spec)
        self.assertNotIn("SecretNeverLeak", str(err_ctx.exception))


class ZenDesignerStudioApiTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="zen studio ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))

    def _start_server(self, *, demo: bool):
        session = Session(self.home, machine.defaults(), demo=demo)
        server = Server(session, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return session, server

    def _post(self, server, session, payload: dict):
        conn = HTTPConnection(server.host, timeout=15)
        self.addCleanup(conn.close)
        conn.request(
            "POST",
            "/api",
            json.dumps(payload).encode("utf-8"),
            {
                "Content-Type": "application/json",
                "Origin": "http://" + server.host,
                "Authorization": "Bearer " + session.secret,
            },
        )
        res = conn.getresponse()
        return res.status, json.loads(res.read().decode("utf-8"))

    def test_static_zen_route_and_http_roundtrip(self):
        self.assertEqual(STATIC["/js/views/zen.js"], ("js/views/zen.js", "text/javascript"))

        session, server = self._start_server(demo=True)

        # If zen.js exists on disk (post-merge), verify HTTP GET returns 200 JS.
        zen_path = Path(__file__).resolve().parents[1] / "workshop" / "app" / "js" / "views" / "zen.js"
        if zen_path.is_file():
            conn = HTTPConnection(server.host, timeout=10)
            self.addCleanup(conn.close)
            conn.request("GET", "/js/views/zen.js")
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertIn("text/javascript", r.getheader("Content-Type", ""))

        # 1. status
        code, st = self._post(server, session, {"op": "designer", "action": "status"})
        self.assertEqual(code, 200)
        self.assertTrue(st["demo"])
        self.assertEqual(st["default_mode"], "grounded3d")
        self.assertIn("slate-blue", st["finishes"])
        self.assertIn("tote-27gal", st["props"])

        # 2. prompt (grounded3d allowed in demo)
        code, p1 = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "prompt",
                "message": "3 wide by 2 tall shelves for 27-gal totes, paint it slate blue",
                "spec": st["spec"],
                "mode": "grounded3d",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual((p1["spec"]["cols"], p1["spec"]["rows"]), (3, 2))
        self.assertEqual(p1["spec"]["appearance"]["frame_color"], "slate-blue")
        self.assertGreater(len(p1["preview_meshes"]), 5)
        self.assertIn("[appearance]", p1["toml_preview"])

        # 3. photoreal blocked in demo mode
        code, err = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "prompt",
                "message": "Render photorealistic",
                "spec": p1["spec"],
                "mode": "photoreal",
                "provider": "gemini",
            },
        )
        self.assertEqual(code, 400)
        self.assertIn("without --demo", err["error"])

        # 4. promote -> creates & builds wood project, stores concept/ outside out/, returns FFF
        events = []
        with patch.object(session, "_publish_event", side_effect=lambda t, d: events.append((t, d))):
            code, prom = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "promote",
                    "spec": p1["spec"],
                    "concepts": [p1["concept"]],
                },
            )
        self.assertEqual(code, 200)
        proj = prom["project"]
        self.assertEqual(proj["status"], "Current")
        self.assertGreater(len(prom["mesh"]), 5)
        self.assertTrue(any("color" in m for m in prom["mesh"]))
        self.assertTrue(any(m.get("role") == "prop" for m in prom["mesh"]))
        self.assertTrue(prom["fff"]["overall_ok"])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "project_updated")
        self.assertEqual(events[0][1]["project"], proj["name"])

        proj_dir = self.home / "projects" / proj["name"]
        self.assertTrue((proj_dir / "concept" / "spec.json").is_file())
        self.assertTrue((proj_dir / "concept" / "concepts.json").is_file())
        self.assertFalse((proj_dir / "out" / proj["revision"] / "concept").exists())

        # 5. fff & instructions endpoints
        code, fff = self._post(
            server,
            session,
            {"op": "designer", "action": "fff", "name": proj["name"]},
        )
        self.assertEqual(code, 200)
        self.assertTrue(fff["overall_ok"])
        self.assertEqual(fff["fit"]["status"], "pass")
        self.assertEqual(fff["appearance"]["frame_color"], "slate-blue")

        code, guide = self._post(
            server,
            session,
            {"op": "designer", "action": "instructions", "name": proj["name"]},
        )
        self.assertEqual(code, 200)
        self.assertEqual(guide["name"], proj["name"])
        self.assertIn("stock", guide["prep"])
        self.assertIn("finish", guide["prep"])
        self.assertIn("hardware", guide["prep"])
        self.assertIn("tools", guide["prep"])
        self.assertGreater(len(guide["steps"]), 0)
        self.assertIn("<svg", guide["review_svg"])
        self.assertTrue(guide["has_assembly_html"])
        self.assertTrue(guide["has_assembly_pdf"])

    def test_personal_session_photoreal_prompt_and_repromote(self):
        session, server = self._start_server(demo=False)
        gemini_payload = json.dumps(
            {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "image",
                                "mime_type": "image/jpeg",
                                "data": base64.b64encode(_SAMPLE_JPG).decode("ascii"),
                            }
                        ],
                    }
                ]
            }
        ).encode("utf-8")

        with (
            patch.object(vault, "get", side_effect=lambda p: "AIzaFakePersonalKey" if p == "gemini" else None),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=[], reply=_FakeReply(200, gemini_payload)
                ),
            ),
        ):
            code, st = self._post(server, session, {"op": "designer", "action": "status"})
            self.assertEqual(code, 200)
            self.assertEqual(st["default_mode"], "auto")

            code, p_res = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "prompt",
                    "message": "2x2 garage tote shelf in navy",
                    "mode": "photoreal",
                    "provider": "gemini",
                    "reference_png": "data:image/png;base64," + base64.b64encode(_SAMPLE_PNG).decode("ascii"),
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(p_res["concept"]["mode"], "photoreal")
            self.assertEqual(p_res["concept"]["provider"], "gemini")
            self.assertTrue(p_res["concept"]["image_data_url"].startswith("data:image/jpeg;base64,"))
