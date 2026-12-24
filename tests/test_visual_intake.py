"""Offline tests for Visual & Drawing Intake, multi-domain designer/promote/FFF/guides, and /api/intake."""

import base64
import io
import json
import os
import threading
import tomllib
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from reportlab.pdfgen import canvas as rl_canvas

from workshop import core, machine, settings
from workshop.app import Server, Session
from workshop.capture import image as cap_image
from workshop.intelligence import designer, engines, intake, ollama, vault


def _make_png_bytes(width: int = 64, height: int = 48, color: tuple[int, int, int] = (40, 110, 100)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_animated_webp_bytes() -> bytes:
    f1 = Image.new("RGB", (32, 32), (255, 0, 0))
    f2 = Image.new("RGB", (32, 32), (0, 255, 0))
    buf = io.BytesIO()
    f1.save(buf, format="WEBP", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


def _make_mcmaster_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(612, 792))
    c.setFont("Helvetica-Bold", 14)
    c.drawString(72, 720, "McMaster-Carr Mounting Plate Drawing")
    c.setFont("Helvetica", 11)
    c.drawString(72, 690, "WIDTH 110 mm")
    c.drawString(72, 670, "DEPTH 70 mm")
    c.drawString(72, 650, "THK 6 mm")
    c.drawString(72, 630, "PITCH X 80 mm")
    c.drawString(72, 610, "PITCH Y 40 mm")
    c.drawString(72, 590, "CORNER R 6 mm")
    c.drawString(72, 570, "4X DIA 6.6 mm M6 CLEARANCE")
    c.rect(72, 320, 220, 140)
    c.showPage()
    c.save()
    return buf.getvalue()


class _FakeReply:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self._buf = io.BytesIO(body)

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


class VisualIntakeUnitTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="intake unit ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))

    def test_mcmaster_pdf_and_png_part_promote_and_fff(self):
        pdf_bytes = _make_mcmaster_pdf_bytes()
        pdf_url = "data:application/pdf;base64," + base64.b64encode(pdf_bytes).decode("ascii")

        res = intake.process_intake(
            filename="mcmaster-9910-plate.pdf",
            mime_type="application/pdf",
            data_url=pdf_url,
            prompt="Machined aluminum mounting plate",
            vision_provider="offline",
            home=self.home,
            demo=False,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["domain"], "part")
        self.assertEqual(res["source_kind"], "drawing_pdf")
        self.assertTrue(res["reference_preview_url"].startswith("data:image/png;base64,"))
        self.assertEqual(res["spec"]["part"], "plate")
        self.assertEqual(res["spec"]["hardware"], "M6")
        dims = res["spec"]["dimensions"]
        self.assertEqual(dims["width_mm"], 110.0)
        self.assertEqual(dims["depth_mm"], 70.0)
        self.assertEqual(dims["height_mm"], 6.0)
        self.assertGreater(len(res["preview_meshes"]), 0)

        dim_map = {d["key"]: d for d in res["dimensions"]}
        self.assertEqual(dim_map["width_mm"]["provenance"], "measured")
        self.assertIn("Drawing callout", dim_map["width_mm"]["evidence"])
        self.assertTrue((self.home / ".cad" / "intake" / f"{res['intake_id']}.pdf").is_file())

        # Also test PNG McMaster drawing with prompt dimensions
        png_url = "data:image/png;base64," + base64.b64encode(_make_png_bytes(400, 260)).decode("ascii")
        png_res = intake.process_intake(
            filename="mcmaster-flange-drawing.png",
            mime_type="image/png",
            data_url=png_url,
            prompt="Circular flange OD 90 mm, center bore 24 mm, bolt circle 64 mm, M5 hardware, 6 mm thick",
            vision_provider="offline",
            home=self.home,
            demo=False,
        )
        self.assertEqual(png_res["domain"], "part")
        self.assertEqual(png_res["spec"]["part"], "flange")
        self.assertEqual(png_res["spec"]["hardware"], "M5")
        self.assertGreater(len(png_res["preview_meshes"]), 0)

    def test_calibrated_silhouette_profile_and_custom_and_plan(self):
        with TemporaryDirectory() as tmp_img_dir:
            sample_path = cap_image.sample(Path(tmp_img_dir) / "bracket.png", sketch=False)
            sample_bytes = sample_path.read_bytes()
        data_url = "data:image/png;base64," + base64.b64encode(sample_bytes).decode("ascii")

        # 800 px baseline in sample() -> 120 mm span => 0.15 mm/px
        res = intake.process_intake(
            filename="bracket-silhouette.png",
            mime_type="image/png",
            data_url=data_url,
            prompt="Laser cut mounting bracket silhouette",
            domain_override="auto",
            calibration={"p1": [50, 540], "p2": [850, 540], "span_mm": 120.0},
            vision_provider="offline",
            home=self.home,
            demo=False,
        )
        self.assertEqual(res["domain"], "profile")
        self.assertEqual(res["source_kind"], "calibrated_silhouette")
        self.assertAlmostEqual(res["spec"]["width_mm"], 120.0, places=1)
        self.assertEqual(len(res["spec"]["holes_mm"]), 3)
        dim_map = {d["key"]: d for d in res["dimensions"]}
        self.assertEqual(dim_map["width_mm"]["provenance"], "measured")
        self.assertEqual(dim_map["thickness_mm"]["provenance"], "estimated")
        self.assertTrue(any(m["key"] == "thickness_mm" for m in res["missing_dimensions"]))

        # apply_dimensions confirms thickness_mm -> measured
        applied = designer.apply_dimension_overrides(
            res["spec"], {"thickness_mm": 5.0}, units="mm"
        )
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["spec"]["thickness_mm"], 5.0)
        app_map = {d["key"]: d for d in applied["dimensions"]}
        self.assertEqual(app_map["thickness_mm"]["provenance"], "measured")
        self.assertEqual(app_map["thickness_mm"]["evidence"], "Confirmed by user")
        self.assertEqual(app_map["width_mm"]["provenance"], "measured")

        # Calibrated custom solid
        custom_res = intake.process_intake(
            filename="sensor-enclosure.png",
            mime_type="image/png",
            data_url=data_url,
            prompt="3D printed enclosure tray",
            domain_override="custom",
            calibration={"p1": [50, 540], "p2": [850, 540], "span_mm": 100.0},
            vision_provider="offline",
            home=self.home,
            demo=False,
        )
        self.assertEqual(custom_res["domain"], "custom")
        self.assertEqual(custom_res["spec"]["shape_kind"], "tray")
        self.assertGreater(len(custom_res["preview_meshes"]), 0)

        # Plan domain
        plan_res = intake.process_intake(
            filename="workshop-floorplan.png",
            mime_type="image/png",
            data_url="data:image/png;base64," + base64.b64encode(_make_png_bytes(120, 90)).decode("ascii"),
            prompt="24 ft x 18 ft studio floor plan",
            domain_override="auto",
            vision_provider="offline",
            home=self.home,
            demo=False,
        )
        self.assertEqual(plan_res["domain"], "plan")
        self.assertGreater(len(plan_res["preview_meshes"]), 0)

    def test_subscription_vision_reads_rendered_references_without_vault(self):
        def ref(name, mime, data):
            url = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
            return {"filename": name, "mime_type": mime, "data_url": url}

        image = ref("test.png", "image/png", _make_png_bytes())
        pdf = ref("test.pdf", "application/pdf", _make_mcmaster_pdf_bytes())
        for provider, model, source, extras in (
            ("opencode", "google/gemini-4-helium", pdf, []),
            ("codex", "gpt-5", image, [image, image]),
        ):
            with self.subTest(provider=provider), patch.object(vault, "get") as get_key:
                settings.update(
                    {"ai_roles.design_vision": {"engine": provider, "model": model}},
                    root=self.home,
                )
                seen = []

                def respond(prompt, **kwargs):
                    seen.append((prompt, kwargs))
                    return json.dumps(
                        {
                            "domain": "part",
                            "summary": "Test plate",
                            "spec_fields": {"part": "plate"},
                        }
                    )

                engines.register_scripted_adapter(provider, respond)
                try:
                    result = intake.process_intake(
                        **source,
                        additional_references=extras,
                        home=self.home,
                        demo=False,
                    )
                    self.assertTrue(result["ok"])
                    self.assertEqual(len(seen), 1)
                    prompt, options = seen[0]
                    if extras:
                        self.assertIn("3 numbered views", prompt)
                    else:
                        self.assertIn("110", prompt)
                    self.assertEqual(options["model"], model)
                    sent = options["image_png"]
                    self.assertTrue(sent.startswith(b"\x89PNG"))
                    self.assertEqual(
                        sent,
                        base64.b64decode(result["reference_preview_url"].split(",")[1]),
                    )
                    intake.process_intake(
                        **image, vision_provider="offline", home=self.home, demo=False
                    )
                    with self.assertRaisesRegex(ValueError, "demo"):
                        intake.process_intake(
                            **image, vision_provider=provider, home=self.home, demo=True
                        )
                    self.assertEqual(len(seen), 1)
                    get_key.assert_not_called()
                finally:
                    engines.register_scripted_adapter(provider, None)

    def test_failed_subscription_read_does_not_fall_back_or_echo_transport(self):
        for outcome in (
            {"text": "{}", "cancelled": True},
            {"text": "Bad reply"},
            RuntimeError("private"),
        ):
            with (
                patch.object(engines, "run_engine_turn", side_effect=[outcome]),
                patch.object(vault, "get") as get_key,
                self.assertRaises(ValueError) as error,
            ):
                intake._call_vision_provider("codex", None, _make_png_bytes(), "prompt")
            self.assertNotIn("private", str(error.exception))
            get_key.assert_not_called()

    def test_detailed_reference_budget_and_safe_vision_failures(self):
        for exc, expected in (
            (TimeoutError("private"), "timed out"),
            (engines.JsonRpcError(-1, "private"), "rejected"),
            (RuntimeError("private"), "did not complete"),
            (engines.VisionUnavailable("Sign in to Codex with ChatGPT to read images."), "Sign in"),
        ):
            with (
                self.subTest(cause=type(exc).__name__),
                patch.object(engines, "run_engine_turn", side_effect=exc) as turn,
                self.assertRaisesRegex(ValueError, expected) as caught,
            ):
                intake._call_vision_provider("codex", None, _make_png_bytes(), "Read both views.")
            self.assertEqual(turn.call_count, 1)
            self.assertEqual(turn.call_args.kwargs["timeout"], 180)
            self.assertNotIn("private", str(caught.exception))
            if not isinstance(exc, engines.VisionUnavailable):
                self.assertNotRegex(str(caught.exception).lower(), r"sign[ -]in")

    def test_sanitize_wood_appearance_normalizes_finish_and_sheen_aliases(self):
        cases = [
            ({"finish": "paint", "sheen": "semi-gloss"}, "painted-satin", "satin"),
            ({"finish": "stain", "sheen": "matte"}, "stained", "matte"),
            ({"finish": "unknown-finish", "sheen": "unknown-sheen"}, "clear-coat", "satin"),
        ]
        for raw_app, expected_finish, expected_sheen in cases:
            with self.subTest(raw_app=raw_app):
                cand = designer.default_spec("wood")
                intake._sanitize_wood_appearance(raw_app, cand)
                normalized = designer.normalize_spec(cand)
                self.assertEqual(normalized["appearance"]["finish"], expected_finish)
                self.assertEqual(normalized["appearance"]["sheen"], expected_sheen)

    def test_mocked_vision_providers_gemini_openai_anthropic_ollama(self):
        img_url = "data:image/png;base64," + base64.b64encode(_make_png_bytes(200, 140)).decode("ascii")

        # 1. Gemini -> YouTube wood shelf
        gemini_calls = []
        gemini_json = {
            "domain": "wood",
            "summary": "2x3 garage tote shelf from YouTube reference",
            "units": "in",
            "title": "2x3 Garage Tote Shelf",
            "confidence": 0.94,
            "spec_fields": {
                "family": "garage",
                "cols": 2,
                "rows": 3,
                "prop": "tote-27gal",
                "casters": True,
                "appearance": {"frame_color": "slate-blue", "panel_color": "natural-birch"},
            },
            "dimensions": [
                {"key": "width_mm", "label": "Width", "value_mm": 1250.0, "provenance": "estimated", "evidence": "Estimated from tote grid"}
            ],
            "missing_dimensions": [],
        }
        gemini_reply = json.dumps(
            {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": json.dumps(gemini_json)}],
                    }
                ]
            }
        ).encode("utf-8")

        with (
            patch.object(vault, "get", return_value="AIzaFakeVisionKey12345"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=gemini_calls, reply=_FakeReply(200, gemini_reply)
                ),
            ),
        ):
            g_res = intake.process_intake(
                filename="youtube-tote-rack.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="gemini",
                vision_model="gemini-4-helium",
                home=self.home,
                demo=False,
            )
        self.assertEqual(g_res["domain"], "wood")
        self.assertEqual((g_res["spec"]["cols"], g_res["spec"]["rows"]), (2, 3))
        self.assertTrue(g_res["spec"]["casters"])
        self.assertEqual(g_res["spec"]["appearance"]["frame_color"], "slate-blue")
        self.assertEqual(gemini_calls[0]["host"], "generativelanguage.googleapis.com")
        self.assertEqual(gemini_calls[0]["path"], "/v1beta/interactions")
        g_body = json.loads(gemini_calls[0]["body"].decode("utf-8"))
        self.assertEqual(g_body["input"][1]["type"], "image")
        self.assertEqual(g_body["model"], "gemini-helium")

        # 2. OpenAI -> custom enclosure
        openai_calls = []
        openai_json = {
            "domain": "custom",
            "summary": "Custom rectangular electronics enclosure",
            "units": "mm",
            "title": "Sensor Enclosure",
            "confidence": 0.91,
            "spec_fields": {
                "shape_kind": "tray",
                "width_mm": 110.0,
                "depth_mm": 75.0,
                "height_mm": 32.0,
            },
            "dimensions": [
                {"key": "width_mm", "label": "Width", "value_mm": 110.0, "provenance": "estimated", "evidence": "Visual proportion"}
            ],
            "missing_dimensions": [],
        }
        openai_reply = json.dumps(
            {
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": json.dumps(openai_json)}],
                    }
                ]
            }
        ).encode("utf-8")

        with (
            patch.object(vault, "get", return_value="sk-test-FakeOpenAIVision123"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=openai_calls, reply=_FakeReply(200, openai_reply)
                ),
            ),
        ):
            o_res = intake.process_intake(
                filename="sensor-photo.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="openai",
                home=self.home,
                demo=False,
            )
        self.assertEqual(o_res["domain"], "custom")
        self.assertEqual(o_res["spec"]["width_mm"], 110.0)
        self.assertEqual(openai_calls[0]["host"], "api.openai.com")
        self.assertEqual(openai_calls[0]["path"], "/v1/responses")
        o_body = json.loads(openai_calls[0]["body"].decode("utf-8"))
        self.assertEqual(o_body["input"][0]["content"][1]["type"], "input_image")

        # 3. Anthropic -> custom solid block
        ant_calls = []
        ant_reply = json.dumps(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "domain": "custom",
                                "summary": "Solid adapter block",
                                "units": "mm",
                                "title": "Adapter Block",
                                "confidence": 0.89,
                                "spec_fields": {"shape_kind": "box", "width_mm": 80.0, "depth_mm": 50.0, "height_mm": 18.0},
                                "dimensions": [],
                                "missing_dimensions": [],
                            }
                        ),
                    }
                ]
            }
        ).encode("utf-8")
        with (
            patch.object(vault, "get", return_value="sk-ant-FakeAnthropicKey123"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=ant_calls, reply=_FakeReply(200, ant_reply)
                ),
            ),
        ):
            a_res = intake.process_intake(
                filename="block.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="anthropic",
                home=self.home,
                demo=False,
            )
        self.assertEqual(a_res["domain"], "custom")
        self.assertEqual(a_res["spec"]["shape_kind"], "box")
        self.assertEqual(ant_calls[0]["host"], "api.anthropic.com")
        self.assertEqual(ant_calls[0]["path"], "/v1/messages")
        a_body = json.loads(ant_calls[0]["body"].decode("utf-8"))
        self.assertEqual(a_body["messages"][0]["content"][0]["type"], "image")

        # 4. Ollama local vision (and reject :cloud tags)
        with self.assertRaisesRegex(ValueError, "cloud"):
            intake.process_intake(
                filename="shelf.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="ollama",
                vision_model="qwen3-vl:cloud",
                home=self.home,
                demo=False,
            )

        def fake_ollama_call(path, payload=None):
            if path == "/api/tags":
                return {"models": [{"name": "qwen3-vl:4b", "digest": "abc123"}]}
            if path == "/api/show":
                return {"capabilities": ["completion", "vision"]}
            if path == "/api/chat":
                return {
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(
                            {
                                "domain": "wood",
                                "summary": "3x2 workbench shelf",
                                "units": "in",
                                "title": "3x2 Tote Shelf",
                                "confidence": 0.9,
                                "spec_fields": {"cols": 3, "rows": 2, "prop": "tote-17gal"},
                                "dimensions": [],
                                "missing_dimensions": [],
                            }
                        ),
                    }
                }
            raise AssertionError(path)

        with (
            patch.object(ollama, "manifest", return_value="abc123"),
            patch.object(ollama, "_call", side_effect=fake_ollama_call),
        ):
            ol_res = intake.process_intake(
                filename="bench.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="ollama",
                vision_model="qwen3-vl:4b",
                home=self.home,
                demo=False,
            )
        self.assertEqual(ol_res["domain"], "wood")
        self.assertEqual(ol_res["spec"]["prop"], "tote-17gal")

    def test_vision_payload_sanitization_and_model_migration(self):
        img_url = "data:image/png;base64," + base64.b64encode(_make_png_bytes(100, 80)).decode("ascii")
        gem_calls: list[dict] = []
        gem_part_reply = json.dumps(
            {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "domain": "part",
                                        "summary": "4-hole aluminum plate",
                                        "units": "in",
                                        "spec_fields": {
                                            "part": "plate",
                                            "hardware": "1/4\" clearance",
                                            "fit": "clearance",
                                        },
                                        "dimensions": [],
                                    }
                                ),
                            }
                        ],
                    }
                ]
            }
        ).encode("utf-8")
        with (
            patch.object(vault, "get", return_value="AIzaFakeVisionKey12345"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=gem_calls, reply=_FakeReply(200, gem_part_reply)
                ),
            ),
        ):
            p_res = intake.process_intake(
                filename="mcmaster-plate.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="gemini",
                vision_model="gemini-2.5-flash",
                home=self.home,
                demo=False,
            )
        self.assertEqual(p_res["domain"], "part")
        self.assertEqual(p_res["spec"]["fit"], "loose")
        self.assertEqual(json.loads(gem_calls[0]["body"].decode("utf-8"))["model"], "gemini-3.5-flash-lite")

        wood_calls: list[dict] = []
        gem_wood_reply = json.dumps(
            {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "domain": "wood",
                                        "summary": "Slate blue workbench",
                                        "units": "in",
                                        "spec_fields": {
                                            "family": "rolling bench",
                                            "cols": 2,
                                            "rows": 2,
                                            "caster_count": 5,
                                            "appearance": "slate blue frame and warm oak top",
                                        },
                                        "dimensions": [],
                                    }
                                ),
                            }
                        ],
                    }
                ]
            }
        ).encode("utf-8")
        with (
            patch.object(vault, "get", return_value="AIzaFakeVisionKey12345"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=wood_calls, reply=_FakeReply(200, gem_wood_reply)
                ),
            ),
        ):
            w_res = intake.process_intake(
                filename="bench.png",
                mime_type="image/png",
                data_url=img_url,
                vision_provider="gemini",
                home=self.home,
                demo=False,
            )
        self.assertEqual(w_res["domain"], "wood")
        self.assertEqual(w_res["spec"]["family"], "workbench")
        self.assertEqual(w_res["spec"]["caster_count"], 4)
        self.assertEqual(w_res["spec"]["appearance"]["frame_color"], "slate-blue")
        self.assertEqual(w_res["spec"]["appearance"]["panel_color"], "warm-oak")

    def test_cabinet_drawing_rejects_unsupported_or_conflicting_features(self):
        def read(**fields):
            return intake._reconcile_vision_payload(
                {"domain": "wood", "spec_fields": {"family": "kitchen", "rows": 2,
                 "case_doors": 1, "hinge_side": "right", "wall_case": True, **fields}},
                domain_override="auto", fallback_domain="wood", base_spec=None, prov_seed={},
            )

        spec, _ = read()
        self.assertEqual((spec["cols"], spec["prop"], spec["hinge_side"]), (1, None, "right"))
        for change in ({"case_doors": 3}, {"case_doors": True}, {"rows": 7}, {"cols": 2},
                       {"hinge_side": "unclear"}, {"adjustable_shelves": 3}, {"back_mm": 1},
                       {"door_type": "sliding"}, {"casters": True}, {"plinth_mm": 50}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                read(**change)

    def test_upload_validation_rejects_bad_inputs(self):
        # Animated WebP rejected
        anim_url = "data:image/webp;base64," + base64.b64encode(_make_animated_webp_bytes()).decode("ascii")
        with self.assertRaisesRegex(ValueError, "Animated"):
            intake.process_intake(
                filename="anim.webp",
                mime_type="image/webp",
                data_url=anim_url,
                vision_provider="offline",
                home=self.home,
                demo=True,
            )

        # Unsafe SVG rejected
        bad_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        bad_svg_url = "data:image/svg+xml;base64," + base64.b64encode(bad_svg).decode("ascii")
        with self.assertRaisesRegex(ValueError, "disallowed"):
            intake.process_intake(
                filename="bad.svg",
                mime_type="image/svg+xml",
                data_url=bad_svg_url,
                vision_provider="offline",
                home=self.home,
                demo=True,
            )

        # Oversized (> 12 MiB decoded) rejected
        oversized_url = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"A" * (12 * 1024 * 1024 + 100)).decode("ascii")
        with self.assertRaisesRegex(ValueError, "12 MiB"):
            intake.process_intake(
                filename="huge.png",
                mime_type="image/png",
                data_url=oversized_url,
                vision_provider="offline",
                home=self.home,
                demo=True,
            )


class VisualIntakeHttpTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="intake http ")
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

    def _post(self, server, session, payload: dict, path: str = "/api"):
        conn = HTTPConnection(server.host, timeout=25)
        self.addCleanup(conn.close)
        conn.request(
            "POST",
            path,
            json.dumps(payload).encode("utf-8"),
            {
                "Content-Type": "application/json",
                "Origin": "http://" + server.host,
                "Authorization": "Bearer " + session.secret,
            },
        )
        res = conn.getresponse()
        return res.status, json.loads(res.read().decode("utf-8"))

    @staticmethod
    def _view(color):
        raw = _make_png_bytes(120, 100, color)
        return {"filename": "image.png", "mime_type": "image/png",
                "data_url": "data:image/png;base64," + base64.b64encode(raw).decode("ascii")}

    def test_drawing_to_cabinet_motion_and_chat_keeps_evidence_with_its_revision(self):
        session, server = self._start_server(demo=False)
        drawing = {
            "domain": "wood", "units": "mm",
            "spec_fields": {"family": "cabinet", "door_count": 1, "hinge_side": "left",
                            "wall_mounted": True, "adjustable_shelves": 1},
            "dimensions": [
                {"key": key, "value_mm": value, "provenance": "measured", "evidence": str(value)}
                for key, value in (("width_mm", 650), ("height_mm", 800), ("depth_mm", 350),
                                   ("panel_thickness_mm", 19), ("back_thickness_mm", 5),
                                   ("case_doors", 2), ("rows", 4), ("wall_case", 3))
            ],
        }
        with patch.object(intake, "_call_vision_provider", return_value=drawing):
            code, first = self._post(server, session, {
                "op": "designer", "action": "intake", **self._view((10, 20, 30)),
                "vision_provider": "codex", "domain_override": "wood",
            })
        self.assertEqual(code, 200, first.get("error"))
        spec = first["spec"]
        self.assertEqual((spec["family"], spec["rows"], spec["case_doors"]), ("kitchen", 2, 1))
        self.assertIs(spec["wall_case"], True)
        self.assertEqual((spec["thickness_mm"], spec["back_mm"]), (19, 5))
        self.assertEqual([d["provenance"] for d in first["dimensions"]], ["measured"] * 5)
        study = first["preview_meshes"][0]["draftStudy"]
        self.assertIn("case-door-left", study["pieces"])
        self.assertTrue(study["groups"])
        self.assertTrue(any("attachment" in q for q in study["questions"]))
        code, revised = self._post(server, session, {
            "op": "designer", "action": "prompt", "spec": spec,
            "message": "Move the hinge to the right side. Make it 700 mm wide.",
        })
        self.assertEqual(code, 200, revised.get("error"))
        self.assertEqual(revised["spec"]["intake_id"], first["intake_id"])
        dims = {d["key"]: d for d in revised["dimensions"]}
        self.assertEqual(dims["width_mm"]["value_mm"], 700)
        self.assertEqual(dims["width_mm"]["provenance"], "revised")
        self.assertEqual(dims["back_mm"]["provenance"], "measured")
        self.assertIn("case-door-right", revised["preview_meshes"][0]["draftStudy"]["pieces"])
        code, edited = self._post(server, session, {
            "op": "designer", "action": "apply_dimensions", "spec": revised["spec"],
            "overrides": {"height_mm": 840},
        })
        self.assertEqual(code, 200, edited.get("error"))
        self.assertIn("case-door-right", edited["preview_meshes"][0]["draftStudy"]["pieces"])

    def test_multiple_views_one_concept_and_all_originals(self):
        session, server = self._start_server(demo=False)
        views = [self._view(color) for color in [(220, 10, 10), (5, 200, 30), (0, 10, 250)]]
        code, result = self._post(server, session, {
            "op": "designer", "action": "intake", **views[0],
            "additional_references": views[1:], "vision_provider": "offline",
            "domain_override": "wood", "prompt": "Wooden shelf",
        }, "/api/intake")
        self.assertEqual(code, 200, result.get("error"))
        ids = result["intake_ids"]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(result["intake_id"], ids[0])
        sheet = base64.b64decode(result["reference_preview_url"].split(",")[1])
        with Image.open(io.BytesIO(sheet)) as image:
            for xy, expected in [((480, 480), (220, 10, 10)), ((1440, 480), (5, 200, 30)),
                                 ((480, 1440), (0, 10, 250))]:
                self.assertEqual(image.getpixel(xy), expected)
        code, saved = self._post(server, session, {
            "op": "designer", "action": "promote", "spec": result["spec"],
            "intake_id": ids[0], "intake_ids": ids, "name": "three-views",
        })
        self.assertEqual(code, 200, saved.get("error"))
        base = self.home / "projects" / "three-views" / "references" / "capture"
        for ident, view in zip(ids, views, strict=True):
            raw = base64.b64decode(view["data_url"].split(",")[1])
            self.assertEqual((base / (ident + ".png")).read_bytes(), raw)

    def test_batch_rejects_invalid_input_before_storage(self):
        session, server = self._start_server(demo=True)
        view = self._view((12, 230, 45))
        for extras in ([view] * 12, [view, view | {"data_url": "broken"}], "bad", [view | {"path": "x"}]):
            code, _ = self._post(server, session, {
                "op": "designer", "action": "intake", **view, "additional_references": extras,
            }, "/api/intake")
            self.assertEqual(code, 400)
            self.assertEqual(session.demo_intake_files, {})

    def test_api_intake_size_boundary_and_demo_guards(self):
        session, server = self._start_server(demo=True)

        # Remote vision blocked in --demo
        png_url = "data:image/png;base64," + base64.b64encode(_make_png_bytes(64, 48)).decode("ascii")
        code, err = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "intake",
                "filename": "test.png",
                "mime_type": "image/png",
                "data_url": png_url,
                "vision_provider": "gemini",
            },
            path="/api/intake",
        )
        self.assertEqual(code, 400)
        self.assertIn("without --demo", err["error"])

        # /api still rejects > 2 MB payloads while /api/intake accepts > 2 MB valid PNGs
        # Create a 2.5 MB noisy PNG so base64 JSON exceeds 2_000_000 bytes
        noise_bytes = os.urandom(900 * 900 * 3)
        big_im = Image.frombytes("RGB", (900, 900), noise_bytes)
        buf = io.BytesIO()
        big_im.save(buf, format="PNG")
        big_png = buf.getvalue()
        self.assertGreater(len(big_png), 1_800_000)
        big_url = "data:image/png;base64," + base64.b64encode(big_png).decode("ascii")

        big_payload = {
            "op": "designer",
            "action": "intake",
            "filename": "large-photo.png",
            "mime_type": "image/png",
            "data_url": big_url,
            "domain_override": "custom",
            "vision_provider": "offline",
        }
        big_bytes = json.dumps(big_payload).encode("utf-8")
        conn_api = HTTPConnection(server.host, timeout=25)
        self.addCleanup(conn_api.close)
        conn_api.putrequest("POST", "/api")
        conn_api.putheader("Content-Type", "application/json")
        conn_api.putheader("Content-Length", str(len(big_bytes)))
        conn_api.putheader("Origin", "http://" + server.host)
        conn_api.putheader("Authorization", "Bearer " + session.secret)
        conn_api.endheaders()
        res_api = conn_api.getresponse()
        code_api = res_api.status
        err_api = json.loads(res_api.read().decode("utf-8"))
        self.assertEqual(code_api, 400)
        self.assertIn("2 MB", err_api["error"])

        code_intake, ok_intake = self._post(server, session, big_payload, path="/api/intake")
        self.assertEqual(code_intake, 200)
        self.assertTrue(ok_intake["ok"])
        self.assertEqual(ok_intake["domain"], "custom")
        # Demo mode does NOT write to .cad/intake on disk
        self.assertFalse((self.home / ".cad" / "intake").exists())
        self.assertIn(ok_intake["intake_id"], session.demo_intake_files)

        # /api/intake rejects non-intake ops
        code_bad_op, _ = self._post(
            server, session, {"op": "dashboard"}, path="/api/intake"
        )
        self.assertEqual(code_bad_op, 400)

    def test_start_mode_photoreal_build_from_photoreal_and_multi_domain_promote(self):
        session, server = self._start_server(demo=False)
        sample_jpg_url = "data:image/jpeg;base64," + base64.b64encode(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        ).decode("ascii")
        png_bytes = _make_png_bytes(160, 100)
        png_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

        # Valid photoreal JPEG response
        photo_out = io.BytesIO()
        Image.new("RGB", (120, 80), (60, 90, 130)).save(photo_out, format="JPEG")
        photo_b64 = base64.b64encode(photo_out.getvalue()).decode("ascii")

        gemini_photo_reply = json.dumps(
            {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": "Photoreal studio concept."},
                            {"type": "image", "mime_type": "image/jpeg", "data": photo_b64},
                        ],
                    }
                ]
            }
        ).encode("utf-8")

        with (
            patch.object(vault, "get", return_value="AIzaFakeKeyPhotoreal99"),
            patch(
                "http.client.HTTPSConnection",
                side_effect=lambda host, timeout=0: _FakeHTTPSConn(
                    host, timeout, recorder=[], reply=_FakeReply(200, gemini_photo_reply)
                ),
            ),
        ):
            code, res = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "intake",
                    "filename": "shelf-sketch.png",
                    "mime_type": "image/png",
                    "data_url": png_url,
                    "prompt": "3x2 27-gal tote shelf in slate blue",
                    "start_mode": "photoreal",
                    "image_provider": "gemini",
                    "vision_provider": "offline",
                },
                path="/api/intake",
            )
        self.assertEqual(code, 200)
        self.assertEqual(res["start_mode"], "photoreal")
        self.assertIsNotNone(res["photoreal"])
        self.assertTrue(res["photoreal"]["image_data_url"].startswith("data:image/jpeg;base64,"))
        self.assertGreater(len(res["preview_meshes"]), 0)

        # build_from_photoreal reconciles image + spec cleanly
        code_b, b_res = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "build_from_photoreal",
                "image_data_url": res["photoreal"]["image_data_url"],
                "spec": res["spec"],
                "prompt": "Keep 3x2 27-gal tote shelf",
                "vision_provider": "offline",
            },
            path="/api/intake",
        )
        self.assertEqual(code_b, 200)
        self.assertTrue(b_res["ok"])
        self.assertEqual(b_res["source_kind"], "photoreal_render")
        self.assertGreater(len(b_res["preview_meshes"]), 0)

        # Multi-domain promote end-to-end: McMaster PDF -> part -> promote -> build -> fff -> instructions
        pdf_url = "data:application/pdf;base64," + base64.b64encode(_make_mcmaster_pdf_bytes()).decode("ascii")
        code_p, p_in = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "intake",
                "filename": "mcmaster-plate.pdf",
                "mime_type": "application/pdf",
                "data_url": pdf_url,
                "vision_provider": "offline",
            },
            path="/api/intake",
        )
        self.assertEqual(code_p, 200)
        self.assertEqual(p_in["domain"], "part")

        code_app, p_app = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "apply_dimensions",
                "spec": p_in["spec"],
                "overrides": {"height_mm": 8.0},
                "units": "mm",
            },
        )
        self.assertEqual(code_app, 200)
        self.assertEqual(p_app["spec"]["dimensions"]["height_mm"], 8.0)

        code_prom, prom = self._post(
            server,
            session,
            {
                "op": "designer",
                "action": "promote",
                "spec": p_app["spec"],
                "intake_id": p_in["intake_id"],
            },
        )
        self.assertEqual(code_prom, 200)
        proj = prom["project"]
        self.assertEqual(proj["kind"], "part")
        self.assertEqual(proj["status"], "Current")
        self.assertTrue(prom["fff"]["overall_ok"])
        self.assertGreater(len(prom["mesh"]), 0)
        ref_file = self.home / "projects" / proj["name"] / "references" / "capture" / f"{p_in['intake_id']}.pdf"
        self.assertTrue(ref_file.is_file())

        code_guide, guide = self._post(
            server,
            session,
            {"op": "designer", "action": "instructions", "name": proj["name"]},
        )
        self.assertEqual(code_guide, 200)
        self.assertGreater(len(guide["steps"]), 0)
        self.assertIn("<svg", guide["review_svg"])

        # Promote profile, custom, and plan domains as well!
        for dom_spec in (
            designer.default_spec("profile"),
            designer.default_spec("custom"),
            designer.default_spec("plan"),
        ):
            code_d, d_prom = self._post(
                server,
                session,
                {"op": "designer", "action": "promote", "spec": dom_spec},
            )
            self.assertEqual(code_d, 200)
            self.assertEqual(d_prom["project"]["kind"], dom_spec["domain"])
            self.assertEqual(d_prom["project"]["status"], "Current")
            self.assertTrue(d_prom["fff"]["overall_ok"])
            c_g, d_guide = self._post(
                server,
                session,
                {"op": "designer", "action": "instructions", "name": d_prom["project"]["name"]},
            )
            self.assertEqual(c_g, 200)
            self.assertGreater(len(d_guide["steps"]), 0)
