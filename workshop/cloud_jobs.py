"""Approval-gated, watchdog-monitored cloud GPU job ledger and lifecycle controller."""

import hashlib
import hmac
import json
import math
import re
import secrets
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from . import cloud_gpu, cloud_watchdog, core, intent, localdb, machine, simulation
from .capabilities.store import now, timestamp
from .jobs import queue
from .lab import station, studio
from .parts.catalog import require
from .review import records

STATES = (
    "pending_approval",
    "approved",
    "rejected",
    "staged",
    "submitted",
    "running",
    "succeeded",
    "failed",
    "timed_out",
    "hung_killed",
    "cancelled",
)
TASKS = ("studio_render", "simulation")
REQUESTERS = ("human", "ai")
SEVERITIES = ("info", "notice", "warning", "critical")

TABLES = {
    "cloud_jobs": """CREATE TABLE cloud_jobs (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        project TEXT NOT NULL,
        task TEXT NOT NULL,
        provider TEXT NOT NULL,
        gpu_tier TEXT NOT NULL,
        spec TEXT NOT NULL,
        inputs TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        requested_by TEXT NOT NULL,
        status TEXT NOT NULL,
        approval_code TEXT NOT NULL,
        approved_by TEXT,
        approved_at TEXT,
        rejected_reason TEXT,
        expected_s INTEGER NOT NULL,
        notice_s INTEGER NOT NULL,
        warn_s INTEGER NOT NULL,
        critical_s INTEGER NOT NULL,
        hard_timeout_s INTEGER NOT NULL,
        heartbeat_timeout_s INTEGER NOT NULL,
        session_id TEXT,
        session_active INTEGER NOT NULL DEFAULT 0,
        progress_stage TEXT,
        last_heartbeat TEXT,
        last_heartbeat_epoch REAL,
        started_at TEXT,
        started_epoch REAL,
        elapsed_s REAL,
        overrun_level TEXT,
        receipt TEXT,
        error TEXT,
        created TEXT NOT NULL,
        updated TEXT NOT NULL
    )""",
    "cloud_alerts": """CREATE TABLE cloud_alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        workspace TEXT NOT NULL,
        severity TEXT NOT NULL,
        kind TEXT NOT NULL,
        message TEXT NOT NULL,
        created TEXT NOT NULL,
        acknowledged INTEGER NOT NULL DEFAULT 0
    )""",
}

_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")
_POSIX_PATH_RE = re.compile(r"/(?:Users|home|tmp|var|mnt|content|opt|etc)/[^\s\"']+")


def connect(*, write=False):
    return localdb.connect(
        machine.SETTINGS.with_name("cloud_jobs.sqlite3"), TABLES, 1, write=write
    )


def _sanitize_text(text, max_len=300):
    if text is None:
        return None
    raw = str(text)
    for root in (core.data_root(), Path.home()):
        root_str = str(root)
        if root_str:
            raw = raw.replace(root_str, "<workspace>")
    raw = _WIN_PATH_RE.sub("<path>", raw)
    raw = _POSIX_PATH_RE.sub("<path>", raw)
    raw = re.sub(r"[\r\n]+", " ", raw).strip()
    return raw[:max_len]


def _file_sha(path):
    with records.regular(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _identifier(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-f0-9]{12}", value),
        "Invalid cloud job ID.",
    )
    return value


def _get_row(db, scope, job_id):
    _identifier(job_id)
    row = (
        db
        and db.execute(
            "SELECT * FROM cloud_jobs WHERE workspace=? AND id=?", (scope, job_id)
        ).fetchone()
    )
    require(row is not None, "Unknown cloud job in this workspace.")
    return row


def _decode_row(row):
    spec = intent.decode(row["spec"].encode("utf8"))
    inputs = intent.decode(row["inputs"].encode("utf8"))
    require(
        row["project"] == spec.get("project")
        and row["task"] == spec.get("task")
        and row["provider"] == spec.get("provider")
        and row["fingerprint"] == intent.digest([row["workspace"], spec, inputs]),
        "Cloud job record integrity check failed.",
    )
    return spec, inputs


def _alert_dict(row):
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "severity": row["severity"],
        "kind": row["kind"],
        "message": row["message"],
        "created": timestamp(row["created"]),
        "acknowledged": bool(row["acknowledged"]),
    }


