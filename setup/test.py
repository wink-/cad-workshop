"""Zero-dependency parallel unittest runner with persistent worker pool and LPT scheduling."""

import argparse
import ast
import concurrent.futures
import fnmatch
import io
import multiprocessing
import os
import re
import sys
import time
import traceback
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Slowest modules launch first (Longest Processing Time first) to minimize tail latency.
HEAVY_MODULES = (
    "test_buildings",
    "test_catalog_project",
    "test_intent",
    "test_review",
    "test_miniature",
    "test_app",
    "test_wood",
    "test_studio",
    "test_plans",
    "test_architecture_drawings",
    "test_project_transfer",
    "test_custom",
    "test_parts",
    "test_simulation",
    "test_benchmark",
    "test_mfg_core",
    "test_mfg_multimaterial",
    "test_fleet",
    "test_mfg_drawing",
    "test_wood_instructions",
    "test_app_agent_integration",
    "test_assembly_edits",
    "test_layout",
    "test_architecture_access",
    "test_architecture",
    "test_jobs",
    "test_mfg_sheetmetal",
    "test_capture",
    "test_cabinet",
    "test_job_operations",
    "test_ai",
    "test_mfg_fdm",
    "test_cutting",
    "test_vet",
    "test_bim",
)
HEAVY_FIRST = {
    name: weight for weight, name in enumerate(reversed(HEAVY_MODULES), start=1)
}
VALID_MODULE_NAME = re.compile(r"[_a-z]\w*\.py$", re.IGNORECASE)
_TESTCASE_BASES = ("TestCase", "IsolatedAsyncioTestCase")


def default_jobs():
    return min(os.cpu_count() or 1, 4)


def _ensure_paths(root_str, start_dir_str):
    if start_dir_str and start_dir_str not in sys.path:
        sys.path.insert(0, start_dir_str)
    if root_str and root_str not in sys.path:
        sys.path.insert(0, root_str)


def _init_worker(root_str, start_dir_str, cache_dir=None):
    _ensure_paths(root_str, start_dir_str)
    if cache_dir:
        os.environ["CAD_TEST_FIXTURE_CACHE"] = cache_dir


def _convert_pattern(pattern):
    return pattern if "*" in pattern else f"*{pattern}*"


def _resolve_start_dir(start_dir):
    candidate = Path(start_dir)
    if candidate.exists():
        return str(candidate.resolve())
    rooted = ROOT / start_dir
    if rooted.exists():
        return str(rooted.resolve())
    return start_dir


def _iter_cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_cases(item)
        else:
            yield item


def _is_failed_test(case):
    cls = type(case)
    return cls.__module__ == "unittest.loader" and cls.__name__ == "_FailedTest"


def _unit_weight(target, weights=HEAVY_FIRST):
    if target in weights:
        return weights[target]
    for part in target.split("."):
        if part in weights:
            return weights[part]
    return 0


def order_units(units, weights=HEAVY_FIRST):
    return sorted(units, key=lambda unit: _unit_weight(unit, weights), reverse=True)


def _load_fallback_units(mod_name, name_patterns, add_unit):
    loader = unittest.TestLoader()
    if name_patterns:
        loader.testNamePatterns = list(name_patterns)
    try:
        sub = loader.loadTestsFromName(mod_name)
    except Exception:
        add_unit(mod_name)
        return
    for case in _iter_cases(sub):
        if _is_failed_test(case):
            add_unit(case._testMethodName or mod_name)
            continue
        cls = type(case)
        mod = sys.modules.get(cls.__module__)
        if mod is not None and (
            hasattr(mod, "setUpModule") or hasattr(mod, "tearDownModule")
        ):
            add_unit(cls.__module__)
        else:
            add_unit(f"{cls.__module__}.{cls.__qualname__}")


def _matches_patterns(mod_name, cls_name, methods, name_patterns):
    if not name_patterns:
        return True
    return any(
        fnmatch.fnmatchcase(f"{mod_name}.{cls_name}.{method}", pat)
        for method in methods
        for pat in name_patterns
    )


