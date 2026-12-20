"""Colab & Cloud Batch Studio render staging, execution, verification, and publishing."""

import hashlib
import io
import json
import re
import secrets
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from . import cloud_gpu as _cg
from . import cloud_watchdog, core, intent
from ._cloud_gpu_templates import (
    AUTH_MODES,
    BUNDLE_SCHEMA,
    CYCLES_DEVICES,
    DEFAULT_BLENDER_VERSION,
    EXPECTED_RESULT_FILES,
    GPU_TIERS,
    PROVIDERS,
    REMOTE_STUDIO_RUNNER,
    RESULT_SCHEMA,
    _studio_batch_spec,
    _studio_notebook,
    _studio_readme,
)
from .benchmark import write
from .parts.catalog import require
from .review import records

_colab_base_args = _cg._colab_base_args
_scrub_error_detail = _cg._scrub_error_detail
parse_size = _cg.parse_size
validate_output_dir = _cg.validate_output_dir
validate_samples = _cg.validate_samples

def _build_studio_bundle(
    scene,
    expected,
    *,
    device,
    size,
    samples,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    require(
        re.fullmatch(r"\d+\.\d+\.\d+", blender_version) is not None,
        "Choose a numeric Blender release like 4.3.2.",
    )
    if blender_sha256 is not None:
        require(
            re.fullmatch(r"[0-9a-fA-F]{64}", blender_sha256) is not None,
            "Expected a 64-character SHA-256 hex digest for blender_sha256.",
        )

    live_bytes = _cg.canonical_live_bytes(scene)
    live_sha = records.sha(live_bytes)
    job_payload = {
        "size": size,
        "samples": samples,
        "device": device,
        "materials": {k: v["material"] for k, v in expected.items()},
        "blender_version": blender_version,
    }
    if blender_sha256:
        job_payload["blender_sha256"] = blender_sha256.lower()
    job_bytes = json.dumps(job_payload, sort_keys=True, indent=2).encode("utf8")

    integrations = core.ROOT / "integrations"
    payloads = {
        "live.json": live_bytes,
        "job.json": job_bytes,
        "live.py": records.regular(integrations / "live.py").read_bytes(),
        "lab_blender.py": records.regular(integrations / "lab_blender.py").read_bytes(),
        "lab_worker.py": records.regular(integrations / "lab_worker.py").read_bytes(),
    }
    manifest = {
        "schema": BUNDLE_SCHEMA,
        "live_sha256": live_sha,
        "revision": scene["revision"],
        "files": {name: records.sha(raw) for name, raw in payloads.items()},
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True, indent=2).encode("utf8")

    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for name, raw in payloads.items():
            zf.writestr(name, raw)
        zf.writestr("bundle_manifest.json", manifest_bytes)
    return buf.getvalue(), live_sha


def stage_studio(
    project_name,
    *,
    provider,
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    spot=False,
    output=None,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    """Stage an offline, hash-pinned cloud GPU studio bundle without submitting."""
    from .lab.studio import prepare_scene

    require(provider in PROVIDERS, f"Choose cloud provider from {', '.join(PROVIDERS)}.")
    require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    from .lab import station

    resolved_size = list(station.SIZE) if size is None else parse_size(size)
    resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
    if output is not None:
        validate_output_dir(output)

    folder = records.project(project_name)
    _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
    bundle_bytes, live_sha = _build_studio_bundle(
        scene,
        expected,
        device=device,
        size=resolved_size,
        samples=resolved_samples,
        blender_version=blender_version,
        blender_sha256=blender_sha256,
    )

    files = {
        "job_bundle.zip": bundle_bytes,
        "run_cloud_studio.py": REMOTE_STUDIO_RUNNER,
        "README.md": _studio_readme(
            project_name, provider, gpu_tier, device, resolved_size, resolved_samples
        ),
    }
    if provider == "colab":
        files["studio_gpu.ipynb"] = (
            json.dumps(
                _studio_notebook(gpu_tier, device, resolved_size, resolved_samples),
                indent=2,
            )
            + "\n"
        )
    else:
        files["batch.json"] = (
            json.dumps(_studio_batch_spec(gpu_tier, spot=spot), indent=2) + "\n"
        )

    dest = write(files, "cloud-studio", output)
    digests = {
        name: hashlib.sha256(
            val if isinstance(val, bytes) else val.encode("utf8")
        ).hexdigest()
        for name, val in files.items()
    }
    return {
        "submitted": False,
        "provider": provider,
        "gpu_tier": gpu_tier,
        "high_mem": bool(high_mem and GPU_TIERS[gpu_tier]["colab_high_mem"]),
        "spot": bool(spot) if provider == "gcp-batch" else False,
        "device": device,
        "size": resolved_size,
        "samples": resolved_samples,
        "live_sha256": live_sha,
        "bundle_sha256": digests["job_bundle.zip"],
        "sha256": digests,
        "directory": str(dest),
    }


def execute_colab_studio(
    project_name,
    *,
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    auth="oauth2",
    timeout_s=900,
    output=None,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    """Run an ephemeral GPU studio render on Colab and verify before publishing."""
    from .lab.studio import prepare_scene

    require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    from .lab import station

    resolved_size = list(station.SIZE) if size is None else parse_size(size)
    resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
    if output is not None:
        validate_output_dir(output)

    colab_exe, _ = _cg.locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required), or pass --stage-only.",
    )

    folder = records.project(project_name)
    _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
    bundle_bytes, _live_sha = _build_studio_bundle(
        scene,
        expected,
        device=device,
        size=resolved_size,
        samples=resolved_samples,
        blender_version=blender_version,
        blender_sha256=blender_sha256,
    )

    session = f"cad-studio-{secrets.token_hex(4)}"
    session_started = False
    runtime_stopped = False

    with TemporaryDirectory(prefix="cad-colab-") as tmp:
        root = Path(tmp)
        local_bundle = root / "cad_job.zip"
        local_runner = root / "run_cloud_studio.py"
        local_result = root / "cad_result.zip"
        local_bundle.write_bytes(bundle_bytes)
        local_runner.write_text(REMOTE_STUDIO_RUNNER, encoding="utf8", newline="\n")

        try:
            new_args = ["new", "-s", session, "--gpu", GPU_TIERS[gpu_tier]["colab_gpu"]]
            if high_mem and GPU_TIERS[gpu_tier]["colab_high_mem"]:
                new_args.append("--high-mem")
            _cg._run_colab(colab_exe, auth, new_args, timeout=240)
            session_started = True
            _cg._run_colab(
                colab_exe,
                auth,
                ["upload", "-s", session, str(local_bundle), "/content/cad_job.zip"],
                timeout=180,
            )
            _cg._run_colab(
                colab_exe,
                auth,
                [
                    "exec",
                    "-s",
                    session,
                    "--timeout",
                    str(timeout_s),
                    "-f",
                    str(local_runner),
                ],
                timeout=timeout_s + 120,
            )
            _cg._run_colab(
                colab_exe,
                auth,
                ["download", "-s", session, "/content/cad_result.zip", str(local_result)],
                timeout=180,
            )
        finally:
            if session_started:
                try:
                    _cg._run_colab(colab_exe, auth, ["stop", "-s", session], timeout=60)
                    runtime_stopped = True
                except (OSError, subprocess.SubprocessError, ValueError):
                    runtime_stopped = False

        summary = verify_and_publish_studio(
            project_name,
            local_result,
            assembly=assembly,
            framing=framing,
            output=output,
            provider="colab",
            gpu_tier=gpu_tier,
            runtime_stopped=runtime_stopped,
        )
        summary["session"] = session
        return summary


def execute_colab_studio_monitored(
    project_name,
    *,
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    auth="oauth2",
    policy=None,
    expected_s=None,
    hard_timeout_s=None,
    heartbeat_timeout_s=None,
    on_session_start=None,
    on_session_stop=None,
    on_heartbeat=None,
    on_alert=None,
    poll_interval_s=1.0,
    clock=None,
    output=None,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    """Run a watchdog-monitored GPU studio render on Colab and always stop the runtime."""
    from .lab.studio import prepare_scene

    require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    from .lab import station

    resolved_size = list(station.SIZE) if size is None else parse_size(size)
    resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
    if output is not None:
        validate_output_dir(output)

    if policy is None:
        est_s = (
            expected_s
            if expected_s is not None
            else cloud_watchdog.estimate_expected_seconds(
                "studio_render",
                gpu_tier=gpu_tier,
                size=resolved_size,
                samples=resolved_samples,
            )
        )
        policy = cloud_watchdog.compute_watchdog_policy(
            est_s,
            hard_timeout_s=hard_timeout_s,
            heartbeat_timeout_s=heartbeat_timeout_s,
        )

    colab_exe, _ = _cg.locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required), or pass --stage-only.",
    )

    folder = records.project(project_name)
    _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
    bundle_bytes, _live_sha = _build_studio_bundle(
        scene,
        expected,
        device=device,
        size=resolved_size,
        samples=resolved_samples,
        blender_version=blender_version,
        blender_sha256=blender_sha256,
    )

    session = f"cad-studio-{secrets.token_hex(4)}"
    session_started = False
    runtime_stopped = False

    with TemporaryDirectory(prefix="cad-colab-") as tmp:
        root = Path(tmp)
        local_bundle = root / "cad_job.zip"
        local_runner = root / "run_cloud_studio.py"
        local_result = root / "cad_result.zip"
        local_bundle.write_bytes(bundle_bytes)
        local_runner.write_text(REMOTE_STUDIO_RUNNER, encoding="utf8", newline="\n")

        try:
            new_args = ["new", "-s", session, "--gpu", GPU_TIERS[gpu_tier]["colab_gpu"]]
            if high_mem and GPU_TIERS[gpu_tier]["colab_high_mem"]:
                new_args.append("--high-mem")
            _cg._run_colab(colab_exe, auth, new_args, timeout=240)
            session_started = True
            if on_session_start is not None:
                on_session_start(session)
            _cg._run_colab(
                colab_exe,
                auth,
                ["upload", "-s", session, str(local_bundle), "/content/cad_job.zip"],
                timeout=180,
            )
            exec_cmd = [
                *_colab_base_args(colab_exe, auth),
                "exec",
                "-s",
                session,
                "--timeout",
                str(policy["hard_timeout_s"]),
                "-f",
                str(local_runner),
            ]
            mon_kwargs = {
                "policy": policy,
                "on_heartbeat": on_heartbeat,
                "on_alert": on_alert,
                "poll_interval_s": poll_interval_s,
            }
            if clock is not None:
                mon_kwargs["clock"] = clock
            run_res = cloud_watchdog.run_monitored_command(exec_cmd, **mon_kwargs)
            if run_res["status"] != "succeeded":
                _raise_watchdog_failure(run_res, policy)
            _cg._run_colab(
                colab_exe,
                auth,
                ["download", "-s", session, "/content/cad_result.zip", str(local_result)],
                timeout=180,
            )
        finally:
            if session_started:
                try:
                    _cg._run_colab(colab_exe, auth, ["stop", "-s", session], timeout=60)
                    runtime_stopped = True
                except (OSError, subprocess.SubprocessError, ValueError):
                    runtime_stopped = False
                if on_session_stop is not None:
                    on_session_stop(session, runtime_stopped)

        try:
            summary = verify_and_publish_studio(
                project_name,
                local_result,
                assembly=assembly,
                framing=framing,
                output=output,
                provider="colab",
                gpu_tier=gpu_tier,
                runtime_stopped=runtime_stopped,
            )
        except ValueError:
            _cg._save_failed_archive(local_result, session)
            raise
        summary["session"] = session
        summary["watchdog"] = run_res
        return summary