def _public_row(row, *, include_approval_code=True):
    spec, inputs = _decode_row(row)
    require(row["status"] in STATES, "Invalid cloud job status.")
    receipt_data = intent.decode(row["receipt"].encode("utf8")) if row["receipt"] else None
    pending = row["status"] == "pending_approval"
    return {
        **spec,
        "id": row["id"],
        "job_id": row["id"],
        "requested_by": row["requested_by"],
        "status": row["status"],
        "human_action_required": pending,
        "approval_code": row["approval_code"] if (include_approval_code and pending) else None,
        "approved_by": row["approved_by"],
        "approved_at": timestamp(row["approved_at"]) if row["approved_at"] else None,
        "rejected_reason": row["rejected_reason"],
        "revision": inputs.get("revision"),
        "source_sha256": inputs.get("source_sha256"),
        "record_sha256": inputs.get("record_sha256"),
        "live_sha256": inputs.get("live_sha256"),
        "expected_s": row["expected_s"],
        "notice_s": row["notice_s"],
        "warn_s": row["warn_s"],
        "critical_s": row["critical_s"],
        "hard_timeout_s": row["hard_timeout_s"],
        "heartbeat_timeout_s": row["heartbeat_timeout_s"],
        "session_id": row["session_id"],
        "session_active": bool(row["session_active"]),
        "progress_stage": row["progress_stage"],
        "last_heartbeat": timestamp(row["last_heartbeat"]) if row["last_heartbeat"] else None,
        "started_at": timestamp(row["started_at"]) if row["started_at"] else None,
        "elapsed_s": row["elapsed_s"],
        "overrun_level": row["overrun_level"],
        "receipt": receipt_data,
        "error": row["error"],
        "created": timestamp(row["created"]),
        "updated": timestamp(row["updated"]),
    }


def _capture_inputs(spec):
    project = spec["project"]
    task = spec["task"]
    folder = records.project(project)
    rec = records.read(folder)
    intent.checked(rec)
    spec_intent = intent.current(folder)
    intent.enforce(rec, spec_intent)
    captured = {
        **rec.identity(),
        "intent_sha256": intent.digest(spec_intent),
    }
    if task == "studio_render":
        require(rec.kind != "plan", "Studio rendering requires a 3D model.")
        _rec2, _spec2, scene, _expected = studio.prepare_scene(
            folder, bool(spec.get("assembly")), bool(spec.get("framing"))
        )
        captured["live_sha256"] = records.sha(cloud_gpu.canonical_live_bytes(scene))
    elif task == "simulation":
        study = spec["study"]
        simulation.compatible(folder, study)
        study_path = folder / "src" / f"{study}.toml"
        require(
            study_path.is_file(),
            f"Missing {study_path.name}. Initialize first with: ./cad simulate {project} --study {study} --init",
        )
        core.read_toml(study_path)
        captured["study_sha256"] = _file_sha(study_path)
    else:
        raise ValueError(f"Unsupported cloud task: {task}")
    return captured


def _insert_alert(db, scope, job_id, severity, kind, message):
    require(severity in SEVERITIES, f"Invalid alert severity: {severity}")
    stamp = now()
    db.execute(
        """INSERT INTO cloud_alerts (job_id, workspace, severity, kind, message, created, acknowledged)
        VALUES (?, ?, ?, ?, ?, ?, 0)""",
        (job_id, scope, severity, kind, _sanitize_text(message), stamp),
    )


def _stop_colab_session(session_id, *, auth="oauth2"):
    if not session_id:
        return False
    colab_exe, _ = cloud_gpu.locate_tool("CAD_COLAB_CLI", "colab")
    if colab_exe is None:
        return False
    try:
        cloud_gpu._run_colab(colab_exe, auth, ["stop", "-s", session_id], timeout=60)
        return True
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def _sanitize_receipt(summary):
    safe = {}
    for key in (
        "execution",
        "provider",
        "gpu_tier",
        "gpu_info",
        "device",
        "size",
        "samples",
        "runtime_stopped",
        "checks",
        "components",
        "session",
        "submitted",
        "study",
        "compute",
        "native",
        "spot",
        "high_mem",
        "solver_compute_class",
        "live_sha256",
        "bundle_sha256",
        "batch_job_id",
        "gcs_output_uri",
        "status_cmd",
        "download_cmd",
    ):
        if key in summary:
            safe[key] = summary[key]
    if "directory" in summary and summary["directory"]:
        safe["output_name"] = Path(summary["directory"]).name
    if "watchdog" in summary and isinstance(summary["watchdog"], dict):
        wd = summary["watchdog"]
        safe["watchdog"] = {
            k: wd[k]
            for k in ("returncode", "status", "elapsed_s", "last_stage")
            if k in wd
        }
    return safe


