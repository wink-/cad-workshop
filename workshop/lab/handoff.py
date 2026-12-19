"""Author pinned public examples in isolated Baku and verify the Windows HIP handoff."""

import json
import platform
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2

from .. import core, intent
from ..benchmark import write
from ..parts.catalog import require
from ..review.records import regular, sha
from . import authoring, campaign, devices, fixtures, hardware, inventory, motion, release, score, stock

SIZE = [1920, 1080]
PREVIEW = [640, 360]
SAMPLES = 64
EXAMPLE = authoring.PINS["workbench"]
STILLS = "reference-hip-2"
ANIMATION = "reference-motion-hip-2"
SUITE = "reference-suite-hip-1"
DRIVERS = ("baku_scene.js", "baku_check.py", "baku_driver.py",
           "lab_sandbox.py", "lab_worker.py", "lab_blender.py")


def stage_mesh(scene, stage, *, animation=False):
    plan = authoring.plan(scene, animation)
    campaign.write(stage / "plan.json", plan)
    for i, part in enumerate(scene["objects"]):
        lengths = [max(axis) - min(axis) for axis in zip(*part["points"], strict=True)]
        data = {
            "id": part["id"],
            "longest": lengths.index(max(lengths)),
            "positions": [x / 1000 for point in part["points"] for x in point],
            "indices": [v for face in part["faces"] for v in face],
        }
        (stage / f"{i}.json").write_text(json.dumps(data, separators=(",", ":"), allow_nan=False))


def author(kit, folder, scene, distro, *, animation=False):
    release.check(kit, release.HANDOFF)
    wsl = ["wsl.exe"] + (["--distribution", distro] if distro else []) + ["--exec"]

    def linux(path):
        return subprocess.check_output(
            [*wsl, "/usr/bin/wslpath", "-a", "-u", path.resolve().as_posix()],
            text=True, encoding="utf8", timeout=20
        ).strip()

    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        stage_mesh(scene, stage, animation=animation)
        (folder / "plan.json").write_bytes((stage / "plan.json").read_bytes())
        cmd = [*wsl, "/usr/bin/python3", "-I", "-B",
               linux(core.ROOT / "integrations" / "lab_sandbox.py"),
               linux(kit / release.HANDOFF.package), release.HANDOFF.digest, linux(stage)]
        if animation:
            cmd.append("--animation")
        with (folder / "worker.log").open("xb") as log:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=600)
        require(proc.returncode == 0, "Baku authoring failed. Inspect local worker.log.")
        for name in ("saved.blend", "first.png", "warm.png", "receipt.json"):
            (folder / name).write_bytes(regular(stage / name).read_bytes())


def candidate(receipt, expected, digest):
    require(
        receipt["cli"].startswith(f"ba {release.HANDOFF.version} ")
        and receipt["version"] == "5.3.0" and receipt["sha256"] == digest,
        "Unexpected Baku runtime or changed scene.",
    )
    scene = receipt["scene"]
    require(
        scene["camera"] == "Hero" and score.geometry(expected, scene)["ok"]
        and all("transform" in ob for ob in scene["objects"].values()),
        "Baku round trip changed the reference scene.",
    )
    require(score.device_ok(receipt, "CPU") and
            all(not receipt[v]["warnings"] for v in stock.VIEWS),
            "Unexpected Baku preview settings or warnings.")


def readback(exe, folder, *, animation=False):
    with TemporaryDirectory() as tmp:
        args = stock.command(exe, "prepare")
        args[args.index("--python") + 1] = str(stock.DRIVER.with_name("baku_check.py"))
        if animation:
            args.append("--animation")
        proc = subprocess.run(
            args, cwd=folder, env=stock.environment(Path(tmp)), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
        )
    (folder / "readback.log").write_bytes(proc.stdout)
    for line in proc.stdout.splitlines():
        if proc.returncode == 0 and line.startswith(b"HANDOFF "):
            return intent.decode(line.removeprefix(b"HANDOFF "))
    raise ValueError("Stock Blender rejected the authored scene. See local readback.log.")


def validate_readback(data, expected, *, animation=False):
    require(
        data["size"] == (motion.SIZE if animation else SIZE)
        and data["samples"] == (motion.SAMPLES if animation else SAMPLES)
        and data["parts"] == len(expected) > 0
        and data["vertices"] == sum(p["vertices"] for p in expected.values())
        and data["triangles"] == sum(p["faces"] for p in expected.values())
        and 0 <= data["max_vertex_error_mm"] <= campaign.protocol()["max_bounds_error_mm"],
        "Unexpected stock scene contents or render settings.",
    )
    if animation:
        motion.validate(data["motion"])


def outputs(info):
    if info["protocol"] in (motion.PROTOCOL, ANIMATION):
        return {"closed.png": "frame_0001.png", "open.png": "frame_0082.png"}
    return {"hero.png": "first.png", "detail.png": "warm.png"}


