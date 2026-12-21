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

        self.assertEqual(designer.GEMINI_IMAGE_MODELS, ("gemini-nano-banana-3",))
        gemini_provider = next(
            p for p in designer.provider_status(demo=False) if p["id"] == "gemini"
        )
        self.assertEqual(gemini_provider["models"], ["gemini-nano-banana-3"])
        self.assertEqual(gemini_provider["default_model"], "gemini-nano-banana-3")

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

            res_legacy = designer.generate_photoreal(
                "gemini",
                "Legacy model check",
                spec,
                model="gemini-nano-banana-2.1",
            )
            self.assertEqual(res_legacy["model"], "gemini-nano-banana-3")
            legacy_body = json.loads(calls[2]["body"].decode("utf-8"))
            self.assertEqual(legacy_body["model"], "gemini-nano-banana-3")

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
            patch.object(vault, "get", return_value="sk-test-FakeOpenAIKey123456"),
            patch("http.client.HTTPSConnection", side_effect=make_openai_conn),
        ):
            o_fresh = designer.generate_photoreal("openai", "Modern workshop", spec)
            self.assertEqual(o_fresh["model"], designer.OPENAI_IMAGE_MODELS[0])
            self.assertTrue(o_fresh["image_data_url"].startswith("data:image/png;base64,"))
            self.assertEqual(openai_calls[0]["path"], "/v1/images/generations")
            self.assertEqual(openai_calls[0]["headers"]["Content-Type"], "application/json")
            fresh_req = json.loads(openai_calls[0]["body"].decode("utf-8"))
            self.assertEqual(fresh_req["output_format"], "jpeg")
            self.assertEqual(fresh_req["model"], "gpt-image-2.6-flare")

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
            self.assertIn(b'name="output_format"\r\n\r\njpeg', openai_calls[1]["body"])

            # Legacy retired model name maps cleanly to the current default OpenAI model
            o_legacy = designer.generate_photoreal("openai", "Modern workshop", spec, model="gpt-image-1")
            self.assertEqual(o_legacy["model"], "gpt-image-2.6-flare")

            edit_prompt = designer._photoreal_prompt("Remove extra shelving", spec, is_edit=True)
            self.assertIn("Remove extra shelving", edit_prompt)
            self.assertNotIn("bays wide by", edit_prompt)

        # Never leak API key on upstream error
        def make_err_conn(host, timeout=0):
            return _FakeHTTPSConn(host, timeout, recorder=[], reply=_FakeReply(401, b"unauthorized"))

        with (
            patch.object(vault, "get", return_value="sk-test-SecretNeverLeak"),
            patch("http.client.HTTPSConnection", side_effect=make_err_conn),
            self.assertRaises(ValueError) as err_ctx,
        ):
            designer.generate_photoreal("openai", "Test", spec)
        self.assertNotIn("SecretNeverLeak", str(err_ctx.exception))

    def test_all_wood_families_honor_case_opening_minimums(self):
        for fam in ("shelves", "garage", "workshop", "kitchen", "workbench", "bench", "desk", "table"):
            for cols in (1, 2, 3, 4):
                for rows in (1, 2, 3):
                    spec = designer.normalize_spec(
                        {
                            "family": fam,
                            "prop": None,
                            "cols": cols,
                            "rows": rows,
                            "width_mm": 600.0,
                            "depth_mm": 250.0,
                            "height_mm": 500.0,
                        }
                    )
                    res = designer.preview_spec(spec)
                    self.assertGreater(len(res["meshes"]), 0)

    def test_spec_from_project_ignores_non_tote_tool_keepouts(self):
        with TemporaryDirectory(prefix="zen wb ") as tmp:
            proj = Path(tmp) / "shop-bench"
            proj.mkdir()
            (proj / "design.toml").write_text(
                "\n".join(
                    [
                        'name = "shop-bench"',
                        'kind = "wood"',
                        'family = "workbench"',
                        'units = "in"',
                        "width_mm = 863.6",
                        "depth_mm = 762.0",
                        "height_mm = 469.9",
                        'material = "birch-ply"',
                        "thickness_mm = 18",
                        "",
                        "[frame]",
                        'bays = ["shelves"]',
                        "top_sections = 1",
                        'material = "spf"',
                        "thickness_mm = 38.1",
                        "width_mm = 88.9",
                        "inset_mm = 25.4",
                        "lower_rail_z_mm = 70",
                        "",
                        "[case]",
                        'back_material = "hardboard"',
                        "back_mm = 6",
                        "shelves = 1",
                        "",
                        "[[keepouts]]",
                        'id = "tool-1"',
                        'label = "Table saw body"',
                        "origin_mm = [50, 50, 50]",
                        "size_mm = [600, 550, 320]",
                        'mode = "both"',
                        "",
                        "[[keepouts]]",
                        'id = "tool-2"',
                        'label = "Dust port"',
                        "origin_mm = [180, 620, 120]",
                        "size_mm = [110, 100, 110]",
                        'mode = "deployed"',
                        "",
                        "[[keepouts]]",
                        'id = "tool-3"',
                        'label = "Fence rail"',
                        "origin_mm = [300, 30, 180]",
                        "size_mm = [700, 60, 60]",
                        'mode = "both"',
                        "",
                        "[[keepouts]]",
                        'id = "tool-4"',
                        'label = "Cord clearance"',
                        "origin_mm = [450, 650, 220]",
                        "size_mm = [120, 80, 80]",
                        'mode = "deployed"',
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            spec = designer.spec_from_project(proj)
            self.assertIsNone(spec["prop"])
            self.assertEqual(spec["cols"], 1)
            self.assertEqual(spec["rows"], 2)
            preview = designer.preview_spec(spec)
            self.assertGreater(len(preview["meshes"]), 0)

    def test_photoreal_http_400_error_extraction_and_openai_edit_retry(self):
        spec = designer.default_spec()
        prev_png = "data:image/png;base64," + base64.b64encode(_SAMPLE_PNG).decode("ascii")

        # 1. OpenAI multipart edit omits output_compression on first attempt and retries
        #    with minimal fields when HTTP 400 mentions output_format/output_compression/size.
        retry_calls = []
        ok_payload = json.dumps(
            {"data": [{"b64_json": base64.b64encode(_SAMPLE_PNG).decode("ascii")}]}
        ).encode("utf-8")
        err_400_payload = json.dumps(
            {"error": {"message": "Unknown parameter: 'output_format'."}}
        ).encode("utf-8")
        replies = [_FakeReply(400, err_400_payload), _FakeReply(200, ok_payload)]

        def make_retry_conn(host, timeout=0):
            return _FakeHTTPSConn(host, timeout, recorder=retry_calls, reply=replies.pop(0))

        with (
            patch.object(vault, "get", return_value="sk-test-FakeOpenAIKey123456"),
            patch("http.client.HTTPSConnection", side_effect=make_retry_conn),
        ):
            res = designer.generate_photoreal(
                "openai",
                "Warm studio lighting",
                spec,
                previous_image_data_url=prev_png,
            )
        self.assertTrue(res["image_data_url"].startswith("data:image/png;base64,"))
        self.assertEqual(len(retry_calls), 2)
        self.assertNotIn(b'name="output_compression"', retry_calls[0]["body"])
        self.assertIn(b'name="output_format"\r\n\r\njpeg', retry_calls[0]["body"])
        self.assertNotIn(b'name="output_format"', retry_calls[1]["body"])
        self.assertNotIn(b'name="output_compression"', retry_calls[1]["body"])
        self.assertIn(b'name="size"\r\n\r\n1536x1024', retry_calls[1]["body"])

        # 2. Both OpenAI and Gemini surface sanitized JSON error.message on non-200
        gemini_err_body = json.dumps(
            {"error": {"code": 400, "message": "Invalid aspect_ratio\nwith key AIzaFakeLeakKey12345"}}
        ).encode("utf-8")
        with (
            patch.object(vault, "get", return_value="AIzaFakeTestKey123456"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=[], reply=_FakeReply(400, gemini_err_body)
                ),
            ),
            self.assertRaises(ValueError) as g_err,
        ):
            designer.generate_photoreal("gemini", "Studio render", spec)
        self.assertIn("Gemini image request failed (HTTP 400):", str(g_err.exception))
        self.assertIn("Invalid aspect_ratio", str(g_err.exception))
        self.assertNotIn("AIzaFakeLeakKey12345", str(g_err.exception))

        openai_err_body = json.dumps(
            {"error": {"message": "Invalid prompt content for policy check."}}
        ).encode("utf-8")
        with (
            patch.object(vault, "get", return_value="sk-test-FakeOpenAIKey123456"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=[], reply=_FakeReply(400, openai_err_body)
                ),
            ),
            self.assertRaises(ValueError) as o_err,
        ):
            designer.generate_photoreal("openai", "Studio render", spec)
        self.assertIn(
            "OpenAI image request failed (HTTP 400): Invalid prompt content for policy check.",
            str(o_err.exception),
        )

    def test_workbench_multibay_caster_defaults_and_non_tote_copy(self):
        # 2-bay workbench on casters defaults to 6 casters; 3-bay defaults to 8.
        spec_2 = designer.default_spec()
        spec_2.update(family="workbench", prop=None, cols=2, rows=2, casters=True)
        toml_2 = designer.compile_spec_to_toml("wb-two", spec_2)
        parsed_2 = tomllib.loads(toml_2)
        self.assertEqual(parsed_2["casters"]["count"], 6)

        spec_3 = designer.default_spec()
        spec_3.update(family="workbench", prop=None, cols=3, rows=2, casters=True)
        toml_3 = designer.compile_spec_to_toml("wb-three", spec_3)
        parsed_3 = tomllib.loads(toml_3)
        self.assertEqual(parsed_3["casters"]["count"], 8)

        # Explicit caster_count override remains intact.
        spec_override = {**spec_2, "caster_count": 4}
        parsed_ov = tomllib.loads(designer.compile_spec_to_toml("wb-ov", spec_override))
        self.assertEqual(parsed_ov["casters"]["count"], 4)

        # Offline workbench natural-language turns (both None and browser default_spec() Turn 1) keep workbench & omit totes.
        for initial_spec in (None, designer.default_spec()):
            wb_t1 = designer.interpret_prompt(
                "Design a 48 inch wide, 28 inch deep, 36 inch tall walnut workbench with 2 bays and 2 shelves on casters",
                initial_spec,
            )
            s1 = wb_t1["spec"]
            self.assertEqual(s1["family"], "workbench")
            self.assertIsNone(s1["prop"])
            self.assertTrue(s1["casters"])
            self.assertEqual(s1["cols"], 2)
            self.assertEqual(s1["rows"], 2)
            self.assertAlmostEqual(s1["width_mm"], 1219.2, places=1)
            self.assertAlmostEqual(s1["depth_mm"], 711.2, places=1)
            self.assertAlmostEqual(s1["height_mm"], 914.4, places=1)
        wb_t2 = designer.interpret_prompt(
            "Make the frame matte black and the shelves warm oak, and widen it to 60 inches",
            s1,
        )
        s2 = wb_t2["spec"]
        self.assertEqual(s2["family"], "workbench")
        self.assertIsNone(s2["prop"])
        self.assertEqual(s2["appearance"]["frame_color"], "matte-black")
        self.assertEqual(s2["appearance"]["panel_color"], "warm-oak")
        self.assertAlmostEqual(s2["width_mm"], 1524.0, places=1)

        # Non-tote saw-stand / workbench on casters: FFF + build_guide emit zero "tote",
        # avoid "painted-satin satin", use "pieces ·", and include rolling height.
        with TemporaryDirectory(prefix="zen saw ") as tmp:
            root = Path(tmp)
            proj = core.new_project("wood", "hercules-saw-stand", root, family="workbench")
            (proj / "design.toml").write_text(
                "\n".join(
                    [
                        'name = "hercules-saw-stand"',
                        'kind = "wood"',
                        'family = "workbench"',
                        'units = "in"',
                        'currency = "USD"',
                        "width_mm = 1524.0",
                        "depth_mm = 762.0",
                        "height_mm = 863.6",
                        'material = "birch-ply"',
                        "thickness_mm = 18",
                        "",
                        "[appearance]",
                        'frame_color = "slate-blue"',
                        'panel_color = "natural-birch"',
                        'accent_color = "slate-blue"',
                        'finish = "painted-satin"',
                        'sheen = "satin"',
                        "",
                        "[frame]",
                        'bays = ["shelves", "shelves"]',
                        "top_sections = 2",
                        'material = "spf"',
                        "thickness_mm = 38.1",
                        "width_mm = 88.9",
                        "inset_mm = 25.4",
                        "lower_rail_z_mm = 120",
                        "",
                        "[case]",
                        'back_material = "hardboard"',
                        "back_mm = 6",
                        "shelves = 1",
                        "",
                        "[casters]",
                        "count = 6",
                        "mounted_height_mm = 100",
                        "plate_mm = [95, 67]",
                        "load_rating_kg = 135",
                        'block_material = "birch-ply"',
                        "block_thickness_mm = 18",
                        "unit_cost = 15",
                        "",
                        "[[keepouts]]",
                        'id = "miter-saw-1"',
                        'label = "Hercules 12-in miter saw"',
                        "origin_mm = [450, 120, 863.6]",
                        "size_mm = [600, 500, 420]",
                        'mode = "both"',
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            _, _ = wood.build(proj)
            rec = records.read(proj)
            fff = designer.evaluate_fff(proj, rec, rec.data)
            guide = designer.build_guide(proj, rec, rec.data)

            fff_text = json.dumps(
                {k: v for k, v in fff.items() if k != "appearance"},
                ensure_ascii=False,
            ).lower()
            guide_text = json.dumps(
                {k: v for k, v in guide.items() if k != "review_svg"},
                ensure_ascii=False,
            ).lower()
            self.assertNotIn("tote", fff_text)
            self.assertNotIn("tote", guide_text)
            self.assertIn("tool / keep-out clearances", fff_text)
            self.assertIn("workspace & zones", fff_text)
            self.assertIn("rolling height", fff_text)
            self.assertIn("pieces ·", guide_text)
            self.assertIn("rolling", guide["summary"].lower())
            self.assertNotIn("painted-satin satin", guide_text)
            self.assertNotIn("painted-matte matte", guide_text)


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

            # Follow-up photoreal edit using only previous_concept_id (server-side cached image)
            # via start_prompt preserves meshes and returns a natural reply.
            code, s_res = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "start_prompt",
                    "message": "Make the lighting warmer and soften the floor shadows",
                    "mode": "photoreal",
                    "provider": "gemini",
                    "engine": "offline",
                    "spec": p_res["spec"],
                    "previous_concept_id": p_res["concept"]["id"],
                },
            )
            self.assertEqual(code, 200)
            self.assertIn("turn_id", s_res)
            turn_id = s_res["turn_id"]
            ev_res = None
            for _ in range(100):
                ecode, pol = self._post(
                    server,
                    session,
                    {"op": "designer", "action": "events", "turn_id": turn_id, "cursor": 0},
                )
                self.assertEqual(ecode, 200)
                if pol["status"] != "running":
                    ev_res = pol
                    break
            self.assertIsNotNone(ev_res)
            self.assertEqual(ev_res["status"], "done")
            edited = ev_res["result"]
            self.assertEqual(edited["concept"]["mode"], "photoreal")
            self.assertEqual(edited["preview_meshes"], [])
            self.assertIsNone(edited["preview_metrics"])
            self.assertIn("Updated the photorealistic view:", edited["reply"])
            self.assertNotIn("open bays", edited["reply"])

            # Fresh photoreal render on an existing built wood project preserves its real 3D mesh
            wb_dir = core.new_project("wood", "custom-saw-stand", base=session.projects, family="workbench")
            wb_spec = designer.spec_from_project(wb_dir)
            code, wb_photo = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "prompt",
                    "message": "Render a photorealistic studio view of this design",
                    "name": "custom-saw-stand",
                    "spec": wb_spec,
                    "mode": "photoreal",
                    "provider": "gemini",
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(wb_photo["preview_meshes"], [])
            self.assertIsNone(wb_photo["preview_metrics"])
            self.assertEqual(wb_photo["concept"]["label"], "Custom Saw Stand")
            self.assertIn("Rendered a photorealistic view of Custom Saw Stand.", wb_photo["reply"])

            # P0-1: photoreal edit with "garage studio lighting" on a workbench spec
            # must NOT mutate family to "garage" or rebuild meshes.
            wb_edit_src = "data:image/jpeg;base64," + base64.b64encode(_SAMPLE_JPG).decode("ascii")
            code, wb_edit = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "prompt",
                    "message": "Warm garage studio lighting and softer shadows",
                    "spec": wb_spec,
                    "mode": "photoreal",
                    "provider": "gemini",
                    "engine": "offline",
                    "previous_image_data_url": wb_edit_src,
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(wb_edit["spec"]["family"], "workbench")
            self.assertEqual(wb_edit["preview_meshes"], [])
            self.assertIsNone(wb_edit["preview_metrics"])

    def test_local_auth_status_and_deduplicated_clamp_warnings(self):
        session, server = self._start_server(demo=True)

        # P2: GET /auth/status returns 200 JSON in local mode
        conn = HTTPConnection(server.host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/auth/status")
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        auth_data = json.loads(res.read().decode("utf-8"))
        self.assertEqual(
            auth_data,
            {
                "serve": False,
                "authenticated": True,
                "subject": "local",
                "auth_method": "token",
                "demo": True,
            },
        )

        # P1-5: Clamp warnings are deduplicated in designer prompt response
        small_spec = designer.default_spec()
        code, clamped = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "prompt",
                "message": "Make it 10 inches wide",
                "spec": small_spec,
                "mode": "grounded3d",
            },
        )
        self.assertEqual(code, 200)
        warnings = clamped["warnings"]
        self.assertGreater(len(warnings), 0)
        self.assertEqual(len(warnings), len(set(warnings)))

    def test_load_concepts_permission_error_falls_back_gracefully(self):
        with TemporaryDirectory() as tmp:
            folder = core.new_project("wood", "perm-test", Path(tmp), family="workbench")
            with patch.object(designer, "_concept_dir", side_effect=PermissionError("Access is denied")):
                spec, concepts = designer.load_concepts(folder)
                self.assertIsNone(spec)
                self.assertEqual(concepts, [])
                rebuilt = designer.spec_from_project(folder)
                self.assertEqual(rebuilt["family"], "workbench")

    def test_human_title_formatting(self):
        from workshop.intelligence._designer.review import _human_title

        self.assertEqual(_human_title("tote-shelf-3x3-27gal"), "Tote Shelf 3×3 27-gal")
        self.assertEqual(_human_title("3d-fc-01-cord-hook"), "3D Fc 01 Cord Hook")
        self.assertEqual(_human_title("backyard-adu-2x4"), "Backyard ADU 2×4")

    def test_save_concepts_preserves_on_none_and_strips_transient_keys(self):
        with TemporaryDirectory(prefix="zen concepts ") as tmp:
            folder = core.new_project("wood", "keep-concepts", Path(tmp), family="shelves")
            spec = designer.default_spec()
            img = "data:image/png;base64," + base64.b64encode(_SAMPLE_PNG).decode("ascii")
            designer.save_concepts(
                folder,
                spec,
                [
                    {
                        "id": "c1",
                        "label": "First",
                        "prompt": "tote shelf",
                        "image_data_url": img,
                        "mode": "photoreal",
                        "provider": "gemini",
                        "preview_meshes": [{"id": "big"}],
                        "preview_metrics": {"tote_count": 9},
                        "intake_meta": {"summary": "ref"},
                        "reference_preview_url": img,
                        "reference_views": [img],
                    }
                ],
            )
            concepts_path = folder / "concept" / "concepts.json"
            saved_before = json.loads(concepts_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved_before), 1)
            for forbidden in (
                "preview_meshes",
                "preview_metrics",
                "intake_meta",
                "reference_preview_url",
                "reference_views",
            ):
                self.assertNotIn(forbidden, saved_before[0])

            # Passing concepts=None (e.g. Stage 2 finish swatch repromote) preserves concepts.json
            updated_spec = {
                **spec,
                "appearance": {**spec["appearance"], "frame_color": "navy"},
            }
            designer.save_concepts(folder, updated_spec, None)
            saved_after = json.loads(concepts_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_after, saved_before)
            reloaded_spec, _ = designer.load_concepts(folder)
            self.assertEqual(reloaded_spec["appearance"]["frame_color"], "navy")

    def test_wood_sheet_svg_has_no_inline_style_attributes(self):
        from workshop.wood import sheet as wood_sheet

        with TemporaryDirectory(prefix="zen svg ") as tmp:
            spec = designer.default_spec()
            spec.update(cols=2, rows=2, casters=True, family="garage")
            folder = designer.scaffold_project("wood", "svg-csp-test", Path(tmp), spec, units="in")
            data = wood_params.normalize(tomllib.loads((folder / "design.toml").read_text("utf-8")))
            job = wood.parse(data)
            svg = wood_sheet.sheet(job, data).decode("utf-8")
            self.assertNotIn(" style=", svg)
            self.assertIn(".floor-note{font-size:11px}", svg)
            self.assertIn(".value-sm{font-size:20px}", svg)
            self.assertIn(".clear-label{font-size:15px}", svg)
            self.assertIn("FLOOR", svg)
            self.assertIn("KEY CLEARANCES", svg)

    def test_compile_imperial_wood_toml_builds_and_roundtrips(self):
        cases = [
            (2, 2, True, "shelves"),
            (3, 2, True, "garage"),
            (2, 2, True, "workbench"),
        ]
        with TemporaryDirectory(prefix="zen imperial ") as tmp:
            root = Path(tmp)
            for idx, (cols, rows, casters, family) in enumerate(cases):
                with self.subTest(cols=cols, rows=rows, casters=casters, family=family):
                    spec = designer.default_spec()
                    spec.update(cols=cols, rows=rows, casters=casters, family=family)
                    toml_text = designer.compile_spec_to_toml(f"imp-{idx}", spec, units="in")
                    parsed = tomllib.loads(toml_text)
                    self.assertEqual(parsed["units"], "in")
                    self.assertIn("width_in", parsed)
                    self.assertIn("depth_in", parsed)
                    self.assertIn("height_in", parsed)
                    self.assertIn("thickness_in", parsed)
                    self.assertNotIn("width_mm", parsed)
                    for panel in parsed.get("extra_panels", []):
                        self.assertIn("origin_in", panel)
                        self.assertIn("size_in", panel)
                        self.assertNotIn("origin_mm", panel)
                    for ko in parsed.get("keepouts", []):
                        self.assertIn("origin_in", ko)
                        self.assertIn("size_in", ko)
                        self.assertNotIn("origin_mm", ko)

                    folder = designer.scaffold_project(
                        "wood", f"imp-{idx}", root, spec, units="in"
                    )
                    _, report = wood.build(folder)
                    _, val_report = wood.validate(folder)
                    self.assertEqual(report, val_report)
                    self.assertEqual(val_report["checks"]["clashes"], 0)
                    self.assertEqual(val_report["checks"]["keepout_clashes"], 0)

                    # Round-trip from design.toml without concept/spec.json
                    rt = designer.spec_from_project(folder)
                    self.assertEqual(rt["family"], family)
                    self.assertEqual(rt["cols"], cols)
                    self.assertEqual(rt["rows"], rows)
                    self.assertEqual(rt["casters"], casters)
                    self.assertAlmostEqual(rt["thickness_mm"], spec["thickness_mm"], places=3)

        # Promote endpoint accepts units="in" and rejects invalid units
        session, server = self._start_server(demo=True)
        spec = designer.default_spec()
        spec.update(cols=2, rows=2, casters=True, family="workbench")
        code, bad = self._post(
            server,
            session,
            {"op": "designer", "action": "promote", "spec": spec, "units": "cm"},
        )
        self.assertEqual(code, 400)
        self.assertIn("in", bad["error"])

        code, prom = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "promote",
                "spec": spec,
                "name": "imp-promote",
                "units": "in",
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(prom["fff"]["overall_ok"])
        prom_toml = tomllib.loads(
            (self.home / "projects" / "imp-promote" / "design.toml").read_text("utf-8")
        )
        self.assertEqual(prom_toml["units"], "in")
        self.assertIn("width_in", prom_toml)

        # Invalid units rejected directly by compiler
        with self.assertRaises(ValueError):
            designer.compile_spec_to_toml("bad-units", spec, units="ft")

    def test_multi_domain_offline_prompts_and_preview_compile(self):
        # 1. Mechanical part (plate, M6, 100 x 60 x 6 mm)
        r_part = designer.interpret_prompt(
            "Design an M6 steel mounting plate 100mm wide by 60mm tall and 6mm thick with 4 corner holes",
            designer.default_spec("wood"),
        )
        sp_part = r_part["spec"]
        self.assertEqual(sp_part["domain"], "part")
        self.assertEqual(sp_part["part"], "plate")
        self.assertEqual(sp_part["hardware"], "M6")
        self.assertEqual(sp_part["dimensions"]["width_mm"], 100.0)
        self.assertEqual(sp_part["dimensions"]["depth_mm"], 60.0)
        self.assertEqual(sp_part["dimensions"]["height_mm"], 6.0)
        prev_part = designer.preview_spec(sp_part)
        self.assertGreaterEqual(len(prev_part["meshes"]), 1)
        self.assertIn('kind = "part"', designer.compile_for_domain("test-part", sp_part))

        # 2. Custom 3D electronics enclosure (tray, 120 x 80 x 45 mm, 3 mm walls)
        r_custom = designer.interpret_prompt(
            "Custom 3D electronics enclosure box 120mm wide by 80mm deep by 45mm tall with 3mm walls",
            designer.default_spec("wood"),
        )
        sp_custom = r_custom["spec"]
        self.assertEqual(sp_custom["domain"], "custom")
        self.assertEqual(sp_custom["shape_kind"], "tray")
        self.assertEqual(sp_custom["width_mm"], 120.0)
        self.assertEqual(sp_custom["depth_mm"], 80.0)
        self.assertEqual(sp_custom["height_mm"], 45.0)
        self.assertEqual(sp_custom["wall_mm"], 3.0)
        prev_custom = designer.preview_spec(sp_custom)
        self.assertGreaterEqual(len(prev_custom["meshes"]), 1)
        self.assertIn('kind = "custom"', designer.compile_for_domain("test-custom", sp_custom))

        # 3. Floor plan (14 ft x 12 ft, 36 in door, 2 windows)
        r_plan = designer.interpret_prompt(
            "Draft a 14 ft by 12 ft workshop studio floor plan with one 36 inch entry door and two windows",
            designer.default_spec("wood"),
        )
        sp_plan = r_plan["spec"]
        self.assertEqual(sp_plan["domain"], "plan")
        self.assertEqual(sp_plan["units"], "in")
        self.assertAlmostEqual(sp_plan["width_mm"], 4267.2, places=1)
        self.assertAlmostEqual(sp_plan["depth_mm"], 3657.6, places=1)
        self.assertEqual(len(sp_plan["doors"]), 1)
        self.assertAlmostEqual(sp_plan["doors"][0]["width_mm"], 914.4, places=1)
        self.assertEqual(len(sp_plan["windows"]), 2)
        prev_plan = designer.preview_spec(sp_plan)
        self.assertGreaterEqual(len(prev_plan["meshes"]), 4)
        self.assertIn('kind = "plan"', designer.compile_for_domain("test-plan", sp_plan))

    def test_apply_spec_patch_domain_switching_guard(self):
        from workshop.intelligence._designer.interpret import _apply_spec_patch

        wood_spec = designer.default_spec("wood")
        sp_part, w_part = _apply_spec_patch(
            wood_spec,
            {
                "domain": "part",
                "part": "plate",
                "hardware": "M6",
                "width_mm": 100,
                "depth_mm": 60,
                "height_mm": 6,
            },
            allow_domain_switch=True,
        )
        self.assertEqual(sp_part["domain"], "part")
        self.assertEqual(sp_part["hardware"], "M6")
        self.assertEqual(sp_part["dimensions"]["width_mm"], 100.0)
        self.assertEqual(sp_part["dimensions"]["depth_mm"], 60.0)
        self.assertEqual(sp_part["dimensions"]["height_mm"], 6.0)
        self.assertEqual(w_part, [])

        sp_custom, _ = _apply_spec_patch(
            wood_spec,
            {"domain": "custom", "shape_kind": "tray", "width_mm": 120, "depth_mm": 80, "height_mm": 45, "wall_mm": 3},
            allow_domain_switch=True,
        )
        self.assertEqual(sp_custom["domain"], "custom")
        self.assertEqual(sp_custom["wall_mm"], 3.0)

        sp_plan, _ = _apply_spec_patch(
            wood_spec,
            {"domain": "plan", "units": "in", "width_mm": 4267.2, "depth_mm": 3657.6, "_door_width_mm": 914.4, "_window_count": 2},
            allow_domain_switch=True,
        )
        self.assertEqual(sp_plan["domain"], "plan")
        self.assertEqual(len(sp_plan["windows"]), 2)

        # Saved project lock prevents switching domains
        blocked, b_warn = _apply_spec_patch(
            wood_spec,
            {"domain": "part", "part": "plate", "hardware": "M6"},
            allow_domain_switch=False,
        )
        self.assertEqual(designer.spec_domain(blocked), "wood")
        self.assertTrue(any("Cannot switch saved wood project" in msg for msg in b_warn))

    def test_plan_preview_meshes_and_zen_routes(self):
        from workshop.app import projects as projects_mod
        from workshop.plans import model as plans_model
        from workshop.review import records

        r_plan = designer.interpret_prompt(
            "Draft a 14 ft by 12 ft workshop studio floor plan with one 36 inch entry door and two windows",
            designer.default_spec("wood"),
        )
        sp_plan = r_plan["spec"]
        toml_text = designer.compile_for_domain("studio-plan", sp_plan)
        data = tomllib.loads(toml_text)

        meshes = designer.plan_preview_meshes(data)
        roles = {m.get("role") for m in meshes}
        self.assertTrue({"wall", "floor", "door", "window"}.issubset(roles))
        self.assertFalse(any(m.get("role") == "gable" for m in meshes))

        wall_zs = [
            pt[2]
            for m in meshes
            if m.get("role") == "wall"
            for pt in m.get("points", [])
        ]
        self.assertAlmostEqual(max(wall_zs), plans_model.ASSUMED_WALL_HEIGHT_MM, places=2)
        self.assertAlmostEqual(min(wall_zs), 0.0, places=2)

        floor_zs = [
            pt[2]
            for m in meshes
            if m.get("role") == "floor"
            for pt in m.get("points", [])
        ]
        self.assertAlmostEqual(max(floor_zs), 0.0, places=2)
        self.assertLess(min(floor_zs), 0.0)

        prev = designer.preview_spec(sp_plan)
        self.assertEqual({m.get("role") for m in prev["meshes"]}, roles)

        session, server = self._start_server(demo=True)
        code, prom = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "promote",
                "name": "studio-plan-zen",
                "spec": sp_plan,
                "units": "in",
            },
        )
        self.assertEqual(code, 200, prom)
        prom_roles = {m.get("role") for m in prom["mesh"]}
        self.assertTrue({"wall", "floor", "door", "window"}.issubset(prom_roles))

        code, fff = self._post(
            server,
            session,
            {"op": "designer", "action": "fff", "name": "studio-plan-zen"},
        )
        self.assertEqual(code, 200, fff)
        self.assertTrue({"wall", "floor", "door", "window"}.issubset({m.get("role") for m in fff["preview_meshes"]}))

        code, status = self._post(
            server,
            session,
            {"op": "designer", "action": "status", "name": "studio-plan-zen"},
        )
        self.assertEqual(code, 200, status)
        self.assertTrue({"wall", "floor", "door", "window"}.issubset({m.get("role") for m in status["preview_meshes"]}))

        # Preserve Advanced Studio / test_app.py contract: projects.mesh returns [] for plan.
        folder = session.projects / "studio-plan-zen"
        self.assertEqual(projects_mod.mesh(records.read(folder)), [])