def propose(
    project,
    *,
    task="studio_render",
    provider="colab",
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    spot=False,
    auth="oauth2",
    study=None,
    native=False,
    compute="CPU",
    expected_s=None,
    expected_minutes=None,
    hard_timeout_s=None,
    heartbeat_timeout_s=None,
    requested_by="human",
):
    """Create a pending_approval cloud GPU job without submitting or spending credits."""
    core.valid_name(project)
    require(task in TASKS, f"Choose cloud task from {', '.join(TASKS)}.")
    require(
        provider in cloud_gpu.PROVIDERS,
        f"Choose cloud provider from {', '.join(cloud_gpu.PROVIDERS)}.",
    )
    require(
        requested_by in REQUESTERS,
        f"requested_by must be one of {', '.join(REQUESTERS)}.",
    )

    if task == "studio_render":
        require(
            gpu_tier in cloud_gpu.GPU_TIERS,
            f"Choose GPU tier from {', '.join(cloud_gpu.GPU_TIERS)}.",
        )
        require(
            device in cloud_gpu.CYCLES_DEVICES,
            "Choose OPTIX or CUDA for cloud GPU rendering.",
        )
        require(auth in cloud_gpu.AUTH_MODES, "Choose auth mode oauth2 or adc.")
        resolved_size = list(station.SIZE) if size is None else cloud_gpu.parse_size(size)
        resolved_samples = (
            station.SAMPLES if samples is None else cloud_gpu.validate_samples(samples)
        )
        spec = {
            "project": project,
            "task": task,
            "provider": provider,
            "gpu_tier": gpu_tier,
            "device": device,
            "size": resolved_size,
            "samples": resolved_samples,
            "assembly": bool(assembly),
            "framing": bool(framing),
            "high_mem": bool(high_mem and cloud_gpu.GPU_TIERS[gpu_tier]["colab_high_mem"]),
            "spot": bool(spot) if provider == "gcp-batch" else False,
            "auth": auth,
        }
    else:
        require(
            isinstance(study, str) and study in simulation.STUDIES,
            f"Choose simulation study from {', '.join(simulation.STUDIES)}.",
        )
        effective_compute = compute
        require(
            effective_compute in cloud_gpu.SIM_COMPUTE_PROFILES,
            f"Choose compute profile from {', '.join(cloud_gpu.SIM_COMPUTE_PROFILES)}.",
        )
        require(auth in cloud_gpu.AUTH_MODES, "Choose auth mode oauth2 or adc.")
        spec = {
            "project": project,
            "task": task,
            "provider": provider,
            "gpu_tier": effective_compute,
            "compute": effective_compute,
            "study": study,
            "native": bool(native),
            "spot": bool(spot) if provider == "gcp-batch" else False,
            "auth": auth,
        }
        resolved_size = None
        resolved_samples = None

    if expected_s is None and expected_minutes is not None:
        require(
            isinstance(expected_minutes, (int, float))
            and not isinstance(expected_minutes, bool)
            and math.isfinite(expected_minutes)
            and 1 <= expected_minutes <= 180,
            "expected_minutes must be between 1 and 180.",
        )
        expected_s = int(round(float(expected_minutes) * 60))

    if expected_s is None:
        expected_s = cloud_watchdog.estimate_expected_seconds(
            task,
            gpu_tier=spec["gpu_tier"] if task == "studio_render" else "L4",
            size=resolved_size,
            samples=resolved_samples,
            native=bool(native),
        )

    policy = cloud_watchdog.compute_watchdog_policy(
        expected_s,
        hard_timeout_s=hard_timeout_s,
        heartbeat_timeout_s=heartbeat_timeout_s,
    )

    scope = queue.workspace()
    inputs = _capture_inputs(spec)
    job_id = uuid4().hex[:12]
    approval_code = secrets.token_hex(4)
    stamp = now()
    fingerprint = intent.digest([scope, spec, inputs])

    with connect(write=True) as db:
        require(scope == queue.workspace(), "Workspace changed while proposing job.")
        db.execute(
            """INSERT INTO cloud_jobs (
                id, workspace, project, task, provider, gpu_tier, spec, inputs, fingerprint,
                requested_by, status, approval_code, expected_s, notice_s, warn_s, critical_s,
                hard_timeout_s, heartbeat_timeout_s, session_active, overrun_level, created, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?, ?, ?, ?, 0, 'none', ?, ?)""",
            (
                job_id,
                scope,
                project,
                task,
                provider,
                spec["gpu_tier"],
                json.dumps(spec, sort_keys=True),
                json.dumps(inputs, sort_keys=True),
                fingerprint,
                requested_by,
                approval_code,
                policy["expected_s"],
                policy["notice_s"],
                policy["warn_s"],
                policy["critical_s"],
                policy["hard_timeout_s"],
                policy["heartbeat_timeout_s"],
                stamp,
                stamp,
            ),
        )
        row = _get_row(db, scope, job_id)
        return _public_row(row, include_approval_code=True)


