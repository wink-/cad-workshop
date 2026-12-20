"""Opt-in, verifiable Google AI Ultra cloud GPU workflows (Colab & Cloud Batch).

Native Windows compatible (no WSL required). Local design masters remain
authoritative; nothing is submitted without an explicit user command, and
every returned render is verified against SHA-256 digests, geometry bounds,
Cycles path-tracing logs, and GPU telemetry before publishing to out/.
"""

import hashlib
import io
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


from . import cloud_watchdog, core, intent
from ._cloud_gpu_templates import (
    AUTH_MODES,
    BUNDLE_SCHEMA,
    CAD_WORKSHOP_PINNED_REVISION,
    CYCLES_DEVICES,
    DEFAULT_BLENDER_VERSION,
    EXPECTED_RESULT_FILES,
    GPU_TIERS,
    MAX_ARCHIVE_BYTES,
    PROVIDERS,
    REMOTE_SIM_RUNNER,
    REMOTE_STUDIO_RUNNER,
    RESULT_SCHEMA,
    SIM_BUNDLE_SCHEMA,
    SIM_COMPUTE_PROFILES,
    SIM_RESULT_SCHEMA,
    WORKLOAD_ROUTING,
    _sim_batch_spec,
    _studio_batch_spec,
    _studio_notebook,
    _studio_readme,
)
from .benchmark import write
from .parts.catalog import require
from .review import records

_COLAB_LOCK_RE = re.compile(
    r"WinError 5|sessions\.json\.lock|lock database|Access is denied",
    re.I,
)
_COLAB_RETRY_DELAYS = (0.4, 0.8, 1.6)

def parse_size(text):
    """Parse WxH render dimensions into [width, height]."""
    if isinstance(text, (list, tuple)) and len(text) == 2:
        w, h = text
    else:
        require(isinstance(text, str), "Size must be formatted as WxH, e.g. 1280x800.")
        match = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", text)
        require(match is not None, "Size must be formatted as WxH, e.g. 1280x800.")
        w, h = int(match[1]), int(match[2])
    require(
        type(w) is int
        and type(h) is int
        and 256 <= w <= 3840
        and 256 <= h <= 2160
        and w % 2 == 0
        and h % 2 == 0,
        "Size must be even dimensions within 256x256..3840x2160.",
    )
    return [w, h]


def validate_samples(value):
    """Require an integer Cycles sample count in [8, 1024]."""
    require(
        type(value) is int and 8 <= value <= 1024,
        "Samples must be an integer between 8 and 1024.",
    )
    return value


def validate_output_dir(path):
    """Reject UNC paths, symlinks/junctions, and existing output folders."""
    require(
        not path.drive.startswith("\\\\")
        and not any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
        and not path.exists(),
        "Choose a new unlinked output directory.",
    )
    return path


def locate_tool(env_var, binary):
    """Locate an optional CLI binary by env var or PATH without running it."""
    override = os.environ.get(env_var)
    if override:
        candidate = Path(override)
        if candidate.is_file():
            return candidate, "env"
    found = shutil.which(binary)
    if found:
        return Path(found), "path"
    return None, None


def status():
    """Return offline local readiness for Google AI Ultra cloud GPU workflows."""
    colab_exe, colab_src = locate_tool("CAD_COLAB_CLI", "colab")
    gcloud_exe, gcloud_src = locate_tool("CAD_GCLOUD_CLI", "gcloud")
    uv_exe, uv_src = locate_tool("CAD_UV_CLI", "uv")
    return {
        "platform": platform.system(),
        "wsl_required": False,
        "tools": {
            "colab": {"available": colab_exe is not None, "source": colab_src},
            "gcloud": {"available": gcloud_exe is not None, "source": gcloud_src},
            "uv": {"available": uv_exe is not None, "source": uv_src},
        },
        "providers": {
            "colab": {
                "ready_for_direct_exec": colab_exe is not None,
                "ready_for_staged_notebook": True,
                "install_hint": "uv tool install google-colab-cli",
                "note": "Uses Google AI Ultra Colab compute units natively without WSL; --stage-only works without CLI.",
            },
            "gcp-batch": {
                "ready_for_staged_kit": True,
                "gcloud_detected": gcloud_exe is not None,
                "install_hint": "gcloud auth login",
                "note": "Stages GPU/CPU batch.json kits for explicit operator submission using GCP credits.",
            },
        },
        "gpu_tiers": GPU_TIERS,
        "workload_routing": WORKLOAD_ROUTING,
    }


