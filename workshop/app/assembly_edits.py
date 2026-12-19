"""Session-only proposals and append-only local assembly versions."""

import json
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, intent
from ..intelligence import edit_providers
from ..parts.catalog import require
from ..review.records import regular, sha
from . import edit_plan, enclosure, mesh_assembly as mesh, scad_runtime

STALE = "The design or preview changed. Refresh and start again."
ACTIONS = {
    "options": set(),
    "prepare": {"message", "provider", "model", "previous"},
    "confirm": {"challenge"},
    "cancel": {"challenge"},
    "approve": {"token"},
    "reject": {"token"},
    "restore": {"version"},
}
IDENTITY = {"name", "sha", "revision", "digest", "edit_id"}


@dataclass
class Design:
    folder: Path
    info: dict
    profile: dict
    manifest: dict
    values: dict
    source: bytes


def _latest(root):
    history = root / "revisions"
    if not history.exists():
        return 0
    versions = sorted(
        int(p.name)
        for p in regular(history, True).iterdir()
        if re.fullmatch("[0-9]{6}", p.name)
    )
    require(
        all(n == i for i, n in enumerate(versions, 1)), "Incomplete assembly history."
    )
    return len(versions)


def open_design(root, version=None):
    if not (root / "src" / enclosure.PROFILE).exists():
        require(not _latest(root), "Restore the edit profile for this version history.")
        return Design(root, mesh.describe(root), {}, {}, {}, b"")
    profile, manifest, source = enclosure.inputs(root)
    n = _latest(root) if version is None else version
    folder = root
    values = profile["defaults"]
    if n:
        capture = regular(regular(root / "revisions", True) / f"{n:06d}", True)
        folder = regular(capture / root.name, True)
        record = intent.decode(mesh._read(capture / "record.json", 8192))
        values = record["values"]
        source = mesh._read(
            regular(folder / "src", True) / profile["master"], 128 * 1024
        )
        require(
            record["profile"] == profile["fingerprint"]
            and record["master"] == sha(source)
            and source
            == (
                enclosure.master(profile, values)
                if values != profile["defaults"]
                else mesh._read(root / "src" / profile["master"], 128 * 1024)
            ),
            "Version differs from its recorded master.",
        )
    info = mesh.describe(folder)
    if n:
        require(
            record["sha"] == info["sha"]
            and (not info["digest"] or record["digest"] == info["digest"]),
            "Version differs from its recorded build.",
        )
    identity = intent.digest(
        [
            root.name,
            n,
            profile["fingerprint"],
            values,
            sha(source),
            info["sha"],
            info["digest"],
        ]
    )
    info.update(edit_id=identity, edit_version=n)
    if info["digest"]:
        info["files"].append(profile["master"])
    return Design(folder, info, profile, manifest, values, source)


def _verify(design):
    verified = mesh.validate(design.folder)
    require(verified["digest"] == design.info["digest"], STALE)
    return verified


def _pack(design):
    # Copy only the verified master, manifest, source parts and generated files.
    info = design.info
    src = regular(design.folder / "src", True)
    files = {
        Path("src") / design.profile["master"]: design.source,
        Path("src/assembly.json"): mesh._read(src / "assembly.json", 65536),
    }
    for part in info["parts"]:
        filename = part["file"]
        files[Path("src") / filename] = mesh._read(src / filename, 8_000_000)
    verified, _, outputs = mesh._saved(design.folder, verify=True)
    require(verified["digest"] == info["digest"], STALE)
    for key, data in outputs.items():
        files[Path("out") / verified["build_id"] / key] = data
    return files


def _approve(root, current, preview):
    n = current.info["edit_version"] + 1
    require(n <= 999999, "Assembly version limit reached.")
    history = root / "revisions"
    history.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=regular(history, True)) as tmp:
        capture = Path(tmp) / "capture"
        folder = capture / root.name
        for filename, data in preview["files"].items():
            dest = folder / filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        check = mesh.validate(folder)
        require(check["digest"] == preview["record"]["digest"], STALE)
        (capture / "record.json").write_text(
            json.dumps(preview["record"], indent=2, allow_nan=False), encoding="utf8"
        )
        require(open_design(root).info["edit_id"] == current.info["edit_id"], STALE)
        # Racing sessions target the same nonempty directory. Only one can win.
        capture.rename(history / f"{n:06d}")
    return {"version": n}