def listing(project=None, *, include_alerts=False, include_approval_code=False):
    """List cloud jobs and counts in the active workspace without creating DB files."""
    args = [queue.workspace()]
    where = "workspace=?"
    if project is not None:
        core.valid_name(project)
        where += " AND project=?"
        args.append(project)
    with connect() as db:
        if db is None:
            result = {"items": [], "counts": {}}
            if include_alerts:
                result.update(alerts=[], unacknowledged_alerts=0)
            return result
        counts = {
            s: n
            for s, n in db.execute(
                f"SELECT status, count(*) FROM cloud_jobs WHERE {where} GROUP BY status",
                args,
            )
            if s in STATES
        }
        rows = db.execute(
            f"SELECT * FROM cloud_jobs WHERE {where} ORDER BY rowid DESC LIMIT 50",
            args,
        ).fetchall()
        result = {
            "items": [
                _public_row(row, include_approval_code=include_approval_code)
                for row in rows
            ],
            "counts": counts,
        }
        if include_alerts:
            scope = args[0]
            alert_rows = db.execute(
                "SELECT * FROM cloud_alerts WHERE workspace=? ORDER BY id DESC LIMIT 50",
                (scope,),
            ).fetchall()
            unacked = db.execute(
                "SELECT count(*) FROM cloud_alerts WHERE workspace=? AND acknowledged=0",
                (scope,),
            ).fetchone()[0]
            result["alerts"] = [_alert_dict(r) for r in alert_rows]
            result["unacknowledged_alerts"] = int(unacked)
        return result


def show(job_id):
    """Inspect a single cloud job including captured input digests and alerts."""
    scope = queue.workspace()
    with connect() as db:
        row = _get_row(db, scope, job_id)
        _spec, inputs = _decode_row(row)
        alert_rows = db.execute(
            "SELECT * FROM cloud_alerts WHERE workspace=? AND job_id=? ORDER BY id DESC",
            (scope, job_id),
        ).fetchall()
        return _public_row(row) | {
            "inputs": inputs,
            "alerts": [_alert_dict(a) for a in alert_rows],
        }


def approve(job_id, *, approval_code, approved_by="human-cli"):
    """Approve a pending cloud job after constant-time code and input-revision checks."""
    require(
        isinstance(approval_code, str) and bool(approval_code.strip()),
        "Approval code is required.",
    )
    require(
        isinstance(approved_by, str)
        and bool(approved_by.strip())
        and approved_by.strip().lower() != "ai",
        "Cloud GPU jobs require human approval.",
    )
    scope = queue.workspace()
    with connect() as db:
        row = _get_row(db, scope, job_id)
        spec, old_inputs = _decode_row(row)
        require(
            row["status"] == "pending_approval",
            f"Cloud job {job_id} is '{row['status']}'; only pending_approval jobs can be approved.",
        )
        require(
            hmac.compare_digest(row["approval_code"], approval_code.strip()),
            "Invalid approval code.",
        )

    current_inputs = _capture_inputs(spec)
    require(
        current_inputs == old_inputs,
        "Project revision or requirements changed since proposal. Create a new proposal.",
    )

    stamp = now()
    with connect(write=True) as db:
        row = _get_row(db, scope, job_id)
        require(
            row["status"] == "pending_approval",
            f"Cloud job {job_id} status changed during approval.",
        )
        db.execute(
            """UPDATE cloud_jobs
            SET status='approved', approved_by=?, approved_at=?, updated=?
            WHERE workspace=? AND id=?""",
            (approved_by.strip(), stamp, stamp, scope, job_id),
        )
        return _public_row(_get_row(db, scope, job_id), include_approval_code=False)


def reject(job_id, *, reason=""):
    """Reject a pending or unstarted approved cloud job."""
    scope = queue.workspace()
    stamp = now()
    clean_reason = _sanitize_text(reason or "Rejected by operator.")
    with connect(write=True) as db:
        row = _get_row(db, scope, job_id)
        _decode_row(row)
        require(
            row["status"] in ("pending_approval", "approved"),
            f"Cloud job {job_id} is '{row['status']}'; only pending or unstarted approved jobs can be rejected.",
        )
        db.execute(
            """UPDATE cloud_jobs
            SET status='rejected', rejected_reason=?, updated=?
            WHERE workspace=? AND id=?""",
            (clean_reason, stamp, scope, job_id),
        )
        return _public_row(_get_row(db, scope, job_id), include_approval_code=False)


