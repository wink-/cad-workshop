"""Tests for grouped CLI help, typo suggestions, and concise Next hints."""

import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import __main__, core, machine


class CliHelpAndSuggestionsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cli ux ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.enterContext(
            patch.object(machine, "SETTINGS", self.home / ".cad/machine.json")
        )

    def _run_main(self, *argv):
        out = StringIO()
        err = StringIO()
        exit_code = 0
        with (
            patch.object(sys, "argv", ["cad", *argv]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            try:
                exit_code = __main__.main() or 0
            except SystemExit as exc:
                exit_code = exc.code if isinstance(exc.code, int) else 1
        return exit_code, out.getvalue(), err.getvalue()

    def test_root_help_is_grouped_fast_and_keeps_epilog_snippets(self):
        t0 = time.perf_counter()
        rc, out, err = self._run_main("--help")
        elapsed = time.perf_counter() - t0
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertLess(elapsed, 0.5)
        for heading in (
            "Start & Studio:",
            "Create & Build:",
            "Review & Shop Packet:",
            "Manufacturing & Simulation:",
            "Catalog & Arsenal:",
            "Workspace, Sync & Fleet:",
        ):
            self.assertIn(heading, out)
        for snippet in (
            "./cad start",
            "./cad start --demo",
            "./cad status",
            "./cad new",
            "./cad mcp --studio --config",
        ):
            self.assertIn(snippet, out)
        self.assertIn("cad --help-all", out)
        self.assertNotIn("{workspace,review", out)

    def test_root_help_subprocess_imports_no_subcommand_modules(self):
        repo_root = Path(__file__).resolve().parents[1]
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        t0 = time.perf_counter()
        proc = subprocess.run(
            [
                sys.executable,
                "-Es",
                "-c",
                (
                    "import sys\n"
                    "import workshop.__main__ as m\n"
                    "sys.argv = ['cad', '--help']\n"
                    "try:\n"
                    "    m.main()\n"
                    "except SystemExit:\n"
                    "    pass\n"
                    "heavy = [n for n in sys.modules if n in ("
                    "'workshop.app', 'workshop.parts.workflow', 'workshop.review.records', "
                    "'workshop.simulation', 'workshop.manufacturing', 'build123d')]\n"
                    "assert not heavy, f'unexpected imports: {heavy}'\n"
                ),
            ],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        elapsed = time.perf_counter() - t0
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertLess(elapsed, 3.0)

    def test_help_all_lists_every_command_once_across_groups(self):
        seen = []
        for _title, names in __main__._ALL_COMMAND_GROUPS:
            seen.extend(names)
        self.assertEqual(len(seen), len(set(seen)), "duplicate command in --help-all groups")
        self.assertEqual(set(seen), set(__main__._COMMAND_HELP.keys()))

        rc, out, err = self._run_main("--help-all")
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        for cmd in __main__._COMMAND_HELP:
            self.assertIn(cmd, out)

    def test_unknown_subcommand_suggests_close_match_and_exits_2(self):
        rc, out, err = self._run_main("bild")
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("cad: unknown command 'bild'.", err)
        self.assertIn("Did you mean: build?", err)
        self.assertIn("cad --help", err)
        self.assertIn("cad --help-all", err)

        rc2, _out2, err2 = self._run_main("zzzzqqqq")
        self.assertEqual(rc2, 2)
        self.assertIn("cad: unknown command 'zzzzqqqq'.", err2)
        self.assertNotIn("Did you mean:", err2)

    def test_unknown_project_suggests_close_project_name(self):
        projects_dir = self.home / "projects"
        core.new_project("part", "alpha-plate", projects_dir, part="plate")
        core.new_project("part", "beta-spacer", projects_dir, part="spacer")

        for cmd in ("build", "validate"):
            with self.subTest(cmd=cmd), self.assertRaises(ValueError) as ctx:
                self._run_main(cmd, "alpha-plat")
            self.assertIn("Did you mean: alpha-plate?", str(ctx.exception))

    def test_next_hints_in_human_output_and_pure_json_in_json_mode(self):
        rc_new, out_new, _ = self._run_main("new", "part", "hint-plate", "--type", "plate")
        self.assertEqual(rc_new, 0)
        self.assertIn("Next: cad build hint-plate", out_new)
        self.assertIn("cad start --project hint-plate", out_new)

        fixtures.copy_built(self.home / "projects", "part", "built-plate", part="plate")

        rc_b_txt, out_b_txt, _ = self._run_main("build", "built-plate")
        self.assertEqual(rc_b_txt, 0)
        self.assertIn("Next: cad view built-plate", out_b_txt)
        self.assertIn("cad validate built-plate", out_b_txt)

        rc_b_json, out_b_json, _ = self._run_main("build", "built-plate", "--json")
        self.assertEqual(rc_b_json, 0)
        parsed_b = json.loads(out_b_json)
        self.assertIn("directory", parsed_b)
        self.assertNotIn("Next:", out_b_json)

        rc_v_txt, out_v_txt, _ = self._run_main("validate", "built-plate")
        self.assertEqual(rc_v_txt, 0)
        self.assertIn("Next: cad view built-plate", out_v_txt)

        rc_v_json, out_v_json, _ = self._run_main("validate", "built-plate", "--json")
        self.assertEqual(rc_v_json, 0)
        parsed_v = json.loads(out_v_json)
        self.assertIn("directory", parsed_v)
        self.assertNotIn("Next:", out_v_json)
