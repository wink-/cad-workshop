"""Windows Cycles lab. Only fixed public meshes and locally pinned runtimes."""

import json
import platform
import re
import sys
from statistics import median

import cv2

from .. import intent
from ..parts.catalog import require
from ..review.records import file_sha, regular, sha
from . import authoring, campaign, devices, fixtures, handoff, hardware, inventory, motion, score, stock
from . import native_worker as worker

PROTOCOL = "native-baku-hip-1"
MODES = ("stock", "hip", "hiprt")


def plan(scene, backend, repeats, animation, compare_denoise):
    require(scene in (*fixtures.CASES, "all") and backend in ("hip", "hiprt", "compare")
            and type(repeats) is int and 1 <= repeats <= 5
            and type(animation) is bool and type(compare_denoise) is bool
            and (not animation or scene == "workbench")
            and (not compare_denoise or (backend == "compare" and not animation)),
            "Choose a public scene. Motion requires workbench. Denoising comparisons require compare stills.")
    modes = MODES if backend == "compare" else (backend,)
    jobs = {}
    for i, name in enumerate(fixtures.CASES if scene == "all" else (scene,)):
        jobs[name] = []
        for j in range(repeats):
            shift = (i + j) % len(modes)
            for mode in modes[shift:] + modes[:shift]:
                flags = (False, True) if (i + j + MODES.index(mode)) % 2 else (True, False)
                for enabled in (flags if compare_denoise else (True,)):
                    key = f"{j + 1}-{mode}" + ("" if enabled else "-raw")
                    jobs[name].append((key, mode, enabled))
    return jobs


def summary(report):
    """Medians of matched trials. Keep raw and denoised timings separate."""
    cases = {}
    for name, case in report["cases"].items():
        runs = case["runs"]
        cases[name] = groups = {}
        for mode in dict.fromkeys(k.split("-", 1)[1] for k in runs):
            keys = [k for k in runs if k.split("-", 1)[1] == mode]
            times = [runs[k]["seconds"] for k in keys]
            result = groups[mode] = dict(
                trials=len(keys), frames_per_trial=runs[keys[0]]["frames"],
                median_s=median(times), min_s=min(times), max_s=max(times),
                median_gpu_pct=median(runs[k]["mean_gpu_pct"] for k in keys),
                peak_vram_mib=max(runs[k]["peak_vram_mib"] for k in keys),
            )
            for comparison in ("stock", "repeat", "denoised"):
                pairs = [case["quality"][k][comparison] for k in keys
                         if comparison in case["quality"][k]]
                if pairs:
                    result[comparison] = dict(min_ssim=min(p["min_ssim"] for p in pairs),
                                              max_mae=max(p["max_mae"] for p in pairs))
            if "stock" in result:
                suffix = "-raw" if mode.endswith("-raw") else ""
                controls = [runs[k.split("-", 1)[0] + "-stock" + suffix]["seconds"] for k in keys]
                result["paired_change_pct"] = round(
                    median(100 * (t / s - 1) for t, s in zip(times, controls, strict=True)), 2)
            if keys[0] + "-raw" in runs:
                result["paired_denoise_cost_s"] = round(median(
                    runs[k]["seconds"] - runs[k + "-raw"]["seconds"] for k in keys), 4)
    return dict(status=report["status"], baku=report["baku"], engine=report["engine"],
                stock=report["stock"], options=report["options"], summary=cases)


def check_model(folder, name, hashes, animation):
    live, target = score.load_fixture(folder, name, hashes["live.json"], hashes["source.blend"])
    scene = json.loads(score.load(folder, "scene.json", hashes["scene.json"]))
    require(scene["camera"] == "Hero" and score.geometry(target, scene)["ok"]
            and all("transform" in ob for ob in scene["objects"].values()),
            "Baku scene readback changed.")
    details = intent.decode(score.load(folder, "readback.json", hashes["readback.json"]))
    handoff.validate_readback(details, target, animation=animation)
    spec = intent.decode(score.load(folder, "plan.json", hashes["plan.json"]))
    require(details["plan_sha256"] == hashes["plan.json"] and spec == authoring.plan(live, animation)
            and details["materials"] == len(spec["materials"]), "Wrong studio plan.")
    return target, details


def dispatch_proof(out, receipt, digest, rt):
    """Bind the trace to one specific worker. HIP device names alone are ambiguous."""
    pid = receipt["pid"]
    logs = list(out.parent.glob("*.renderer-*.log"))
    require(type(pid) is int and pid > 0 and len(logs) == 1
            and logs[0].name.endswith(f".renderer-{pid}.log")
            and file_sha(regular(logs[0])) == digest, "Missing or mixed Baku renderer logs.")
    trace = score.load(out, "renderer.log", digest)
    require(not re.search(rb"fall(?:ing)?[ -]?back|fell back|switching to CPU|out of memory", trace, re.I),
            "Fallback or memory error in Baku renderer log.")
    require(bool(worker.TRACE.search(trace)) == rt, "Incorrect HIP RT dispatch evidence.")