def run_approved(
    job_id,
    *,
    output=None,
    force_stage_only=False,
    gcp_project=None,
    gcp_region=None,
    gcp_bucket=None,
    gcp_service_account=None,
):
    """Execute, submit, or stage an explicitly approved cloud job with watchdog enforcement."""
    if output is not None:
        cloud_gpu.validate_output_dir(Path(output))

    gcp_args = (gcp_project, gcp_region, gcp_bucket, gcp_service_account)
    any_gcp = any(v is not None for v in gcp_args)
    all_gcp = all(v is not None for v in gcp_args)

    scope = queue.workspace()
    with connect() as db:
        row = _get_row(db, scope, job_id)
        spec, old_inputs = _decode_row(row)
        require(
            row["status"] == "approved",
            f"Cloud job {job_id} has status '{row['status']}'; only approved jobs may run.",
        )
        if any_gcp and not force_stage_only:
            require(
                spec["provider"] == "gcp-batch",
                "GCP Batch options only apply to gcp-batch jobs.",
            )
            require(
                all_gcp,
                "Explicit GCP Batch submission requires all 4 options: "
                "--gcp-project, --gcp-region, --gcp-bucket, and --gcp-service-account.",
            )
        policy = {
            "expected_s": row["expected_s"],
            "notice_s": row["notice_s"],
            "warn_s": row["warn_s"],
            "critical_s": row["critical_s"],
            "hard_timeout_s": row["hard_timeout_s"],
            "heartbeat_timeout_s": row["heartbeat_timeout_s"],
        }

    try:
        current_inputs = _capture_inputs(spec)
    except Exception as exc:
        err_msg = _sanitize_text(str(exc) or "Failed to verify project inputs.")
        with connect(write=True) as db:
            db.execute(
                "UPDATE cloud_jobs SET status='failed', error=?, updated=? WHERE workspace=? AND id=? AND status='approved'",
                (err_msg, now(), scope, job_id),
            )
        raise ValueError(err_msg) from exc

    if current_inputs != old_inputs:
        err_msg = "Project revision or requirements changed after approval."
        with connect(write=True) as db:
            db.execute(
                "UPDATE cloud_jobs SET status='failed', error=?, updated=? WHERE workspace=? AND id=? AND status='approved'",
                (err_msg, now(), scope, job_id),
            )
        raise ValueError(err_msg)

    start_stamp = now()
    start_epoch = time.time()
    with connect(write=True) as db:
        cur = _get_row(db, scope, job_id)
        require(
            cur["status"] == "approved",
            f"Cloud job {job_id} has status '{cur['status']}'; only approved jobs may run.",
        )
        db.execute(
            """UPDATE cloud_jobs
            SET status='running', started_at=?, started_epoch=?,
                last_heartbeat=?, last_heartbeat_epoch=?,
                progress_stage='starting', overrun_level='none', updated=?
            WHERE workspace=? AND id=?""",
            (start_stamp, start_epoch, start_stamp, start_epoch, start_stamp, scope, job_id),
        )

    gcp_submit = bool(
        spec["provider"] == "gcp-batch" and not force_stage_only and all_gcp
    )
    stage_only = bool(
        force_stage_only or (spec["provider"] == "gcp-batch" and not gcp_submit)
    )
    if stage_only or gcp_submit:
        try:
            if gcp_submit:
                if spec["task"] == "studio_render":
                    summary = cloud_gpu.submit_gcp_batch(
                        spec["project"],
                        gcp_project=gcp_project,
                        region=gcp_region,
                        bucket=gcp_bucket,
                        service_account=gcp_service_account,
                        task="studio_render",
                        gpu_tier=spec["gpu_tier"],
                        device=spec["device"],
                        size=spec["size"],
                        samples=spec["samples"],
                        assembly=spec["assembly"],
                        framing=spec["framing"],
                        spot=spec["spot"],
                    )
                else:
                    summary = cloud_gpu.submit_gcp_batch(
                        spec["project"],
                        gcp_project=gcp_project,
                        region=gcp_region,
                        bucket=gcp_bucket,
                        service_account=gcp_service_account,
                        task="simulation",
                        study=spec["study"],
                        native=spec["native"],
                        compute=spec["compute"],
                        spot=spec["spot"],
                    )
                next_status = "submitted"
                next_session_id = summary["batch_job_id"]
            else:
                if spec["task"] == "studio_render":
                    summary = cloud_gpu.stage_studio(
                        spec["project"],
                        provider=spec["provider"],
                        gpu_tier=spec["gpu_tier"],
                        device=spec["device"],
                        size=spec["size"],
                        samples=spec["samples"],
                        assembly=spec["assembly"],
                        framing=spec["framing"],
                        high_mem=spec["high_mem"],
                        spot=spec["spot"],
                        output=output,
                    )
                else:
                    summary = cloud_gpu.stage_simulation(
                        spec["project"],
                        study=spec["study"],
                        provider=spec["provider"],
                        compute=spec["compute"],
                        native=spec["native"],
                        spot=spec["spot"],
                        output=output,
                    )
                next_status = "staged"
                next_session_id = None
            elapsed = round(max(0.0, time.time() - start_epoch), 3)
            end_stamp = now()
            safe_receipt = _sanitize_receipt(summary)
            with connect(write=True) as db:
                db.execute(
                    """UPDATE cloud_jobs
                    SET status=?, progress_stage=?, session_id=COALESCE(?, session_id),
                        session_active=0, elapsed_s=?, receipt=?, updated=?
                    WHERE workspace=? AND id=? AND status='running'""",
                    (
                        next_status,
                        next_status,
                        next_session_id,
                        elapsed,
                        json.dumps(safe_receipt, sort_keys=True),
                        end_stamp,
                        scope,
                        job_id,
                    ),
                )
                result = _public_row(_get_row(db, scope, job_id), include_approval_code=False)
                result["output_directory"] = summary.get("directory")
                return result
        except Exception as exc:
            elapsed = round(max(0.0, time.time() - start_epoch), 3)
            err_msg = _sanitize_text(
                str(exc) or ("Cloud Batch submission failed." if gcp_submit else "Cloud staging failed.")
            )
            with connect(write=True) as db:
                row_now = _get_row(db, scope, job_id)
                if row_now["status"] != "cancelled":
                    db.execute(
                        """UPDATE cloud_jobs
                        SET status='failed', elapsed_s=?, error=?, updated=?
                        WHERE workspace=? AND id=? AND status='running'""",
                        (elapsed, err_msg, now(), scope, job_id),
                    )
                    _insert_alert(
                        db,
                        scope,
                        job_id,
                        "warning",
                        "failed",
                        f"Cloud job {job_id} failed: {err_msg}",
                    )
            raise

    # Live monitored Colab execution (studio_render or simulation)
    def _on_session_start(session_id):
        stamp = now()
        with connect(write=True) as db:
            db.execute(
                """UPDATE cloud_jobs
                SET session_id=?, session_active=1, progress_stage='session_started',
                    last_heartbeat=?, last_heartbeat_epoch=?, updated=?
                WHERE workspace=? AND id=?""",
                (session_id, stamp, time.time(), stamp, scope, job_id),
            )

    def _on_session_stop(_session_id, stopped):
        if stopped:
            with connect(write=True) as db:
                db.execute(
                    "UPDATE cloud_jobs SET session_active=0, updated=? WHERE workspace=? AND id=?",
                    (now(), scope, job_id),
                )

    def _on_heartbeat(stage, _payload):
        now_ep = time.time()
        elapsed_now = max(0.0, now_ep - start_epoch)
        level = cloud_watchdog.evaluate_overrun(elapsed_now, policy)["level"]
        stamp = now()
        with connect(write=True) as db:
            db.execute(
                """UPDATE cloud_jobs
                SET progress_stage=COALESCE(?, progress_stage),
                    last_heartbeat=?, last_heartbeat_epoch=?,
                    elapsed_s=?, overrun_level=?, updated=?
                WHERE workspace=? AND id=?""",
                (stage, stamp, now_ep, round(elapsed_now, 3), level, stamp, scope, job_id),
            )

    def _on_alert(kind, severity, message):
        stamp = now()
        level = (
            "hard_timeout"
            if kind == "hard_timeout_killed"
            else ("critical" if severity == "critical" else "warning")
        )
        with connect(write=True) as db:
            _insert_alert(db, scope, job_id, severity, kind, message)
            db.execute(
                "UPDATE cloud_jobs SET overrun_level=?, updated=? WHERE workspace=? AND id=?",
                (level, stamp, scope, job_id),
            )
        cloud_watchdog.notify_user(job_id, severity, message)

    try:
        if spec["task"] == "studio_render":
            summary = cloud_gpu.execute_colab_studio_monitored(
                spec["project"],
                gpu_tier=spec["gpu_tier"],
                device=spec["device"],
                size=spec["size"],
                samples=spec["samples"],
                assembly=spec["assembly"],
                framing=spec["framing"],
                high_mem=spec["high_mem"],
                auth=spec["auth"],
                policy=policy,
                on_session_start=_on_session_start,
                on_session_stop=_on_session_stop,
                on_heartbeat=_on_heartbeat,
                on_alert=_on_alert,
                output=output,
            )
        else:
            summary = cloud_gpu.execute_colab_simulation_monitored(
                spec["project"],
                study=spec["study"],
                compute=spec["compute"],
                native=spec["native"],
                auth=spec.get("auth", "oauth2"),
                policy=policy,
                on_session_start=_on_session_start,
                on_session_stop=_on_session_stop,
                on_heartbeat=_on_heartbeat,
                on_alert=_on_alert,
                output=output,
            )
        elapsed = round(max(0.0, time.time() - start_epoch), 3)
        end_stamp = now()
        safe_receipt = _sanitize_receipt(summary)
        with connect(write=True) as db:
            row_now = _get_row(db, scope, job_id)
            if row_now["status"] != "cancelled":
                db.execute(
                    """UPDATE cloud_jobs
                    SET status='succeeded', progress_stage='complete',
                        elapsed_s=?, receipt=?, session_active=?, updated=?
                    WHERE workspace=? AND id=?""",
                    (
                        elapsed,
                        json.dumps(safe_receipt, sort_keys=True),
                        0 if summary.get("runtime_stopped") else int(row_now["session_active"]),
                        end_stamp,
                        scope,
                        job_id,
                    ),
                )
            result = _public_row(_get_row(db, scope, job_id), include_approval_code=False)
            result["output_directory"] = summary.get("directory")
            return result
    except Exception as exc:
        elapsed = round(max(0.0, time.time() - start_epoch), 3)
        wd = getattr(exc, "watchdog", None)
        wd_status = wd.get("status") if isinstance(wd, dict) else None
        final_status = (
            wd_status if wd_status in ("timed_out", "hung_killed") else "failed"
        )
        err_msg = _sanitize_text(str(exc) or "Cloud GPU execution failed.")
        with connect(write=True) as db:
            row_now = _get_row(db, scope, job_id)
            if row_now["status"] != "cancelled":
                db.execute(
                    """UPDATE cloud_jobs
                    SET status=?, elapsed_s=?, error=?, updated=?
                    WHERE workspace=? AND id=?""",
                    (final_status, elapsed, err_msg, now(), scope, job_id),
                )
                if final_status == "failed":
                    _insert_alert(
                        db,
                        scope,
                        job_id,
                        "warning",
                        "failed",
                        f"Cloud job {job_id} failed: {err_msg}",
                    )
        raise