def assess(root):
    """Hash and replay the staged evidence without executing either renderer."""
    regular(root, True)
    if (root / "suite.json").exists():
        suite = intent.read(root / "suite.json")
        require(suite["protocol"] == SUITE and set(suite["cases"]) == set(fixtures.CASES),
                "Incomplete reference suite.")
        results = {}
        for name in fixtures.CASES:
            case = regular(root / name, True)
            info = intent.decode(score.load(case, "handoff.json", suite["cases"][name]))
            require(info["protocol"] == STILLS and info["fixture"] == name
                    and all(info[k] == suite[k] for k in ("probe", "drivers", "blender")),
                    "Mixed reference suite.")
            results[name] = assess_one(case, info)
        passed = all(r["status"] == "passed" for r in results.values())
        return {"status": "passed" if passed else "blocked", "device": "HIP", "cases": results}
    return assess_one(root, intent.read(root / "handoff.json"))


def assess_one(root, info):
    legacy = info["protocol"] in ("workbench-hip-1", motion.PROTOCOL)
    animation = info["protocol"] in (motion.PROTOCOL, ANIMATION)
    name = "workbench" if legacy else info["fixture"]
    require((legacy or info["protocol"] in (STILLS, ANIMATION))
            and name in authoring.PINS and (not animation or name == "workbench")
            and info["example"] == authoring.PINS[name]
            and info["kit"] == release.HANDOFF.digest, "Unexpected handoff pin or fixture.")
    folder = regular(root / name, True)
    arm = regular(root / "baku", True)
    mesh = score.load(folder, "live.json", info["mesh"], 16000000)
    scene = json.loads(mesh)
    require(scene["revision"] == name and scene["units"] == "mm", "Wrong fixture.")
    expected = fixtures.target(scene)
    digest = info["blend"]
    score.load(folder, "source.blend", digest, 80000000)
    score.load(arm, "saved.blend", digest, 80000000)
    receipt = intent.decode(score.load(arm, "receipt.json", info["receipt"]))
    candidate(receipt, expected, digest)
    details = intent.decode(score.load(folder, "readback.json", info["readback"]))
    validate_readback(details, expected, animation=animation)
    if legacy:
        require(len(expected) == 60, "Incorrect workbench component count.")
    else:
        plan = intent.decode(score.load(folder, "plan.json", info["plan"]))
        score.load(arm, "plan.json", info["plan"])
        require(details["plan_sha256"] == info["plan"]
                and plan == authoring.plan(scene, animation)
                and details["materials"] == len(plan["materials"]),
                "Scene description changed.")
        if not animation:
            probe = intent.decode(score.load(regular(root / "control", True), "probe.json",
                                             info["probe"]))
            require(all(hardware.passed(probe["tests"].get(k)) for k in ("CPU", "HIP")),
                    "Missing stock CPU/HIP control.")
    if animation:
        checks, frames = motion.evaluate(root, info, details)
    else:
        checks, frames = stock.evaluate(
            regular(root / "hip", True), expected, "HIP", digest, info["stock"],
            system="Windows", size=SIZE, samples=SAMPLES,
        )
        require(checks["ok"], "Stock HIP verification failed. Inspect the preserved HIP evidence.")
    require(details["version"] == checks["version"], "Stock executable changed.")
    comparisons = {}
    for view in stock.VIEWS:
        raw = score.load(arm, view + ".png", info["previews"][view])
        preview = score.image(raw, size=PREVIEW)
        small = cv2.resize(frames[view], tuple(PREVIEW), interpolation=cv2.INTER_AREA)
        comparisons[view] = score.compare_frames(preview, small)
    ok = all(pair["ok"] for pair in comparisons.values())
    report = {
        "status": "passed" if ok else "blocked", "device": "HIP",
        "baku": receipt["cli"], "author_engine": receipt["version"],
        "blend_sha256": digest, "stock": details, "checks": checks["checks"],
        "preview_comparison": comparisons, "metrics": checks["metrics"],
        "telemetry": checks["telemetry"],
    }
    final = root / "final"
    if not legacy:
        report.update(fixture=name, plan_sha256=info["plan"])
    if animation:
        report["video_sha256"] = checks["video_sha256"]
    if final.exists() or final.is_symlink():
        regular(final, True)
        score.load(final, name + ".blend", digest, 80000000)
        if not legacy:
            score.load(final, "plan.json", info["plan"])
        for filename, source in outputs(info).items():
            score.load(final, filename, info["stock"][source], 24000000)
        if animation:
            score.load(final, motion.VIDEO, info["video"], motion.LIMIT)
        require(intent.read(final / "checks.json") == report, "Published handoff report changed.")
    return report


def drivers():
    return {n: sha(regular(core.ROOT / "integrations" / n).read_bytes()) for n in DRIVERS}