def _inspect_ast_file(file_path, mod_name, name_patterns, add_unit):
    """Inspect a test file via AST without importing it. Return False to stop package recursion."""
    try:
        source = Path(file_path).read_bytes()
        tree = ast.parse(source, filename=file_path)
    except (OSError, SyntaxError, ValueError):
        _load_fallback_units(mod_name, name_patterns, add_unit)
        return False

    top_names = set()
    unittest_mods = {"unittest"}
    case_mods = set()
    testcase_names = set(_TESTCASE_BASES)
    classes = {}

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_names.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    top_names.add(target.id)
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.value is not None
        ):
            top_names.add(stmt.target.id)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                top_names.add(local)
                if alias.name == "unittest":
                    unittest_mods.add(alias.asname or "unittest")
                elif alias.name in ("unittest.case", "unittest.async_case") and alias.asname:
                    case_mods.add(alias.asname)
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                local = alias.asname or alias.name
                top_names.add(local)
                if stmt.module == "unittest":
                    if alias.name in _TESTCASE_BASES:
                        testcase_names.add(local)
                    elif alias.name in ("case", "async_case"):
                        case_mods.add(local)
                elif stmt.module in ("unittest.case", "unittest.async_case"):
                    if alias.name in _TESTCASE_BASES:
                        testcase_names.add(local)
        elif isinstance(stmt, ast.ClassDef):
            classes[stmt.name] = stmt

    if "load_tests" in top_names:
        _load_fallback_units(mod_name, name_patterns, add_unit)
        return False

    def is_direct_testcase(base):
        if isinstance(base, ast.Name):
            return base.id in testcase_names
        if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
            return (
                base.value.id in unittest_mods or base.value.id in case_mods
            ) and base.attr in _TESTCASE_BASES
        if (
            isinstance(base, ast.Attribute)
            and isinstance(base.value, ast.Attribute)
            and isinstance(base.value.value, ast.Name)
        ):
            return (
                base.value.value.id in unittest_mods
                and base.value.attr in ("case", "async_case")
                and base.attr in _TESTCASE_BASES
            )
        return False

    tc_cache = {}

    def is_testcase(name, visiting=()):
        if name in tc_cache:
            return tc_cache[name]
        if name in visiting or name not in classes:
            return False
        node = classes[name]
        result = any(
            is_direct_testcase(base)
            or (isinstance(base, ast.Name) and is_testcase(base.id, visiting + (name,)))
            for base in node.bases
        )
        tc_cache[name] = result
        return result

    methods_cache = {}

    def all_test_methods(name, visiting=()):
        if name in methods_cache:
            return methods_cache[name]
        if name in visiting or name not in classes:
            return set()
        node = classes[name]
        methods = {
            stmt.name
            for stmt in node.body
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
            and stmt.name.startswith("test")
        }
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id in classes:
                methods |= all_test_methods(base.id, visiting + (name,))
        methods_cache[name] = methods
        return methods

    if "setUpModule" in top_names or "tearDownModule" in top_names:
        test_classes = [
            (cls_name, all_test_methods(cls_name))
            for cls_name in sorted(classes)
            if is_testcase(cls_name)
        ]
        if not name_patterns or not test_classes or any(
            _matches_patterns(mod_name, cls_name, methods, name_patterns)
            for cls_name, methods in test_classes
        ):
            add_unit(mod_name)
        return True

    for cls_name in sorted(classes):
        if not is_testcase(cls_name):
            continue
        methods = all_test_methods(cls_name)
        if not methods:
            continue
        if _matches_patterns(mod_name, cls_name, methods, name_patterns):
            add_unit(f"{mod_name}.{cls_name}")
    return True


def _walk_ast_dir(root_dir, current_dir, pattern, name_patterns, add_unit):
    if not os.path.isdir(current_dir):
        raise ImportError(f"Start directory is not importable: {current_dir!r}")
    for entry in sorted(os.listdir(current_dir)):
        full_path = os.path.join(current_dir, entry)
        if os.path.isfile(full_path):
            if not VALID_MODULE_NAME.match(entry) or not fnmatch.fnmatch(entry, pattern):
                continue
            rel = os.path.splitext(os.path.relpath(full_path, root_dir))[0]
            mod_name = rel.replace(os.path.sep, ".")
            _inspect_ast_file(full_path, mod_name, name_patterns, add_unit)
        elif os.path.isdir(full_path):
            init_path = os.path.join(full_path, "__init__.py")
            if not os.path.isfile(init_path):
                continue
            rel = os.path.relpath(full_path, root_dir)
            pkg_name = rel.replace(os.path.sep, ".")
            if _inspect_ast_file(init_path, pkg_name, name_patterns, add_unit):
                _walk_ast_dir(root_dir, full_path, pattern, name_patterns, add_unit)