def _raise_watchdog_failure(run_res, policy):
    tail = _scrub_error_detail(run_res.get("stdout_tail") or "")
    if run_res["status"] == "timed_out":
        exc = TimeoutError(
            f"Colab exec exceeded hard timeout ({policy['hard_timeout_s']}s)."
        )
    elif run_res["status"] == "hung_killed":
        exc = RuntimeError(
            f"Colab exec hung with no heartbeat for {policy['heartbeat_timeout_s']}s."
        )
    else:
        exc = ValueError(
            f"google-colab-cli exec failed (exit {run_res['returncode']})"
            + (f": {tail}" if tail else ".")
        )
    exc.watchdog = run_res
    raise exc


def _safe_extract_result(archive_path, dest_dir):
    path = records.regular(Path(archive_path))
    require(
        0 < path.stat().st_size <= _cg.MAX_ARCHIVE_BYTES,
        "Cloud result archive exceeds size bounds.",
    )
    archive_sha = records.sha(path.read_bytes())
    dest_root = dest_dir.resolve()
    names = set()
    with ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            require(
                bool(name)
                and not info.is_dir()
                and not name.startswith("/")
                and "/" not in name
                and "\\" not in name
                and ":" not in name
                and ".." not in name,
                f"Unsafe member in cloud result archive: {name}",
            )
            require(
                ((info.external_attr >> 16) & 0o170000) != 0o120000,
                f"Symlink member rejected in cloud result archive: {name}",
            )
            require(name not in names, f"Duplicate member in archive: {name}")
            target = (dest_root / name).resolve()
            require(target.parent == dest_root, f"Invalid archive member path: {name}")
            target.write_bytes(zf.read(info))
            names.add(name)
    require(
        names == EXPECTED_RESULT_FILES,
        "Cloud result archive is missing required verification files or has extra files.",
    )
    return archive_sha


