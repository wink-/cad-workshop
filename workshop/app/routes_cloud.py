"""Approval-gated cloud GPU job route handlers for the local Web Studio."""

import base64
import json
import re
import subprocess
import threading

from .. import core
from ..parts.catalog import require

CLOUD_JOB_ACTIONS = (
    "status",
    "list",
    "usage",
    "preview",
    "propose",
    "approve",
    "reject",
    "run",
    "kill",
    "sweep",
    "alerts",
    "ack-alert",
)
CLOUD_JOB_FIELDS = (
    "id",
    "job_id",
    "project",
    "task",
    "provider",
    "gpu_tier",
    "device",
    "size",
    "samples",
    "assembly",
    "framing",
    "high_mem",
    "spot",
    "auth",
    "compute",
    "study",
    "native",
    "requested_by",
    "status",
    "human_action_required",
    "approved_by",
    "approved_at",
    "rejected_reason",
    "revision",
    "source_sha256",
    "record_sha256",
    "live_sha256",
    "expected_s",
    "notice_s",
    "warn_s",
    "critical_s",
    "hard_timeout_s",
    "heartbeat_timeout_s",
    "session_id",
    "session_active",
    "progress_stage",
    "last_heartbeat",
    "started_at",
    "elapsed_s",
    "overrun_level",
    "error",
    "created",
    "updated",
)
CLOUD_RECEIPT_FIELDS = (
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
    "output_name",
    "batch_job_id",
    "gcs_output_uri",
    "watchdog",
)
CLOUD_PROPOSE_KEYS = frozenset(
    {
        "op",
        "action",
        "project",
        "task",
        "provider",
        "gpu_tier",
        "device",
        "size",
        "samples",
        "assembly",
        "framing",
        "high_mem",
        "spot",
        "auth",
        "study",
        "native",
        "compute",
        "expected_minutes",
        "expected_s",
        "hard_timeout_s",
        "heartbeat_timeout_s",
    }
)

# Maps action -> (exact_match, allowed_keys, required_keys, error_message)
_CLOUD_ACTION_SCHEMAS = {
    "status": (
        True,
        frozenset({"op", "action"}),
        frozenset(),
        "Cloud GPU status accepts no extra options.",
    ),
    "list": (
        False,
        frozenset({"op", "action", "project"}),
        frozenset(),
        "Unexpected cloud job list options.",
    ),
    "usage": (
        False,
        frozenset({"op", "action", "auth"}),
        frozenset(),
        "Unexpected cloud usage options.",
    ),
    "preview": (
        True,
        frozenset({"op", "action", "job_id"}),
        frozenset(),
        "Unexpected cloud preview options.",
    ),
    "propose": (
        False,
        CLOUD_PROPOSE_KEYS,
        frozenset(),
        "Unexpected cloud job proposal options.",
    ),
    "approve": (
        True,
        frozenset({"op", "action", "job_id", "approval_code"}),
        frozenset(),
        "Unexpected cloud job approval options.",
    ),
    "reject": (
        False,
        frozenset({"op", "action", "job_id", "reason"}),
        frozenset({"job_id"}),
        "Unexpected cloud job reject options.",
    ),
    "kill": (
        False,
        frozenset({"op", "action", "job_id", "reason"}),
        frozenset({"job_id"}),
        "Unexpected cloud job kill options.",
    ),
    "run": (
        False,
        frozenset({"op", "action", "job_id", "force_stage_only"}),
        frozenset({"job_id"}),
        "Unexpected cloud job run options.",
    ),
    "sweep": (
        True,
        frozenset({"op", "action"}),
        frozenset(),
        "Cloud job sweep accepts no extra options.",
    ),
    "alerts": (
        False,
        frozenset({"op", "action", "unacknowledged_only", "job_id"}),
        frozenset(),
        "Unexpected cloud alert options.",
    ),
    "ack-alert": (
        False,
        frozenset({"op", "action", "alert_id", "ack_all"}),
        frozenset(),
        "Unexpected cloud alert acknowledgement options.",
    ),
}

_PROPOSE_STR_KEYS = (
    "task",
    "provider",
    "gpu_tier",
    "device",
    "auth",
    "study",
    "compute",
)
_PROPOSE_BOOL_KEYS = ("assembly", "framing", "high_mem", "spot", "native")
_PROPOSE_INT_KEYS = ("samples", "expected_s", "hard_timeout_s", "heartbeat_timeout_s")


