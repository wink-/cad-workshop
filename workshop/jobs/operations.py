"""Bind local jobs to their inputs and publish only checked, complete outputs."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from .. import core, evidence, intent, machine, simulation
from ..app import projects
from ..lab import stock, studio
from ..parts import catalog
from ..parts.catalog import require
from ..review import records
from ..sync import linked


class Stale(ValueError):
    """The submitted project or one of its dependencies changed."""


def _hash(path):
    with records.regular(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _printer(name):
    require(isinstance(name, str), "Missing printer profile.")
    path = catalog.profile_path(name)
    records.regular(path.parent.parent, True)
    records.regular(path.parent, True)
    digest = _hash(path)
    catalog.profile(name)
    # Profile names and calibration settings are private station data.
    return intent.digest([name, digest])


def _study(folder, study):
    simulation.compatible(folder, study)
    src = records.regular(folder / "src", True)
    return records.regular(src / (study + ".toml"))


def _inputs(spec, *, validate=False):
    task = spec["task"]
    require(task in ("build", "render", "simulation"), "Unknown job task.")
    root = records.regular(core.data_root(), True)
    folder = projects.folder_at(root / "projects", spec["project"])
    kind = records.kind_of(folder)
    history = projects.history(folder)
    revision = history[-1] if history else None
    # Core validators use a broader glob. Do not let a stray directory or
    # link redirect them to a different revision than the checked reader.
    out = folder / "out"
    latest = max(out.glob(records.PREFIX[kind] + "-*Z"), default=None)
    if latest is not None:
        require(
            latest.name == revision and latest.name.isascii(),
            "Unexpected build directory.",
        )
        records.regular(latest, True)
    requirements = intent.current(folder)
    brief = folder / "brief.md"
    guard = {
        "request_sha256": intent.digest(spec),
        "source_sha256": _hash(folder / "design.toml"),
        "brief_sha256": _hash(brief) if brief.exists() or linked(brief) else None,
        "intent_sha256": intent.digest(requirements),
        "revision": revision,
    }
    rec = None
    if task != "build":
        rec = records.read(folder)
        guard.update(rec.identity())
    if kind == "part":
        printer = rec.report.get("profile") if rec else machine.load()["printer"]
        guard["profile_sha256"] = _printer(printer)
        guard["hardware_sha256"] = _hash(catalog.CATALOG)
    if kind in ("profile", "custom"):
        printer = core.read_toml(folder / "design.toml").get("profile")
        guard["profile_sha256"] = _printer(printer)
    if task == "simulation":
        settings = _study(folder, spec["study"])
        core.read_toml(settings)
        guard["study_sha256"] = _hash(settings)
    if task == "render":
        require(kind != "plan", "Studio rendering requires a 3D model.")
    if rec and validate:
        intent.checked(rec)
        intent.enforce(rec, requirements)
    return folder, guard


def capture(spec):
    """Queue only the requested project and its reviewed, relevant inputs."""
    return _inputs(spec, validate=True)[1]


def _unchanged(spec, guard):
    try:
        folder, now = _inputs(spec)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Stale("A job input is unavailable or invalid.") from exc
    if now != guard:
        raise Stale("Job inputs changed. Review the project and queue it again.")
    return folder


def _build(folder, guard, root):
    # A failed intent check must not make an intermediate revision current.
    stage = root / folder.name
    stage.mkdir()
    source = records.regular(folder / "design.toml").read_bytes()
    if records.sha(source) != guard["source_sha256"]:
        raise Stale("Build source changed.")
    (stage / "design.toml").write_bytes(source)
    output = projects.build(stage, machine.load())
    rec = records.read(stage)
    require(rec.directory == output, "Unexpected build output.")
    if (
        rec.kind == "part"
        and _printer(rec.report["profile"]) != guard["profile_sha256"]
    ):
        raise Stale("Build printer changed.")
    intent.checked(rec)
    intent.enforce(rec, intent.current(folder))
    require(output.name > (guard["revision"] or ""), "Revision clock conflict.")
    return output


def _simulate(folder, spec, guard, root):
    study, native = spec["study"], spec["native"]
    settings = _study(folder, study)
    intent.enforce(records.read(folder), intent.current(folder))
    output = root / f"sim-{study}-{evidence.stamp()}"
    # study_run reopens CAD, isolates solver inputs, then verifies the entire
    # output inventory, revision, settings and requested fidelity.
    result = simulation.study_run(folder, study, settings, native, output)
    meta = evidence.read(output / "source.json")
    require(
        result["revision"] == guard["revision"]
        and result["native"] is native
        and meta["source"]["sha256"]["checks.json"] == guard["record_sha256"]
        and meta["study_sha256"] == guard["study_sha256"],
        "Study did not use the approved inputs or fidelity.",
    )
    return output


def _render(spec, guard, renderer, root):
    require(renderer in stock.BACKENDS, "An approved stock renderer is required.")
    output = root / ("studio-" + evidence.stamp())
    args = SimpleNamespace(
        name=spec["project"],
        assembly=False,
        framing=False,
        blender_dir=None,
        output=output,
    )
    result = studio.render(args, approved=renderer, force_cpu=spec["cpu"])
    checks = evidence.read(output / "checks.json")
    require(
        result["device"] == checks["device"] == renderer
        and checks["intent_sha256"] == guard["intent_sha256"]
        and checks["source"]
        == {
            k: guard[k] for k in ("kind", "revision", "record_sha256", "source_sha256")
        },
        "Studio did not use the approved revision and device.",
    )
    return output


def execute(spec, guard, renderer):
    """Run one existing workflow. The worker owns the per-project writer lock."""
    folder = _unchanged(spec, guard)
    task = spec["task"]
    require(task == "render" or renderer is None, "Unexpected rendering device.")
    out = folder / "out"
    out.mkdir(exist_ok=True)
    records.regular(out, True)
    with TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        try:
            if task == "build":
                stage = _build(folder, guard, root)
            elif task == "simulation":
                stage = _simulate(folder, spec, guard, root)
            else:
                stage = _render(spec, guard, renderer, root)
        except Exception:
            # Workflow checks may have caught a concurrent edit first.
            _unchanged(spec, guard)
            raise
        records.regular(stage, True)
        digest = _hash(stage / "checks.json")
        if _unchanged(spec, guard) != folder:
            raise Stale("Workspace changed during the job.")
        dest = out / stage.name
        require(not dest.exists() and not linked(dest), "Output already exists.")
        stage.rename(dest)
    return {
        "revision": dest.name if task == "build" else guard["revision"],
        "output": dest.name,
        "renderer": renderer,
        "digest": digest,
    }