def run(kit, output, scene, backend, repeats=1, animation=False, compare_denoise=False):
    options = dict(scene=scene, backend=backend, repeats=repeats, animation=animation,
                   compare_denoise=compare_denoise)
    jobs = plan(**options)
    require(platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64"),
            "The portable Baku fork requires Windows x64.")
    require(hardware.settings().get("mode") != "CPU", "Station preferences require CPU.")
    for name in jobs:
        require(sha(fixtures.source(name)) == authoring.PINS[name], "Public fixture changed.")
    encoder = motion.encoder() if animation else None
    blender = devices.executable()
    root = devices.output(output)
    manifest = dict(protocol=PROTOCOL, archive=worker.ARCHIVE, options=options, cases={},
                    blender=devices.binary_digest(blender), drivers=handoff.drivers())

    def unchanged():
        require(hardware.settings().get("mode") != "CPU" and devices.executable() == blender
                and devices.binary_digest(blender) == manifest["blender"]
                and hardware.fingerprint(inventory.discover(), blender) == control["fingerprint"]
                and handoff.drivers() == manifest["drivers"],
                "Stock Blender, station policy, device or lab drivers changed.")

    with worker.portable(kit) as exe:
        print("Checking stock CPU and HIP", file=sys.stderr, flush=True)
        hardware.probe(root / "control", False)
        manifest["probe"] = file_sha(regular(root / "control/probe.json"))
        control = score.check_control_probe(root, manifest["probe"])
        for name, runs in jobs.items():
            unchanged()
            print("Authoring", name, file=sys.stderr, flush=True)
            case = root / name
            case.mkdir()
            folder = case / "model"
            live = fixtures.generate(name, folder, source_sha256=authoring.PINS[name])
            worker.author(exe, folder, live, animation)
            details = handoff.readback(blender, folder, animation=animation)
            campaign.write(folder / "readback.json", details)
            hashes = stock.digests(folder)
            target, _ = check_model(folder, name, hashes, animation)
            digest = hashes["source.blend"]
            record = dict(example=authoring.PINS[name], model=hashes, runs={})
            for key, mode, denoise in runs:
                unchanged()
                print(name, key, file=sys.stderr, flush=True)
                dest = case / key
                dest.mkdir()
                out = dest / "hip"
                if mode == "stock":
                    state = stock.trial(blender, folder, out, "HIP", denoise=denoise,
                                        frames=motion.FRAMES if animation else ())
                    require(state["exit"] == 0 and state["source_sha256"] == digest,
                            "Stock Blender trial failed or used a different scene.")
                else:
                    worker.render(exe, folder, dest, digest, mode == "hiprt", animation, denoise)
                info = dict(files=stock.digests(out))
                check_run(out, info["files"], mode, denoise, animation, digest, target, details)
                if animation:
                    info["video"] = motion.encode(dest, encoder)
                campaign.write(dest / "trial.json", info)
                record["runs"][key] = file_sha(dest / "trial.json")
            manifest["cases"][name] = record
            unchanged()
    campaign.write(root / "native.json", manifest)
    report = assess(root)
    campaign.write(root / "results.json", report)
    campaign.write(root / "summary.json", summary(report))
    return report


