"""Tests for the up-to-3-reviewer independent JSON design review board."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import cutting, wood
from workshop.intelligence import board


def _make_wood_project(root: Path, name: str = "board-demo") -> Path:
    proj = root / name
    (proj / "out").mkdir(parents=True)
    (proj / "src").mkdir(parents=True)
    fake_path = "/" + "/".join(("home", "alice", "secret-room"))
    (proj / "brief.md").write_text(
        f"Bedside table for {fake_path} 19 in wide.", encoding="utf8"
    )
    toml = """name = "board-demo"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 19.0
depth_in = 16.5
height_in = 24.25
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "leg-fl"
material = "pine"
origin_in = [1.0, 1.0, 0.0]
size_in = [1.5, 1.5, 23.5]
role = "leg"

[[extra_boards]]
id = "leg-fr"
material = "pine"
origin_in = [16.5, 1.0, 0.0]
size_in = [1.5, 1.5, 23.5]
role = "leg"

[[extra_boards]]
id = "apron-front"
material = "pine"
origin_in = [2.5, 1.25, 4.0]
size_in = [14.0, 0.75, 1.5]
role = "apron"

[[pocket_holes]]
id = "ph-apron-l"
piece = "apron-front"
face = "y+"
edge = "x-"
setback_in = 1.0
offsets_in = [0.75]