def discover_units(
    targets=(),
    start_dir="tests",
    pattern="test*.py",
    name_patterns=None,
    weights=HEAVY_FIRST,
):
    start_dir_str = _resolve_start_dir(start_dir)
    _ensure_paths(str(ROOT), start_dir_str)

    units = []
    seen = set()

    def add_unit(unit):
        if unit not in seen:
            seen.add(unit)
            units.append(unit)

    if targets:
        loader = unittest.TestLoader()
        if name_patterns:
            loader.testNamePatterns = list(name_patterns)
        for target in targets:
            sub = loader.loadTestsFromName(target)
            for case in _iter_cases(sub):
                if _is_failed_test(case):
                    add_unit(target)
                    continue
                cls = type(case)
                method_id = f"{cls.__module__}.{cls.__qualname__}.{case._testMethodName}"
                mod = sys.modules.get(cls.__module__)
                if target == method_id:
                    add_unit(target)
                elif mod is not None and (
                    hasattr(mod, "setUpModule") or hasattr(mod, "tearDownModule")
                ):
                    add_unit(cls.__module__)
                else:
                    add_unit(f"{cls.__module__}.{cls.__qualname__}")
    else:
        _walk_ast_dir(
            start_dir_str, start_dir_str, pattern, name_patterns, add_unit
        )

    return order_units(units, weights=weights)


def _format_details(result):
    sep = "=" * 70
    line = "-" * 70
    parts = []
    for label, rows in (("ERROR", result.errors), ("FAIL", result.failures)):
        for test, trace in rows:
            parts.append(f"{sep}\n{label}: {test.id()}\n{line}\n{trace.rstrip()}\n")
    for test in result.unexpectedSuccesses:
        parts.append(f"{sep}\nUNEXPECTED SUCCESS: {test.id()}\n{line}\n")
    return "\n".join(parts)


def _run_unit(
    target,
    root_str,
    start_dir_str,
    verbosity=1,
    name_patterns=None,
    failfast=False,
):
    _ensure_paths(root_str, start_dir_str)
    loader = unittest.TestLoader()
    if name_patterns:
        loader.testNamePatterns = list(name_patterns)
    try:
        suite = loader.loadTestsFromName(target)
    except Exception:
        return {
            "target": target,
            "tests_run": 0,
            "failures": 0,
            "errors": 1,
            "skipped": 0,
            "expected_failures": 0,
            "unexpected_successes": 0,
            "elapsed": 0.0,
            "details": (
                f"{'=' * 70}\nERROR: {target}\n{'-' * 70}\n"
                f"{traceback.format_exc().rstrip()}\n"
            ),
            "output": "",
            "ok": False,
        }
    buf = io.StringIO()
    runner = unittest.TextTestRunner(
        stream=buf,
        verbosity=verbosity,
        failfast=failfast,
    )
    started = time.perf_counter()
    result = runner.run(suite)
    elapsed = time.perf_counter() - started
    return {
        "target": target,
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "elapsed": elapsed,
        "details": _format_details(result),
        "output": buf.getvalue(),
        "ok": result.wasSuccessful(),
    }


def _status_tag(res):
    if not res["ok"]:
        if res["errors"]:
            return "ERROR"
        if res["failures"]:
            return "FAIL"
        return "UNEXPECTED"
    if res["tests_run"] == 0 and res["skipped"] > 0:
        return "skip"
    if res["tests_run"] > 0 and res["skipped"] == res["tests_run"]:
        return "skip"
    return "ok"


def _pre_summary_lines(output):
    if not output:
        return []
    for marker in ("\n" + "=" * 70, "\n" + "-" * 70):
        idx = output.find(marker)
        if idx != -1:
            output = output[:idx]
    return [line for line in output.splitlines() if line.strip()]