def canonical_live_bytes(scene):
    """Return deterministic UTF-8 JSON bytes for a staged studio scene."""
    return json.dumps(
        scene, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf8")


def _colab_base_args(colab_exe, auth):
    args = [str(colab_exe), f"--auth={auth}"]
    cfg = os.environ.get("CAD_COLAB_CONFIG")
    if cfg:
        args.extend(["--config", cfg])
    return args


def _scrub_error_detail(text):
    clean = str(text or "").strip()
    clean = re.sub(r"(https?://[^\s\"'?]+)\?[^\s\"']+", r"\1?[redacted]", clean)
    clean = re.sub(r"(?<![A-Za-z])[A-Za-z]:(?:\\|/(?!/))[^\s\"']+", "<path>", clean)
    clean = re.sub(r"/(?:Users|home)/[^\s\"']+", "<path>", clean)
    return clean[-400:]


def _prune_failed_archives(failed_dir: Path, *, keep: int = 5):
    """Delete oldest *.zip archives beyond `keep` by mtime, ignoring OSError."""
    try:
        candidates = list(Path(failed_dir).glob("*.zip"))
    except OSError:
        return
    stamped = []
    for path in candidates:
        try:
            if path.is_file() and not path.is_symlink():
                stamped.append((path.stat().st_mtime, path))
        except OSError:
            continue
    stamped.sort(key=lambda item: item[0], reverse=True)
    for _mtime, old in stamped[max(0, int(keep)) :]:
        try:
            old.unlink()
        except OSError:
            pass


def _save_failed_archive(local_result: Path, session: str):
    if local_result.is_file():
        try:
            failed_dir = core.data_root() / ".cad" / "cloud_failed"
            failed_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local_result, failed_dir / f"{session}.zip")
            _prune_failed_archives(failed_dir)
        except OSError:
            pass


def _run_colab(colab_exe, auth, args, *, timeout=180, retries=3):
    cmd = [*_colab_base_args(colab_exe, auth), *args]
    max_retries = max(0, int(retries))
    for attempt in range(max_retries + 1):
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf8",
            errors="replace",
            timeout=timeout,
        )
        if proc.returncode == 0:
            return proc
        combined = f"{proc.stderr or ''}\n{proc.stdout or ''}"
        if re.search(
            r"accounts\.google\.com/o/oauth2|code_challenge=|InstalledAppFlow|please visit this url",
            combined,
            re.I,
        ):
            raise ValueError(
                "Google Colab CLI is not signed in. Run 'colab usage' once in PowerShell "
                "to complete Google OAuth sign-in, then retry."
            )
        if attempt < max_retries and _COLAB_LOCK_RE.search(combined):
            delay = _COLAB_RETRY_DELAYS[min(attempt, len(_COLAB_RETRY_DELAYS) - 1)]
            time.sleep(delay)
            continue
        detail = _scrub_error_detail(proc.stderr or proc.stdout or "")
        raise ValueError(
            f"google-colab-cli command {' '.join(args[:2])} failed"
            + (f": {detail}" if detail else ".")
        )


def colab_usage(*, auth="oauth2") -> dict:
    """Query Google Colab compute unit balance on demand (never call in status())."""
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    colab_exe, _ = locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required).",
    )
    proc = _run_colab(colab_exe, auth, ["usage"], timeout=30)
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    m_bal = re.search(r"Current balance:\s*([0-9.]+)\s*compute units", text, re.I)
    m_rate = re.search(r"Usage rate:\s*([0-9.]+)/hr", text, re.I)
    m_active = re.search(r"Active assignments:\s*(\d+)", text, re.I)
    return {
        "available": True,
        "balance_cu": float(m_bal[1]) if m_bal else None,
        "usage_rate_per_hr": float(m_rate[1]) if m_rate else None,
        "active_assignments": int(m_active[1]) if m_active else None,
    }


def _validate_gcp_token(value, label, pattern):
    require(
        isinstance(value, str)
        and bool(value)
        and value.strip() == value
        and not value.startswith("-")
        and ".." not in value
        and re.fullmatch(pattern, value) is not None,
        f"Invalid {label}.",
    )
    return value


