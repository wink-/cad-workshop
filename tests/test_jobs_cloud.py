"""Offline checks for the public Google handoff. Never execute a cloud payload."""

import ast
import hashlib
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import __main__, core, machine
from workshop.jobs import cloud, queue


def generate(folder, *args):
    with (
        patch.object(
            sys, "argv", ["cad", "jobs", "cloud", "--output", str(folder), *args]
        ),
        redirect_stdout(StringIO()) as out,
    ):
        if __main__.main() != 0:
            raise AssertionError("Generation failed")
        return json.loads(out.getvalue())


class PublicHandoff(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cloud kit ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.output = self.root / "private-directory-name"

    def test_offline_generation_is_reproducible_and_private(self):
        for obj, name in (
            (machine, "load"),
            (core, "data_root"),
            (queue, "connect"),
        ):
            self.enterContext(patch.object(obj, name, side_effect=AssertionError))
        with (
            patch("subprocess.Popen", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
            patch.object(
                os,
                "environ",
                {**os.environ, "CLOUDSDK_CORE_PROJECT": "private-project-name"},
            ),
        ):
            receipt = generate(self.output, "--json")
            second = self.root / "copy"
            self.assertEqual(receipt, generate(second))
        self.assertFalse(receipt["submitted"])
        self.assertTrue(receipt["synthetic"])
        expected = {"README.md", "workshop.ipynb", "batch.json"}
        self.assertEqual(set(receipt["sha256"]), expected)
        self.assertEqual({p.name for p in self.output.iterdir()}, expected)
        self.assertNotIn("private-directory-name", json.dumps(receipt))
        for name in expected:
            payload = (self.output / name).read_bytes()
            self.assertEqual(
                receipt["sha256"][name], hashlib.sha256(payload).hexdigest()
            )
            self.assertEqual(payload, (second / name).read_bytes())
            self.assertNotIn(b"private-directory-name", payload)
            self.assertNotIn(b"private-project-name", payload)

    def test_no_project_script_or_submission_options(self):
        for bad in ("--project", "--input", "--script", "--url", "--submit", "--token"):
            with (
                self.subTest(bad=bad),
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit),
            ):
                generate(self.output, bad, "private")
        self.assertFalse(self.output.exists())
        self.output.mkdir()
        with self.assertRaises(ValueError):
            generate(self.output)
        self.assertFalse(list(self.output.iterdir()))

    def test_colab_is_interactive_and_has_no_saved_results(self):
        generate(self.output)
        notebook = json.loads((self.output / "workshop.ipynb").read_bytes())
        self.assertEqual((notebook["nbformat"], notebook["nbformat_minor"]), (4, 5))
        cells = notebook["cells"]
        self.assertEqual(len({c["id"] for c in cells}), len(cells))
        code = [c for c in cells if c["cell_type"] == "code"]
        for cell in code:
            self.assertIsNone(cell["execution_count"])
            self.assertEqual(cell["outputs"], [])
            compile(cell["source"], "<reviewed notebook>", "exec")
        self.assertEqual(code[0]["source"], cloud.PROGRAM)
        self.assertIn("report = reference()", code[1]["source"])
        self.assertNotIn("reference()", code[2]["source"])
        self.assertNotIn("gcloud", str(cells))
        self.assertNotIn("drive.mount", str(cells))

    def test_batch_bounds_and_same_program_as_notebook(self):
        generate(self.output)
        batch = json.loads((self.output / "batch.json").read_bytes())
        (group,) = batch["taskGroups"]
        self.assertEqual((group["taskCount"], group["parallelism"]), ("1", "1"))
        task = group["taskSpec"]
        self.assertEqual(task["maxRunDuration"], "1200s")
        self.assertEqual(task["maxRetryCount"], 0)
        self.assertEqual(
            task["computeResource"], {"cpuMilli": "2000", "memoryMib": "6144"}
        )
        self.assertNotIn("volumes", task)
        self.assertNotIn("environment", task)
        policy = batch["allocationPolicy"]
        self.assertEqual(policy["serviceAccount"]["email"], "SERVICE_ACCOUNT_EMAIL")
        self.assertEqual(
            policy["instances"], [{"policy": {"machineType": "e2-standard-2"}}]
        )
        (runnable,) = task["runnables"]
        script = runnable["script"]["text"]
        self.assertTrue(script.startswith("#!/bin/bash\n"))
        python = script.split("<<'REFERENCE'\n", 1)[1].removesuffix("REFERENCE\n")
        self.assertEqual(python, cloud.PROGRAM + cloud.EXECUTE)
        compile(python, "<reviewed Batch script>", "exec")
        self.assertIn('user="nobody"', python)
        self.assertIn("timeout=945", python)
        self.assertNotIn("os.environ", python)
        self.assertNotIn("gs://", script)

    def test_public_release_and_inputs_are_checked_before_install(self):
        program = ast.parse(cloud.PROGRAM)
        revision, script = [ast.literal_eval(node.value) for node in program.body[:2]]
        self.assertEqual(revision, "32c538afa3888504d83ed8853a73cd9992e806a3")
        self.assertIn(
            "https://github.com/wink-/cad-workshop.git refs/tags/v0.18.0", script
        )
        install = script.index("bash setup/install.sh")
        self.assertIn("set -euo pipefail", script[:install])
        self.assertIn(
            f"test \"$(git rev-parse HEAD)\" = '{revision}'", script[:install]
        )
        self.assertIn("sha256sum --check --status", script[:install])
        self.assertIn(cloud.LOCK + "  uv.lock", script[:install])
        self.assertIn(cloud.INSTALLER + "  setup/install.sh", script[:install])
        self.assertIn(
            cloud.STUDY + "  examples/simulation/structural.toml", script[:install]
        )
        self.assertTrue(
            script.endswith("./cad example simulation --study structural --json\n")
        )