def kill_job(job_id, *, reason="Cancelled by operator"):
    """Cancel a cloud job and attempt to stop any active Colab runtime session."""
    scope = queue.workspace()
    with connect() as db:
        row = _get_row(db, scope, job_id)
        spec, _inputs = _decode_row(row)
        session_id = row["session_id"]
        session_active = bool(row["session_active"])

    stopped = False
    if session_id and session_active and spec.get("provider") == "colab":
        stopped = _stop_colab_session(session_id, auth=spec.get("auth", "oauth2"))

    stamp = now()
    clean_reason = _sanitize_text(reason or "Cancelled by operator")
    with connect(write=True) as db:
        row = _get_row(db, scope, job_id)
        new_status = (
            "cancelled"
            if row["status"] in ("pending_approval", "approved", "running")
            else row["status"]
        )
        new_active = 0 if stopped else int(row["session_active"])
        db.execute(
            """UPDATE cloud_jobs
            SET status=?, session_active=?, error=?, updated=?
            WHERE workspace=? AND id=?""",
            (new_status, new_active, clean_reason, stamp, scope, job_id),
        )
        _insert_alert(
            db,
            scope,
            job_id,
            "warning",
            "killed",
            f"Job {job_id} cancelled by operator"
            + (" (session stopped)." if stopped else "."),
        )
        return _public_row(_get_row(db, scope, job_id), include_approval_code=False)


