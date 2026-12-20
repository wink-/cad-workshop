"""Colab & Cloud Batch simulation staging, execution, verification, and publishing."""

import hashlib
import io
import json
import re
import secrets
import shutil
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
    CAD_WORKSHOP_PINNED_REVISION,
    PROVIDERS,
    REMOTE_SIM_RUNNER,
    SIM_BUNDLE_SCHEMA,
    SIM_COMPUTE_PROFILES,
    SIM_RESULT_SCHEMA,
    _sim_batch_spec,
)
from .benchmark import write
from .parts.catalog import require
from .review import records

_colab_base_args = _cg._colab_base_args
validate_output_dir = _cg.validate_output_dir


def _raise_watchdog_failure(*args, **kwargs):
    return _cg._raise_watchdog_failure(*args, **kwargs)

def _build_sim_bundle(folder, *, study, native=False):
    from . import simulation

    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    simulation.compatible(folder, study)
    study_path = folder / "src" / f"{study}.toml"
    require(
        study_path.is_file(),
        f"Missing {study_path.name}. Initialize first with: ./cad simulate {folder.name} --study {study} --init",
    )
    rec = records.read(folder)
    intent.checked(rec)

    design_bytes = records.regular(folder / "design.toml").read_bytes()
    study_bytes = records.regular(study_path).read_bytes()
    payloads = {
        "design.toml": design_bytes,
        f"{study}.toml": study_bytes,
    }
    manifest = {
        "schema": SIM_BUNDLE_SCHEMA,
        "study": study,
        "native": bool(native),
        "revision": rec.directory.name,
        "solver_compute_class": "cpu_primary",
        "files": {name: records.sha(raw) for name, raw in payloads.items()},
    }
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for name, raw in payloads.items():
            zf.writestr(name, raw)
        zf.writestr(
            "bundle_manifest.json",
            json.dumps(manifest, sort_keys=True, indent=2).encode("utf8"),
        )
    return buf.getvalue(), {
        "design_sha256": manifest["files"]["design.toml"],
        "study_sha256": manifest["files"][f"{study}.toml"],
        "revision": rec.directory.name,
    }


def stage_simulation(
    project_name,
    *,
    study,
    provider,
    compute="CPU",
    native=False,
    spot=False,
    output=None,
):
    """Stage an offline cloud simulation bundle without submitting."""
    require(provider in PROVIDERS, f"Choose cloud provider from {', '.join(PROVIDERS)}.")
    from . import simulation

    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    require(
        compute in SIM_COMPUTE_PROFILES,
        f"Choose compute profile from {', '.join(SIM_COMPUTE_PROFILES)}.",
    )
    if output is not None:
        validate_output_dir(output)

    folder = records.project(project_name)
    bundle_bytes, _meta = _build_sim_bundle(folder, study=study, native=native)

    profile = SIM_COMPUTE_PROFILES[compute]
    runner_src = REMOTE_SIM_RUNNER
    readme = "\n".join(
        [
            f"# Staged Cloud Simulation Kit ({provider} · {study})",
            "",
            "Nothing has been submitted. `solver_compute_class`: `cpu_primary`.",
            "",
            f"- **Selected compute profile**: `{compute}` ({profile['gcp_machine_type']})",
            f"- **Note**: {profile['note']}",
            "- Stock Gmsh, CalculiX, OpenFOAM, Elmer, and EnergyPlus do not use GPU CUDA cores.",
            "",
        ]
    )
    files = {
        "sim_bundle.zip": bundle_bytes,
        "run_cloud_sim.py": runner_src,
        "README.md": readme,
    }
    if provider == "colab":
        nb = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "kernelspec": {
                    "name": "python3",
                    "display_name": "Python 3",
                    "language": "python",
                }
            },
            "cells": [
                {"cell_type": "markdown", "id": "intro", "metadata": {}, "source": readme},
                {
                    "cell_type": "code",
                    "id": "run",
                    "metadata": {},
                    "execution_count": None,
                    "outputs": [],
                    "source": "import subprocess, sys\nsubprocess.run([sys.executable, 'run_cloud_sim.py'], check=True)\n",
                },
            ],
        }
        files["sim_cloud.ipynb"] = json.dumps(nb, indent=2) + "\n"
    else:
        files["batch.json"] = (
            json.dumps(_sim_batch_spec(compute, spot=spot), indent=2) + "\n"
        )

    dest = write(files, "cloud-sim", output)
    digests = {
        name: hashlib.sha256(
            val if isinstance(val, bytes) else val.encode("utf8")
        ).hexdigest()
        for name, val in files.items()
    }
    return {
        "submitted": False,
        "provider": provider,
        "study": study,
        "compute": compute,
        "native": bool(native),
        "spot": bool(spot) if provider == "gcp-batch" else False,
        "solver_compute_class": "cpu_primary",
        "bundle_sha256": digests["sim_bundle.zip"],
        "sha256": digests,
        "directory": str(dest),
    }