def _run_gcloud(gcloud_exe, args, *, timeout=180):
    proc = subprocess.run(
        [str(gcloud_exe), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        detail = _scrub_error_detail(proc.stderr or proc.stdout or "")
        raise ValueError(
            f"gcloud command {' '.join(args[:3])} failed"
            + (f": {detail}" if detail else ".")
        )
    return proc


def submit_gcp_batch(
    project_name,
    *,
    gcp_project,
    region,
    bucket,
    service_account,
    task="studio_render",
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    study=None,
    native=False,
    compute="CPU",
    spot=False,
) -> dict:
    """Explicitly upload a bundle to GCS and submit a Google Cloud Batch job."""
    require(task in ("studio_render", "simulation"), f"Unsupported cloud task: {task}")
    clean_project = _validate_gcp_token(
        gcp_project, "GCP project ID", r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"
    )
    clean_region = _validate_gcp_token(
        region, "GCP region", r"[a-z0-9][a-z0-9-]{1,62}"
    )
    raw_bucket = bucket[5:] if isinstance(bucket, str) and bucket.startswith("gs://") else bucket
    clean_bucket = _validate_gcp_token(
        raw_bucket, "GCS bucket name", r"[a-z0-9][a-z0-9._-]{1,220}"
    )
    clean_sa = _validate_gcp_token(
        service_account,
        "GCP service account email",
        r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}@[A-Za-z0-9][A-Za-z0-9.-]{0,252}",
    )

    gcloud_exe, _ = locate_tool("CAD_GCLOUD_CLI", "gcloud")
    require(
        gcloud_exe is not None,
        "Google Cloud CLI ('gcloud') not found. Install Google Cloud SDK or pass --stage-only.",
    )

    folder = records.project(project_name)
    batch_job_id = (
        f"cad-{'studio' if task == 'studio_render' else 'sim'}-{secrets.token_hex(6)}"
    )

    if task == "studio_render":
        from .lab import station
        from .lab.studio import prepare_scene

        require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
        require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
        resolved_size = list(station.SIZE) if size is None else parse_size(size)
        resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
        _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
        bundle_bytes, live_sha = _build_studio_bundle(
            scene,
            expected,
            device=device,
            size=resolved_size,
            samples=resolved_samples,
        )
        bundle_name = "job_bundle.zip"
        result_name = "cad_result.zip"
        gcs_input_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{bundle_name}"
        gcs_output_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{result_name}"
        batch_spec = _studio_batch_spec(gpu_tier, spot=spot)
        batch_spec["taskGroups"][0]["taskSpec"]["environment"]["variables"] = {
            "GCS_INPUT_URI": gcs_input_uri,
            "GCS_OUTPUT_URI": gcs_output_uri,
        }
        batch_spec["allocationPolicy"]["serviceAccount"]["email"] = clean_sa
        extra = {
            "gpu_tier": gpu_tier,
            "device": device,
            "size": resolved_size,
            "samples": resolved_samples,
            "spot": bool(spot),
            "live_sha256": live_sha,
            "bundle_sha256": records.sha(bundle_bytes),
        }
        download_cmd = (
            f"gcloud storage cp {gcs_output_uri} ./cad_result.zip && "
            f"./cad jobs cloud-gpu import-studio {project_name} --archive ./cad_result.zip "
            f"--provider gcp-batch --gpu {gpu_tier} --json"
        )
    else:
        from . import simulation

        require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
        require(
            compute in SIM_COMPUTE_PROFILES,
            f"Choose compute profile from {', '.join(SIM_COMPUTE_PROFILES)}.",
        )
        bundle_bytes, _meta = _build_sim_bundle(folder, study=study, native=native)
        bundle_name = "sim_bundle.zip"
        result_name = "cad_sim_result.zip"
        gcs_input_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{bundle_name}"
        gcs_output_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{result_name}"
        batch_spec = _sim_batch_spec(
            compute,
            spot=spot,
            gcs_input_uri=gcs_input_uri,
            gcs_output_uri=gcs_output_uri,
            service_account=clean_sa,
        )
        native_flag = " --native" if native else ""
        extra = {
            "study": study,
            "compute": compute,
            "native": bool(native),
            "spot": bool(spot),
            "solver_compute_class": "cpu_primary",
            "bundle_sha256": records.sha(bundle_bytes),
        }
        download_cmd = (
            f"gcloud storage cp {gcs_output_uri} ./cad_sim_result.zip && "
            f"./cad jobs cloud-gpu import-sim {project_name} --study {study}{native_flag} "
            f"--archive ./cad_sim_result.zip --provider gcp-batch --compute {compute} --json"
        )

    with TemporaryDirectory(prefix="cad-gcp-batch-") as tmp:
        root = Path(tmp)
        local_bundle = root / bundle_name
        batch_file = root / "batch.json"
        local_bundle.write_bytes(bundle_bytes)
        batch_file.write_text(json.dumps(batch_spec, indent=2) + "\n", encoding="utf8")

        _run_gcloud(gcloud_exe, ["storage", "cp", str(local_bundle), gcs_input_uri])
        _run_gcloud(
            gcloud_exe,
            [
                "batch",
                "jobs",
                "submit",
                batch_job_id,
                f"--project={clean_project}",
                f"--location={clean_region}",
                f"--config={batch_file}",
            ],
        )

    status_cmd = (
        f"gcloud batch jobs describe {batch_job_id} "
        f"--project={clean_project} --location={clean_region}"
    )
    return {
        "submitted": True,
        "provider": "gcp-batch",
        "task": task,
        "batch_job_id": batch_job_id,
        "gcs_input_uri": gcs_input_uri,
        "gcs_output_uri": gcs_output_uri,
        "status_cmd": status_cmd,
        "download_cmd": download_cmd,
        **extra,
    }


def register(actions):
    from . import simulation
    """Register `cad jobs cloud-gpu` subcommands."""
    parser = actions.add_parser(
        "cloud-gpu",
        help="run or stage Google AI Ultra cloud GPU/compute workflows",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="cloud_action", required=True)

    st = sub.add_parser("status", help="inspect local cloud GPU CLI readiness")
    st.add_argument("--json", action="store_true")

    usg = sub.add_parser("usage", help="query Google Colab compute unit balance on demand")
    usg.add_argument("--auth", choices=AUTH_MODES, default="oauth2")
    usg.add_argument("--json", action="store_true")

    stu = sub.add_parser("studio", help="render or stage a studio GPU job")
    stu.add_argument("name")
    stu.add_argument("--provider", choices=PROVIDERS, required=True)
    stu.add_argument("--gpu", choices=tuple(GPU_TIERS), default="L4")
    stu.add_argument("--device", choices=CYCLES_DEVICES, default="OPTIX")
    stu.add_argument("--size")
    stu.add_argument("--samples", type=int)
    stu.add_argument("--high-mem", action="store_true")
    stu.add_argument("--auth", choices=AUTH_MODES, default="oauth2")
    stu.add_argument("--spot", action="store_true")
    stu.add_argument("--stage-only", action="store_true")
    grp = stu.add_mutually_exclusive_group()
    grp.add_argument("--framing", action="store_true")
    grp.add_argument("--assembly", action="store_true")
    stu.add_argument("--output", type=Path)
    stu.add_argument("--json", action="store_true")

    imp = sub.add_parser(
        "import-studio", help="verify and publish a downloaded cloud result ZIP"
    )
    imp.add_argument("name")
    imp.add_argument("--archive", type=Path, required=True)
    imp.add_argument("--provider", choices=PROVIDERS)
    imp.add_argument("--gpu", choices=tuple(GPU_TIERS))
    grp2 = imp.add_mutually_exclusive_group()
    grp2.add_argument("--framing", action="store_true")
    grp2.add_argument("--assembly", action="store_true")
    imp.add_argument("--output", type=Path)
    imp.add_argument("--json", action="store_true")

    sim = sub.add_parser("sim", help="stage an engineering simulation cloud bundle")
    sim.add_argument("name")
    sim.add_argument("--study", choices=tuple(simulation.STUDIES), required=True)
    sim.add_argument("--provider", choices=PROVIDERS, required=True)
    sim.add_argument("--compute", choices=("CPU", *GPU_TIERS), default="CPU")
    sim.add_argument("--native", action="store_true")
    sim.add_argument("--spot", action="store_true")
    sim.add_argument("--output", type=Path, required=True)
    sim.add_argument("--json", action="store_true")

    imp_sim = sub.add_parser(
        "import-sim", help="verify and publish a downloaded cloud simulation ZIP"
    )
    imp_sim.add_argument("name")
    imp_sim.add_argument("--study", choices=tuple(simulation.STUDIES), required=True)
    imp_sim.add_argument("--archive", type=Path, required=True)
    imp_sim.add_argument("--native", action="store_true")
    imp_sim.add_argument("--provider", choices=PROVIDERS)
    imp_sim.add_argument("--compute", choices=("CPU", *GPU_TIERS))
    imp_sim.add_argument("--output", type=Path)
    imp_sim.add_argument("--json", action="store_true")

    prop = sub.add_parser(
        "propose", help="propose a pending_approval cloud GPU job with watchdog thresholds"
    )
    prop.add_argument("name")
    prop.add_argument(
        "--task", choices=("studio_render", "simulation"), default="studio_render"
    )
    prop.add_argument("--provider", choices=PROVIDERS, default="colab")
    prop.add_argument("--gpu", choices=tuple(GPU_TIERS), default="L4")
    prop.add_argument("--device", choices=CYCLES_DEVICES, default="OPTIX")
    prop.add_argument("--size")
    prop.add_argument("--samples", type=int)
    prop.add_argument("--high-mem", action="store_true")
    prop.add_argument("--auth", choices=AUTH_MODES, default="oauth2")
    prop.add_argument("--spot", action="store_true")
    grp3 = prop.add_mutually_exclusive_group()
    grp3.add_argument("--framing", action="store_true")
    grp3.add_argument("--assembly", action="store_true")
    prop.add_argument("--study", choices=tuple(simulation.STUDIES))
    prop.add_argument("--compute", choices=("CPU", *GPU_TIERS), default="CPU")
    prop.add_argument("--native", action="store_true")
    prop.add_argument("--expected-s", type=int)
    prop.add_argument("--hard-timeout-s", type=int)
    prop.add_argument("--heartbeat-timeout-s", type=int)
    prop.add_argument("--requested-by", choices=("human", "ai"), default="human")
    prop.add_argument("--json", action="store_true")

    ls = sub.add_parser("list", help="list cloud GPU jobs in this workspace")
    ls.add_argument("--project")
    ls.add_argument("--include-alerts", action="store_true")
    ls.add_argument("--json", action="store_true")

    sh = sub.add_parser("show", help="inspect a cloud GPU job and its alerts")
    sh.add_argument("job_id")
    sh.add_argument("--json", action="store_true")

    ap = sub.add_parser("approve", help="approve a pending cloud GPU job")
    ap.add_argument("job_id")
    ap.add_argument("--code", required=True)
    ap.add_argument("--by", default="human-cli")
    ap.add_argument("--json", action="store_true")

    rj = sub.add_parser("reject", help="reject a pending or unstarted cloud GPU job")
    rj.add_argument("job_id")
    rj.add_argument("--reason", default="")
    rj.add_argument("--json", action="store_true")

    rn = sub.add_parser("run", help="run an approved cloud GPU job")
    rn.add_argument("job_id")
    rn.add_argument("--stage-only", action="store_true")
    rn.add_argument("--output", type=Path)
    rn.add_argument("--gcp-project")
    rn.add_argument("--gcp-region")
    rn.add_argument("--gcp-bucket")
    rn.add_argument("--gcp-service-account")
    rn.add_argument("--json", action="store_true")

    kl = sub.add_parser("kill", help="cancel a cloud GPU job and stop its runtime")
    kl.add_argument("job_id")
    kl.add_argument("--reason", default="Cancelled by operator")
    kl.add_argument("--json", action="store_true")

    al = sub.add_parser("alerts", help="list or acknowledge cloud GPU watchdog alerts")
    al.add_argument("--unacked", action="store_true")
    al.add_argument("--job")
    al_grp = al.add_mutually_exclusive_group()
    al_grp.add_argument("--ack", type=int)
    al_grp.add_argument("--ack-all", action="store_true")
    al.add_argument("--json", action="store_true")

    sw = sub.add_parser(
        "sweep", help="sweep stale running jobs and stop lingering Colab runtimes"
    )
    sw.add_argument("--json", action="store_true")


def run(args):
    """Dispatch `cad jobs cloud-gpu` actions."""
    action = args.cloud_action
    if action == "status":
        data = status()
    elif action == "usage":
        data = colab_usage(auth=args.auth)
    elif action == "studio":
        if args.stage_only or args.provider == "gcp-batch":
            data = stage_studio(
                args.name,
                provider=args.provider,
                gpu_tier=args.gpu,
                device=args.device,
                size=args.size,
                samples=args.samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=args.high_mem,
                spot=args.spot,
                output=args.output,
            )
        else:
            data = execute_colab_studio(
                args.name,
                gpu_tier=args.gpu,
                device=args.device,
                size=args.size,
                samples=args.samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=args.high_mem,
                auth=args.auth,
                output=args.output,
            )
    elif action == "import-studio":
        data = verify_and_publish_studio(
            args.name,
            args.archive,
            assembly=args.assembly,
            framing=args.framing,
            output=args.output,
            provider=args.provider,
            gpu_tier=args.gpu,
        )
    elif action == "sim":
        data = stage_simulation(
            args.name,
            study=args.study,
            provider=args.provider,
            compute=args.compute,
            native=args.native,
            spot=args.spot,
            output=args.output,
        )
    elif action == "import-sim":
        data = verify_and_publish_simulation(
            args.name,
            args.archive,
            study=args.study,
            native=args.native,
            output=args.output,
            provider=args.provider,
            compute=args.compute,
        )
    elif action in (
        "propose",
        "list",
        "show",
        "approve",
        "reject",
        "run",
        "kill",
        "alerts",
        "sweep",
    ):
        from . import cloud_jobs

        if action == "propose":
            data = cloud_jobs.propose(
                args.name,
                task=args.task,
                provider=args.provider,
                gpu_tier=args.gpu,
                device=args.device,
                size=args.size,
                samples=args.samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=args.high_mem,
                spot=args.spot,
                auth=args.auth,
                study=args.study,
                native=args.native,
                compute=args.compute,
                expected_s=args.expected_s,
                hard_timeout_s=args.hard_timeout_s,
                heartbeat_timeout_s=args.heartbeat_timeout_s,
                requested_by=args.requested_by,
            )
        elif action == "list":
            data = cloud_jobs.listing(
                args.project, include_alerts=args.include_alerts
            )
        elif action == "show":
            data = cloud_jobs.show(args.job_id)
        elif action == "approve":
            data = cloud_jobs.approve(
                args.job_id, approval_code=args.code, approved_by=args.by
            )
        elif action == "reject":
            data = cloud_jobs.reject(args.job_id, reason=args.reason)
        elif action == "run":
            data = cloud_jobs.run_approved(
                args.job_id,
                output=args.output,
                force_stage_only=args.stage_only,
                gcp_project=args.gcp_project,
                gcp_region=args.gcp_region,
                gcp_bucket=args.gcp_bucket,
                gcp_service_account=args.gcp_service_account,
            )
        elif action == "kill":
            data = cloud_jobs.kill_job(args.job_id, reason=args.reason)
        elif action == "alerts":
            if args.ack is not None or args.ack_all:
                data = cloud_jobs.ack_alert(args.ack, ack_all=args.ack_all)
            else:
                data = cloud_jobs.alerts(
                    unacknowledged_only=args.unacked, job_id=args.job
                )
        else:
            data = cloud_jobs.sweep_lingering()
    else:
        raise ValueError(f"Unknown cloud-gpu action: {action}")
    print(json.dumps(data, indent=2, allow_nan=False))
    return 0

from ._cloud_gpu_sim import (
    _build_sim_bundle,
    _safe_extract_sim_archive,
    execute_colab_simulation_monitored,
    stage_simulation,
    verify_and_publish_simulation,
)
from ._cloud_gpu_studio import (
    _build_studio_bundle,
    _diagnose_backend_failure,
    _gpu_telemetry_ok,
    _raise_watchdog_failure,
    _safe_extract_result,
    execute_colab_studio,
    execute_colab_studio_monitored,
    stage_studio,
    verify_and_publish_studio,
)