def alerts(*, unacknowledged_only=False, job_id=None):
    """List cloud job alerts in the active workspace without creating DB files."""
    scope = queue.workspace()
    args = [scope]
    where = "workspace=?"
    if unacknowledged_only:
        where += " AND acknowledged=0"
    if job_id is not None:
        _identifier(job_id)
        where += " AND job_id=?"
        args.append(job_id)
    with connect() as db:
        if db is None:
            return {"items": [], "unacknowledged": 0, "count": 0}
        rows = db.execute(
            f"SELECT * FROM cloud_alerts WHERE {where} ORDER BY id DESC LIMIT 100",
            args,
        ).fetchall()
        unacked = db.execute(
            "SELECT count(*) FROM cloud_alerts WHERE workspace=? AND acknowledged=0",
            (scope,),
        ).fetchone()[0]
        items = [_alert_dict(r) for r in rows]
        return {
            "items": items,
            "unacknowledged": int(unacked),
            "count": len(items),
        }


def ack_alert(alert_id=None, *, ack_all=False):
    """Acknowledge one alert by ID or all unacknowledged alerts in the active workspace."""
    require(
        (alert_id is not None) != bool(ack_all),
        "Specify either alert_id or ack_all=True.",
    )
    scope = queue.workspace()
    with connect(write=True) as db:
        if ack_all:
            cur = db.execute(
                "UPDATE cloud_alerts SET acknowledged=1 WHERE workspace=? AND acknowledged=0",
                (scope,),
            )
            changed = cur.rowcount
        else:
            require(type(alert_id) is int and alert_id > 0, "Invalid alert ID.")
            cur = db.execute(
                "UPDATE cloud_alerts SET acknowledged=1 WHERE workspace=? AND id=?",
                (scope, alert_id),
            )
            require(cur.rowcount > 0, "Unknown alert in this workspace.")
            changed = cur.rowcount
        remaining = db.execute(
            "SELECT count(*) FROM cloud_alerts WHERE workspace=? AND acknowledged=0",
            (scope,),
        ).fetchone()[0]
        return {"acknowledged": int(changed), "unacknowledged": int(remaining)}