def _print_unit_progress(res, idx, total, verbosity):
    tag = _status_tag(res)
    count = res["tests_run"]
    noun = "test" if count == 1 else "tests"
    extra = f", {res['skipped']} skipped" if res["skipped"] else ""
    print(
        f"[{idx}/{total}] {tag:<5} {res['target']} ({count} {noun}{extra}, {res['elapsed']:.2f}s)",
        flush=True,
    )
    if verbosity >= 2:
        for line in _pre_summary_lines(res["output"]):
            print(f"  {line}", flush=True)


def _preprocess_argv(argv):
    args = list(argv)
    out = []
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--timings":
            if i + 1 < len(args) and args[i + 1].lstrip("+-").isdigit():
                out.append(token)
            else:
                out.append("--timings=15")
        else:
            out.append(token)
        i += 1
    return out


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run CAD Workshop unittest suite in parallel across persistent workers."
    )
    parser.add_argument(
        "targets",
        nargs="*",
        help="Optional dotted module, class, or test targets (default: discover under -s)",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=default_jobs(),
        help="Maximum parallel worker processes (default: min(cpu_count, 4))",
    )
    parser.add_argument(
        "-s",
        "--start-directory",
        default="tests",
        help="Directory to start discovery (default: tests)",
    )
    parser.add_argument(
        "-p",
        "--pattern",
        default="test*.py",
        help="Pattern to match test files (default: test*.py)",
    )
    parser.add_argument(
        "-k",
        action="append",
        dest="patterns",
        metavar="PATTERN",
        help="Only run test methods and classes matching the pattern or substring",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Verbose output",
    )
    parser.add_argument(
        "-f",
        "--failfast",
        action="store_true",
        help="Stop scheduling remaining units on the first failure or error",
    )
    parser.add_argument(
        "--timings",
        nargs="?",
        const=15,
        type=int,
        metavar="N",
        help="Print the N slowest test units (default 15 when flag given without value)",
    )
    raw = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(_preprocess_argv(raw))
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.timings is not None and args.timings < 0:
        parser.error("--timings must be non-negative")
    return args


def _is_empty_filtered(res, name_patterns):
    return bool(
        name_patterns
        and res["ok"]
        and res["tests_run"] == 0
        and res["skipped"] == 0
    )


