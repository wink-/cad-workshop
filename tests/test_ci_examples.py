"""Unit tests for the cross-platform CI example runner."""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import threading
from unittest import TestCase
from unittest.mock import patch

from setup import ci_examples, privacy


EXPECTED_CI_COMMANDS = {
    ("bim-check", "--json"),
    ("example", "catalog", "--json"),
    ("example", "manufacturing", "--json"),
    ("example", "simulation", "--json"),
    ("example", "simulation", "--study", "structural", "--native", "--json"),
    ("example", "simulation", "--study", "optimization", "--native", "--json"),
    ("example", "workshop"),
    ("example", "capture"),
    ("example", "wood"),
    ("example", "architecture"),
}
EXPECTED_FLEET_COMMAND = ("fleet", "check", "--json")


class CIExamplesTests(TestCase):
    def test_default_runs_all_ten_ci_commands_then_fleet_check(self):
        calls: list[tuple[list[str], Path]] = []

        def fake_run(cmd, *, cwd, capture_output, text, errors, check):
            self.assertTrue(capture_output)
            self.assertTrue(text)
            self.assertEqual(errors, "replace")
            self.assertFalse(check)
            calls.append((cmd, cwd))
            return subprocess.CompletedProcess(cmd, 0, '{"ok": true}\n', "")

        out = StringIO()
        with (
            patch("setup.ci_examples.subprocess.run", side_effect=fake_run),
            redirect_stdout(out),
        ):
            code = ci_examples.main(["--jobs", "4"])

        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 11)
        prefix = [sys.executable, "-Es", "-m", "workshop"]
        for cmd, cwd in calls:
            self.assertEqual(cmd[:4], prefix)
            self.assertEqual(cwd, ci_examples.ROOT)

        invoked = [tuple(cmd[4:]) for cmd, _ in calls]
        self.assertEqual(invoked[-1], EXPECTED_FLEET_COMMAND)
        self.assertEqual(set(invoked[:-1]), EXPECTED_CI_COMMANDS)
        self.assertIn("11/11 CI example checks passed", out.getvalue())

    def test_skip_bim_and_skip_fleet_flags(self):
        invoked: list[tuple[str, ...]] = []

        def fake_run(cmd, **_kwargs):
            invoked.append(tuple(cmd[4:]))
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

        with (
            patch("setup.ci_examples.subprocess.run", side_effect=fake_run),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(ci_examples.main(["--skip-bim", "--jobs", "2"]), 0)

        self.assertEqual(invoked[-1], EXPECTED_FLEET_COMMAND)
        self.assertEqual(
            set(invoked[:-1]),
            EXPECTED_CI_COMMANDS - {("bim-check", "--json")},
        )

        invoked.clear()
        with (
            patch("setup.ci_examples.subprocess.run", side_effect=fake_run),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(
                ci_examples.main(["--skip-bim", "--skip-fleet", "--jobs", "2"]), 0
            )

        self.assertEqual(
            set(invoked),
            EXPECTED_CI_COMMANDS - {("bim-check", "--json")},
        )

    def test_longest_first_and_simulation_serialization(self):
        lanes, final_step = ci_examples.build_plan()
        self.assertEqual(final_step.args, EXPECTED_FLEET_COMMAND)

        weights = [sum(step.weight for step in lane) for lane in lanes]
        self.assertEqual(weights, sorted(weights, reverse=True))

        # Serialized simulation lane stays strictly non-overlapping; independent steps overlap.
        lock = threading.Lock()
        active_sim = 0
        max_active_sim = 0
        active_other = 0
        max_active_other = 0
        fleet_saw_active = False
        parallel_barrier = threading.Barrier(2, timeout=2.0)

        def fake_run(cmd, **_kwargs):
            nonlocal active_sim, max_active_sim, active_other, max_active_other, fleet_saw_active
            args = tuple(cmd[4:])
            if args == EXPECTED_FLEET_COMMAND:
                with lock:
                    if active_sim > 0 or active_other > 0:
                        fleet_saw_active = True
                return subprocess.CompletedProcess(cmd, 0, "", "")

            is_sim = args[:2] == ("example", "simulation")
            with lock:
                if is_sim:
                    active_sim += 1
                    max_active_sim = max(max_active_sim, active_sim)
                else:
                    active_other += 1
                    max_active_other = max(max_active_other, active_other)
            try:
                if args in {("bim-check", "--json"), ("example", "workshop")}:
                    parallel_barrier.wait()
            finally:
                with lock:
                    if is_sim:
                        active_sim -= 1
                    else:
                        active_other -= 1
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (
            patch("setup.ci_examples.subprocess.run", side_effect=fake_run),
            redirect_stdout(StringIO()),
        ):
            code = ci_examples.main(["--jobs", "4"])

        self.assertEqual(code, 0)
        self.assertEqual(max_active_sim, 1)
        self.assertGreaterEqual(max_active_other, 2)
        self.assertFalse(fleet_saw_active)

    def test_nonzero_exit_fails_cleanly_and_prints_captured_output(self):
        def fake_run(cmd, **_kwargs):
            args = tuple(cmd[4:])
            if args == ("example", "capture"):
                return subprocess.CompletedProcess(
                    cmd,
                    2,
                    "CAPTURE_STDOUT_DETAIL\nline two\n",
                    "CAPTURE_STDERR_DETAIL\ntraceback info\n",
                )
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

        out = StringIO()
        with (
            patch("setup.ci_examples.subprocess.run", side_effect=fake_run),
            redirect_stdout(out),
        ):
            code = ci_examples.main(["--skip-bim", "--jobs", "2"])

        text = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("[fail] example capture (", text)
        self.assertIn("[ok] fleet check (", text)
        self.assertIn("=== FAILED: example capture (exit 2,", text)
        self.assertIn("CAPTURE_STDOUT_DETAIL", text)
        self.assertIn("CAPTURE_STDERR_DETAIL", text)
        self.assertIn("9/10 CI example checks passed", text)

    def test_fleet_failure_returns_nonzero_and_prints_output(self):
        def fake_run(cmd, **_kwargs):
            args = tuple(cmd[4:])
            if args == EXPECTED_FLEET_COMMAND:
                return subprocess.CompletedProcess(
                    cmd, 1, '{"ok": false}\n', "fleet check failed\n"
                )
            return subprocess.CompletedProcess(cmd, 0, "", "")

        out = StringIO()
        with (
            patch("setup.ci_examples.subprocess.run", side_effect=fake_run),
            redirect_stdout(out),
        ):
            code = ci_examples.main(["--skip-bim", "--jobs", "2"])

        text = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("[fail] fleet check (", text)
        self.assertIn('{"ok": false}', text)
        self.assertIn("fleet check failed", text)

    def test_invalid_jobs_rejected(self):
        from contextlib import redirect_stderr

        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ci_examples.parse_args(["--jobs", "0"])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ci_examples.parse_args(["--jobs", "-3"])

    def test_privacy_policy(self):
        script = ci_examples.ROOT / "setup" / "ci_examples.py"
        self.assertTrue(privacy.path_ok("setup/ci_examples.py"))
        self.assertTrue(privacy.path_ok("tests/test_ci_examples.py"))
        privacy.verify_text(script.read_bytes())
        privacy.verify_text(Path(__file__).read_bytes())

    def test_historical_zen_mock_does_not_exempt_other_content_or_staged_files(self):
        path = "tests/test_zen_designer.py"
        oid = "1c78d1d650fa44225ba25a32d99c15d7cfb9b928"
        mock = b"sk-proj-" + b"FakeOpenAIKey123456"
        privacy.verify_blob(mock, path, oid, staged=False)
        for data, name, version, staged in (
            (mock, path, oid, True),
            (mock, path, "0" * 40, False),
            (mock, "tests/other.py", oid, False),
            (mock + b" " + mock, path, oid, False),
            (mock + b" " + b"ghp_" + b"a" * 24, path, oid, False),
        ):
            with self.subTest(name=name, version=version, staged=staged):
                with self.assertRaisesRegex(ValueError, "possible credential"):
                    privacy.verify_blob(data, name, version, staged=staged)
