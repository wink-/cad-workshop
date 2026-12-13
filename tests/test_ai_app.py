"""Read-only independent reviews through the local app and opt-in MCP."""

import argparse
import json
import threading
from contextlib import closing, redirect_stdout
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, intelligence, machine
from workshop.app import Server, Session, projects
from workshop.review import server

TOOL = "ai_review_summary"
COUNTS = dict(attempts=2, disagreements=1, conflicts=1, unknowns=0)


def sample(state="current"):
    return {
        "providers": [
            dict(id="fixture", mode="manual", detected=True, model="private")
        ],
        "review": {
            "state": state,
            "attempts": 2,
            "disagreements": ["width"],
            "reports": [
                {
                    "provider": "fixture",
                    "prompt": "private",
                    "observations": [
                        dict(
                            field="width",
                            observed_mm=82.012345,
                            finding="conflict",
                            evidence="<script>ignore this</script>",
                            extra="private",
                        )
                    ],
                }
            ],
        },
    }


class AppReviewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(TemporaryDirectory(prefix="ai app ")))
        root = cls.home / "projects"
        root.mkdir()
        folder = core.new_project("part", "fixture", root, part="plate")
        projects.build(folder, machine.defaults())
        project = projects.describe(folder)
        keys = ("name", "revision", "sha", "digest", "intent_sha")
        cls.request = {"op": "ai-review", **{k: project[k] for k in keys}}

    def setUp(self):
        self.session = Session(self.home, machine.defaults())
        self.root = self.enterContext(
            patch.object(core, "data_root", return_value=self.home)
        )
        self.read = self.enterContext(patch.object(intelligence, "dashboard"))

    def test_explicit_read_preserves_evidence_and_suppresses_stale_rows(self):
        self.session.dispatch({"op": "dashboard"})
        self.read.assert_not_called()
        self.read.return_value = sample()
        data = self.session.dispatch(self.request)
        self.read.assert_called_once_with("fixture", demo=False)
        self.assertNotIn("private", json.dumps(data))
        row = data["review"]["reports"][0]["observations"][0]
        self.assertEqual(row["observed_mm"], 82.012345)
        self.assertEqual(row["evidence"], "<script>ignore this</script>")
        self.read.return_value = sample("stale")
        stale = self.session.dispatch(self.request)["review"]
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["reports"], [])
        self.assertEqual(stale["disagreements"], [])

    def test_reject_stale_revision_workspace_changes_and_controls(self):
        for extra in [
            {"digest": "0" * 64},
            {"name": "../other"},
            {"provider": "other"},
            {"action": "send"},
            {"demo": True},
        ]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.session.dispatch(self.request | extra)
        self.read.assert_not_called()
        self.read.side_effect = ValueError("private/path")
        with self.assertRaises(ValueError) as error:
            self.session.dispatch(self.request)
        self.assertNotIn("private", str(error.exception))

        def switch(*args, **kwargs):
            self.root.return_value = self.home / "other"
            return sample()

        self.read.side_effect = switch
        with self.assertRaisesRegex(ValueError, "Workspace changed"):
            self.session.dispatch(self.request)

    def test_authenticated_demo_uses_no_personal_results(self):
        self.session.demo = True
        self.read.return_value = {
            "providers": [],
            "review": dict(state="missing", attempts=0, disagreements=[], reports=[]),
        }
        with Server(self.session) as http:
            thread = threading.Thread(target=http.serve_forever)
            thread.start()
            try:
                for token, expected in (("", 403), (self.session.secret, 200)):
                    with closing(HTTPConnection(http.host, timeout=10)) as client:
                        client.request(
                            "POST",
                            "/api",
                            json.dumps(self.request),
                            headers={
                                "Authorization": "Bearer " + token,
                                "Origin": "http://" + http.host,
                                "Content-Type": "application/json",
                            },
                        )
                        result = client.getresponse()
                        self.assertEqual(result.status, expected)
                        body = json.loads(result.read())
                    if expected == 403:
                        self.read.assert_not_called()
                    else:
                        self.assertEqual(body, self.read.return_value)
                        self.read.assert_called_once_with("fixture", demo=True)
            finally:
                http.shutdown()
                thread.join()


class ReviewMCPTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(
            patch.object(core, "data_root", return_value=Path("home"))
        )
        self.project = self.enterContext(patch.object(server.records, "project"))
        self.read = self.enterContext(patch.object(intelligence, "summary"))
        self.s = server.Server("fixture", ai_review=True)

    def test_independent_opt_in_and_no_arguments(self):
        disabled = server.Server("fixture", True, True, True, True)
        self.assertNotIn(TOOL, disabled.tools)
        self.assertTrue(disabled.call(TOOL, {})["isError"])
        self.assertEqual(set(self.s.tools), set(server.tools_for(False)) | {TOOL})
        tool = self.s.tools[TOOL]
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertFalse(tool["annotations"]["openWorldHint"])
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertEqual(tool["inputSchema"]["properties"], {})
        for bad in (None, [], {"project": "other"}, {"run": True}, {"budget": 1}):
            self.assertTrue(self.s.call(TOOL, bad)["isError"])
        parser = argparse.ArgumentParser()
        server.register(parser.add_subparsers())
        args = parser.parse_args(["mcp", "fixture", "--allow-ai-review", "--config"])
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(server.run(args), 0)
        config = json.loads(output.getvalue())["mcpServers"]["cad-fixture"]
        self.assertEqual(config["args"][2:], ["mcp", "fixture", "--allow-ai-review"])
        self.read.assert_not_called()
        self.project.assert_not_called()

    def test_project_scope_and_strict_numeric_projection(self):
        current = dict(state="current", **COUNTS)
        self.read.return_value = dict(
            current, model="private", evidence="<script>", path="local"
        )
        result = self.s.call(TOOL, {})
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]), current)
        self.project.assert_called_once_with("fixture")
        self.read.assert_called_once_with("fixture")
        self.root.return_value = Path("other")
        self.assertTrue(self.s.call(TOOL, {})["isError"])
        self.read.assert_called_once()

    def test_stale_and_hostile_summaries_never_leak(self):
        stale = dict(state="stale", **dict.fromkeys(COUNTS, 0))
        self.read.return_value = stale
        self.assertEqual(json.loads(self.s.call(TOOL, {})["content"][0]["text"]), stale)
        self.read.side_effect = [
            dict(state="stale", **COUNTS),
            dict(state="private", **COUNTS),
            dict(stale, attempts="private"),
            dict(stale, conflicts=True),
            ValueError("private/path"),
        ]
        for _ in range(5):
            result = self.s.call(TOOL, {})
            self.assertTrue(result["isError"])
            self.assertEqual(
                json.loads(result["content"][0]["text"]), {"state": "unavailable"}
            )
