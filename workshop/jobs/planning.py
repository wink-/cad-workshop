"""Use one live machine observation per dispatch wave, never a prior plan."""

import psutil

from .. import capabilities, core, resources
from ..capabilities import advice
from ..parts.catalog import require
from . import queue


def observe():
    data = capabilities._snapshot()
    live = resources.sample(data["inventory"])
    # The projects volume can be separate from both the checkout and scratch.
    try:
        project_free = (
            psutil.disk_usage(str(core.data_root() / "projects")).free // 2**20
        )
    except (OSError, psutil.Error):
        project_free = None
    live["project_free_mib"] = project_free
    return data, live


def decide(spec, data, live):
    caps = data["capabilities"]
    if spec["cpu"]:
        # Per-attempt override. The stored preference and device proofs stay intact.
        caps = dict(caps, mode="CPU", selected="CPU")
    study = None
    if spec["task"] == "simulation":
        study = spec["study"] + ("/native" if spec["native"] else "/core")
    policy = advice.recommend(
        spec["task"],
        data["inventory"],
        caps,
        live,
        data["benchmarks"]["items"],
        *(spec[key] for key in queue.LIMITS),
        study=study,
    )
    if study and study not in caps["tested_studies"]:
        policy["reasons"].append(
            f"No successful {study} example on this configuration."
        )
    if live["project_free_mib"] is None:
        if policy["status"] != "wait":
            policy["status"] = "check"
        policy["reasons"].append("Project storage availability is unknown.")
    elif live["project_free_mib"] * 9 // 10 < (spec["disk_mib"] or 1):
        policy.update(status="wait", max_jobs=0)
        policy["reasons"].append("Insufficient free space on the project volume.")
    return policy


def next_wave(jobs, parallel, observation):
    """Parallelize only independent builds with known per-job RAM and disk demand."""
    require(type(parallel) is int and 1 <= parallel <= 8, "Use 1 to 8 workers.")
    data, live = observation
    batch, deferred, blocked = [], [], []
    used_ram = used_disk = 0
    projects = set()
    for job in jobs:
        spec, _ = queue.decode(job)
        policy = decide(spec, data, live)
        entry = {"id": job["id"], "project": spec["project"], **policy}
        if policy["status"] != "ready":
            blocked.append(entry)
            continue
        ram, disk = spec["ram_mib"], spec["disk_mib"]
        limit = (
            min(parallel, policy["max_jobs"])
            if spec["task"] == "build" and ram and disk
            else 1
        )
        if batch and (
            len(batch) >= limit
            or spec["project"] in projects
            or used_ram + ram > live["ram_available_mib"] * 9 // 10
            or used_disk + disk
            > min(
                live[k] for k in ("disk_free_mib", "temp_free_mib", "project_free_mib")
            )
            * 9
            // 10
        ):
            deferred.append(entry)
            continue
        parallel = limit
        projects.add(spec["project"])
        used_ram += ram or 0
        used_disk += disk or 0
        batch.append(entry)
    return {"start": batch, "deferred": deferred, "blocked": blocked}