def run(args):
    started = time.perf_counter()
    start_dir_str = _resolve_start_dir(args.start_directory)
    root_str = str(ROOT)
    verbosity = 1 + (1 if args.verbose else 0)
    name_patterns = (
        [_convert_pattern(pat) for pat in args.patterns] if args.patterns else None
    )

    units = discover_units(
        targets=args.targets,
        start_dir=start_dir_str,
        pattern=args.pattern,
        name_patterns=name_patterns,
    )
    total_units = len(units)
    results = []

    had_cache_env = "CAD_TEST_FIXTURE_CACHE" in os.environ
    prev_cache_env = os.environ.get("CAD_TEST_FIXTURE_CACHE")
    owned_cache = None
    if prev_cache_env:
        cache_dir = prev_cache_env
    else:
        owned_cache = TemporaryDirectory(prefix="cad-test-cache-")
        cache_dir = owned_cache.name
        os.environ["CAD_TEST_FIXTURE_CACHE"] = cache_dir

    try:
        if total_units > 0:
            pool_size = min(args.jobs, total_units)
            if pool_size == 1:
                for idx, target in enumerate(units, start=1):
                    res = _run_unit(
                        target,
                        root_str,
                        start_dir_str,
                        verbosity,
                        name_patterns,
                        args.failfast,
                    )
                    results.append(res)
                    if not _is_empty_filtered(res, name_patterns):
                        _print_unit_progress(res, idx, total_units, verbosity)
                    if args.failfast and not res["ok"]:
                        break
            else:
                mp_context = multiprocessing.get_context("spawn")
                with concurrent.futures.ProcessPoolExecutor(
                    max_workers=pool_size,
                    mp_context=mp_context,
                    initializer=_init_worker,
                    initargs=(root_str, start_dir_str, cache_dir),
                ) as executor:
                    pending = set()
                    future_to_target = {}
                    unit_iter = iter(units)
                    aborted = False

                    def submit_next():
                        if aborted:
                            return False
                        try:
                            target = next(unit_iter)
                        except StopIteration:
                            return False
                        fut = executor.submit(
                            _run_unit,
                            target,
                            root_str,
                            start_dir_str,
                            verbosity,
                            name_patterns,
                            args.failfast,
                        )
                        pending.add(fut)
                        future_to_target[fut] = target
                        return True

                    for _ in range(pool_size):
                        if not submit_next():
                            break

                    while pending:
                        done, pending = concurrent.futures.wait(
                            pending, return_when=concurrent.futures.FIRST_COMPLETED
                        )
                        for fut in done:
                            target = future_to_target[fut]
                            try:
                                res = fut.result()
                            except Exception:
                                res = {
                                    "target": target,
                                    "tests_run": 0,
                                    "failures": 0,
                                    "errors": 1,
                                    "skipped": 0,
                                    "expected_failures": 0,
                                    "unexpected_successes": 0,
                                    "elapsed": 0.0,
                                    "details": (
                                        f"{'=' * 70}\nERROR: {target}\n{'-' * 70}\n"
                                        f"{traceback.format_exc().rstrip()}\n"
                                    ),
                                    "output": "",
                                    "ok": False,
                                }
                            results.append(res)
                            if not _is_empty_filtered(res, name_patterns):
                                _print_unit_progress(
                                    res, len(results), total_units, verbosity
                                )
                            if args.failfast and not res["ok"]:
                                aborted = True
                                for other in list(pending):
                                    other.cancel()
                        if not aborted:
                            while len(pending) < pool_size and submit_next():
                                pass
    finally:
        if had_cache_env:
            os.environ["CAD_TEST_FIXTURE_CACHE"] = prev_cache_env
        else:
            os.environ.pop("CAD_TEST_FIXTURE_CACHE", None)
        if owned_cache is not None:
            owned_cache.cleanup()

    wall_elapsed = time.perf_counter() - started

    detail_blocks = [r["details"] for r in results if r["details"]]
    if detail_blocks:
        print()
        for block in detail_blocks:
            print(block)

    if args.timings and results:
        timed = [r for r in results if not _is_empty_filtered(r, name_patterns)]
        slowest = sorted(timed, key=lambda r: r["elapsed"], reverse=True)[
            : args.timings
        ]
        if slowest:
            print(f"\nSlowest {len(slowest)} test units:")
            for row in slowest:
                print(
                    f"  {row['elapsed']:6.3f}s  {row['target']} ({row['tests_run']} tests)"
                )

    total_tests = sum(r["tests_run"] for r in results)
    total_failures = sum(r["failures"] for r in results)
    total_errors = sum(r["errors"] for r in results)
    total_skipped = sum(r["skipped"] for r in results)
    total_expected = sum(r["expected_failures"] for r in results)
    total_unexpected = sum(r["unexpected_successes"] for r in results)
    all_ok = all(r["ok"] for r in results)

    print("-" * 70)
    noun = "test" if total_tests == 1 else "tests"
    print(f"Ran {total_tests} {noun} in {wall_elapsed:.3f}s\n")

    if not all_ok:
        infos = []
        if total_failures:
            infos.append(f"failures={total_failures}")
        if total_errors:
            infos.append(f"errors={total_errors}")
        if total_unexpected:
            infos.append(f"unexpected successes={total_unexpected}")
        if total_skipped:
            infos.append(f"skipped={total_skipped}")
        if total_expected:
            infos.append(f"expected failures={total_expected}")
        suffix = f" ({', '.join(infos)})" if infos else ""
        print(f"FAILED{suffix}")
        return 1

    if total_tests == 0 and total_skipped == 0:
        print("NO TESTS RAN")
        return 1

    infos = []
    if total_skipped:
        infos.append(f"skipped={total_skipped}")
    if total_expected:
        infos.append(f"expected failures={total_expected}")
    suffix = f" ({', '.join(infos)})" if infos else ""
    print(f"OK{suffix}")
    return 0


def main(argv=None):
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