def _gpu_telemetry_ok(receipt, gpu_info):
    from .lab import score

    if not (
        isinstance(gpu_info, dict)
        and isinstance(gpu_info.get("gpu"), str)
        and bool(gpu_info["gpu"].strip())
        and type(gpu_info.get("vram_mib")) is int
        and gpu_info["vram_mib"] > 0
        and isinstance(gpu_info.get("driver"), str)
        and bool(gpu_info["driver"].strip())
    ):
        return False
    telemetry = receipt.get("telemetry", {})
    for view in ("first_render", "warm_render"):
        row = telemetry.get(view, {})
        if not (
            type(row.get("samples")) is int
            and row["samples"] > 0
            and score.finite(row.get("busy_pct"))
            and 0 <= row["busy_pct"] <= 100
            and score.finite(row.get("used_mib"))
            and row["used_mib"] > 0
        ):
            return False
    return True


def _diagnose_backend_failure(receipt, device, log_text, samples):
    """Return a concise, path-free diagnostic summary when device_proof fails."""
    clean_log = log_text.replace("\r\n", "\n")
    fb_match = re.search(
        r"^.*(?:fall(?:ing)?[ -]?back|fell back|switching to CPU|out of memory).*$",
        clean_log,
        re.I | re.M,
    )
    fallback = fb_match.group(0).strip()[:160] if fb_match else None
    blocks = re.split(r"(?m)^STEP ", clean_log)
    view_info = []
    for view in ("first", "warm"):
        step = view + "_render"
        sections = [s for s in blocks if s.startswith(step + "\n")]
        sel = (receipt.get(view) or {}).get("selected")
        if not sections:
            view_info.append(f"{view}:no_step selected={sel}")
            continue
        sec = sections[0]
        reports = re.findall(r"(?m)^\s*\|\s*Path tracing on: (.+)$", sec)
        rendered = bool(re.search(rf"\|\s*Rendered {samples} samples in ", sec))
        rep_txt = reports[0][:120] if reports else "none"
        view_info.append(
            f"{view}:selected={sel} report={rep_txt!r} rendered={rendered}"
        )
    parts = [f"expected={device}/{samples}", *view_info]
    if fallback:
        parts.append(f"fallback={fallback!r}")
    return "; ".join(parts)