def _safe_cloud_job(job, cloud_jobs_mod):
    """Project safe browser fields for a cloud GPU job without host paths."""
    projected = {key: job.get(key) for key in CLOUD_JOB_FIELDS}
    projected["approval_code"] = (
        job.get("approval_code")
        if job.get("status") == "pending_approval"
        else None
    )
    projected["error"] = cloud_jobs_mod._sanitize_text(projected.get("error"))
    projected["rejected_reason"] = cloud_jobs_mod._sanitize_text(
        projected.get("rejected_reason")
    )
    receipt = job.get("receipt")
    projected["receipt"] = (
        {k: receipt[k] for k in CLOUD_RECEIPT_FIELDS if k in receipt}
        if isinstance(receipt, dict)
        else None
    )
    return projected


def _safe_cloud_alert(alert, cloud_jobs_mod):
    """Project safe browser fields for a cloud GPU alert without host paths."""
    return {
        "id": alert.get("id"),
        "job_id": alert.get("job_id"),
        "severity": alert.get("severity"),
        "kind": alert.get("kind"),
        "message": cloud_jobs_mod._sanitize_text(alert.get("message")),
        "created": alert.get("created"),
        "acknowledged": bool(alert.get("acknowledged")),
    }


def _collect_propose_kwargs(q):
    kwargs = {}
    for key in _PROPOSE_STR_KEYS:
        if key in q and q[key] is not None:
            require(
                isinstance(q[key], str),
                f"Invalid {key.replace('_', ' ')} option.",
            )
            kwargs[key] = q[key]
    for key in _PROPOSE_BOOL_KEYS:
        if key in q:
            require(
                type(q[key]) is bool,
                f"{key.replace('_', ' ')} must be a boolean.",
            )
            kwargs[key] = q[key]
    if "size" in q and q["size"] is not None:
        require(
            isinstance(q["size"], (str, list)),
            "Size must be formatted as WxH, e.g. 1280x800.",
        )
        kwargs["size"] = q["size"]
    for key in _PROPOSE_INT_KEYS:
        if key in q and q[key] is not None:
            require(
                type(q[key]) is int,
                f"{key.replace('_', ' ')} must be a whole number.",
            )
            kwargs[key] = q[key]
    if "expected_minutes" in q and q["expected_minutes"] is not None:
        require(
            isinstance(q["expected_minutes"], (int, float))
            and type(q["expected_minutes"]) is not bool,
            "Expected minutes must be a number.",
        )
        kwargs["expected_minutes"] = q["expected_minutes"]
    return kwargs


def _preview_cloud_render(session, q, cloud_jobs, records):
    job_id = q.get("job_id")
    require(isinstance(job_id, str), "Invalid cloud job ID.")
    session.guard_workspace()
    job = cloud_jobs.show(job_id)
    require(
        job.get("status") == "succeeded" and job.get("task") == "studio_render",
        "Preview is only available for succeeded studio render jobs.",
    )
    receipt = job.get("receipt") or {}
    output_name = receipt.get("output_name") if isinstance(receipt, dict) else None
    require(
        isinstance(output_name, str)
        and bool(re.fullmatch(r"studio-cloud-\d{8}-\d{6}-\d{6}Z", output_name)),
        "Cloud render output directory is not available.",
    )
    project_name = job.get("project")
    require(isinstance(project_name, str), "Invalid project name.")
    core.valid_name(project_name)
    projects_root = records.regular(session.projects, True)
    project_dir = records.regular(projects_root / project_name, True)
    out_root = records.regular(project_dir / "out", True)
    out_dir = records.regular(out_root / output_name, True)

    max_png_bytes = 8 * 1024 * 1024

    def _png_data_url(filename):
        file_path = records.regular(out_dir / filename)
        require(
            file_path.stat().st_size <= max_png_bytes,
            f"{filename} exceeds 8 MiB preview limit.",
        )
        raw = file_path.read_bytes()
        require(
            len(raw) <= max_png_bytes,
            f"{filename} exceeds 8 MiB preview limit.",
        )
        return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")

    hero_data_url = _png_data_url("hero.png")
    detail_data_url = _png_data_url("detail.png")
    checks_path = records.regular(out_dir / "checks.json")
    require(
        checks_path.stat().st_size <= 2_000_000,
        "checks.json exceeds preview limit.",
    )
    checks_doc = json.loads(checks_path.read_bytes())
    require(isinstance(checks_doc, dict), "Invalid checks.json format.")
    cloud_meta = (
        checks_doc.get("cloud") if isinstance(checks_doc.get("cloud"), dict) else {}
    )
    session.guard_workspace()
    return {
        "job_id": job.get("job_id"),
        "project": project_name,
        "output_name": output_name,
        "hero_data_url": hero_data_url,
        "detail_data_url": detail_data_url,
        "gpu_info": (
            cloud_meta.get("gpu_info")
            if cloud_meta.get("gpu_info") is not None
            else receipt.get("gpu_info")
        ),
        "device": (
            checks_doc.get("device")
            or cloud_meta.get("device")
            or receipt.get("device")
            or job.get("device")
        ),
        "size": (
            cloud_meta.get("size") or receipt.get("size") or job.get("size")
        ),
        "samples": (
            cloud_meta.get("samples")
            if cloud_meta.get("samples") is not None
            else (
                receipt.get("samples")
                if receipt.get("samples") is not None
                else job.get("samples")
            )
        ),
        "checks": (
            checks_doc.get("checks")
            if isinstance(checks_doc.get("checks"), dict)
            else (
                receipt.get("checks")
                if isinstance(receipt.get("checks"), dict)
                else {}
            )
        ),
        "metrics": (
            checks_doc.get("metrics")
            if isinstance(checks_doc.get("metrics"), dict)
            else {}
        ),
    }