def _preview(session, root, current, values, planner, restore=None):
    before = _verify(current)
    require(values != current.values, "The result matches the saved version.")
    profile = current.profile
    # Returning to all defaults must recover the original files byte for byte.
    if restore is None and values == profile["defaults"]:
        restore = 0
    with TemporaryDirectory() as tmp:
        if restore is None:
            folder = Path(tmp) / root.name
            after, bodies, checks = enclosure.rebuild(
                current.folder,
                folder,
                profile,
                current.manifest,
                current.values,
                values,
                before,
                rollout_home=session.home,
            )
            proposal = Design(
                folder,
                after,
                profile,
                current.manifest,
                values,
                enclosure.master(profile, values),
            )
        else:
            proposal = open_design(root, restore)
            require(proposal.values == values, STALE)
            after = _verify(proposal)
            bodies = mesh.mesh(proposal.folder)
            checks = enclosure.inspect(
                profile,
                current.values,
                values,
                before,
                after,
                mesh.mesh(current.folder),
                bodies,
                restoring=True,
            )
        files = _pack(proposal)
    require(open_design(root).info["edit_id"] == current.info["edit_id"], STALE)
    record = dict(
        values=values,
        profile=profile["fingerprint"],
        master=sha(proposal.source),
        sha=after["sha"],
        digest=after["digest"],
        parent=current.info["edit_id"],
        planner=planner,
        restored_from=restore,
        checks=checks,
    )
    changed = [
        part["label"]
        for old, part in zip(before["parts"], after["parts"], strict=True)
        if old["sha256"] != part["sha256"] or old["offset"] != part["offset"]
    ]
    require(changed, "No change in the resulting parts.")
    token = secrets.token_urlsafe()
    session.edit_preview = dict(token=token, record=record, files=files)
    session.edit_consent = None
    return dict(
        info=after,
        mesh=bodies,
        values=values,
        checks=checks,
        changed=changed,
        token=token,
        planner=planner,
    )


def _pending(session, design, token):
    pending = session.edit_preview
    require(
        pending
        and pending["token"] == token
        and pending["record"]["parent"] == design.info["edit_id"],
        STALE,
    )
    return pending


def handle(session, q):
    from .projects import is_assembly

    action = q.get("action")
    require(
        isinstance(action, str)
        and action in ACTIONS
        and q.keys() == IDENTITY | {"action", "op"} | ACTIONS[action],
        "Unexpected edit options.",
    )
    require(isinstance(q["name"], str), "Select an assembly.")
    core.valid_name(q["name"])
    root = regular(session.projects, True) / q["name"]
    require(is_assembly(root), "Select an assembly.")
    design = open_design(root)
    info = design.info
    require(
        design.profile
        and info["status"] == "Current"
        and all(info[k] == q[k] for k in IDENTITY),
        STALE,
    )
    if action == "options":
        return dict(
            runtime=scad_runtime.status(),
            providers=[] if session.demo else edit_providers.options(),
            controls={
                k: [edit_plan.FIELDS[k][0], v, *design.profile["limits"][k]]
                for k, v in design.values.items()
            },
        )
    if action in ("approve", "reject"):
        preview = _pending(session, design, q["token"])
        result = (
            _approve(root, design, preview)
            if action == "approve"
            else {"rejected": True}
        )
        session.edit_preview = session.edit_consent = None
        return result
    if action == "restore":
        n = q["version"]
        require(
            type(n) is int and 0 <= n < info["edit_version"], "Select a saved version."
        )
        return _preview(
            session, root, design, open_design(root, n).values, "restore", n
        )
    if action in ("confirm", "cancel"):
        consent = session.edit_consent
        if action == "cancel":
            if (
                consent
                and consent["challenge"] == q["challenge"]
                and consent["id"] == info["edit_id"]
            ):
                session.edit_consent = None
            return {"cancelled": True}
        session.edit_consent = None
        require(
            not session.demo
            and consent
            and consent["challenge"] == q["challenge"]
            and consent["id"] == info["edit_id"]
            and consent["expires"] > time.monotonic(),
            "Review this request again before sending it.",
        )
        previous = consent["previous"]
        provider = consent["provider"]
    else:
        session.edit_consent = None
        previous = q["previous"]
        provider = q["provider"]
    values = (
        _pending(session, design, previous)["record"]["values"]
        if previous is not None
        else design.values
    )
    if action == "prepare":
        message = q["message"]
        prompt = edit_plan.prompt(message, design.profile, values)
        if provider != "offline":
            model = q["model"]
            item = next(
                (p for p in edit_providers.options() if provider == p["id"]), None
            )
            require(
                not session.demo
                and item
                and item["ready"]
                and isinstance(model, str)
                and (
                    item["model"] == model
                    or (
                        provider == "ollama"
                        and re.fullmatch(
                            r"[a-z0-9][a-z0-9._-]{0,46}:[a-z0-9][a-z0-9._-]{0,46}",
                            model,
                        )
                        and "cloud" not in model
                    )
                ),
                "Choose an available provider and model.",
            )
            payload = dict(
                challenge=secrets.token_urlsafe(),
                prompt=prompt,
                provider=provider,
                model=model,
            )
            session.edit_consent = dict(
                payload,
                id=info["edit_id"],
                previous=previous,
                expires=time.monotonic() + 300,
            )
            return payload
        require(q["model"] == "", "Offline commands do not use a model.")
        changes = edit_plan.offline(message, values)
        planner = "offline"
    else:
        changes = edit_plan.model_changes(
            edit_providers.generate(provider, consent["model"], consent["prompt"])
        )
        planner = provider + "/" + consent["model"]
    proposed = edit_plan.target(design.profile, values, changes)
    return _preview(session, root, design, proposed, planner)