[[pocket_holes]]
id = "ph-apron-r"
piece = "apron-front"
face = "y+"
edge = "x+"
setback_in = 1.0
offsets_in = [0.75]
"""
    (proj / "design.toml").write_text(toml, encoding="utf8")
    wood.build(proj)
    cutting.build(proj)
    return proj


def _valid_reply(verdict="revise", subject="apron-front", issue="Single pocket hole height", extra_check="Measure wall space."):
    return {
        "verdict": verdict,
        "confidence": "high",
        "summary": "Review complete.",
        "findings": [
            {
                "severity": "medium",
                "category": "joinery",
                "subject": subject,
                "issue": issue,
                "recommendation": "Stagger perpendicular screws.",
                "evidence": "apron-front z=4.0 in",
            }
        ],
        "physical_checks": [extra_check],
    }


class ReviewBoardTests(TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory(prefix="cad-board-")
        self.root = Path(self._tmp.name)
        self.settings_path = self.root / ".cad" / "machine.json"
        self.proj = _make_wood_project(self.root)
        self.patch_settings = patch.object(board.machine, "SETTINGS", self.settings_path)
        self.patch_project = patch.object(board.records, "project", return_value=self.proj)
        self.patch_settings.start()
        self.patch_project.start()

    def tearDown(self):
        self.patch_project.stop()
        self.patch_settings.stop()
        self._tmp.cleanup()

    def test_config_validation_and_persistence(self):
        self.assertEqual(board.load_board()["reviewers"], [])

        r1 = board.parse_reviewer_spec("struct:openai:gpt-5-mini:joinery")
        r2 = board.parse_reviewer_spec("stock:gemini:gemini-3.6-flash:cut plan")
        r3 = board.parse_reviewer_spec("local:ollama:qwen3:8b:safety checks")
        self.assertEqual(r3["model"], "qwen3:8b")
        self.assertEqual(r3["focus"], "safety checks")

        saved = board.set_board([r1, r2, r3])
        self.assertEqual(len(saved["reviewers"]), 3)
        self.assertEqual(board.load_board()["reviewers"], [r1, r2, r3])

        with self.assertRaisesRegex(ValueError, "1 and 3"):
            board.set_board([r1, r2, r3, {**r1, "id": "fourth"}])
        with self.assertRaisesRegex(ValueError, "unique"):
            board.set_board([r1, {**r2, "id": "struct"}])
        with self.assertRaisesRegex(ValueError, "supported model"):
            board.parse_reviewer_spec("bad:openai:not-a-real-model")

        board.clear_board()
        self.assertEqual(board.load_board()["reviewers"], [])

    def test_packet_excludes_paths_secrets_and_workshop_skills(self):
        pkt = board.build_packet("board-demo")
        self.assertEqual(pkt["schema"], board.PACKET_SCHEMA)
        self.assertFalse(pkt["workshop_skills_included"])
        self.assertTrue(pkt["fingerprint"])
        self.assertTrue(pkt["boards"])
        self.assertIsNotNone(pkt["cut_plan"])
        serialized = json.dumps(pkt)
        self.assertNotIn("alice", serialized)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn("SKILL.md", serialized)
        self.assertNotIn("workshop-fabrication", serialized)
        prompt = board._build_prompt(pkt)
        self.assertIn("Do NOT assume, reference, or apply any CAD Workshop skills", prompt)

    def test_dry_run_default_and_mocked_multi_reviewer_consensus(self):
        board.set_board(
            [
                board.parse_reviewer_spec("r1:openai:gpt-5-mini"),
                board.parse_reviewer_spec("r2:gemini:gemini-3.6-flash"),
                board.parse_reviewer_spec("r3:ollama:qwen3:8b"),
            ]
        )

        # Without --confirm-send, zero network calls or credential lookups occur.
        with patch.object(board, "_call_reviewer") as mock_call:
            dry = board.run_board("board-demo", confirm_send=False)
            mock_call.assert_not_called()
        self.assertTrue(dry["dry_run"])
        self.assertFalse(dry["submitted"])
        self.assertEqual(len(dry["reviewers"]), 3)
        self.assertFalse(dry["reviewers"][2]["remote"])
        self.assertTrue(dry["reviewers"][0]["remote"])

        # With --confirm-send, every reviewer gets the identical packet fingerprint and visuals.
        seen_fps = []
        seen_image_counts = []

        def fake_call(reviewer, pkt, images=None):
            seen_fps.append((reviewer["id"], pkt["fingerprint"]))
            seen_image_counts.append(len(images or ()))
            if reviewer["id"] == "r3":
                raise ValueError("Reviewer r3 failed or returned invalid JSON.")
            return _valid_reply(
                verdict="revise",
                subject="apron-front",
                issue=f"Check {reviewer['id']}",
                extra_check="Measure wall space.",
            )

        with patch.object(board, "_call_reviewer", side_effect=fake_call):
            rep = board.run_board("board-demo", confirm_send=True)
        self.assertEqual(len({fp for _, fp in seen_fps}), 1)
        if board.board_visuals.rasterizer_available():
            self.assertTrue(all(c >= 1 for c in seen_image_counts))
        self.assertEqual(rep["board_verdict"], "revise")
        self.assertEqual(rep["tallies"], {"approve": 0, "revise": 2, "block": 0, "failed": 1})
        self.assertEqual(len(rep["consensus_findings"]), 1)
        self.assertEqual(rep["consensus_findings"][0]["votes"], 2)
        self.assertEqual(rep["physical_checks"], ["Measure wall space."])

    def test_validate_response_and_offline_import(self):
        with self.assertRaises(ValueError):
            board.validate_response('{"verdict": "approve"}')
        with self.assertRaises(ValueError):
            bad = _valid_reply()
            bad["extra"] = 1
            board.validate_response(bad)
        with self.assertRaises(ValueError):
            board.validate_response(json.dumps(_valid_reply()), secret="apron-front")

        pkt = board.build_packet("board-demo")
        reply_file = self.root / "external.json"
        reply_file.write_text(
            json.dumps({**_valid_reply(verdict="approve"), "fingerprint": pkt["fingerprint"]}),
            encoding="utf8",
        )
        rep = board.import_reply("board-demo", "ext1", reply_file, provider="manual", model="human")
        self.assertEqual(rep["board_verdict"], "approve")
        self.assertEqual(rep["tallies"]["approve"], 1)

        stale_file = self.root / "stale.json"
        stale_file.write_text(
            json.dumps({**_valid_reply(verdict="approve"), "fingerprint": "0" * 64}),
            encoding="utf8",
        )
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            board.import_reply("board-demo", "ext2", stale_file)

    def test_packet_bundle_contains_visuals_and_multimodal_payloads(self):
        from workshop.intelligence import edit_providers

        bundle = self.root / "packet-bundle"
        meta = board.write_packet_bundle("board-demo", bundle)
        self.assertTrue(meta["written"])
        self.assertGreaterEqual(meta["visual_count"], 2)  # ortho + cut-plan (+ assembly plates)
        self.assertTrue((bundle / "packet.json").is_file())
        self.assertTrue((bundle / "index.html").is_file())
        svg_files = sorted((bundle / "visuals").glob("*.svg"))
        self.assertGreaterEqual(len(svg_files), 2)
        pkt = json.loads((bundle / "packet.json").read_text(encoding="utf8"))
        self.assertEqual(len(pkt["visuals"]), meta["visual_count"])
        self.assertNotIn(str(self.root), json.dumps(pkt))
        html = (bundle / "index.html").read_text(encoding="utf8")
        self.assertIn("Independent Review Board Packet", html)

        if board.board_visuals.rasterizer_available():
            png_files = sorted((bundle / "visuals").glob("*.png"))
            self.assertEqual(len(png_files), len(svg_files))
            self.assertGreater(meta["visual_png_bytes"], 0)
            png_bytes = png_files[0].read_bytes()
            self.assertTrue(png_bytes.startswith(b"\x89PNG"))
            # Verify multimodal request payload formatting for all 4 remote APIs.
            _, oai = edit_providers._request("openai", "gpt-5-mini", "hi", images=[png_bytes])
            self.assertEqual(oai["input"][0]["content"][1]["type"], "input_image")
            _, gem = edit_providers._request("gemini", "gemini-3.6-flash", "hi", images=[png_bytes])
            self.assertEqual(gem["input"][1]["type"], "image")
            _, ant = edit_providers._request("anthropic", "claude-sonnet-4-6", "hi", images=[png_bytes])
            self.assertEqual(ant["messages"][0]["content"][1]["type"], "image")
            _, opr = edit_providers._request("openrouter", "openai/gpt-5-mini", "hi", images=[png_bytes])
            self.assertEqual(opr["messages"][0]["content"][1]["type"], "image_url")

    def test_sanitize_preserves_domain_keys_and_matches_fingerprints(self):
        from workshop.intelligence import codex_trial

        sanitized = board._sanitize_value(
            {
                "edge_profiles": [{"piece": "top", "direction": "x+"}],
                "output_path": "should-drop",
                "work_dir": "should-drop",
                "source_file": "should-drop",
            }
        )
        self.assertIn("edge_profiles", sanitized)
        self.assertEqual(sanitized["edge_profiles"][0]["direction"], "x+")
        self.assertNotIn("output_path", sanitized)
        self.assertNotIn("work_dir", sanitized)
        self.assertNotIn("source_file", sanitized)

        pkt_png = board.build_packet("board-demo", include_visuals=True, render_png=True)
        pkt_svg = board.build_packet("board-demo", include_visuals=True, render_png=False)
        self.assertEqual(pkt_png["fingerprint"], pkt_svg["fingerprint"])
        self.assertTrue(pkt_png["revision"]["source_sha256"])

        pkt_text = board.build_packet("board-demo", include_visuals=False, render_png=False)
        reply_file = self.root / "text-only.json"
        reply_file.write_text(
            json.dumps({**_valid_reply(verdict="approve"), "fingerprint": pkt_text["fingerprint"]}),
            encoding="utf8",
        )
        rep = board.import_reply("board-demo", "txt1", reply_file, include_visuals=False)
        self.assertEqual(rep["board_verdict"], "approve")

        with patch.object(codex_trial, "_turn", return_value={"raw": "{}"}) as mock_turn:
            codex_trial.plan("hi", image=b"\x89PNG")
        self.assertTrue(mock_turn.call_args.kwargs.get("isolate"))