def check_run(out, files, mode, denoise, animation, digest, target, details):
    views = motion.VIEWS if animation else stock.VIEWS
    receipt = intent.decode(score.load(out, "receipt.json", files["receipt.json"]))
    if mode == "stock":
        if animation:
            state = intent.decode(score.load(out, "process.json", files["process.json"]))
            require(state["exit"] == 0 and state["source_sha256"] == digest, "Wrong stock input.")
            motion.proof(receipt, score.load(out, "cycles.log", files["cycles.log"], motion.LIMIT).decode())
        else:
            checks, _ = stock.evaluate(out, target, "HIP", digest, files, system="Windows",
                                       size=handoff.SIZE, samples=handoff.SAMPLES)
            require(checks["ok"], "Stock HIP checks failed.")
        require(receipt["version"] == details["version"]
                and all(receipt[v]["denoise"] is denoise for v in views),
                "Stock version or denoising changed.")
    else:
        rt = mode == "hiprt"
        dispatch_proof(out, receipt, files["renderer.log"], rt)
        require(receipt["version"] == "5.3.0" and receipt["source_sha256"] == digest
                and receipt["rt"] is rt
                and receipt["settings"] == worker.expected_settings(animation, denoise),
                "Wrong Baku input, configuration or HIP RT dispatch.")
        rows = score.load(out, "frames.jsonl", files["frames.jsonl"]).splitlines()
        require(len(rows) == len(views), "Incomplete Baku sequence.")
        for number, (view, raw) in enumerate(zip(views, rows, strict=True), 1):
            row = intent.decode(raw)
            require(row["view"] == view and row["pid"] == receipt["pid"] > 0, "Mixed Baku workers.")
            worker.check_frame(row["frame"], view, number, animation)
    samples = receipt["telemetry"]
    require(stock.telemetry_ok(samples, views=views), "Missing process GPU evidence.")
    counters = [samples[v + "_render"] for v in views]
    times = [receipt["ms"][v + "_render"] for v in views]
    require(all(score.finite(x) and x > 0 for x in (*times, receipt["ms"]["startup"], receipt["ms"]["open"]))
            and all(score.finite(c["mean_busy"]) and 0 < c["mean_busy"] <= c["busy_pct"] + 0.0001
                    and type(c["busy_samples"]) is int and 0 < c["busy_samples"] <= c["samples"]
                    for c in counters),
            "Incomplete GPU counters or invalid timings.")
    busy = sum(c["mean_busy"] * c["busy_samples"] for c in counters)
    return dict(frames=len(times), seconds=round(sum(times) / 1000, 4),
                first_ms=round(times[0], 3), warm_ms=round(median(times[1:]), 3),
                startup_ms=round(receipt["ms"]["startup"], 3), open_ms=round(receipt["ms"]["open"], 3),
                mean_gpu_pct=round(busy / sum(c["busy_samples"] for c in counters), 3),
                peak_vram_mib=round(max(c["used_mib"] for c in counters), 2))


def compare(case, trials, animation):
    """Stream by view so full motion replay never holds a sequence in memory."""
    views = motion.VIEWS if animation else stock.VIEWS
    size = motion.SIZE if animation else handoff.SIZE
    comparisons = {}

    def frame(key, view):
        name = view + ".png"
        return score.image(score.load(case / key / "hip", name, trials[key]["files"][name],
                                      24_000_000), size=size)

    for key in trials:
        repeat, mode = key.split("-", 1)
        refs = {}
        if not mode.startswith("stock") and "1-stock" in trials:
            refs["stock"] = repeat + "-stock" + ("-raw" if mode.endswith("-raw") else "")
        if repeat != "1":
            refs["repeat"] = "1-" + mode
        if mode.endswith("-raw"):
            refs["denoised"] = key.removesuffix("-raw")
        metrics = comparisons[key] = {}
        for view in views:
            image = frame(key, view)
            require(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).std() >= campaign.protocol()["min_std"],
                    "Blank render.")
            if view == "warm":
                require(cv2.absdiff(image, frame(key, "first")).mean() > 2, "Unchanged camera view.")
            for label, ref in refs.items():
                pair = score.compare_frames(image, frame(ref, view))
                if label != "denoised":
                    require(pair["ok"], f"Image comparison failed for {key} {view} against {ref}.")
                values = metrics.setdefault(label, dict(min_ssim=1, max_mae=0))
                values["min_ssim"] = min(values["min_ssim"], pair["ssim"])
                values["max_mae"] = max(values["max_mae"], pair["mae"])
    return comparisons


def assess(root):
    regular(root, True)
    data = intent.read(root / "native.json")
    require(data["protocol"] == PROTOCOL and data["archive"] == worker.ARCHIVE,
            "Wrong native trial or portable build.")
    jobs = plan(**data["options"])
    require(set(jobs) == set(data["cases"]), "Incomplete native suite.")
    control = score.check_control_probe(root, data["probe"])
    animation = data["options"]["animation"]
    report = dict(status="passed", baku=worker.VERSION, engine="5.3.0", stock=control["version"],
                  options=data["options"], cases={})
    for name, runs in jobs.items():
        case = regular(root / name, True)
        record = data["cases"][name]
        require(record["example"] == authoring.PINS[name]
                and list(record["runs"]) == [key for key, _, _ in runs], "Unexpected runs or fixture.")
        hashes = record["model"]
        target, details = check_model(regular(case / "model", True), name, hashes, animation)
        require(details["version"] == control["version"], "Stock control version mismatch.")
        results, trials = {}, {}
        for key, mode, denoise in runs:
            dest = regular(case / key, True)
            out = regular(dest / "hip", True)
            info = trials[key] = intent.decode(score.load(dest, "trial.json", record["runs"][key]))
            results[key] = check_run(out, info["files"], mode, denoise, animation,
                                     hashes["source.blend"], target, details)
            if animation:
                _, video = motion.check_video(dest, out, info["files"], info["video"])
                results[key].update(video)
        quality = compare(case, trials, animation)
        report["cases"][name] = dict(readback=details, blend=hashes["source.blend"],
                                     runs=results, quality=quality)
    for filename, expected in (("results.json", report), ("summary.json", summary(report))):
        if (root / filename).exists():
            require(intent.read(root / filename) == expected, "Changed native results.")
    return report
