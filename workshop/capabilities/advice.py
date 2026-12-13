"""Conservative scheduling hints. This module cannot change or execute a job."""

from math import ceil

TASKS = ("render", "preview", "build", "simulation", "manufacturing", "inference")


def limitations(facts, caps, history):
    items = [
        "Baku remains restricted to the isolated synthetic lab. Use stock Blender for designs.",
        "Solver discovery and rendering do not validate engineering results or physical fit.",
    ]
    if caps["store"] != "current" or not caps["reference"]:
        items.append(
            "Run cad machine refresh to update inventory and check the CAD reference."
        )
    if not facts["software"]["blender"]["installed"]:
        items.append("Stock Blender was not found.")
    elif not caps["verified"]:
        items.append("No current Cycles control. Recheck with cad hardware-probe.")
    if caps["mode"] == "CPU":
        items.append("CPU mode excludes accelerated recommendations.")
    if caps["probe_incomplete"]:
        items.append(
            "The last saved device check did not finish. Preserve the evidence and repeat the probe."
        )
    if caps["failed"]:
        items.append("Failed Cycles checks for " + ", ".join(caps["failed"]) + ".")
    if caps["vulkan_failed"]:
        items.append("The EEVEE Vulkan preview test failed.")
    if caps["render_failures"]:
        items.append(
            "Recheck failed stock operations for "
            + ", ".join(caps["render_failures"])
            + "."
        )
    if any(r["current"] and not r["ok"] for r in history):
        items.append(
            "Local trials include failures. Review the external evidence before reuse."
        )
    if caps["failed_studies"]:
        items.append(
            "Failed simulation examples include "
            + ", ".join(caps["failed_studies"])
            + "."
        )
    if not facts["software"]["prusaslicer"]["installed"]:
        items.append("PrusaSlicer was not found. Packaging can still run offline.")
    return {"items": items}


