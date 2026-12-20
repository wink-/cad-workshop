"""Watchdog estimation, policy thresholds, notifications, and process monitoring for cloud GPU jobs."""

import json
import math
import os
import platform
import re
import subprocess
import sys
import threading
import time
from collections import deque

from .parts.catalog import require

GPU_FACTORS = {
    "H100": 35,
    "A100": 50,
    "G4": 75,
    "L4": 90,
    "T4": 150,
}

DEFAULT_SIZE = (640, 400)
DEFAULT_SAMPLES = 24
_HEARTBEAT_PREFIX = "CAD-HEARTBEAT "


def _parse_size_dims(size):
    if size is None:
        return DEFAULT_SIZE
    if isinstance(size, (list, tuple)) and len(size) == 2:
        w, h = size
    else:
        require(isinstance(size, str), "Size must be formatted as WxH, e.g. 1280x800.")
        match = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", size)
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
    return w, h


def estimate_expected_seconds(
    task,
    *,
    gpu_tier="L4",
    size=None,
    samples=None,
    native=False,
) -> int:
    """Estimate expected cloud runtime in seconds for a supported task."""
    if task == "studio_render":
        require(
            gpu_tier in GPU_FACTORS,
            f"Choose GPU tier from {', '.join(GPU_FACTORS)}.",
        )
        w, h = _parse_size_dims(size)
        if samples is None:
            resolved_samples = DEFAULT_SAMPLES
        else:
            require(
                type(samples) is int and 8 <= samples <= 1024,
                "Samples must be an integer between 8 and 1024.",
            )
            resolved_samples = samples
        raw_s = (
            90.0
            + ((w * h) / (DEFAULT_SIZE[0] * DEFAULT_SIZE[1]))
            * (resolved_samples / float(DEFAULT_SAMPLES))
            * GPU_FACTORS[gpu_tier]
        )
        rounded = int(round(raw_s / 60.0)) * 60
        return max(180, min(3600, rounded))
    if task == "simulation":
        return 900 if native else 180
    raise ValueError(f"Unsupported cloud watchdog task: {task}")