def _safe_extract_sim_archive(archive_path, dest_dir):
    path = records.regular(Path(archive_path))
    require(
        0 < path.stat().st_size <= _cg.MAX_ARCHIVE_BYTES,
        "Cloud simulation archive exceeds size bounds.",
    )
    archive_sha = records.sha(path.read_bytes())
    dest_root = dest_dir.resolve()
    files = set()
    total_bytes = 0
    with ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            require(
                bool(name)
                and not name.startswith("/")
                and "\\" not in name
                and ":" not in name
                and ".." not in Path(name).parts,
                f"Unsafe member in cloud simulation archive: {name}",
            )
            require(
                ((info.external_attr >> 16) & 0o170000) != 0o120000,
                f"Symlink member rejected in cloud simulation archive: {name}",
            )
            target = (dest_root / name).resolve()
            require(
                target.is_relative_to(dest_root) and target != dest_root,
                f"Invalid archive member path: {name}",
            )
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            require(name not in files, f"Duplicate member in archive: {name}")
            raw = zf.read(info)
            total_bytes += len(raw)
            require(
                total_bytes <= _cg.MAX_ARCHIVE_BYTES * 4,
                "Cloud simulation archive uncompressed size exceeds bounds.",
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            files.add(name)
    return archive_sha, files


def verify_and_publish_simulation(
    project_name,
    archive_path,
    *,
    study,
    native=False,
    output=None,
    provider=None,
    compute=None,
    runtime_stopped=None,
) -> dict:
    """Cryptographically verify a cloud simulation result ZIP and publish to out/."""
    from . import simulation

    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    if output is not None:
        validate_output_dir(Path(output))

    folder = records.project(project_name)
    simulation.compatible(folder, study)
    study_path = folder / "src" / f"{study}.toml"
    require(
        study_path.is_file(),
        f"Missing {study_path.name}. Initialize first with: ./cad simulate {project_name} --study {study} --init",
    )
    expected_design_sha = records.sha(records.regular(folder / "design.toml").read_bytes())
    expected_study_sha = records.sha(records.regular(study_path).read_bytes())

    with TemporaryDirectory(prefix="cad-cloud-sim-verify-") as tmp:
        root = Path(tmp)
        archive_sha, extracted = _safe_extract_sim_archive(archive_path, root)
        require(
            "sim_manifest.json" in extracted,
            "Cloud simulation archive missing sim_manifest.json.",
        )
        manifest = intent.decode((root / "sim_manifest.json").read_bytes())
        require(
            manifest.get("schema") == SIM_RESULT_SCHEMA,
            "Unsupported cloud simulation manifest schema.",
        )
        require(
            manifest.get("study") == study,
            "Cloud simulation archive study mismatch.",
        )
        if native:
            require(
                bool(manifest.get("native")),
                "Cloud simulation did not run the native solver.",
            )
        require(
            manifest.get("design_sha256") == expected_design_sha,
            "Cloud simulation result does not match the current design.toml.",
        )
        require(
            manifest.get("study_sha256") == expected_study_sha,
            f"Cloud simulation result does not match the current src/{study}.toml.",
        )
        manifest_files = manifest.get("files")
        require(
            isinstance(manifest_files, dict) and bool(manifest_files),
            "Cloud simulation manifest missing file inventory.",
        )
        payload_names = extracted - {"sim_manifest.json"}
        require(
            set(manifest_files) == payload_names,
            "Cloud simulation manifest file inventory mismatch.",
        )
        for rel, expected_sha in manifest_files.items():
            require(
                rel != "cloud_meta.json",
                "Unexpected cloud_meta.json in simulation archive.",
            )
            actual_sha = records.sha((root / rel).read_bytes())
            require(
                actual_sha == expected_sha,
                f"Cloud simulation integrity check failed for {rel}.",
            )

        require(
            "results.json" in manifest_files and (root / "results.json").is_file(),
            "Cloud simulation archive missing results.json.",
        )
        try:
            results_data = json.loads((root / "results.json").read_text(encoding="utf8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("Invalid results.json in cloud simulation archive.") from exc
        require(
            isinstance(results_data, dict),
            "Invalid results.json in cloud simulation archive.",
        )
        json.dumps(results_data, allow_nan=False)

        require(
            records.sha(records.regular(folder / "design.toml").read_bytes())
            == expected_design_sha
            and records.sha(records.regular(study_path).read_bytes())
            == expected_study_sha,
            "Design or study settings changed during cloud simulation.",
        )

        cloud_meta = {
            "schema": SIM_RESULT_SCHEMA,
            "execution": "cloud",
            "provider": provider or "imported",
            "compute": compute,
            "study": study,
            "native": bool(manifest.get("native")),
            "runtime_stopped": runtime_stopped,
            "design_sha256": expected_design_sha,
            "study_sha256": expected_study_sha,
            "result_sha256": archive_sha,
        }
        (root / "cloud_meta.json").write_text(
            json.dumps(cloud_meta, indent=2, allow_nan=False) + "\n",
            encoding="utf8",
        )

        dest = (
            Path(output)
            if output is not None
            else folder
            / "out"
            / datetime.now(UTC).strftime(f"sim-cloud-{study}-%Y%m%d-%H%M%S-%fZ")
        )
        require(
            not dest.exists() and not dest.is_symlink(),
            "Choose an unused output folder.",
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent) as stage_tmp:
            stage = Path(stage_tmp) / "ready"
            shutil.copytree(root, stage)
            require(not dest.exists(), "Output folder appeared during simulation publish.")
            stage.rename(dest)

    return {
        "directory": str(dest),
        "execution": "cloud",
        "provider": provider or "imported",
        "compute": compute,
        "study": study,
        "native": bool(manifest.get("native")),
        "runtime_stopped": runtime_stopped,
        "solver_compute_class": "cpu_primary",
        "engine": results_data.get("engine"),
        "metrics": results_data.get("metrics"),
        "checks": results_data.get("checks"),
        "result_sha256": archive_sha,
    }


def execute_colab_simulation_monitored(
    project_name,
    *,
    study,
    compute="CPU",
    native=False,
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
) -> dict:
    """Run a watchdog-monitored engineering simulation on Colab and always stop the runtime."""
    from . import simulation

    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    require(
        compute in SIM_COMPUTE_PROFILES,
        f"Choose compute profile from {', '.join(SIM_COMPUTE_PROFILES)}.",
    )
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    if output is not None:
        validate_output_dir(Path(output))

    if policy is None:
        est_s = (
            expected_s
            if expected_s is not None
            else cloud_watchdog.estimate_expected_seconds(
                "simulation", native=bool(native)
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
    bundle_bytes, _meta = _build_sim_bundle(folder, study=study, native=native)

    session = f"cad-sim-{secrets.token_hex(4)}"
    session_started = False
    runtime_stopped = False

    with TemporaryDirectory(prefix="cad-colab-sim-") as tmp:
        root = Path(tmp)
        local_bundle = root / "sim_bundle.zip"
        local_runner = root / "run_cloud_sim.py"
        local_result = root / "cad_sim_result.zip"
        local_bundle.write_bytes(bundle_bytes)
        local_runner.write_text(REMOTE_SIM_RUNNER, encoding="utf8", newline="\n")

        try:
            new_args = ["new", "-s", session]
            colab_gpu = SIM_COMPUTE_PROFILES[compute]["colab_gpu"]
            if colab_gpu:
                new_args.extend(["--gpu", colab_gpu])
            _cg._run_colab(colab_exe, auth, new_args, timeout=240)
            session_started = True
            if on_session_start is not None:
                on_session_start(session)
            _cg._run_colab(
                colab_exe,
                auth,
                ["upload", "-s", session, str(local_bundle), "/content/sim_bundle.zip"],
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
                ["download", "-s", session, "/content/cad_sim_result.zip", str(local_result)],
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
            summary = verify_and_publish_simulation(
                project_name,
                local_result,
                study=study,
                native=native,
                output=output,
                provider="colab",
                compute=compute,
                runtime_stopped=runtime_stopped,
            )
        except ValueError:
            _cg._save_failed_archive(local_result, session)
            raise
        summary["session"] = session
        summary["watchdog"] = run_res
        return summary