def sweep_lingering(*, now_epoch=None):
    """Detect stale running jobs and lingering active Colab sessions and stop them."""
    now_ts = time.time() if now_epoch is None else float(now_epoch)
    scope = queue.workspace()
    with connect() as db:
        if db is None:
            return {"swept": [], "stopped_sessions": [], "errors": []}
        candidates = db.execute(
            "SELECT * FROM cloud_jobs WHERE workspace=? AND (status='running' OR session_active=1)",
            (scope,),
        ).fetchall()

    swept = []
    stopped_sessions = []
    errors = []
    for row in candidates:
        spec, _inputs = _decode_row(row)
        job_id = row["id"]
        session_id = row["session_id"]
        session_active = bool(row["session_active"])

        if row["status"] == "running":
            last_hb = (
                row["last_heartbeat_epoch"]
                if row["last_heartbeat_epoch"] is not None
                else row["started_epoch"]
            )
            started = row["started_epoch"] if row["started_epoch"] is not None else last_hb
            idle = max(0.0, now_ts - last_hb) if last_hb is not None else 0.0
            elapsed = max(0.0, now_ts - started) if started is not None else 0.0
            over_hard = elapsed >= row["hard_timeout_s"]
            stale_hb = idle >= row["heartbeat_timeout_s"]
            if not (over_hard or stale_hb):
                continue

            stopped = False
            if session_id and session_active and spec.get("provider") == "colab":
                stopped = _stop_colab_session(session_id, auth=spec.get("auth", "oauth2"))

            new_status = "timed_out" if over_hard else "hung_killed"
            kind = "hard_timeout_killed" if over_hard else "hung_killed"
            msg = (
                f"Swept lingering job {job_id} ({new_status}; "
                f"idle={int(idle)}s, elapsed={int(elapsed)}s)."
            )
            stamp = now()
            with connect(write=True) as db:
                db.execute(
                    """UPDATE cloud_jobs
                    SET status=?, session_active=?, elapsed_s=?, overrun_level=?, error=?, updated=?
                    WHERE workspace=? AND id=?""",
                    (
                        new_status,
                        0 if stopped else int(session_active),
                        round(elapsed, 3),
                        "hard_timeout" if over_hard else row["overrun_level"],
                        msg,
                        stamp,
                        scope,
                        job_id,
                    ),
                )
                _insert_alert(db, scope, job_id, "critical", kind, msg)
            cloud_watchdog.notify_user(job_id, "critical", msg)
            swept.append(
                {
                    "job_id": job_id,
                    "status": new_status,
                    "session_stopped": stopped,
                }
            )
            if stopped and session_id:
                stopped_sessions.append(session_id)
        elif session_active and session_id:
            stopped = False
            if spec.get("provider") == "colab":
                stopped = _stop_colab_session(session_id, auth=spec.get("auth", "oauth2"))
            stamp = now()
            with connect(write=True) as db:
                if stopped:
                    db.execute(
                        "UPDATE cloud_jobs SET session_active=0, updated=? WHERE workspace=? AND id=?",
                        (stamp, scope, job_id),
                    )
                    _insert_alert(
                        db,
                        scope,
                        job_id,
                        "warning",
                        "lingering_session_stopped",
                        f"Stopped lingering cloud session for job {job_id}.",
                    )
                else:
                    _insert_alert(
                        db,
                        scope,
                        job_id,
                        "critical",
                        "lingering_session_stop_failed",
                        f"Failed to stop lingering cloud session for job {job_id}.",
                    )
            if stopped:
                stopped_sessions.append(session_id)
            else:
                errors.append({"job_id": job_id, "error": "Unable to stop Colab session."})

    return {
        "swept": swept,
        "stopped_sessions": stopped_sessions,
        "errors": errors,
    }
