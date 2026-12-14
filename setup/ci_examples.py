"""Run the CI example and BIM verification commands across threads safely."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Step:
    name: str
    args: tuple[str, ...]
    weight: int
    group: str | None = None


@dataclass(frozen=True)
class StepResult:
    name: str
    args: tuple[str, ...]
    returncode: int
    elapsed: float
    stdout: str
    stderr: str


# Estimated relative runtime weights for longest-first scheduling.
# The three `example simulation*` commands share `.cad/capabilities.sqlite3` writes
# via `capabilities.remember_studies` and the `out/simulation-*` prefix, so they run
# sequentially within the `"simulation"` group while independent commands run concurrently.
CONCURRENT_STEPS: tuple[Step, ...] = (
    Step("bim-check", ("bim-check", "--json"), 100),
    Step("example wood", ("example", "wood"), 95),
    Step("example workshop", ("example", "workshop"), 90),
    Step("example architecture", ("example", "architecture"), 80),
    Step(
        "example simulation (optimization --native)",
        ("example", "simulation", "--study", "optimization", "--native", "--json"),
        65,
        group="simulation",
    ),
    Step(
        "example simulation (structural --native)",
        ("example", "simulation", "--study", "structural", "--native", "--json"),
        55,
        group="simulation",
    ),
    Step(
        "example simulation",
        ("example", "simulation", "--json"),
        45,
        group="simulation",
    ),
    Step("example capture", ("example", "capture"), 50),
    Step("example manufacturing", ("example", "manufacturing", "--json"), 40),
    Step("example catalog", ("example", "catalog", "--json"), 30),
)

FLEET_STEP = Step("fleet check", ("fleet", "check", "--json"), 20)


def default_jobs() -> int:
    return min(os.cpu_count() or 1, 4)


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected positive integer, got {value!r}") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError(f"Expected >= 1, got {parsed}")
    return parsed


def build_plan(
    *, skip_bim: bool = False, skip_fleet: bool = False
) -> tuple[list[list[Step]], Step | None]:
    """Build longest-first execution lanes, grouping conflicting steps sequentially."""
    selected = [
        step
        for step in CONCURRENT_STEPS
        if not (skip_bim and step.args == ("bim-check", "--json"))
    ]
    groups: dict[str, list[Step]] = {}
    lanes: list[tuple[int, list[Step]]] = []
    for step in selected:
        if step.group is None:
            lanes.append((step.weight, [step]))
        else:
            groups.setdefault(step.group, []).append(step)
    for steps in groups.values():
        ordered = sorted(steps, key=lambda item: item.weight, reverse=True)
        total_weight = sum(item.weight for item in ordered)
        lanes.append((total_weight, ordered))
    lanes.sort(key=lambda item: item[0], reverse=True)
    return [lane for _, lane in lanes], (None if skip_fleet else FLEET_STEP)


def run_step(step: Step, root: Path, print_lock: threading.Lock) -> StepResult:
    cmd = [sys.executable, "-Es", "-m", "workshop", *step.args]
    start = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=root,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    elapsed = time.monotonic() - start
    status = "ok" if proc.returncode == 0 else "fail"
    with print_lock:
        print(f"[{status}] {step.name} ({elapsed:.2f}s)", flush=True)
    return StepResult(
        name=step.name,
        args=step.args,
        returncode=proc.returncode,
        elapsed=elapsed,
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
    )


def _run_lane(steps: list[Step], root: Path, print_lock: threading.Lock) -> list[StepResult]:
    return [run_step(step, root, print_lock) for step in steps]


def run_all(
    *,
    jobs: int | None = None,
    skip_bim: bool = False,
    skip_fleet: bool = False,
    root: Path = ROOT,
) -> int:
    workers = jobs if jobs is not None else default_jobs()
    lanes, final_step = build_plan(skip_bim=skip_bim, skip_fleet=skip_fleet)
    print_lock = threading.Lock()
    wall_start = time.monotonic()
    results: list[StepResult] = []
    if lanes:
        max_workers = min(workers, len(lanes))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_run_lane, lane, root, print_lock) for lane in lanes]
            for future in futures:
                results.extend(future.result())
    if final_step is not None:
        results.append(run_step(final_step, root, print_lock))
    wall_elapsed = time.monotonic() - wall_start

    failures = [res for res in results if res.returncode != 0]
    for res in failures:
        print(
            f"\n=== FAILED: {res.name} (exit {res.returncode}, {res.elapsed:.2f}s) ===",
            flush=True,
        )
        if res.stdout:
            print("--- stdout ---", flush=True)
            print(res.stdout.rstrip(), flush=True)
        if res.stderr:
            print("--- stderr ---", flush=True)
            print(res.stderr.rstrip(), flush=True)

    passed = len(results) - len(failures)
    print(
        f"{passed}/{len(results)} CI example checks passed in {wall_elapsed:.2f}s.",
        flush=True,
    )
    return 0 if not failures else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run CAD Workshop CI example and BIM checks concurrently."
    )
    parser.add_argument(
        "--skip-bim",
        action="store_true",
        help="skip bim-check --json",
    )
    parser.add_argument(
        "--skip-fleet",
        action="store_true",
        help="skip final fleet check --json",
    )
    parser.add_argument(
        "--jobs",
        "-j",
        type=positive_int,
        default=default_jobs(),
        help="maximum parallel worker threads (default: min(cpu_count, 4))",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return run_all(jobs=args.jobs, skip_bim=args.skip_bim, skip_fleet=args.skip_fleet)


if __name__ == "__main__":
    sys.exit(main())
