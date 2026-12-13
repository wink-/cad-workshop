"""Check local model identity and HTTP boundaries without starting a model service."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workshop.benchmark import drawings
from workshop.intelligence import ollama


class LocalAdapter(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.object(
                ollama, "os", SimpleNamespace(environ={"OLLAMA_MODELS": str(home)})
            )
        )
        self.model = "tiny:1"
        self.file = home / "manifests" / "registry.ollama.ai" / "library" / "tiny" / "1"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(
            json.dumps(
                {
                    "layers": [
                        {
                            "mediaType": "application/vnd.ollama.image.model",
                            "size": 9000,
                        }
                    ]
                }
            ),
            encoding="utf8",
        )
        self.digest = ollama.manifest(self.model)
        self.tags = {"models": [{"name": self.model, "digest": self.digest}]}
        self.info = {"capabilities": ["completion", "vision"]}
        self.result = {
            "done": True,
            "model": self.model,
            "done_reason": "stop",
            "message": {"role": "assistant", "content": json.dumps(drawings.control())},
            "prompt_eval_count": 456,
            "eval_count": 123,
        }

    def test_no_cloud_or_ambiguous_tag(self):
        for name in (
            "tiny",
            "tiny:cloud",
            "tiny:a-cloud",
            "../tiny:1",
            "tiny:1/../../x",
            None,
        ):
            with self.assertRaises(ValueError):
                ollama.manifest(name)
        self.file.write_text('{"layers":[]}', encoding="utf8")
        with self.assertRaises(ValueError):
            ollama.manifest(self.model)

    def test_no_private_payload_until_capability_and_identity_match(self):
        for tags, info in (
            ({"models": []}, self.info),
            ({"models": [{"name": self.model, "digest": "unknown"}]}, self.info),
            (self.tags, {"capabilities": ["completion"]}),
            (self.tags, self.info | {"remote_host": "external"}),
        ):
            with (
                patch.object(ollama, "_call", side_effect=[tags, info]) as call,
                self.assertRaises(ValueError),
            ):
                ollama.invoke(drawings.case(), self.model, self.digest)
            self.assertNotIn("/api/chat", str(call.call_args_list))

    def test_preflight_and_complete_local_vision_response(self):
        with patch.object(
            ollama, "_call", side_effect=[self.tags, self.info, self.result]
        ) as call:
            reply = ollama.invoke(drawings.case(), self.model, self.digest)
            message = call.call_args.args[1]["messages"][0]
            self.assertIn("images", message)
            self.assertEqual(reply["response"], drawings.control())
            self.assertEqual(reply["output_tokens"], 123)

    def test_text_only_and_refuse_unrequested_model_or_tools(self):
        private = {"brief": "Private checks", "targets": {"x": 1}, "image_png": b""}
        for change in (
            {"model": "other"},
            {"done_reason": "length"},
            {"message": self.result["message"] | {"tool_calls": [{}]}},
        ):
            with (
                patch.object(
                    ollama,
                    "_call",
                    side_effect=[self.tags, self.info, self.result | change],
                ) as call,
                self.assertRaises(ValueError),
            ):
                ollama.invoke(private, self.model, self.digest)
            self.assertNotIn("images", call.call_args.args[1]["messages"][0])

    def test_bounded_loopback_http_refuses_redirect_and_oversize(self):
        for status, raw in (
            (302, b"{}"),
            (200, b" " * 150000),
            (200, b'{"a":1,"a":2}'),
        ):
            with patch.object(ollama, "HTTPConnection") as connection:
                client = connection.return_value
                response = client.getresponse.return_value
                response.status = status
                response.read.return_value = raw
                with self.assertRaisesRegex(ValueError, "local-only"):
                    ollama._call("/api/show", {"model": self.model})
                connection.assert_called_once_with("127.0.0.1", 11434, timeout=90)
                client.request.assert_called_once()
                client.close.assert_called_once()