def _handle_cloud_jobs(session, q, projects_mod):
    """Dispatch approval-gated cloud GPU operations for the local Studio UI."""
    action = q.get("action")
    require(
        isinstance(action, str) and action in _CLOUD_ACTION_SCHEMAS,
        "Choose a cloud GPU job action.",
    )
    exact, allowed, required, err_msg = _CLOUD_ACTION_SCHEMAS[action]
    keys = q.keys()
    if exact:
        require(keys == allowed, err_msg)
    else:
        require(keys <= allowed and required <= keys, err_msg)

    if session.demo:
        if action in ("status", "list", "alerts"):
            return {
                "demo": True,
                "items": [],
                "counts": {},
                "alerts": [],
                "unacknowledged_alerts": 0,
            }
        if action == "usage":
            return {"demo": True, "available": False}
        raise ValueError("Open a personal session to manage cloud GPU jobs.")

    from .. import cloud_gpu, cloud_jobs, simulation
    from ..review import records

    try:
        if action == "status":
            data = cloud_gpu.status()
            session.guard_workspace()
            return {
                "demo": False,
                "studies": list(simulation.STUDIES),
                **data,
            }

        if action == "list":
            project = q.get("project")
            if project is not None:
                require(isinstance(project, str), "Select a project.")
                core.valid_name(project)
            data = cloud_jobs.listing(
                project=project,
                include_alerts=True,
                include_approval_code=True,
            )
            session.guard_workspace()
            return {
                "demo": False,
                "counts": data.get("counts", {}),
                "items": [
                    _safe_cloud_job(item, cloud_jobs)
                    for item in data.get("items", [])[:50]
                ],
                "alerts": [
                    _safe_cloud_alert(alert, cloud_jobs)
                    for alert in data.get("alerts", [])[:100]
                ],
                "unacknowledged_alerts": int(
                    data.get("unacknowledged_alerts", 0)
                ),
            }

        if action == "usage":
            auth = q.get("auth", "oauth2")
            require(
                isinstance(auth, str) and auth in cloud_gpu.AUTH_MODES,
                "Choose auth mode oauth2 or adc.",
            )
            session.guard_workspace()
            try:
                data = cloud_gpu.colab_usage(auth=auth)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                return {
                    "available": False,
                    "balance_cu": None,
                    "usage_rate_per_hr": None,
                    "active_assignments": None,
                    "error": cloud_jobs._sanitize_text(str(exc))
                    or "Unable to check Colab CU balance.",
                }
            session.guard_workspace()
            return {
                "available": bool(data.get("available", True)),
                "balance_cu": data.get("balance_cu"),
                "usage_rate_per_hr": data.get("usage_rate_per_hr"),
                "active_assignments": data.get("active_assignments"),
            }

        if action == "preview":
            return _preview_cloud_render(session, q, cloud_jobs, records)

        if action == "propose":
            project = q.get("project")
            require(isinstance(project, str), "Select a project.")
            projects_mod.folder_at(session.projects, project)
            kwargs = _collect_propose_kwargs(q)
            job = cloud_jobs.propose(project, **kwargs, requested_by="human")
            session.guard_workspace()
            return {"job": _safe_cloud_job(job, cloud_jobs)}

        if action == "approve":
            job_id = q.get("job_id")
            approval_code = q.get("approval_code")
            require(isinstance(job_id, str), "Invalid cloud job ID.")
            require(isinstance(approval_code, str), "Approval code is required.")
            job = cloud_jobs.approve(
                job_id,
                approval_code=approval_code,
                approved_by="human-studio",
            )
            session.guard_workspace()
            return {"job": _safe_cloud_job(job, cloud_jobs)}

        if action in ("reject", "kill"):
            job_id = q.get("job_id")
            require(isinstance(job_id, str), "Invalid cloud job ID.")
            reason = q.get("reason")
            if reason is not None:
                label = "rejection" if action == "reject" else "cancellation"
                require(
                    isinstance(reason, str) and len(reason) <= 300,
                    f"Enter a {label} reason up to 300 characters.",
                )
            if action == "reject":
                job = cloud_jobs.reject(job_id, reason=reason or "")
            else:
                job = cloud_jobs.kill_job(
                    job_id, reason=reason or "Cancelled by operator"
                )
            session.guard_workspace()
            return {"job": _safe_cloud_job(job, cloud_jobs)}

        if action == "run":
            job_id = q.get("job_id")
            require(isinstance(job_id, str), "Invalid cloud job ID.")
            if "force_stage_only" in q:
                require(
                    type(q["force_stage_only"]) is bool,
                    "force_stage_only must be a boolean.",
                )
            force_stage_only = bool(q.get("force_stage_only", False))
            job = cloud_jobs.show(job_id)
            require(
                job.get("status") == "approved",
                f"Cloud job {job_id} has status '{job.get('status')}'; only approved jobs may run.",
            )
            for active_id in [
                k for k, thread in session.cloud_runs.items() if not thread.is_alive()
            ]:
                session.cloud_runs.pop(active_id, None)
            require(
                job_id not in session.cloud_runs,
                f"Cloud job {job_id} is already running.",
            )
            session.guard_workspace()

            def _runner():
                try:
                    cloud_jobs.run_approved(
                        job_id,
                        force_stage_only=force_stage_only,
                    )
                except Exception:  # noqa: BLE001 - cloud_jobs records sanitized failure state in SQLite
                    pass

            thread = threading.Thread(
                target=_runner,
                name=f"cad-cloud-{job_id}",
                daemon=True,
            )
            session.cloud_runs[job_id] = thread
            thread.start()
            return {"started": True, "job": _safe_cloud_job(job, cloud_jobs)}

        if action == "sweep":
            res = cloud_jobs.sweep_lingering()
            session.guard_workspace()
            return {
                "swept": res.get("swept", []),
                "stopped_sessions": res.get("stopped_sessions", []),
                "errors": [
                    {
                        "job_id": err.get("job_id"),
                        "error": cloud_jobs._sanitize_text(err.get("error")),
                    }
                    for err in res.get("errors", [])
                ],
            }

        if action == "alerts":
            unacked_only = q.get("unacknowledged_only", False)
            require(
                type(unacked_only) is bool,
                "unacknowledged_only must be a boolean.",
            )
            job_id = q.get("job_id")
            if job_id is not None:
                require(isinstance(job_id, str), "Invalid cloud job ID.")
            res = cloud_jobs.alerts(
                unacknowledged_only=unacked_only,
                job_id=job_id,
            )
            session.guard_workspace()
            return {
                "demo": False,
                "items": [
                    _safe_cloud_alert(alert, cloud_jobs)
                    for alert in res.get("items", [])[:100]
                ],
                "unacknowledged": int(res.get("unacknowledged", 0)),
                "count": int(res.get("count", 0)),
            }

        # action == "ack-alert"
        ack_all = q.get("ack_all", False)
        require(type(ack_all) is bool, "ack_all must be a boolean.")
        alert_id = q.get("alert_id")
        if alert_id is not None:
            require(
                type(alert_id) is int and alert_id > 0,
                "Invalid alert ID.",
            )
        res = cloud_jobs.ack_alert(alert_id=alert_id, ack_all=ack_all)
        session.guard_workspace()
        return {
            "acknowledged": int(res.get("acknowledged", 0)),
            "unacknowledged": int(res.get("unacknowledged", 0)),
        }
    except ValueError as exc:
        raise ValueError(
            cloud_jobs._sanitize_text(str(exc)) or "Cloud GPU request failed."
        ) from None
    except OSError:
        raise ValueError(
            "Cannot access cloud GPU jobs. Check cad jobs cloud-gpu list."
        ) from None