def recommend(
    task, facts, caps, live, history, ram_mib, vram_mib, disk_mib, *, study=None
):
    reasons, steps = [], []
    renderer = None
    check = wait = False
    jobs = 1
    software = facts["software"]
    if caps["store"] == "unavailable":
        check = True
        reasons.append("Local measurement and failure history is unreadable.")
        steps.append(
            "Preserve the store and inspect it before relying on prior measurements."
        )
    if task in ("render", "preview"):
        selected = caps["selected"]
        if not software["blender"]["installed"]:
            check = True
            reasons.append("Stock Blender is missing.")
            steps.append("Inspect the optional installer with cad apps render.")
        elif task == "preview" and caps["mode"] == "auto" and caps["vulkan_verified"]:
            renderer = "EEVEE Vulkan"
            reasons.append("The stock EEVEE Vulkan preview passed on this station.")
            steps.append(
                "Use for visual inspection only. The studio command uses Cycles."
            )
        elif selected not in caps["verified"]:
            check = True
            reasons.append(
                "There is no current passing Cycles test for the selected device."
            )
            steps.append(
                "Check cad hardware-info and run cad hardware-probe on synthetic geometry."
            )
        else:
            renderer = selected
            reasons.append(
                "CPU mode is active."
                if caps["mode"] == "CPU"
                else f"Cycles {selected} won the saved preview and edit test."
            )
            if selected in caps["render_failures"]:
                check = True
                reasons.append(
                    "A stock render failed since this device was last checked."
                )
                steps.append(
                    "Preserve the failure and rerun cad hardware-probe before retrying."
                )
            trial = next(
                (
                    r
                    for r in history
                    if r["kind"] == "campaign"
                    and r["current"]
                    and r["backend"] == selected
                ),
                None,
            )
            if trial:
                if not trial["ok"]:
                    check = True
                    reasons.append(
                        "The latest matching paired campaign was incomplete or failed."
                    )
                    steps.append(
                        "Review the failed trials before relying on this backend."
                    )
                else:
                    change = trial["iteration_change_percent"]
                    difference = (
                        f"{abs(change):.2f}% {'less' if change < 0 else 'more'} time than"
                        if change
                        else "the same time as"
                    )
                    reasons.append(
                        f"Across {trial['pairs']} synthetic pairs, editing, saving and rendering "
                        f"with {selected} took {difference} with a four-thread CPU "
                        "(median paired change)."
                    )
                    if change > 0:
                        check = True
                        steps.append(
                            "Compare this workload with CPU before committing to a long run."
                        )
                    peak = trial["peak_vram_mib"]
                    if vram_mib is None and peak:
                        vram_mib = ceil(peak)
                        reasons.append(
                            f"Using the synthetic GPU peak of {vram_mib} MiB as a planning hint. "
                            "Larger scenes may need more."
                        )
    elif task == "inference":
        check = True
        reasons.append(
            "Confirm the intended model, context size and memory budget locally."
        )
        if not software["ollama"]["installed"]:
            reasons.append("No Ollama command was found on PATH.")
        if facts["local_models"]["manifests"]:
            reasons.append(
                "Local model manifests were found. Model availability has not been tested."
            )
        steps.append(
            "Do not start a service or send design context without authorization."
        )
    else:
        if not caps["reference"] or not caps["runtime"]:
            check = True
            reasons.append(
                "The current CAD round trip or runtime still needs verification."
            )
            steps.append(
                "Run cad machine refresh and resolve failures with cad doctor."
            )
        if task == "build":
            reasons.append(
                "Keep the editable master and verify exported dimensions after each build."
            )
            steps.append(
                "Use separate project outputs for concurrent jobs. Serialize writes per project."
            )
        if task == "simulation":
            tested = caps["tested_studies"]
            check = check or not study or study not in tested
            reasons.append(
                "Completed examples include " + ", ".join(tested) + "."
                if tested
                else "No simulation example is recorded for this setup."
            )
            steps.append(
                "Match the solver to the study. Run cad example simulation --study STUDY "
                "with --native when a native solve is needed. Preserve accuracy and tolerances."
            )
        if task == "manufacturing":
            check = True
            reasons.append(
                "Checked packages still require a machine, material and settings review."
            )
            steps.append(
                "For FDM, review cad print-profiles and the actual printer. "
                "Verify physical allowances before any manual equipment operation."
            )

    cpu = live["cpu_percent"]
    available = live["ram_available_mib"]
    if task == "build" and ram_mib and available and cpu is not None:
        cores = facts["cpu"].get("physical_cores") or 1
        jobs = max(1, int(cores * (1 - cpu / 100)))
    if (live["ram_used_percent"] or 0) >= 90 or (cpu or 0) >= 95:
        wait = True
        reasons.append(
            "High system memory or CPU pressure. Resample after other jobs finish."
        )
    gpu = renderer not in (None, "CPU") or vram_mib is not None
    if gpu and (live["gpu_used_percent"] or 0) >= 95:
        wait = True
        reasons.append(
            "The busiest GPU engine was saturated. Check again before starting."
        )
    for label, free, needed in (
        ("RAM", available, ram_mib),
        ("checkout disk", live["disk_free_mib"], disk_mib),
        ("temporary disk", live["temp_free_mib"], disk_mib),
        ("GPU memory", live["gpu_free_mib"], vram_mib),
    ):
        if free is None:
            if needed or label == "RAM" or (label == "GPU memory" and gpu):
                check = True
                jobs = min(jobs, 1)
                reasons.append(f"Available {label} is unknown.")
        elif needed:
            fits = (free * 9 // 10) // needed
            jobs = min(jobs, fits)
            if not fits:
                wait = True
                reasons.append(
                    f"Insufficient {label} with headroom ({free} MiB free, {needed} MiB per job)."
                )
                if (
                    label == "GPU memory"
                    and renderer not in (None, "CPU")
                    and "CPU" in caps["verified"]
                ):
                    steps.append(
                        "For a separate CPU retry, confirm host RAM and explicitly choose "
                        "cad machine configure --renderer CPU. Retain failed GPU evidence."
                    )
        elif free == 0 and (label != "GPU memory" or gpu):
            wait = True
            reasons.append(f"No free {label} reported.")
    if ram_mib is None and not wait:
        steps.append("Supply peak RAM per job to plan concurrency. Start with one job.")
    if wait:
        steps.append(
            "Wait for capacity and resample without weakening validation or changing the master."
        )
    return {
        "task": task,
        "status": "wait" if wait else "check" if check else "ready",
        "renderer": renderer,
        "max_jobs": 0 if wait else jobs,
        "reasons": reasons,
        "next_steps": steps,
    }