def verify_and_publish_studio(
    project_name,
    archive_path,
    *,
    assembly=False,
    framing=False,
    output=None,
    provider=None,
    gpu_tier=None,
    runtime_stopped=None,
):
    """Cryptographically verify a cloud studio result ZIP and publish to out/."""
    from .lab.studio import prepare_scene

    if output is not None:
        validate_output_dir(output)
    folder = records.project(project_name)
    rec, spec, scene, expected = prepare_scene(folder, assembly, framing)
    expected_live_sha = records.sha(_cg.canonical_live_bytes(scene))

    with TemporaryDirectory(prefix="cad-cloud-verify-") as tmp:
        root = Path(tmp)
        archive_sha = _safe_extract_result(archive_path, root)
        manifest = intent.decode((root / "manifest.json").read_bytes())
        require(
            manifest.get("schema") == RESULT_SCHEMA,
            "Unsupported cloud result manifest schema.",
        )
        require(
            manifest.get("live_sha256") == expected_live_sha,
            "Cloud result does not match the current checked scene digest.",
        )
        device = manifest.get("device")
        require(device in CYCLES_DEVICES, "Unsupported cloud Cycles device.")
        size = parse_size(manifest.get("size"))
        samples = validate_samples(manifest.get("samples"))

        manifest_files = manifest.get("files", {})
        expected_hashed = EXPECTED_RESULT_FILES - {"manifest.json"}
        require(
            set(manifest_files) == expected_hashed,
            "Cloud manifest file inventory mismatch.",
        )
        for name, expected_sha in manifest_files.items():
            actual_sha = records.sha((root / name).read_bytes())
            require(
                actual_sha == expected_sha,
                f"Cloud result integrity check failed for {name}.",
            )

        gpu_info = intent.decode((root / "gpu.json").read_bytes())
        trial_keys = ("receipt.json", "process.json", "cycles.log", "first.png", "warm.png")
        trial_hashes = {name: manifest_files[name] for name in trial_keys}
        from .lab import stock

        result, _ = stock.evaluate(
            root,
            expected,
            device,
            manifest["source_sha256"],
            trial_hashes,
            system="Linux",
            size=size,
            samples=samples,
        )
        receipt = intent.decode((root / "receipt.json").read_bytes())
        if not result.get("ok"):
            failed = [k for k, v in result.get("checks", {}).items() if not v]
            detail = f" ({', '.join(failed)})" if failed else ""
            ver = f" [blender {result.get('version')}]" if result.get("version") else ""
            diag = ""
            if "backend" in failed:
                log_text = (root / "cycles.log").read_text(encoding="utf8", errors="replace")
                diag = " — " + _diagnose_backend_failure(receipt, device, log_text, samples)
            raise ValueError(
                result.get("failure")
                or f"Cloud Cycles render failed checks{detail}{ver}{diag}."
            )
        gpu_ok = _gpu_telemetry_ok(receipt, gpu_info)
        result["checks"]["gpu_telemetry"] = gpu_ok
        result["ok"] = all(result["checks"].values())
        require(
            result["ok"],
            "Cloud result failed nvidia-smi GPU telemetry verification.",
        )

        require(
            records.read(folder).identity() == rec.identity()
            and intent.current(folder) == spec,
            "Design or requirements changed during render.",
        )

        result.update(
            device=device,
            blend_sha256=manifest["source_sha256"],
            source=rec.identity(),
            intent_sha256=intent.digest(spec),
            execution="cloud",
            cloud={
                "provider": provider or "imported",
                "gpu_tier": gpu_tier,
                "gpu_info": gpu_info,
                "device": device,
                "size": size,
                "samples": samples,
                "runtime_stopped": runtime_stopped,
                "result_sha256": archive_sha,
            },
        )
        dest = output or folder / "out" / datetime.now(UTC).strftime(
            "studio-cloud-%Y%m%d-%H%M%S-%fZ"
        )
        write(
            {
                "studio.blend": (root / "source.blend").read_bytes(),
                "hero.png": (root / "first.png").read_bytes(),
                "detail.png": (root / "warm.png").read_bytes(),
                "checks.json": result,
            },
            "studio",
            dest,
        )
    return {
        "directory": str(dest),
        "execution": "cloud",
        "provider": provider or "imported",
        "gpu_tier": gpu_tier,
        "gpu_info": gpu_info,
        "runtime_stopped": runtime_stopped,
        "device": device,
        "size": size,
        "samples": samples,
        "checks": result["checks"],
        "components": len(expected),
    }