def run(kit, output, distro=None, *, name="workbench", animation=False):
    require(name in (*fixtures.CASES, "all") and (not animation or name == "workbench"),
            "Choose a public fixture. Only the workbench supports --animation.")
    require(platform.system() == "Windows", "This HIP handoff requires Windows and WSL.")
    require(hardware.settings().get("mode") != "CPU", "Station preferences require CPU.")
    names = fixtures.CASES if name == "all" else (name,)
    for case in names:
        require(sha(fixtures.source(case)) == authoring.PINS[case], "Public fixture changed.")
    release.check(kit, release.HANDOFF)
    encoder = motion.encoder() if animation else None
    root = devices.output(output)
    exe = devices.executable()
    binary = devices.binary_digest(exe)
    sources = drivers()
    # One fresh synthetic control for this serial run. Never change the station choice.
    probe = hardware.probe(root / "control", False)
    require(all(hardware.passed(probe["tests"].get(k)) for k in ("CPU", "HIP")),
            "Fresh stock CPU/HIP control failed. Review the control folder.")
    raw = regular(root / "control" / "probe.json").read_bytes()
    fingerprint = intent.decode(raw)["fingerprint"]

    def unchanged():
        require(devices.executable() == exe and devices.binary_digest(exe) == binary
                and hardware.fingerprint(inventory.discover(), exe) == fingerprint
                and hardware.settings().get("mode") != "CPU" and drivers() == sources,
                "Stock Blender, device, preferences or authoring drivers changed.")

    cases = {}
    for case in names:
        unchanged()
        dest = root
        if name == "all":
            dest = root / case
            (dest / "control").mkdir(parents=True)
            (dest / "control" / "probe.json").write_bytes(raw)
        result = run_one(case, kit, dest, distro, exe, binary, encoder, unchanged)
        if name != "all":
            return result
        cases[case] = sha((dest / "handoff.json").read_bytes())
    campaign.write(root / "suite.json", dict(protocol=SUITE, cases=cases, drivers=sources,
                                             probe=sha(raw), blender=binary))
    return assess(root)


def run_one(name, kit, root, distro, exe, binary, encoder, unchanged):
    animation = encoder is not None
    arm = root / "baku"
    arm.mkdir()
    folder = root / name
    scene = fixtures.generate(name, folder, source_sha256=authoring.PINS[name])
    expected = fixtures.target(scene)
    author(kit, arm, scene, distro, animation=animation)
    blend = regular(arm / "saved.blend").read_bytes()
    digest = sha(blend)
    candidate(intent.read(arm / "receipt.json"), expected, digest)
    (folder / "source.blend").write_bytes(blend)
    (folder / "plan.json").write_bytes(regular(arm / "plan.json").read_bytes())
    details = readback(exe, folder, animation=animation)
    campaign.write(folder / "readback.json", details)
    validate_readback(details, expected, animation=animation)
    unchanged()
    hip = root / "hip"
    if animation:
        stock.trial(exe, folder, hip, "HIP", frames=motion.FRAMES)
    else:
        stock.trial(exe, folder, hip, "HIP")
    unchanged()
    return finish(root, binary, digest, name=name, encoder=encoder)


def finish(root, binary, digest, *, name, encoder=None):
    """Seal a completed run and publish only after offline verification."""
    arm, folder, hip = root / "baku", root / name, root / "hip"
    animation = encoder is not None
    info = {
        "protocol": ANIMATION if animation else STILLS, "example": authoring.PINS[name],
        "fixture": name, "plan": sha((folder / "plan.json").read_bytes()),
        "probe": sha(regular(root / "control" / "probe.json").read_bytes()),
        "kit": release.HANDOFF.digest, "blend": digest, "blender": binary,
        "drivers": drivers(),
        "mesh": sha((folder / "live.json").read_bytes()),
        "receipt": sha((arm / "receipt.json").read_bytes()),
        "readback": sha((folder / "readback.json").read_bytes()),
        "previews": {v: sha((arm / (v + ".png")).read_bytes()) for v in stock.VIEWS},
        "stock": stock.digests(hip),
    }
    if animation:
        motion.proof(intent.read(hip / "receipt.json"),
                     regular(hip / "cycles.log").read_text(encoding="utf8"))
        info["video"] = motion.encode(root, encoder)
    campaign.write(root / "handoff.json", info)
    result = assess(root)
    if result["status"] == "passed":
        files = {name: score.load(hip, src, info["stock"][src], 24000000)
                 for name, src in outputs(info).items()}
        if animation:
            files[motion.VIDEO] = score.load(root, motion.VIDEO, info["video"], motion.LIMIT)
        write({**files, "checks.json": result, "plan.json": score.load(folder, "plan.json", info["plan"]),
               name + ".blend": score.load(arm, "saved.blend", digest, 80000000)},
              "handoff", root / "final")
    return result