def compute_watchdog_policy(
    expected_s: int,
    *,
    hard_timeout_s=None,
    heartbeat_timeout_s=None,
) -> dict:
    """Compute overrun notice/warn/critical thresholds and hard/heartbeat kill limits."""
    require(
        type(expected_s) is int and 60 <= expected_s <= 10800,
        "expected_s must be an integer between 60 and 10800 seconds.",
    )
    notice_s = max(int(expected_s * 1.5), expected_s + 120)
    warn_s = int(expected_s + min(max(300, expected_s * 0.6), 600))
    critical_s = int(expected_s + min(max(480, expected_s * 0.9), 900))

    if hard_timeout_s is None:
        resolved_hard = int(
            min(expected_s + min(max(720, expected_s * 1.25), 1500), 7200)
        )
    else:
        require(
            type(hard_timeout_s) is int and expected_s <= hard_timeout_s <= 14400,
            "hard_timeout_s must be an integer between expected_s and 14400.",
        )
        resolved_hard = hard_timeout_s

    critical_s = min(critical_s, resolved_hard)
    warn_s = min(warn_s, critical_s)
    notice_s = min(notice_s, warn_s)

    if heartbeat_timeout_s is None:
        resolved_hb = min(max(180, min(expected_s // 2, 360)), resolved_hard)
    else:
        require(
            type(heartbeat_timeout_s) is int
            and 30 <= heartbeat_timeout_s <= resolved_hard,
            "heartbeat_timeout_s must be an integer between 30 and hard_timeout_s.",
        )
        resolved_hb = heartbeat_timeout_s

    return {
        "expected_s": expected_s,
        "notice_s": notice_s,
        "warn_s": warn_s,
        "critical_s": critical_s,
        "hard_timeout_s": resolved_hard,
        "heartbeat_timeout_s": resolved_hb,
    }


def evaluate_overrun(elapsed_s: float, policy: dict) -> dict:
    """Classify current elapsed runtime against a watchdog policy."""
    require(
        isinstance(elapsed_s, (int, float))
        and not isinstance(elapsed_s, bool)
        and math.isfinite(elapsed_s),
        "elapsed_s must be a finite number.",
    )
    elapsed = max(0.0, float(elapsed_s))
    expected = float(policy["expected_s"])
    overrun = max(0.0, elapsed - expected)
    ratio = elapsed / expected if expected > 0 else 0.0

    if elapsed >= policy["hard_timeout_s"]:
        level = "hard_timeout"
        msg = (
            f"Hard timeout reached: {int(elapsed)}s >= {policy['hard_timeout_s']}s "
            f"(expected {policy['expected_s']}s)."
        )
    elif elapsed >= policy["critical_s"]:
        level = "critical"
        msg = (
            f"Critical overrun: {int(elapsed)}s elapsed vs {policy['expected_s']}s "
            f"expected (hard kill at {policy['hard_timeout_s']}s)."
        )
    elif elapsed >= policy["warn_s"]:
        level = "warning"
        msg = (
            f"Overrun warning: {int(elapsed)}s elapsed vs {policy['expected_s']}s "
            f"expected ({ratio:.2f}x)."
        )
    elif elapsed >= policy["notice_s"]:
        level = "notice"
        msg = (
            f"Overrun notice: {int(elapsed)}s elapsed vs {policy['expected_s']}s "
            f"expected."
        )
    else:
        level = "none"
        msg = f"Within expected runtime ({int(elapsed)}s / {policy['expected_s']}s)."

    return {
        "level": level,
        "notify": level in ("warning", "critical", "hard_timeout"),
        "elapsed_s": round(elapsed, 3),
        "overrun_s": round(overrun, 3),
        "ratio": round(ratio, 4),
        "message": msg,
    }


def notify_user(job_id: str, severity: str, message: str) -> dict:
    """Log concise alert to stderr and send a generic non-blocking Windows toast on warning/critical."""
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(job_id))[:32] or "unknown"
    safe_sev = str(severity).strip().lower()
    clean_msg = re.sub(r"[\r\n]+", " ", str(message)).strip()[:240]
    print(
        f"[cloud-watchdog] job={safe_id} severity={safe_sev}: {clean_msg}",
        file=sys.stderr,
        flush=True,
    )

    desktop_notified = False
    is_windows = sys.platform == "win32" or platform.system() == "Windows"
    if (
        is_windows
        and os.environ.get("CAD_DISABLE_DESKTOP_NOTIFY") != "1"
        and safe_sev in ("warning", "critical")
    ):
        title = f"CAD Workshop cloud job {safe_id}"
        body = (
            "Cloud GPU job reached critical overrun or was terminated."
            if safe_sev == "critical"
            else "Cloud GPU job exceeded expected runtime threshold."
        )
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; "
            "$n.Icon = [System.Drawing.SystemIcons]::Warning; "
            "$n.Visible = $true; "
            f"$n.ShowBalloonTip(5000, '{title}', '{body}', "
            "[System.Windows.Forms.ToolTipIcon]::Warning); "
            "Start-Sleep -Seconds 6; $n.Dispose()"
        )
        try:
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    ps_script,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            desktop_notified = True
        except Exception:
            desktop_notified = False

    return {
        "job_id": safe_id,
        "severity": safe_sev,
        "stderr_logged": True,
        "desktop_notified": desktop_notified,
    }


def _terminate_process(proc, reader_thread):
    try:
        if proc.poll() is None:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    if proc.stdout is not None:
        try:
            proc.stdout.close()
        except OSError:
            pass
    reader_thread.join(timeout=2)


def run_monitored_command(
    cmd,
    *,
    policy,
    on_heartbeat=None,
    on_alert=None,
    poll_interval_s=1.0,
    clock=time.monotonic,
) -> dict:
    """Run a subprocess with stdout/heartbeat parsing and watchdog kill enforcement."""
    lock = threading.Lock()
    start = float(clock())
    state = {
        "last_activity": start,
        "last_stage": None,
        "tail": deque(maxlen=60),
    }
    reader_done = threading.Event()

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf8",
        errors="replace",
        bufsize=1,
    )

    def _read_stdout():
        try:
            if proc.stdout is None:
                return
            try:
                for raw_line in proc.stdout:
                    now = float(clock())
                    line = raw_line.rstrip("\r\n")
                    hb_stage = None
                    hb_payload = None
                    stripped = line.strip()
                    if stripped.startswith(_HEARTBEAT_PREFIX):
                        try:
                            parsed = json.loads(stripped[len(_HEARTBEAT_PREFIX) :])
                            if isinstance(parsed, dict):
                                hb_payload = parsed
                                stage_val = parsed.get("stage")
                                if isinstance(stage_val, str) and stage_val.strip():
                                    hb_stage = stage_val.strip()
                        except ValueError:
                            hb_payload = None
                    with lock:
                        state["last_activity"] = now
                        if hb_stage is not None:
                            state["last_stage"] = hb_stage
                        if line:
                            state["tail"].append(line)
                    if hb_payload is not None and on_heartbeat is not None:
                        try:
                            on_heartbeat(hb_stage, hb_payload)
                        except Exception:
                            pass
            except (OSError, ValueError):
                pass
        finally:
            reader_done.set()

    reader_thread = threading.Thread(target=_read_stdout, daemon=True)
    reader_thread.start()

    fired_alerts = set()
    status = "failed"
    last_checked = start

    try:
        while True:
            rc = proc.poll()
            if rc is not None and reader_done.is_set():
                status = "succeeded" if rc == 0 else "failed"
                last_checked = float(clock())
                break

            now = float(clock())
            last_checked = now
            elapsed = max(0.0, now - start)
            with lock:
                idle = max(0.0, now - state["last_activity"])

            overrun = evaluate_overrun(elapsed, policy)
            if elapsed >= policy["hard_timeout_s"]:
                _terminate_process(proc, reader_thread)
                status = "timed_out"
                if on_alert is not None and "hard_timeout_killed" not in fired_alerts:
                    fired_alerts.add("hard_timeout_killed")
                    try:
                        on_alert("hard_timeout_killed", "critical", overrun["message"])
                    except Exception:
                        pass
                break

            if idle >= policy["heartbeat_timeout_s"]:
                _terminate_process(proc, reader_thread)
                status = "hung_killed"
                if on_alert is not None and "hung_killed" not in fired_alerts:
                    fired_alerts.add("hung_killed")
                    try:
                        on_alert(
                            "hung_killed",
                            "critical",
                            f"No output or heartbeat for {int(idle)}s "
                            f"(limit {policy['heartbeat_timeout_s']}s).",
                        )
                    except Exception:
                        pass
                break

            level = overrun["level"]
            if level in ("warning", "critical") and level not in fired_alerts:
                fired_alerts.add(level)
                if on_alert is not None:
                    kind = (
                        "overrun_warning"
                        if level == "warning"
                        else "overrun_critical"
                    )
                    try:
                        on_alert(kind, level, overrun["message"])
                    except Exception:
                        pass

            if rc is not None:
                reader_done.wait(0.2)
                if reader_done.is_set():
                    status = "succeeded" if rc == 0 else "failed"
                    last_checked = float(clock())
                    break

            reader_done.wait(max(0.01, float(poll_interval_s)))
    finally:
        if proc.poll() is None:
            _terminate_process(proc, reader_thread)
        else:
            reader_thread.join(timeout=2)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

    elapsed_s = max(0.0, last_checked - start)
    with lock:
        last_stage = state["last_stage"]
        stdout_tail = "\n".join(state["tail"])[-4000:]

    return {
        "returncode": proc.returncode,
        "status": status,
        "elapsed_s": round(elapsed_s, 3),
        "last_stage": last_stage,
        "stdout_tail": stdout_tail,
    }
