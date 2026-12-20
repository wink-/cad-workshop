"""Tests for the zero-dependency parallel test runner in setup/test.py."""

import importlib
import io
import json
import os
import subprocess
import sys
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from setup import test as runner
from tests import fixtures
from workshop import core
from workshop.review import records

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "setup" / "test.py"


def _run_cli(args, cwd=ROOT, env=None):
    return subprocess.run(
        [sys.executable, "-Es", str(SCRIPT), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


@contextmanager
def _isolated_test_dir(base: Path):
    saved_path = list(sys.path)
    mod_names = {p.stem for p in base.rglob("*.py")}
    stashed = {}
    for name in list(sys.modules):
        if name in mod_names or any(name.startswith(f"{m}.") for m in mod_names):
            stashed[name] = sys.modules.pop(name)
    before = set(sys.modules)
    importlib.invalidate_caches()
    try:
        yield
    finally:
        for name in list(sys.modules):
            if name not in before and (
                name in mod_names
                or any(name.startswith(f"{m}.") for m in mod_names)
            ):
                sys.modules.pop(name, None)
        sys.modules.update(stashed)
        sys.path[:] = saved_path
        importlib.invalidate_caches()


def _run_main(args, base: Path):
    buf = io.StringIO()
    with _isolated_test_dir(base), redirect_stdout(buf):
        rc = runner.main(args)
    return rc, buf.getvalue()


class ParallelTestRunnerTests(TestCase):
    def test_class_discovery_lpt_ordering_and_module_fixtures(self):
        with TemporaryDirectory(prefix="runner lpt ") as tmp:
            base = Path(tmp)
            (base / "test_alpha_light.py").write_text(
                "import unittest\n"
                "class FirstAlpha(unittest.TestCase):\n"
                "    def test_one(self): pass\n"
                "class SecondAlpha(unittest.TestCase):\n"
                "    def test_two(self): pass\n",
                encoding="utf8",
            )
            (base / "test_wood.py").write_text(
                "import unittest\n"
                "class WoodSlow(unittest.TestCase):\n"
                "    def test_one(self): pass\n",
                encoding="utf8",
            )
            (base / "test_intent.py").write_text(
                "import unittest\n"
                "class IntentSlowest(unittest.TestCase):\n"
                "    def test_one(self): pass\n",
                encoding="utf8",
            )
            (base / "test_with_module_fixture.py").write_text(
                "import unittest\n"
                "def setUpModule(): pass\n"
                "class ModClassA(unittest.TestCase):\n"
                "    def test_a(self): pass\n"
                "class ModClassB(unittest.TestCase):\n"
                "    def test_b(self): pass\n",
                encoding="utf8",
            )

            with _isolated_test_dir(base):
                before = set(sys.modules)
                units = runner.discover_units(start_dir=str(base))
                added = set(sys.modules) - before

            self.assertEqual(
                [
                    m
                    for m in (
                        "test_alpha_light",
                        "test_wood",
                        "test_intent",
                        "test_with_module_fixture",
                    )
                    if m in added
                ],
                [],
            )
            self.assertEqual(
                units,
                [
                    "test_intent.IntentSlowest",
                    "test_wood.WoodSlow",
                    "test_alpha_light.FirstAlpha",
                    "test_alpha_light.SecondAlpha",
                    "test_with_module_fixture",
                ],
            )

    def test_passing_multiclass_suite_jobs_1_and_2_with_module_fixture(self):
        with TemporaryDirectory(prefix="runner pass ") as tmp:
            base = Path(tmp)
            marker = base / "setup_module_count.txt"
            cache_log = base / "caches.txt"
            (base / "test_pass_a.py").write_text(
                "import os, time, unittest\n"
                "from pathlib import Path\n"
                f"LOG = Path({str(cache_log)!r})\n"
                "def _record_cache(case):\n"
                "    if os.environ.get('CAD_TEST_SLEEP'):\n"
                "        time.sleep(0.05)\n"
                "    val = os.environ.get('CAD_TEST_FIXTURE_CACHE', '')\n"
                "    case.assertTrue(val)\n"
                "    case.assertTrue(Path(val).is_dir())\n"
                "    with LOG.open('a', encoding='utf8') as fh:\n"
                "        fh.write(val + '\\n')\n"
                "class GroupOne(unittest.TestCase):\n"
                "    def test_ok_1(self):\n"
                "        _record_cache(self)\n"
                "        self.assertEqual(2 + 2, 4)\n"
                "    @unittest.skip('demo skip')\n"
                "    def test_skip_1(self): pass\n"
                "class GroupTwo(unittest.TestCase):\n"
                "    def test_ok_2(self):\n"
                "        _record_cache(self)\n"
                "        self.assertTrue(True)\n",
                encoding="utf8",
            )
            (base / "test_pass_mod.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                f"MARKER = Path({str(marker)!r})\n"
                f"LOG = Path({str(cache_log)!r})\n"
                "def setUpModule():\n"
                "    MARKER.write_text(MARKER.read_text() + 'x' if MARKER.exists() else 'x')\n"
                "def _record_cache(case):\n"
                "    val = os.environ.get('CAD_TEST_FIXTURE_CACHE', '')\n"
                "    case.assertTrue(val)\n"
                "    case.assertTrue(Path(val).is_dir())\n"
                "    with LOG.open('a', encoding='utf8') as fh:\n"
                "        fh.write(val + '\\n')\n"
                "class ModOne(unittest.TestCase):\n"
                "    def test_m1(self): _record_cache(self)\n"
                "class ModTwo(unittest.TestCase):\n"
                "    def test_m2(self): _record_cache(self)\n",
                encoding="utf8",
            )

            # In-process -j 1 check for multiclass pass/skip/timings and single setUpModule.
            rc, stdout = _run_main(
                ["-s", str(base), "-j", "1", "-v", "--timings", "3"], base
            )
            self.assertEqual(rc, 0, stdout)
            self.assertIn("Ran 5 tests in ", stdout)
            self.assertIn("OK (skipped=1)", stdout)
            self.assertIn("Slowest 3 test units:", stdout)
            self.assertEqual(marker.read_text(), "x")
            self.assertEqual(
                len(
                    [
                        line.strip()
                        for line in cache_log.read_text(encoding="utf8").splitlines()
                        if line.strip()
                    ]
                ),
                4,
            )

            # Un-set CAD_TEST_FIXTURE_CACHE with -j 2 in ONE real spawned CLI subprocess:
            # verifies multiclass pass/skip/timings, single setUpModule across ModOne & ModTwo,
            # and run-scoped cache creation, worker sharing, and auto-cleanup on exit.
            marker.unlink()
            cache_log.unlink()
            parent_cache = os.environ.get("CAD_TEST_FIXTURE_CACHE")
            clean_env = dict(os.environ)
            clean_env.pop("CAD_TEST_FIXTURE_CACHE", None)
            clean_env["CAD_TEST_SLEEP"] = "1"
            proc = _run_cli(
                ["-s", str(base), "-j", "2", "-v", "--timings", "3"], env=clean_env
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Ran 5 tests in ", proc.stdout)
            self.assertIn("OK (skipped=1)", proc.stdout)
            self.assertIn("Slowest 3 test units:", proc.stdout)
            # setUpModule ran exactly once even though ModOne and ModTwo exist
            self.assertEqual(marker.read_text(), "x")
            seen = [
                line.strip()
                for line in cache_log.read_text(encoding="utf8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(seen), 4)
            self.assertEqual(len(set(seen)), 1)
            if parent_cache:
                self.assertNotEqual(seen[0], parent_cache)
            self.assertFalse(Path(seen[0]).exists())

    def test_external_fixture_cache_is_preserved(self):
        with TemporaryDirectory(prefix="runner ext cache ") as tmp:
            base = Path(tmp)
            external_cache = base / "ext_cache"
            external_cache.mkdir()
            cache_log = base / "caches.txt"
            (base / "test_ext_cache.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                f"LOG = Path({str(cache_log)!r})\n"
                "class ExtCacheTests(unittest.TestCase):\n"
                "    def test_seen_cache(self):\n"
                "        val = os.environ.get('CAD_TEST_FIXTURE_CACHE', '')\n"
                "        self.assertTrue(val)\n"
                "        self.assertTrue(Path(val).is_dir())\n"
                "        LOG.write_text(val, encoding='utf8')\n",
                encoding="utf8",
            )
            with patch.dict(
                os.environ, {"CAD_TEST_FIXTURE_CACHE": str(external_cache)}
            ):
                rc, stdout = _run_main(["-s", str(base), "-j", "1"], base)
                self.assertEqual(
                    os.environ.get("CAD_TEST_FIXTURE_CACHE"), str(external_cache)
                )
            self.assertEqual(rc, 0, stdout)
            self.assertIn("Ran 1 test in ", stdout)
            self.assertIn("OK", stdout)
            self.assertEqual(
                cache_log.read_text(encoding="utf8").strip(), str(external_cache)
            )
            self.assertTrue(external_cache.is_dir())

    def test_failing_suite_returns_1_and_prints_traceback(self):
        with TemporaryDirectory(prefix="runner fail ") as tmp:
            base = Path(tmp)
            (base / "test_good.py").write_text(
                "import unittest\n"
                "class GoodTests(unittest.TestCase):\n"
                "    def test_ok(self): pass\n",
                encoding="utf8",
            )
            (base / "test_bad_case.py").write_text(
                "import unittest\n"
                "class BrokenTests(unittest.TestCase):\n"
                "    def test_broken(self):\n"
                "        self.assertEqual(10, 20, 'synthetic mismatch')\n",
                encoding="utf8",
            )

            rc, stdout = _run_main(["-s", str(base), "-j", "1"], base)
            self.assertEqual(rc, 1)
            self.assertIn("FAIL: test_bad_case.BrokenTests.test_broken", stdout)
            self.assertIn("synthetic mismatch", stdout)
            self.assertIn("Ran 2 tests in ", stdout)
            self.assertIn("FAILED (failures=1)", stdout)

    def test_k_filtering_and_empty_match(self):
        with TemporaryDirectory(prefix="runner filter ") as tmp:
            base = Path(tmp)
            (base / "test_filter_one.py").write_text(
                "import unittest\n"
                "class AlphaFilter(unittest.TestCase):\n"
                "    def test_keep_alpha(self): pass\n"
                "    def test_drop_beta(self): raise AssertionError('should not run')\n",
                encoding="utf8",
            )
            (base / "test_filter_two.py").write_text(
                "import unittest\n"
                "class GammaFilter(unittest.TestCase):\n"
                "    def test_keep_gamma(self): pass\n"
                "    def test_drop_delta(self): raise AssertionError('should not run')\n",
                encoding="utf8",
            )

            rc, stdout = _run_main(
                ["-s", str(base), "-j", "1", "-k", "keep_alpha", "-k", "keep_gamma"],
                base,
            )
            self.assertEqual(rc, 0, stdout)
            self.assertIn("Ran 2 tests in ", stdout)
            self.assertIn("OK", stdout)

            empty_rc, empty_out = _run_main(
                ["-s", str(base), "-j", "1", "-k", "no_such_test_name"], base
            )
            self.assertEqual(empty_rc, 1)
            self.assertIn("NO TESTS RAN", empty_out)

    def test_failfast_and_timings_before_target(self):
        with TemporaryDirectory(prefix="runner ff ") as tmp:
            base = Path(tmp)
            marker = base / "ran.txt"
            (base / "test_intent.py").write_text(
                "import unittest\n"
                "class FFHeavyFail(unittest.TestCase):\n"
                "    def test_boom(self): self.fail('stop early')\n",
                encoding="utf8",
            )
            for idx in range(1, 5):
                (base / f"test_ff_{idx}.py").write_text(
                    "import time, unittest\n"
                    "from pathlib import Path\n"
                    f"MARKER = Path({str(marker)!r})\n"
                    f"class FFGroup{idx}(unittest.TestCase):\n"
                    "    def test_pass(self):\n"
                    "        time.sleep(0.06)\n"
                    f"        MARKER.write_text((MARKER.read_text() if MARKER.exists() else '') + '{idx},')\n",
                    encoding="utf8",
                )

            rc, stdout = _run_main(["-s", str(base), "-j", "1", "-f"], base)
            self.assertEqual(rc, 1)
            self.assertIn("Ran 1 test in ", stdout)
            self.assertIn("FAILED (failures=1)", stdout)
            self.assertFalse(marker.exists())

            par_rc, par_out = _run_main(["-s", str(base), "-j", "2", "-f"], base)
            self.assertEqual(par_rc, 1)
            self.assertIn("FAILED (failures=1)", par_out)
            # Heavy failing unit + at most 1 sibling started concurrently; remaining units never scheduled.
            ran_count = len(
                [x for x in (marker.read_text() if marker.exists() else "").split(",") if x]
            )
            self.assertLessEqual(ran_count, 1)

            rc2, stdout2 = _run_main(["-s", str(base), "--timings", "test_ff_2"], base)
            self.assertEqual(rc2, 0, stdout2)
            self.assertIn("Ran 1 test in ", stdout2)
            self.assertIn("Slowest 1 test units:", stdout2)
            self.assertIsInstance(runner.default_jobs(), int)

    def test_ast_discovery_inheritance_module_fixtures_and_load_tests_fallback(self):
        with TemporaryDirectory(prefix="runner ast ") as tmp:
            base = Path(tmp)
            # Local multi-level inheritance: AbstractBase has 0 test* methods (skip),
            # BaseWithTest has def test_inherited, ChildOnlyInherits has 0 own test* methods (emit!),
            # PlainHelper is not a TestCase (skip even with test_not_a_testcase).
            (base / "test_inherit.py").write_text(
                "import unittest as ut\n"
                "from unittest import TestCase as TC\n"
                "class PlainHelper:\n"
                "    def test_not_a_testcase(self): pass\n"
                "class AbstractBase(TC):\n"
                "    def helper(self): return 1\n"
                "class ConcreteFromAbstract(AbstractBase):\n"
                "    def test_own(self): self.assertEqual(self.helper(), 1)\n"
                "class BaseWithTest(ut.TestCase):\n"
                "    def test_inherited(self): pass\n"
                "class ChildOnlyInherits(BaseWithTest):\n"
                "    pass\n",
                encoding="utf8",
            )
            (base / "test_teardown_mod.py").write_text(
                "import unittest\n"
                "def tearDownModule(): pass\n"
                "class One(unittest.TestCase):\n"
                "    def test_one(self): pass\n"
                "class Two(unittest.TestCase):\n"
                "    def test_two(self): pass\n",
                encoding="utf8",
            )
            (base / "test_custom_loader.py").write_text(
                "import unittest\n"
                "class Included(unittest.TestCase):\n"
                "    def test_keep(self): pass\n"
                "class Excluded(unittest.TestCase):\n"
                "    def test_skip_me(self): raise AssertionError('excluded by load_tests')\n"
                "def load_tests(loader, standard_tests, pattern):\n"
                "    return loader.loadTestsFromTestCase(Included)\n",
                encoding="utf8",
            )

            with _isolated_test_dir(base):
                before = set(sys.modules)
                units = runner.discover_units(start_dir=str(base))
                added = set(sys.modules) - before

            self.assertEqual(
                [
                    m
                    for m in (
                        "build123d",
                        "OCP",
                        "ifcopenshell",
                        "test_inherit",
                        "test_teardown_mod",
                    )
                    if m in added
                ],
                [],
            )
            self.assertEqual(
                units,
                [
                    "test_custom_loader.Included",
                    "test_inherit.BaseWithTest",
                    "test_inherit.ChildOnlyInherits",
                    "test_inherit.ConcreteFromAbstract",
                    "test_teardown_mod",
                ],
            )

            run_rc, run_out = _run_main(["-s", str(base), "-j", "1"], base)
            self.assertEqual(run_rc, 0, run_out)
            self.assertIn("Ran 6 tests in ", run_out)
            self.assertIn("OK", run_out)

            # Syntax error in a file falls back cleanly and reports ERROR.
            (base / "test_syntax_err.py").write_text("def broken(:\n", encoding="utf8")
            err_rc, err_out = _run_main(["-s", str(base), "-j", "1"], base)
            self.assertEqual(err_rc, 1)
            self.assertIn("ERROR: test_syntax_err", err_out)

    def test_ast_discovery_repo_zero_imports_and_k_suppression(self):
        probe = (
            "import json, sys; sys.path.insert(0, %r); "
            "from setup import test as r; "
            "units = r.discover_units(start_dir='tests'); "
            "heavy = [m for m in ('build123d', 'OCP', 'ifcopenshell', 'scipy') if m in sys.modules]; "
            "print(json.dumps({'units': units, 'heavy': heavy}))"
            % str(ROOT)
        )
        proc = subprocess.run(
            [sys.executable, "-Es", "-c", probe],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout.strip())
        self.assertEqual(data["heavy"], [])
        units = set(data["units"])
        self.assertIn("test_project_transfer.Backups", units)
        self.assertIn("test_project_transfer.SyncBasics", units)
        self.assertIn("test_project_transfer.SyncConflicts", units)
        self.assertNotIn("test_project_transfer._SyncBase", units)
        self.assertNotIn("test_project_transfer.Projects", units)
        self.assertIn("test_ai.PrivateReview", units)
        self.assertIn("test_ai.Ledger", units)
        self.assertNotIn("test_ai.Isolated", units)
        self.assertIn("test_sim_view.ResultView", units)
        self.assertNotIn("test_sim_view.Reader", units)

        with TemporaryDirectory(prefix="runner ktarget ") as tmp:
            base = Path(tmp)
            (base / "test_multi.py").write_text(
                "import unittest\n"
                "class KeptClass(unittest.TestCase):\n"
                "    def test_target_match(self): pass\n"
                "class FilteredOutClass(unittest.TestCase):\n"
                "    def test_other(self): pass\n",
                encoding="utf8",
            )
            rc, stdout = _run_main(
                ["-s", str(base), "-j", "1", "-k", "target_match", "test_multi"], base
            )
            self.assertEqual(rc, 0, stdout)
            self.assertIn("Ran 1 test in ", stdout)
            self.assertNotIn("FilteredOutClass", stdout)
            self.assertNotIn("(0 tests", stdout)

class FixtureCacheTests(TestCase):
    def test_cache_root_fallback_without_env(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAD_TEST_FIXTURE_CACHE", None)
            first = fixtures.cache_root()
            second = fixtures.cache_root()
            self.assertEqual(first, second)
            self.assertTrue(first.is_dir())

    def test_copy_built_cache_reuse_isolation_and_cutting(self):
        from workshop.parts import workflow as parts_wf

        with TemporaryDirectory(prefix="fixture copy ") as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            cache_dir.mkdir()
            with patch.dict(os.environ, {"CAD_TEST_FIXTURE_CACHE": str(cache_dir)}):
                self.assertEqual(fixtures.cache_root(), cache_dir)
                with patch("workshop.parts.workflow.build", wraps=parts_wf.build) as spy_build:
                    copy_a = fixtures.copy_built(
                        root / "a", "part", "fixture", part="plate"
                    )
                    self.assertEqual(spy_build.call_count, 1)
                    rec_a = records.read(copy_a)
                    self.assertEqual(rec_a.report["part"], "plate")

                    # Mutate copy_a aggressively and ensure cached/second copy stays pristine.
                    (copy_a / "design.toml").write_text("corrupted = true\n", encoding="utf8")
                    (rec_a.directory / "model.step").unlink()

                    copy_b = fixtures.copy_built(
                        root / "b", "part", "fixture", part="plate"
                    )
                    self.assertEqual(spy_build.call_count, 1)
                    rec_b = records.read(copy_b)
                    self.assertEqual(rec_b.report["part"], "plate")
                    self.assertTrue((rec_b.directory / "model.step").is_file())

                # Test layered cutting_kwargs cache reuse, keying, and isolation with a fast stub workflow.
                def stub_cab_build(folder):
                    dest = folder / "out" / "build-20260101-000000-000000Z"
                    dest.mkdir(parents=True)
                    (dest / "panels.csv").write_text("id,width_mm\np1,100\n", encoding="utf8")
                    rep = {"kind": "cabinet", "project": folder.name}
                    (dest / "checks.json").write_text(json.dumps(rep), encoding="utf8")
                    return dest, rep

                def stub_cut_build(folder, **kwargs):
                    dest = folder / "out" / "cutting-20260101-000000-000000Z"
                    dest.mkdir(parents=True)
                    (dest / "shop.csv").write_text(
                        f"kerf_mm,{kwargs.get('kerf_mm')}\n", encoding="utf8"
                    )
                    (dest / "cutting.html").write_text(
                        f"<html>kerf={kwargs.get('kerf_mm')}</html>\n", encoding="utf8"
                    )
                    rep = {"overrides": kwargs}
                    (dest / "checks.json").write_text(json.dumps(rep), encoding="utf8")
                    return dest, rep

                stub_wf = SimpleNamespace(
                    starter=lambda name: f'name = "{name}"\nkind = "cabinet"\n',
                    build=Mock(side_effect=stub_cab_build),
                )
                with (
                    patch.object(core, "workflow", return_value=stub_wf),
                    patch("workshop.cutting.build", side_effect=stub_cut_build) as spy_cut,
                ):
                    cab_base = fixtures.copy_built(root / "c0", "cabinet", "case")
                    self.assertEqual(stub_wf.build.call_count, 1)
                    self.assertEqual(spy_cut.call_count, 0)
                    self.assertTrue(any((cab_base / "out").glob("build-*Z/panels.csv")))
                    self.assertFalse(list((cab_base / "out").glob("cutting-*Z")))

                    # Mutate cab_base and confirm base cache stays isolated for layered cutting.
                    (cab_base / "design.toml").write_text("corrupted = true\n", encoding="utf8")
                    next((cab_base / "out").glob("build-*Z/panels.csv")).unlink()

                    cab_a = fixtures.copy_built(
                        root / "c1",
                        "cabinet",
                        "case",
                        cutting_kwargs={"kerf_mm": 3.0},
                    )
                    self.assertEqual(stub_wf.build.call_count, 1)
                    self.assertEqual(spy_cut.call_count, 1)
                    self.assertTrue(any((cab_a / "out").glob("build-*Z/panels.csv")))
                    self.assertTrue(any((cab_a / "out").glob("cutting-*Z/shop.csv")))

                    # Mutate cab_a cutting outputs and confirm cutting cache copy stays pristine.
                    next((cab_a / "out").glob("cutting-*Z/shop.csv")).unlink()
                    next((cab_a / "out").glob("cutting-*Z/cutting.html")).write_text(
                        "corrupted", encoding="utf8"
                    )

                    cab_b = fixtures.copy_built(
                        root / "c2",
                        "cabinet",
                        "case",
                        cutting_kwargs={"kerf_mm": 3.0},
                    )
                    self.assertEqual(stub_wf.build.call_count, 1)
                    self.assertEqual(spy_cut.call_count, 1)
                    self.assertTrue(any((cab_b / "out").glob("build-*Z/panels.csv")))
                    self.assertTrue(any((cab_b / "out").glob("cutting-*Z/shop.csv")))
                    self.assertTrue(any((cab_b / "out").glob("cutting-*Z/cutting.html")))

                    # Different cutting_kwargs hits base cache but misses cutting cache.
                    cab_c = fixtures.copy_built(
                        root / "c3",
                        "cabinet",
                        "case",
                        cutting_kwargs={"kerf_mm": 4.0},
                    )
                    self.assertEqual(stub_wf.build.call_count, 1)
                    self.assertEqual(spy_cut.call_count, 2)
                    self.assertIn(
                        "kerf_mm,4.0",
                        next((cab_c / "out").glob("cutting-*Z/shop.csv")).read_text(
                            encoding="utf8"
                        ),
                    )
                    self.assertIn(
                        "kerf_mm,3.0",
                        next((cab_b / "out").glob("cutting-*Z/shop.csv")).read_text(
                            encoding="utf8"
                        ),
                    )

                # Simulate atomic publish race when ready dir already exists.
                ready = root / "race" / "ready"
                ready.mkdir(parents=True)
                stage = root / "race" / "build-loser"
                stage.mkdir()
                (stage / "dummy.txt").write_text("stale", encoding="utf8")
                fixtures._publish_stage(stage, ready)
                self.assertFalse(stage.exists())
                self.assertTrue(ready.is_dir())

    def test_cached_benchmark_builds_hit_miss_and_restoration(self):
        from workshop.parts import workflow as parts_wf

        with TemporaryDirectory(prefix="fixture bench ") as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            cache_dir.mkdir()
            before_workflow = core.workflow

            f1 = core.new_project("part", "bench-part", base=root / "one", part="standoff", fastener="M4")
            f2 = core.new_project("part", "bench-part", base=root / "two", part="standoff", fastener="M4")

            with (
                patch.dict(os.environ, {"CAD_TEST_FIXTURE_CACHE": str(cache_dir)}),
                patch("workshop.parts.workflow.build", wraps=parts_wf.build) as spy_build,
            ):
                with fixtures.cached_benchmark_builds():
                    wf = core.workflow("part")
                    self.assertEqual(wf.FILES, parts_wf.FILES)

                    dest1, rep1 = wf.build(f1, "generic-pla")
                    self.assertEqual(spy_build.call_count, 1)
                    rec1 = records.read(f1)
                    self.assertEqual(dest1, rec1.directory)
                    self.assertEqual(rep1, rec1.report)

                    # Cache hit with identical design.toml in a fresh folder.
                    dest2, rep2 = wf.build(f2, "generic-pla")
                    self.assertEqual(spy_build.call_count, 1)
                    rec2 = records.read(f2)
                    self.assertEqual(dest2, rec2.directory)
                    self.assertEqual(rep2, rec2.report)

                    # Rebuilding inside f2 generates a distinct valid revision name without failing.
                    dest2b, rep2b = wf.build(f2, "generic-pla")
                    self.assertEqual(spy_build.call_count, 1)
                    self.assertNotEqual(dest2b, dest2)
                    rec2b = records.read(f2)
                    self.assertEqual(dest2b, rec2b.directory)
                    self.assertEqual(rep2b, rec2b.report)

            self.assertIs(core.workflow, before_workflow)

            # Cache miss when design.toml differs (fast stub workflow avoids slow multi-bore builds).
            stub_calls = []

            def stub_bench_build(folder, profile_name):
                stub_calls.append((folder.name, profile_name))
                out = folder / "out"
                out.mkdir(exist_ok=True)
                dest = out / f"build-20260101-00000{len(stub_calls)}-000000Z"
                dest.mkdir()
                rep = {"project": folder.name, "call": len(stub_calls), "profile": profile_name}
                (dest / "checks.json").write_text(json.dumps(rep), encoding="utf8")
                return dest, rep

            stub_wf = SimpleNamespace(FILES=parts_wf.FILES, build=stub_bench_build)
            f3 = root / "three" / "bench-part"
            f3.mkdir(parents=True)
            (f3 / "design.toml").write_text('name = "bench-part"\nvariant = "a"\n', encoding="utf8")
            f4 = root / "four" / "bench-part"
            f4.mkdir(parents=True)
            (f4 / "design.toml").write_text('name = "bench-part"\nvariant = "b"\n', encoding="utf8")

            with (
                patch.dict(os.environ, {"CAD_TEST_FIXTURE_CACHE": str(cache_dir)}),
                patch.object(core, "workflow", new=lambda _kind: stub_wf),
                fixtures.cached_benchmark_builds(),
            ):
                swf = core.workflow("part")
                d3, r3 = swf.build(f3, "generic-pla")
                self.assertEqual(len(stub_calls), 1)
                self.assertEqual(r3["call"], 1)

                d3_hit, r3_hit = swf.build(f3, "generic-pla")
                self.assertEqual(len(stub_calls), 1)
                self.assertNotEqual(d3_hit, d3)
                self.assertEqual(r3_hit, r3)

                d4, r4 = swf.build(f4, "generic-pla")
                self.assertEqual(len(stub_calls), 2)
                self.assertNotEqual(d4, d3)
                self.assertEqual(r4["call"], 2)

            self.assertIs(core.workflow, before_workflow)
