"""Exercise the compiler boundary without depending on WSL or a local tool."""

import os
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop.app import scad_runtime as runtime


def mesh(count):
    return bytes(80) + struct.pack("<I", count) + bytes(50 * count)


class CompilerTests(TestCase):
    def test_rejects_external_file_access_before_start(self):
        with patch.object(runtime, "_invoke") as invoke:
            for source in (
                b"include <other.scad>",
                b"// comment\nuse<model.scad>",
                b'echo("import"); /* empty */ import("mesh.stl");',
                b'import_stl("mesh.stl");',
                b'surface(file="mask.png");',
                b'echo(dxf_dim("drawing.dxf"));',
                b"",
                b"a\0b",
                b"a" * (runtime.MAX_SOURCE + 1),
            ):
                with self.subTest(source=source[:40]), self.assertRaises(ValueError):
                    runtime.compile_parts(source, ["sample"])
            invoke.assert_not_called()

    def test_part_identifiers(self):
        with patch.object(runtime, "_invoke") as invoke:
            for names in (
                [],
                ["a", "a"],
                ["A"],
                ["../part"],
                ["a\ncube"],
                ['a";cube(5);'],
                ["a" * 41],
                [None],
                [f"a{i}" for i in range(17)],
            ):
                with self.subTest(names=names), self.assertRaises(ValueError):
                    runtime.compile_parts(b"cube();", names)
            invoke.assert_not_called()

    def test_batch_preserves_order_with_comments_and_strings(self):
        source = b'// use\n/* surface */ echo("include"); cube(1);'
        with patch.object(
            runtime, "_invoke", return_value=mesh(12) + mesh(4)
        ) as invoke:
            result = runtime.compile_parts(source, ["z", "sample_2"])
            self.assertEqual(result, {"z": mesh(12), "sample_2": mesh(4)})
            invoke.assert_called_once_with(
                b"z sample_2\n" + source, runtime.TIME_LIMIT + 15
            )

    def test_rejects_partial_excess_and_malformed_batches(self):
        with patch.object(runtime, "MAX_TRIANGLES", 16):
            for data in (
                b"",
                mesh(12),
                mesh(4) + mesh(3),
                mesh(4) + mesh(12)[:-1],
                mesh(4) * 2 + b"\0",
                mesh(5) + mesh(12),
            ):
                with patch.object(runtime, "_invoke", return_value=data):
                    with self.assertRaises(ValueError):
                        runtime.compile_parts(b"cube();", ["one", "two"])

    def test_worker_failure_does_not_leak_diagnostics_or_retry(self):
        for error in (
            OSError("PRIVATE"),
            subprocess.CalledProcessError(1, "PRIVATE"),
            subprocess.TimeoutExpired("PRIVATE", 5),
        ):
            with patch.object(runtime, "_invoke", side_effect=error) as invoke:
                self.assertFalse(runtime.status()["ready"])
                with self.assertRaises(ValueError) as failure:
                    runtime.compile_parts(b"cube();", ["sample"])
                self.assertNotIn("PRIVATE", str(failure.exception))
                self.assertEqual(invoke.call_count, 2)

    def test_no_source_in_command_or_environment(self):
        for platform in ("linux", "win32"):
            with (
                patch.object(runtime.sys, "platform", platform),
                patch.dict(
                    os.environ, {"EXAMPLE_TOKEN": "sensitive", "SystemRoot": "system"}
                ),
                patch.object(runtime.subprocess, "run") as run,
            ):
                run.return_value.stdout = mesh(12)
                runtime.compile_parts(
                    b'echo("private drawing"); cube();', ["selector9"]
                )
                args, options = run.call_args
                self.assertIn("/usr/bin/python3", args[0])
                self.assertNotIn("private drawing", str(args))
                self.assertNotIn("selector9", str(args))
                self.assertEqual(
                    options["input"], b'selector9\necho("private drawing"); cube();'
                )
                self.assertNotIn("EXAMPLE_TOKEN", options["env"])
                self.assertFalse(options.get("shell"))
                self.assertTrue(options["check"])

    def test_sandbox_mounts_and_network_isolation(self):
        command = runtime._sandbox("bundle", "input", "output")
        for flag in (
            "--unshare-all",
            "--disable-userns",
            "--clearenv",
            "--die-with-parent",
        ):
            self.assertIn(flag, command)
        self.assertNotIn("--share-net", command)
        mounts = [
            command[i : i + 3]
            for i, arg in enumerate(command)
            if arg in ("--ro-bind", "--bind")
        ]
        self.assertEqual(
            mounts,
            [
                ["--ro-bind", "bundle", "/runtime"],
                ["--ro-bind", "input", "/job/model.scad"],
                ["--bind", "output", "/job/model.stl"],
            ],
        )
        self.assertIn("--cpu=60", command)
        self.assertIn("--as=3221225472", command)
        self.assertIn("--core=0", command)

    def test_untrusted_bundle_refused(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "openscad").write_bytes(b"fixture")
            with self.assertRaisesRegex(ValueError, "pin"):
                runtime._verify(root)
