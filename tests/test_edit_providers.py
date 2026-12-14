"""Synthetic prompts, fake providers and fake credentials only."""

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from workshop.intelligence import codex_trial, edit_providers as edits, keys, ollama

PROMPT = "Return JSON for 8 vents."
ANSWER = '{"vent_count":8}'
SECRET = "fake-private-credential"


def generate(provider):
    return edits.generate(provider, edits.MODELS[provider], PROMPT)


def responses(answer=ANSWER):
    text = {"type": "text", "text": answer}
    return {
        "openai": {
            "model": "gpt-5-mini-2025-08-07",
            "status": "completed",
            "error": None,
            "output": [
                {"type": "reasoning"},
                {
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": answer}],
                },
            ],
        },
        "gemini": {
            "model": edits.MODELS["gemini"],
            "status": "completed",
            "steps": [
                {"type": "user_input"},
                {"type": "thought"},
                {"type": "model_output", "content": [text]},
            ],
        },
        "anthropic": {
            "model": edits.MODELS["anthropic"],
            "stop_reason": "end_turn",
            "role": "assistant",
            "content": [text],
        },
        "openrouter": {
            "model": edits.MODELS["openrouter"],
            "provider": "OpenAI",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": answer},
                }
            ],
        },
    }


class EditProviderTests(unittest.TestCase):
    def setUp(self):
        self.key = self.enterContext(
            patch.object(keys.vault, "get", return_value=SECRET)
        )
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value.__enter__.return_value
        self.reply.status = 200
        self.local = self.enterContext(patch.object(ollama, "_call"))
        self.run = self.enterContext(patch.object(codex_trial.subprocess, "run"))

    def test_options_do_not_check_access_or_start_a_service(self):
        with patch.object(edits.shutil, "which", return_value=None):
            items = {p["id"]: p for p in edits.options()}
        self.assertEqual(set(items), set(keys.ENDPOINTS) | {"ollama", "codex"})
        for provider, meta in items.items():
            self.assertEqual(meta["remote"], provider != "ollama")
            self.assertEqual(meta["ready"], provider in keys.ENDPOINTS)
            self.assertEqual(meta["model"], edits.MODELS[provider])
            self.assertTrue(meta["name"] and meta["detail"])
        self.key.assert_not_called()
        self.https.assert_not_called()
        self.local.assert_not_called()
        self.run.assert_not_called()

    def test_reject_input_before_credentials_or_network(self):
        for args in (
            ("unknown", "model", PROMPT),
            ("openai", "different-model", PROMPT),
            ("gemini", edits.MODELS["gemini"], " "),
            ("openai", edits.MODELS["openai"], "á" * 9000),
            ("ollama", "unsuitable:cloud", PROMPT),
        ):
            with self.subTest(provider=args[0]), self.assertRaises(ValueError):
                edits.generate(*args)
        self.key.assert_not_called()
        self.https.assert_not_called()
        self.local.assert_not_called()

    def test_key_required_and_checked_only_for_selected_provider(self):
        for key in (None, "sk-ant-test", SECRET + "\r\n"):
            self.key.return_value = key
            with self.assertRaises(ValueError) as error:
                generate("openai")
            self.assertNotIn(SECRET, str(error.exception))
        self.key.side_effect = OSError(SECRET)
        with self.assertRaisesRegex(ValueError, "credential store"):
            generate("openai")
        self.https.assert_not_called()

    def test_one_bounded_text_request(self):
        for provider, data in responses().items():
            with self.subTest(provider=provider):
                self.https.reset_mock()
                self.key.reset_mock()
                self.reply.read.return_value = json.dumps(data).encode()
                self.assertEqual(generate(provider), ANSWER)
                self.key.assert_called_once_with(provider)
                self.https.assert_called_once_with(
                    keys.ENDPOINTS[provider][1], timeout=60
                )
                self.conn.request.assert_called_once()
                call = self.conn.request.call_args
                self.assertEqual(call.args[0], "POST")
                self.assertTrue(call.args[1].startswith("/"))
                self.assertNotIn(SECRET, str(call.args))
                self.assertIn(SECRET, str(call.kwargs["headers"]))
                self.assertNotIn(SECRET.encode(), call.kwargs["body"])
                body = json.loads(call.kwargs["body"])
                self.assertEqual(body["model"], edits.MODELS[provider])
                self.assertIs(body["stream"], False)
                self.assertNotIn("tools", body)
                if provider in ("openai", "gemini"):
                    self.assertEqual(body["input"], PROMPT)
                    self.assertIs(body["store"], False)
                    self.assertEqual(
                        body.get("generation_config", body)["max_output_tokens"], 1024
                    )
                else:
                    self.assertEqual(
                        body["messages"], [{"role": "user", "content": PROMPT}]
                    )
                    self.assertEqual(
                        body.get("max_tokens", body.get("max_completion_tokens")), 1024
                    )
                if provider == "openrouter":
                    self.assertEqual(body["provider"]["only"], ["openai"])
                    self.assertIs(body["provider"]["allow_fallbacks"], False)
                self.reply.read.assert_called_once_with(edits.intent.LIMIT + 1)
                self.conn.close.assert_called_once()
        self.run.assert_not_called()
        self.local.assert_not_called()

    def test_models_are_bound_to_provider_request_and_response(self):
        for provider, reply in responses().items():
            for model in edits.CHOICES[provider]:
                with self.subTest(provider=provider, model=model):
                    data = reply | {"model": model}
                    if provider == "openrouter":
                        data["provider"] = edits.route(model)
                    self.reply.read.return_value = json.dumps(data).encode()
                    self.assertEqual(edits.generate(provider, model, PROMPT), ANSWER)
                    body = json.loads(self.conn.request.call_args.kwargs["body"])
                    self.assertEqual(body["model"], model)
                    if provider == "openrouter":
                        self.assertEqual(
                            body["provider"]["only"], [data["provider"].lower()]
                        )
                        self.assertFalse(body["provider"]["allow_fallbacks"])
                    if provider == "openai" and model.startswith("gpt-6"):
                        self.assertEqual(body["reasoning"]["effort"], "low")
                    if provider == "gemini" and model.startswith("gemini-4"):
                        self.assertEqual(
                            body["generation_config"]["thinking_level"], "low"
                        )
        for provider, model in (
            ("openai", "gpt-5-nano"),
            ("gemini", "gemini-3.6-flash"),
            ("anthropic", "claude-sonnet-5-5"),
        ):
            self.reply.read.return_value = json.dumps(responses()[provider]).encode()
            with self.assertRaises(ValueError):
                edits.generate(provider, model, PROMPT)
        model = "anthropic/claude-sonnet-4.6"
        wrong_route = responses()["openrouter"] | {"model": model}
        self.reply.read.return_value = json.dumps(wrong_route).encode()
        with self.assertRaises(ValueError):
            edits.generate("openrouter", model, PROMPT)

    def test_redirects_failures_and_diagnostics_do_not_escape(self):
        for status in (302, 401, 429, 500):
            self.reply.status = status
            with self.assertRaisesRegex(ValueError, "selected planner"):
                generate("gemini")
        self.reply.read.assert_not_called()
        self.conn.request.side_effect = OSError(SECRET + PROMPT)
        with self.assertRaises(ValueError) as error:
            generate("gemini")
        self.assertNotIn(SECRET, str(error.exception))
        self.assertIsNone(error.exception.__context__)
        self.assertEqual(self.conn.request.call_count, 5)
        self.assertEqual(self.conn.close.call_count, 5)
        self.local.assert_not_called()
        self.run.assert_not_called()

    def test_refuse_tool_incomplete_oversize_duplicate_or_secret(self):
        bad = responses()
        bad["openai"]["output"][0]["type"] = "function_call"
        bad["gemini"]["steps"][1]["type"] = "function_call"
        bad["anthropic"]["stop_reason"] = "max_tokens"
        bad["openrouter"]["choices"][0]["message"]["tool_calls"] = [1]
        for provider, data in bad.items():
            self.reply.read.return_value = json.dumps(data).encode()
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                generate(provider)
        for raw in (
            json.dumps(responses()["openai"] | {"model": "other"}).encode(),
            b'{"foo": 0, "foo": 1}',
            b" " * edits.intent.LIMIT + json.dumps(responses()["openai"]).encode(),
            json.dumps(responses(SECRET)["openai"]).encode(),
            json.dumps(responses("z" * (edits.ANSWER_LIMIT + 1))["openai"]).encode(),
        ):
            self.reply.read.return_value = raw
            with self.assertRaisesRegex(ValueError, "selected planner"):
                generate("openai")

    def test_ollama_requires_matching_local_weights_before_and_after(self):
        model = edits.MODELS["ollama"]
        tags = {"models": [{"name": model, "digest": "abc"}]}
        info = {"capabilities": ["completion"]}
        result = {
            "model": model,
            "done": True,
            "done_reason": "stop",
            "message": {"role": "assistant", "content": ANSWER},
        }
        with patch.object(ollama, "manifest", return_value="abc") as manifest:
            for failure in (
                info | {"remote_host": "cloud"},
                info | {"capabilities": []},
            ):
                self.local.side_effect = [tags, failure]
                with self.assertRaises(ValueError):
                    generate("ollama")
            self.assertTrue(
                all(PROMPT not in str(c) for c in self.local.call_args_list)
            )
            self.local.side_effect = [tags, info, result]
            self.assertEqual(generate("ollama"), ANSWER)
            path, body = self.local.call_args.args
            self.assertEqual(path, "/api/chat")
            self.assertEqual(body["messages"], [{"role": "user", "content": PROMPT}])
            self.assertEqual(body["options"]["num_predict"], 1024)
            manifest.side_effect = ["abc", "abc", "different"]
            self.local.side_effect = [tags, info, result]
            with self.assertRaises(ValueError):
                generate("ollama")
        self.key.assert_not_called()
        self.https.assert_not_called()

    def test_codex_text_only_isolated_stdin_with_pinned_client(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.object(
                codex_trial,
                "os",
                SimpleNamespace(
                    name=os.name,
                    environ={"CODEX_HOME": str(home), "OPENAI_API_KEY": SECRET},
                ),
            )
        )
        self.enterContext(
            patch.object(edits.shutil, "which", return_value=sys.executable)
        )

        def invoke(args, **params):
            self.assertNotIn(SECRET, str(params["env"]))
            self.assertEqual(list(params["cwd"].iterdir()), [])
            if args[1] == "--version":
                stdout = "codex-cli " + codex_trial.CLIENT
            elif args[1] == "login":
                stdout = "Logged in using ChatGPT"
            else:
                self.assertEqual(args[1], "exec")
                self.assertNotIn("--image", args)
                self.assertNotIn(PROMPT, str(args))
                self.assertIn("--ignore-user-config", args)
                self.assertIn("project_doc_max_bytes=0", args)
                self.assertIn("memories.use_memories=false", args)
                self.assertIn("read-only", args)
                self.assertEqual(params["input"], PROMPT.encode())
                stdout = "\n".join(
                    json.dumps(row)
                    for row in (
                        {"type": "turn.started"},
                        {
                            "type": "item.completed",
                            "item": {"type": "agent_message", "text": ANSWER},
                        },
                        {"type": "turn.completed"},
                    )
                )
            return SimpleNamespace(returncode=0, stdout=stdout.encode(), stderr=b"")

        self.run.side_effect = invoke
        self.assertEqual(generate("codex"), ANSWER)
        self.assertEqual(edits.generate("codex", "gpt-6.2-sol", PROMPT), ANSWER)
        cmd = self.run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--model") + 1], "gpt-6.2-sol")
        self.assertEqual(codex_trial.MODEL, edits.MODELS["codex"])
        self.assertEqual(self.run.call_count, 6)
        self.run.reset_mock()
        self.assertEqual(generate("codex"), ANSWER)
        self.assertEqual(self.run.call_count, 3)
        (home / "AGENTS.override.md").write_text("Extra context.")
        with self.assertRaises(ValueError):
            generate("codex")
        self.assertEqual(self.run.call_count, 3)
        self.https.assert_not_called()
        self.key.assert_not_called()

    def test_codex_fails_closed_on_bad_client_login_or_tool_activity(self):
        self.enterContext(
            patch.object(codex_trial, "_text_home", return_value="synthetic")
        )
        self.enterContext(
            patch.object(edits.shutil, "which", return_value=sys.executable)
        )

        def completed(stdout):
            return SimpleNamespace(returncode=0, stdout=stdout.encode(), stderr=b"")

        version = completed("codex-cli " + codex_trial.CLIENT)
        login = completed("Logged in using ChatGPT")
        unexpected = completed(
            '{"type":"turn.started"}\n'
            '{"type":"item.completed","item":{"type":"command_execution"}}'
        )
        for process_results in (
            [completed("codex-cli unknown")],
            [version, completed("API key")],
            [version, login, unexpected],
            [version, login, edits.subprocess.TimeoutExpired(SECRET, 1)],
        ):
            self.run.reset_mock()
            self.run.side_effect = process_results
            with self.assertRaisesRegex(ValueError, "selected planner") as error:
                generate("codex")
            self.assertNotIn(SECRET, str(error.exception))
            self.assertEqual(self.run.call_count, len(process_results))
        self.https.assert_not_called()
        self.key.assert_not_called()
