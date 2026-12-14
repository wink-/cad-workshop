"""Local qualification of tool outputs. Never load or execute candidate software."""

import hashlib
import json
import os
import re
from datetime import date, timedelta
from functools import lru_cache
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from . import core, intent
from .benchmark import results, suite, write
from .parts.catalog import require
from .review import records

TRACKS = ("step", "dxf", "benchmark")
QUESTIONS = {
    "source_verified": "Release origin and publisher checksum or signature independently verified",
    "license_verified": "License permits the intended use",
    "free_to_use": "No required paid subscription or metered service",
    "maintenance_reviewed": "Support status, advisories and dependency updates reviewed",
    "isolated": "Test used synthetic data in a disposable environment",
    "least_privilege": "Permissions restricted to the trial files",
    "offline": "No project or credential access, telemetry or provider upload",
    "rollback_tested": "Removal or rollback tested on the disposable station",
}
REVIEW_DAYS = 90

MAX_PLUGIN_FILE_BYTES = 1_048_576
_MAX_COMPONENT_ITEMS = 128
_MAX_MCP_SERVERS = 64
_MAX_HOOK_EVENTS = 32
_MAX_PROMPTS = 16
_MAX_NOTES = 32
_MAX_CORPUS_CHARS = 2_097_152

CAPABILITY_KEYS = (
    "mechanical_cad",
    "electrical_pcb",
    "circuit_sim",
    "fea_structural",
    "fea_thermal",
    "cfd_airflow",
    "architecture_bim",
    "woodworking_cabinetry",
    "manufacturing_cam",
    "viewer_3d_mcp_app",
    "lifecycle_hooks",
    "reviewer_subagent",
    "deterministic_verification",
    "station_capability_adaptation",
    "offline_local_first",
)

WORKSHOP_BASELINE = {
    "mechanical_cad": True,
    "electrical_pcb": True,
    "circuit_sim": True,
    "fea_structural": True,
    "fea_thermal": True,
    "cfd_airflow": True,
    "architecture_bim": True,
    "woodworking_cabinetry": True,
    "manufacturing_cam": True,
    "viewer_3d_mcp_app": True,
    "lifecycle_hooks": True,
    "reviewer_subagent": True,
    "deterministic_verification": True,
    "station_capability_adaptation": True,
    "offline_local_first": True,
}

_HOME_PATH_RE = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]+[^\s\"'`,;)}\]]+"
    r"|\\\\[^\s\"'`,;)}\]]+"
    r"|~[\\/][^\s\"'`,;)}\]]+"
    r"|(?<![\w.-])/(?:Users|home|workspace)/[^\s\"'`,;)}\]]+"
    r")",
    re.IGNORECASE,
)
_SYS_PATH_RE = re.compile(
    r"(?<![\w.-])/(?:tmp|var/folders|private/var|private/tmp)/[^\s\"'`,;)}\]]+",
    re.IGNORECASE,
)
_SECRET_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE"
    + r" KEY-----"
    + r"|\b(?:gh[pousr]_|github_pat_|sk-)[\w-]{8,}"
    + r"|\bAIza[0-9A-Za-z_-]{12,}"
    + r"|\b(?:AKIA|ASIA)[0-9A-Z]{12,}"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9.+_%-])[a-z0-9.+_%-]+@[a-z0-9.-]+\.[a-z]{2,}",
    re.IGNORECASE,
)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")


def fingerprint(path):
    with records.regular(path).open("rb") as stream:
        require(stream.read(1), "Select a nonempty tool artifact.")
        stream.seek(0)
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=4)
def _build_fixture(track):
    """Regenerate expected measurements independently of the candidate files."""
    from .parts.design import starter as part
    from .plans.starter import starter as plan
    from .variants import change

    name = "calibration"
    if track == "step":
        raw = change(part(name, "plate", "M4").encode(), "dimensions.width_mm", "94")
        filename = "model.step"
    else:
        require(track == "dxf", "Choose a measurement track.")
        raw = plan(name).encode()
        filename = "plan.dxf"
    with TemporaryDirectory() as root:
        folder = Path(root) / name
        folder.mkdir()
        (folder / "design.toml").write_bytes(raw)
        dest, built = core.workflow(records.kind_of(folder)).build(
            folder, *(["generic-pla"] if track == "step" else [])
        )
        rec = records.read(folder)
        require(
            dest == rec.directory and built == rec.report,
            "Build changed during validation.",
        )
        report = rec.report
        if track == "step":
            dims = report["envelope_mm"]
            holes = rec.table("bores.csv")
            goals = {
                "solids": report["checks"]["step"]["solids"],
                "x_mm": dims[0],
                "y_mm": dims[1],
                "z_mm": dims[2],
                "volume_mm3": report["checks"]["step"]["volume_mm3"],
                "through_bores": len(holes),
                "diameter_mm": float(holes[0]["target_mm"]),
            }
            for axis in ("x", "y"):
                vals = [float(row[axis + "_mm"]) for row in holes]
                goals[f"pitch_{axis}_mm"] = max(vals) - min(vals)
        else:
            checks = report["checks"]["dxf"]
            goals = {
                "millimeters_per_unit": 1,
                "wall_span_x_mm": report["size_mm"][0],
                "wall_span_y_mm": report["size_mm"][1],
                "dimensions": checks["dimensions"],
                "swing_arcs": checks["swings"],
                "D1_width_mm": next(
                    float(o["width_mm"])
                    for o in rec.table("openings.csv")
                    if o["id"] == "D1"
                ),
            }
        data = rec.files.get(filename)
        if data is None:
            data = (rec.directory / filename).read_bytes()
        return filename, data, tuple(goals.items())


def fixture(track):
    """Regenerate expected measurements independently of the candidate files."""
    filename, data, goals = _build_fixture(track)
    return filename, data, dict(goals)


def label(s):
    return isinstance(s, str) and bool(s.strip()) and s.isprintable() and len(s) <= 180


def issue(name, version, track, artifact):
    require(
        label(name) and label(version) and track in TRACKS,
        "Supply a tool name, version and supported track.",
    )
    card = {
        "schema": 1,
        "name": name,
        "version": version,
        "track": track,
        "artifact_sha256": fingerprint(artifact),
        "issued": date.today().isoformat(),
        "source": "",
        "license": "",
        "scope": "",
        "rollback": "",
        "evidence": "",
        "review": dict.fromkeys(QUESTIONS),
    }
    if track == "benchmark":
        card["protocol"] = results.protocol()
        card["participant"] = {"agent": "", "model": "", "skill": ""}
        files = {"challenges.zip": suite.pack()}
    else:
        filename, data, goals = fixture(track)
        card["fixture_sha256"] = records.sha(data)
        card["protocol"] = intent.digest(goals)
        files = {
            filename: data,
            "observations.json": {
                "artifact_sha256": card["artifact_sha256"],
                "fixture_sha256": card["fixture_sha256"],
                "trial": "",
                "measurements": dict.fromkeys(goals),
            },
        }
    notes = "\n".join(f"- {k} — {v}" for k, v in QUESTIONS.items())
    files.update(
        {
            "candidate.json": card,
            "READ-ME.md": f"""# Candidate review

Keep candidate.json on the evaluator side. Verify the publisher before running any candidate. Use a disposable machine without personal data, account sessions or workshop write access. The evaluator never launches a candidate.

For STEP or DXF, open the issued file in the tool. Measure the geometry and complete observations.json in a new file. Report the model-space wall outline span and D1 door width for DXF. Count native DIMENSION entities and door swings. For STEP use the nominal body and the through-bore center spacing. Use a distinct trial ID for every fresh run and keep the file digests unchanged.

For an agent or tool integration give the participant only challenges.zip. Copy the candidate agent, model and skill labels into candidate.json under participant. Return the actual completed submission.json from the isolated tool workflow. Use the same agent, model and skill labels across repeats, and a unique trial ID for each. Supply a known baseline submission separately.

Record an HTTPS source, license, intended scope, tested rollback method and review evidence in candidate.json. For each review flag use true for a documented pass, false for failure and null for pending. A checksum alone cannot prove origin.

{notes}

Use cad vet check with two or more independently collected files. Never edit a failed attempt. Review expires after {REVIEW_DAYS} days or when the artifact, permissions, environment or protocol changes.
""",
        }
    )
    return files


def policy(card, *, tracks=TRACKS):
    track = card.get("track")
    allowed = {
        "schema",
        "name",
        "version",
        "artifact_sha256",
        "track",
        "issued",
        "source",
        "license",
        "scope",
        "rollback",
        "evidence",
        "review",
        "protocol",
    }
    if track != "benchmark":
        allowed.add("fixture_sha256")
    else:
        allowed.add("participant")
    require(
        set(card) == allowed
        and type(card["schema"]) is int
        and card["schema"] == 1
        and track in tracks,
        "Invalid tool review card.",
    )
    require(
        all(label(card[k]) for k in ("name", "version"))
        and all(
            isinstance(card[k], str) and re.fullmatch("[0-9a-f]{64}", card[k])
            for k in allowed & {"artifact_sha256", "fixture_sha256", "protocol"}
        ),
        "Invalid tool identity.",
    )
    require(isinstance(card["issued"], str), "Invalid issue date.")
    issued = date.fromisoformat(card["issued"])
    require(issued <= date.today(), "Future issue date.")
    review = card["review"]
    require(
        isinstance(review, dict)
        and review.keys() == QUESTIONS.keys()
        and all(v is None or type(v) is bool for v in review.values()),
        "Keep every review flag and use true, false or null.",
    )
    blocked = [v for k, v in QUESTIONS.items() if review[k] is False]
    pending = [v for k, v in QUESTIONS.items() if review[k] is None]
    for k in ("license", "scope", "source", "rollback", "evidence"):
        require(
            isinstance(card[k], str)
            and len(card[k]) <= 2048
            and (not card[k] or card[k].isprintable()),
            "Invalid review text.",
        )
        if not card[k].strip():
            pending.append("Document " + k)
    if card["source"]:
        url = urlsplit(card["source"])
        require(
            url.scheme == "https"
            and url.hostname
            and not (url.username or url.password or url.query or url.fragment),
            "Use a public HTTPS source URL without credentials or query parameters.",
        )
    expires = issued + timedelta(days=REVIEW_DAYS)
    if date.today() >= expires:
        blocked.append("Review expired. Issue a new kit and retest.")
    return blocked, pending, expires.isoformat()


def measurements(card, entries, folder):
    filename, _, goals = fixture(card["track"])
    require(
        intent.digest(goals) == card["protocol"],
        "Measurement protocol changed. Issue a new kit.",
    )
    require(
        fingerprint(folder / filename) == card["fixture_sha256"],
        "Issued calibration file changed.",
    )
    trials = []
    for e in entries:
        require(
            set(e) == {"artifact_sha256", "fixture_sha256", "trial", "measurements"}
            and all(e[k] == card[k] for k in ("artifact_sha256", "fixture_sha256")),
            "Observations belong to another tool or fixture.",
        )
        values = e["measurements"]
        require(
            isinstance(values, dict) and values.keys() == goals.keys(),
            "Use the provided measurement fields.",
        )
        rules = {
            k: {
                "target": v,
                "tolerance": 0.01
                if k.endswith("_mm3")
                else 0.001
                if k.endswith("_mm")
                else 0,
            }
            for k, v in goals.items()
        }
        trials.append(
            {
                "trial": e["trial"],
                "input_sha256": intent.digest(e),
                **intent.assess(values, rules),
            }
        )
    return trials


def benchmarks(card, entries, baseline):
    require(card["protocol"] == results.protocol(), "Benchmark protocol changed.")
    require(baseline is not None, "Choose a baseline submission.")
    identity = card["participant"]
    require(
        isinstance(identity, dict)
        and set(identity) == {"agent", "model", "skill"}
        and all(label(v) for v in identity.values()),
        "Fill in the expected candidate agent, model and skill.",
    )
    for e in [baseline, *entries]:
        results.validate(e)
    require(
        all(all(e[key] == identity[key] for key in identity) for e in entries),
        "Use the same candidate across repeats.",
    )
    require(
        baseline["trial"] not in [e["trial"] for e in entries],
        "Use a distinct baseline trial.",
    )
    cache = {}
    base = results.evaluate(baseline, _cache=cache)
    trials = []
    for e in entries:
        run = results.evaluate(e, _cache=cache)
        change = results.compare([base, run])["rows"][1]
        missed = [k for k in suite.TASKS if k not in run["summary"]["passed"]]
        trials.append(
            {
                "trial": e["trial"],
                "input_sha256": intent.digest(e),
                "ok": not missed,
                "technical": run["summary"]["technical"],
                "delta": change["delta"],
                "changes": change["changes"],
                "corrections": ["Resolve " + k for k in missed],
            }
        )
    return trials


def evaluate(path, artifact, inputs, baseline=None):
    card = intent.read(path)
    blocked, pending, expires = policy(card)
    require(
        fingerprint(artifact) == card["artifact_sha256"],
        "Candidate bytes changed. Reissue and retest.",
    )
    require(1 <= len(inputs) <= 8, "Supply one to eight observations.")
    entries = [intent.read(p) for p in inputs]
    ids = [e.get("trial") for e in entries]
    require(
        all(label(k) for k in ids) and len(set(ids)) == len(ids),
        "Use distinct trial IDs.",
    )
    previous = intent.read(baseline) if baseline is not None else None
    if card["track"] == "benchmark":
        trials = benchmarks(card, entries, previous)
    else:
        require(previous is None, "File probes use a regenerated Workshop baseline.")
        trials = measurements(card, entries, path.parent)
    if len(trials) < 2:
        pending.append("Repeat on a fresh station or in a clean process.")
    for t in trials:
        if not t["ok"]:
            blocked.append("Failed acceptance checks in " + t["trial"])
        if any(v["regressed"] for v in t.get("changes", {}).values()):
            blocked.append("Lost baseline checks in " + t["trial"])
    require(
        fingerprint(artifact) == card["artifact_sha256"]
        and intent.digest(intent.read(path)) == intent.digest(card),
        "Tool or review card changed during testing.",
    )
    return {
        "status": "blocked"
        if blocked
        else "pending"
        if pending
        else "ready_for_review",
        "candidate": card,
        "review_by": expires,
        "blocked": blocked,
        "pending": pending,
        "baseline_sha256": intent.digest(previous) if previous else card["protocol"],
        "trials": trials,
        "scope": "Operator-supplied evidence. Requires independent review before use. No installation, trust grant or project change.",
    }


def _scrub_email(match):
    addr = match[0]
    if addr == "git@github.com" or addr.lower().endswith("@users.noreply.github.com"):
        return addr
    return "[redacted]"


def _plugin_roots(root, root_resolved=None):
    candidates = [core.ROOT, root]
    if isinstance(root_resolved, Path):
        candidates.append(root_resolved)
    try:
        candidates.append(Path.home())
    except RuntimeError:
        pass
    roots = []
    for base in candidates:
        if not isinstance(base, Path):
            continue
        variants = [base]
        try:
            variants.append(base.resolve())
        except OSError:
            pass
        for variant in variants:
            if variant.is_absolute():
                for text in (str(variant), variant.as_posix()):
                    if len(text) > 4 and text not in roots:
                        roots.append(text)
    return sorted(roots, key=len, reverse=True)


def _scrub(value, roots=()):
    if isinstance(value, str):
        text = _CTRL_RE.sub("", value)
        for root in roots:
            if root and root in text:
                text = text.replace(root, "[local-path]")
        text = _HOME_PATH_RE.sub("[local-path]", text)
        text = _SYS_PATH_RE.sub("[local-path]", text)
        text = _SECRET_RE.sub("[redacted]", text)
        text = _EMAIL_RE.sub(_scrub_email, text)
        return text
    if isinstance(value, list):
        return [_scrub(item, roots) for item in value]
    if isinstance(value, tuple):
        return [_scrub(item, roots) for item in value]
    if isinstance(value, dict):
        return {_scrub(str(k), roots): _scrub(v, roots) for k, v in value.items()}
    return value


def _is_linked(path):
    return path.is_symlink() or path.is_junction()


def _safe_child(root, root_resolved, rel):
    if not isinstance(rel, (str, Path)):
        return None, False
    raw = str(rel).strip()
    if not raw:
        return None, False
    if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw):
        return None, False
    parts = [p for p in re.split(r"[\\/]+", raw) if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None, False
    cur = root
    for part in parts:
        cur = cur / part
        if _is_linked(cur):
            return None, True
    try:
        resolved = cur.resolve()
    except OSError:
        return None, False
    if not resolved.is_relative_to(root_resolved):
        return None, True
    return cur, False


def _read_bytes_capped(path, limit=MAX_PLUGIN_FILE_BYTES):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        return raw[:limit], True
    return raw, False


def _read_json_capped(root, root_resolved, rel, notes_state):
    path, linked = _safe_child(root, root_resolved, rel)
    if linked:
        notes_state["symlink"] = True
        return None, False
    if path is None or not path.exists() or not path.is_file():
        return None, False
    try:
        raw, truncated = _read_bytes_capped(path)
    except OSError:
        return None, False
    if truncated:
        notes_state["oversized"].append(rel)
        return None, True
    try:
        data = json.loads(raw.decode("utf8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        notes_state["malformed"].append(rel)
        return None, True
    if not isinstance(data, dict):
        notes_state["malformed"].append(rel)
        return None, True
    return data, True


def _read_text_capped(path, rel_label, notes_state):
    try:
        raw, truncated = _read_bytes_capped(path)
    except OSError:
        return ""
    if truncated:
        notes_state["oversized"].append(rel_label)
    return raw.decode("utf8", errors="replace")


def _parse_frontmatter(text):
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for idx in range(1, min(len(lines), 160)):
        if lines[idx].strip() == "---":
            end = idx
            break
    if end is None:
        return {}, text
    meta = {}
    key = None
    buf = []
    block_scalar = False
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            if block_scalar and key:
                buf.append("")
            continue
        if block_scalar and (
            line.startswith((" ", "\t"))
            or not re.match(r"^[A-Za-z0-9_-]+\s*:", line)
        ):
            buf.append(line.strip())
            continue
        if block_scalar and key:
            meta[key] = " ".join(x for x in buf if x).strip()
            key = None
            buf = []
            block_scalar = False
        match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if match:
            k = match.group(1).strip()
            v = match.group(2).strip()
            if v in (">", "|", ">-", "|-"):
                key = k
                buf = []
                block_scalar = True
            elif v.startswith("[") and v.endswith("]"):
                meta[k] = [
                    item.strip().strip("'\"")
                    for item in v[1:-1].split(",")
                    if item.strip()
                ]
                key = k
            elif v == "":
                key = k
                buf = []
                block_scalar = False
            else:
                if (v.startswith('"') and v.endswith('"')) or (
                    v.startswith("'") and v.endswith("'")
                ):
                    v = v[1:-1]
                meta[k] = v
                key = k
        elif key and line.lstrip().startswith("- "):
            item = line.lstrip()[2:].strip().strip("'\"")
            existing = meta.get(key)
            if isinstance(existing, list):
                existing.append(item)
            else:
                meta[key] = [item]
    if block_scalar and key:
        meta[key] = " ".join(x for x in buf if x).strip()
    return meta, "\n".join(lines[end + 1 :])


def _bound_str(value, limit=240):
    if not isinstance(value, str):
        return ""
    cleaned = re.sub(r"\s+", " ", _CTRL_RE.sub("", value)).strip()
    return cleaned[:limit]


def _add_corpus(corpus_parts, corpus_len, text):
    if not text or corpus_len[0] >= _MAX_CORPUS_CHARS:
        return
    remaining = _MAX_CORPUS_CHARS - corpus_len[0]
    chunk = text[:remaining]
    corpus_parts.append(chunk)
    corpus_len[0] += len(chunk)


def _iter_safe_entries(directory, root_resolved, notes_state):
    if _is_linked(directory) or not directory.exists() or not directory.is_dir():
        return []
    try:
        resolved = directory.resolve()
    except OSError:
        return []
    if not resolved.is_relative_to(root_resolved):
        notes_state["symlink"] = True
        return []
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    safe = []
    for entry in entries:
        if _is_linked(entry):
            notes_state["symlink"] = True
            continue
        try:
            entry_resolved = entry.resolve()
        except OSError:
            continue
        if not entry_resolved.is_relative_to(root_resolved):
            notes_state["symlink"] = True
            continue
        safe.append(entry)
    return safe


def _first_str(*values, limit=240):
    for val in values:
        if isinstance(val, str):
            text = _bound_str(val, limit=limit)
            if text:
                return text
    return ""


def _collect_prompts(manifests_data):
    prompts = []
    seen = set()

    def add_prompt(item):
        if len(prompts) >= _MAX_PROMPTS:
            return
        text = _bound_str(item, limit=240)
        if text and text not in seen:
            seen.add(text)
            prompts.append(text)

    for data in manifests_data:
        sources = [
            data.get("suggestedPrompts"),
            data.get("suggested_prompts"),
            data.get("defaultPrompt"),
        ]
        iface = data.get("interface")
        if isinstance(iface, dict):
            sources.extend(
                [
                    iface.get("defaultPrompt"),
                    iface.get("suggestedPrompts"),
                    iface.get("suggested_prompts"),
                ]
            )
        ext = data.get("extensions")
        if isinstance(ext, dict) and isinstance(ext.get("com.openai"), dict):
            openai_ext = ext["com.openai"]
            sources.extend(
                [
                    openai_ext.get("defaultPrompt"),
                    openai_ext.get("suggestedPrompts"),
                    openai_ext.get("suggested_prompts"),
                ]
            )
        for src in sources:
            if isinstance(src, str):
                add_prompt(src)
            elif isinstance(src, list):
                for entry in src:
                    add_prompt(entry)
    return prompts


def _detect_logo(root, root_resolved, manifests_data, notes_state):
    candidates = []
    for data in manifests_data:
        for key in ("logo", "icon"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())
        for subkey in ("interface",):
            sub = data.get(subkey)
            if isinstance(sub, dict):
                for key in ("logo", "icon"):
                    val = sub.get(key)
                    if isinstance(val, str) and val.strip():
                        candidates.append(val.strip())
        ext = data.get("extensions")
        if isinstance(ext, dict) and isinstance(ext.get("com.openai"), dict):
            val = ext["com.openai"].get("logo")
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())

    for ref in candidates:
        if ref.startswith("https://"):
            return True
        path, linked = _safe_child(root, root_resolved, ref)
        if linked:
            notes_state["symlink"] = True
            continue
        if path is not None:
            if path.exists() and path.is_file():
                return True
            if not path.exists() and not ref.startswith(("/", "\\")):
                return True

    for rel in (
        "logo.svg",
        "logo.png",
        "icon.svg",
        "icon.png",
        "assets/logo.svg",
        "assets/logo.png",
        "assets/icon.svg",
        "assets/icon.png",
    ):
        path, linked = _safe_child(root, root_resolved, rel)
        if linked:
            notes_state["symlink"] = True
            continue
        if path is not None and path.exists() and path.is_file():
            return True
    return False


def _sanitize_external_url(raw_url):
    if not isinstance(raw_url, str):
        return None, False, False
    stripped = raw_url.strip()
    if not stripped:
        return None, False, False
    parsed = urlsplit(stripped)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None, False, False
    host = (parsed.hostname or "").lower()
    if not host:
        return None, False, False
    has_url_auth = bool(parsed.username or parsed.password) or bool(
        re.search(r"(?:^|&)(?:key|api_key|token|auth|secret)=", parsed.query, re.I)
    )
    if host in ("localhost", "127.0.0.1", "::1"):
        return None, False, has_url_auth
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port:
        netloc += f":{parsed.port}"
    clean = f"{scheme}://{netloc}{parsed.path}"
    return clean, True, has_url_auth


_AUTH_KEY_RE = re.compile(
    r"(?:KEY|TOKEN|SECRET|AUTH|PASSWORD|PASS|CREDENTIAL|OAUTH|PAT|BEARER)",
    re.IGNORECASE,
)


def _extract_mcp_servers(mcp_sources, corpus_parts, corpus_len):
    merged = {}
    stdio_names = []
    https_urls = []
    http_urls = []
    auth_names = []

    for data in mcp_sources:
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("mcpServers"), dict):
            servers = data["mcpServers"]
        elif isinstance(data.get("servers"), dict):
            servers = data["servers"]
        else:
            servers = {
                k: v
                for k, v in data.items()
                if isinstance(v, dict)
                and any(field in v for field in ("command", "url", "serverUrl"))
            }
        for raw_name, cfg in servers.items():
            if not isinstance(raw_name, str) or not isinstance(cfg, dict):
                continue
            name = _bound_str(raw_name, limit=120)
            if not name:
                continue
            if len(merged) >= _MAX_MCP_SERVERS and name not in merged:
                continue
            raw_url = cfg.get("url") if isinstance(cfg.get("url"), str) else cfg.get("serverUrl")
            raw_type = _bound_str(cfg.get("type") or "", limit=32).lower()
            command = cfg.get("command") if isinstance(cfg.get("command"), str) else ""
            ext_url, is_external, has_url_auth = _sanitize_external_url(raw_url)
            if raw_type in ("streamable-http", "sse", "http", "stdio"):
                transport = raw_type
            elif isinstance(raw_url, str) and raw_url.strip():
                path_part = urlsplit(raw_url.strip()).path.rstrip("/").lower()
                transport = "sse" if path_part.endswith("/sse") else "streamable-http"
            elif command.strip():
                transport = "stdio"
            else:
                transport = "unknown"

            requires_auth = bool(
                cfg.get("requiresAuth")
                or cfg.get("requires_auth")
                or cfg.get("auth")
                or cfg.get("oauth")
                or cfg.get("oauth2")
                or has_url_auth
            )
            headers = cfg.get("headers")
            if isinstance(headers, dict) and headers:
                if any(
                    _AUTH_KEY_RE.search(str(k))
                    or (isinstance(v, str) and "${" in v)
                    for k, v in headers.items()
                ):
                    requires_auth = True
            env = cfg.get("env")
            if isinstance(env, dict) and env:
                if any(
                    _AUTH_KEY_RE.search(str(k))
                    or (isinstance(v, str) and "${" in v and _AUTH_KEY_RE.search(v))
                    for k, v in env.items()
                ):
                    requires_auth = True
            args = cfg.get("args")
            if isinstance(args, list):
                for arg in args:
                    if isinstance(arg, str) and re.search(
                        r"--(?:api-?key|token|auth|oauth)|(?:API_KEY|OAUTH)",
                        arg,
                        re.I,
                    ):
                        requires_auth = True

            prev = merged.get(name)
            if prev is None:
                merged[name] = {
                    "name": name,
                    "transport": transport,
                    "requires_auth": requires_auth,
                    "external_url": ext_url if is_external else None,
                }
            else:
                prev["requires_auth"] = prev["requires_auth"] or requires_auth
                if prev["external_url"] is None and is_external:
                    prev["external_url"] = ext_url
                if prev["transport"] == "unknown" and transport != "unknown":
                    prev["transport"] = transport

            _add_corpus(corpus_parts, corpus_len, f"\nMCP {name}")
            if isinstance(cfg.get("description"), str):
                _add_corpus(corpus_parts, corpus_len, f" {cfg['description']}")
            if isinstance(cfg.get("tools"), list):
                for tool in cfg["tools"][:128]:
                    if isinstance(tool, str):
                        _add_corpus(corpus_parts, corpus_len, f" {tool}")
                    elif isinstance(tool, dict):
                        _add_corpus(
                            corpus_parts,
                            corpus_len,
                            f" {tool.get('name', '')} {tool.get('description', '')}",
                        )
            if command.strip():
                _add_corpus(corpus_parts, corpus_len, f" {Path(command.strip()).name}")

    result = [merged[k] for k in sorted(merged)]
    for entry in result:
        if entry["transport"] == "stdio":
            stdio_names.append(entry["name"])
        if entry["external_url"]:
            if entry["external_url"].startswith("https://"):
                https_urls.append(entry["external_url"])
            elif entry["external_url"].startswith("http://"):
                http_urls.append(entry["external_url"])
        if entry["requires_auth"]:
            auth_names.append(entry["name"])
    return result, stdio_names, https_urls, http_urls, auth_names


def _extract_hooks(hook_sources):
    events = []
    seen = set()
    has_commands = False
    skip_keys = {"enabled", "description", "version", "$schema", "name", "tags"}

    def record_event(ev):
        if len(events) >= _MAX_HOOK_EVENTS:
            return
        name = _bound_str(ev, limit=64)
        if name and name not in seen:
            seen.add(name)
            events.append(name)

    def inspect_handlers(items):
        nonlocal has_commands
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "command" or (
                isinstance(item.get("command"), str) and item["command"].strip()
            ):
                has_commands = True
            nested = item.get("hooks")
            if isinstance(nested, list):
                for sub in nested:
                    if isinstance(sub, dict) and (
                        sub.get("type") == "command"
                        or (isinstance(sub.get("command"), str) and sub["command"].strip())
                    ):
                        has_commands = True

    for data in hook_sources:
        if not isinstance(data, dict):
            continue
        root_map = data["hooks"] if isinstance(data.get("hooks"), dict) else data
        for key, val in root_map.items():
            if key in skip_keys:
                continue
            if isinstance(val, list):
                record_event(key)
                inspect_handlers(val)
            elif isinstance(val, dict):
                for sub_key, sub_val in val.items():
                    if sub_key in skip_keys:
                        continue
                    if isinstance(sub_val, list):
                        record_event(sub_key)
                        inspect_handlers(sub_val)

    return sorted(events), has_commands


def _detect_capabilities(
    corpus,
    *,
    hook_events,
    has_hook_scripts,
    reviewer_agent_found,
    mcp_servers,
):
    text = corpus.lower()
    fea_stripped = re.sub(r"\bthermal[- ]+(?:fea|fem)\b", "", text)

    mechanical_cad = bool(
        re.search(
            r"\b(?:mcad|3d[- ]cad|mechanical[- ]cad|mechanical[- ]engineering|"
            r"build123d|cadquery|freecad|openscad|solidworks|onshape|fusion\s*360|"
            r"siemens\s*nx|catia|creo|inventor|rhino|grasshopper|b-?rep|"
            r"solid\s+modeling|parametric\s+(?:part|parts|enclosure|assembly|model|bracket)|"
            r"heat-?set\s+insert|gd&?t|step\s+(?:export|file|model|assembly)|"
            r"(?:step|stl|3mf)\s+assemblies)\b"
            r"|\.(?:step|stp|iges|igs)\b|\bstep\s*/\s*stl\b|\bexport\s+step\b",
            text,
        )
    )
    electrical_pcb = bool(
        re.search(
            r"\b(?:ecad|pcb|pcb[- ]layout|kicad|altium|allegro|orcad|eagle|"
            r"schematic|gerber|netlist|differential[- ]pair|via[- ]stub|backdrill|"
            r"electrical[- ]cad|electrical[- ]engineering|board[- ]layout|drc)\b",
            text,
        )
    )
    circuit_sim = bool(
        re.search(
            r"\b(?:ngspice|ltspice|spice|xyce|pyspice|circuit[- ]simulat\w*|"
            r"s-?parameter\w*|touchstone|tdr|signal[- ]integrity|power[- ]electronics|"
            r"buck[- ]converter|boost[- ]converter|phase[- ]margin|bode[- ]plot|"
            r"waveform\w*|transient[- ]analysis|ac[- ]sweep)\b|\.s[1-9]p\b",
            text,
        )
    )
    fea_structural = bool(
        re.search(
            r"\b(?:calculix|ccx|abaqus|ansys|nastran|fea|fem|finite[- ]element|"
            r"von[- ]mises|structural[- ](?:simulat\w*|analysis|fea|fem|stress|deflection|load)|"
            r"safety[- ]factor|mesh[- ]convergence|yield[- ]strength|stress[- ]contour)\b",
            fea_stripped,
        )
    )
    fea_thermal = bool(
        re.search(
            r"\b(?:thermal[- ]+(?:simulat\w*|analysis|fea|fem|solver|model\w*|stress|"
            r"dissipation|resistance|gradient|conductivity)|"
            r"heat[- ]+transfer|heat[- ]+sink|heatsink|steady[- ]+state[- ]+thermal|"
            r"temperature[- ]+field|ambient[- ]+air)\b"
            r"|\bthermal\b(?=.*\b(?:cfd|fea|fem|simulat\w*|solver|heat|temperature|watt|kelvin)\b)"
            r"|\b(?:fea|cfd)\b(?=.*\bthermal\b)",
            text,
        )
    )
    cfd_airflow = bool(
        re.search(
            r"\b(?:cfd|openfoam|icofoam|simplefoam|computational[- ]+fluid\w*|"
            r"air[- ]*flow|fluid[- ]+flow|pressure[- ]+drop|reynolds|"
            r"navier[- ]+stokes|turbulence|aerodynamic\w*)\b",
            text,
        )
    )
    architecture_bim = bool(
        re.search(
            r"\b(?:bim|nativeifc|ifc4?|ifcopenshell|revit|archicad|"
            r"floor[- ]+plan\w*|multi-?storey|rough[- ]+opening\w*|"
            r"door[- ]+swing\w*|(?:building|door|fire|stair)[- ]+egress|parcel[- ]+setback\w*|"
            r"architectural[- ]+(?:drawing\w*|plan\w*|model\w*|bim|cad|design|building\w*))\b",
            text,
        )
    )
    woodworking_cabinetry = bool(
        re.search(
            r"\b(?:woodwork\w*|cabinetry|cabinet[- ]+making|joinery|mortise|tenon|"
            r"dovetail|sheet[- ]+goods|cut[- ]+list\w*|cutlist\w*|plywood|lumber|"
            r"carpentry|wood[- ]+shop|router[- ]+template\w*|bookcase|dado|rabbet)\b",
            text,
        )
    )
    manufacturing_cam = bool(
        re.search(
            r"\b(?:cnc|dfm|gcode|g-?code|toolpath\w*|tool[- ]+path\w*|"
            r"prusaslicer|orcaslicer|bambu[- ]*studio|sheet[- ]+metal|laser[- ]+cut\w*|"
            r"3d[- ]+print\w*|fdm|injection[- ]+mold\w*|machining|manufacturing|kerf|bend[- ]+allowance)\b"
            r"|\bcam\b(?=.*\b(?:cad|cnc|toolpath|machin\w*|mill\w*|lathe|manufactur\w*)\b)",
            text,
        )
    )
    viewer_3d_mcp_app = bool(
        re.search(
            r"\b(?:mcp[- ]+app|3d[- ]+viewer|interactive[- ]+3d|"
            r"three\.?js|webgl|exploded[- ]+view|section[- ]+plane\w*|cross-?section\s+view)\b"
            r"|ui://"
            r"|\bviewport\b(?=.*\b(?:3d|cad|step|stl|glb|gltf|mesh|waveform|exploded|cross-?section|mcp)\b)"
            r"|\b(?:3d|cad|step|stl|glb|gltf|mesh|waveform)\b(?=.*\bviewport\b)"
            r"|\bviewer\b(?=.*\b(?:3d|step|stl|glb|gltf|mesh|cad|waveform)\b)"
            r"|\b(?:3d|step|stl|glb|gltf)\b(?=.*\bviewer\b)",
            text,
        )
    )
    lifecycle_hooks = bool(hook_events or has_hook_scripts)
    reviewer_subagent = bool(
        reviewer_agent_found
        or re.search(
            r"\b(?:reviewer[- ]+subagent|review[- ]+subagent|subagent[- ]+reviewer|"
            r"independent[- ]+review[- ]+agent)\b",
            text,
        )
    )
    deterministic_verification = bool(
        re.search(
            r"\b(?:deterministic[- ]+(?:verif\w*|check\w*|validat\w*|cad|geometry)|"
            r"b-?rep[- ]+check\w*|dfm[- ]+check\w*|mesh[- ]+convergence|"
            r"equilibrium[- ]+check\w*|zero[- ]+interference|clearance[- ]+check\w*|"
            r"tolerance[- ]+check\w*|regression[- ]+check\w*|"
            r"never\s+fabricat\w+\s+numbers|drc[- ]+(?:check\w*|violation\w*)|"
            r"real\s+engineering\s+kernels)\b"
            r"|\bsha-?256\b(?=.*\b(?:step|dxf|ifc|cad|geometry|revision|checks\.json|manifest)\b)",
            text,
        )
    )
    station_capability_adaptation = bool(
        re.search(
            r"\b(?:station[- ]+capabilit\w*|hardware[- ]+probe|capability[- ]+adapt\w*|"
            r"vram|gpu\s+vs\.?\s+cpu|cpu[- ]+only|local[- ]+hardware[- ]+detect\w*|"
            r"detect\w*[- ]+(?:installed|local)[- ]+(?:tool\w*|solver\w*|cad|gpu)|"
            r"adapt\w*[- ]+to[- ]+(?:station|hardware|machine))\b",
            text,
        )
    )
    has_external_mcp = any(s.get("external_url") for s in mcp_servers)
    has_local_mcp_or_tools = any(
        s.get("transport") == "stdio" and not s.get("external_url")
        for s in mcp_servers
    )
    offline_hint = bool(
        re.search(
            r"\b(?:offline|local-?first|local[- ]+only|zero[- ]+cloud|no[- ]+network|"
            r"zero[- ]+external[- ]+network|air-?gapped|zero[- ]+commercial[- ]+license\w*|"
            r"zero-?license\s+open-?source|runs?\s+locally)\b",
            text,
        )
    )
    offline_local_first = offline_hint and (not has_external_mcp or has_local_mcp_or_tools)

    values = {
        "mechanical_cad": mechanical_cad,
        "electrical_pcb": electrical_pcb,
        "circuit_sim": circuit_sim,
        "fea_structural": fea_structural,
        "fea_thermal": fea_thermal,
        "cfd_airflow": cfd_airflow,
        "architecture_bim": architecture_bim,
        "woodworking_cabinetry": woodworking_cabinetry,
        "manufacturing_cam": manufacturing_cam,
        "viewer_3d_mcp_app": viewer_3d_mcp_app,
        "lifecycle_hooks": lifecycle_hooks,
        "reviewer_subagent": reviewer_subagent,
        "deterministic_verification": deterministic_verification,
        "station_capability_adaptation": station_capability_adaptation,
        "offline_local_first": offline_local_first,
    }
    return {key: bool(values[key]) for key in CAPABILITY_KEYS}


def inspect_plugin(folder):
    """Statically inspect an agent plugin directory without executing any candidate files."""
    require(isinstance(folder, (str, os.PathLike)), "Provide a plugin directory path.")
    root = Path(folder)
    require(not _is_linked(root), "Linked plugin directories are not supported.")
    require(root.exists() and root.is_dir(), "Plugin directory does not exist.")
    root_resolved = root.resolve()
    roots = _plugin_roots(root, root_resolved)

    notes_state = {"symlink": False, "oversized": [], "malformed": []}
    manifests_found = []
    manifest_map = {}

    manifest_candidates = (
        "plugin.json",
        ".antigravity-plugin/plugin.json",
        ".codex-plugin/plugin.json",
        ".agents/plugins/marketplace.json",
        ".claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
        "mcp_config.json",
        "mcp.json",
        ".mcp.json",
        "hooks.json",
        "hooks/hooks.json",
    )
    for rel in manifest_candidates:
        data, present = _read_json_capped(root, root_resolved, rel, notes_state)
        if present:
            manifests_found.append(rel)
        if data is not None:
            manifest_map[rel] = data

    rules_dir_path, rules_linked = _safe_child(root, root_resolved, "rules")
    if rules_linked:
        notes_state["symlink"] = True
    rules_dir_present = (
        rules_dir_path is not None
        and rules_dir_path.exists()
        and rules_dir_path.is_dir()
    )

    plugin_json = manifest_map.get("plugin.json")
    has_antigravity_schema = (
        isinstance(plugin_json, dict)
        and isinstance(plugin_json.get("$schema"), str)
        and "antigravity" in plugin_json["$schema"].lower()
    )
    has_openai_ext = (
        isinstance(plugin_json, dict)
        and isinstance(plugin_json.get("extensions"), dict)
        and "com.openai" in plugin_json["extensions"]
    )

    formats = set()
    if "plugin.json" in manifests_found:
        formats.add("agent-plugins")
    if (
        any(
            m in manifests_found
            for m in (".antigravity-plugin/plugin.json", "mcp_config.json", "hooks.json")
        )
        or rules_dir_present
        or has_antigravity_schema
    ):
        formats.add("antigravity")

    codex_strong = (
        any(
            m in manifests_found
            for m in (
                ".codex-plugin/plugin.json",
                ".agents/plugins/marketplace.json",
                "mcp.json",
            )
        )
        or has_openai_ext
    )
    claude_strong = any(
        m in manifests_found
        for m in (
            ".claude-plugin/plugin.json",
            ".claude-plugin/marketplace.json",
            ".mcp.json",
        )
    )
    hooks_subdir = "hooks/hooks.json" in manifests_found
    if codex_strong or (hooks_subdir and not claude_strong):
        formats.add("codex")
    if claude_strong or (hooks_subdir and not codex_strong):
        formats.add("claude-code")

    primary_order = (
        "plugin.json",
        ".antigravity-plugin/plugin.json",
        ".codex-plugin/plugin.json",
        ".claude-plugin/plugin.json",
        ".agents/plugins/marketplace.json",
        ".claude-plugin/marketplace.json",
    )
    primary_manifests = [manifest_map[k] for k in primary_order if k in manifest_map]

    first_mp_plugin = {}
    for mp_key in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
        mp = manifest_map.get(mp_key)
        if isinstance(mp, dict) and isinstance(mp.get("plugins"), list):
            for entry in mp["plugins"]:
                if isinstance(entry, dict):
                    first_mp_plugin = entry
                    break
            if first_mp_plugin:
                break

    name_candidates = [m.get("name") for m in primary_manifests] + [
        first_mp_plugin.get("name"),
        root.name,
    ]
    plugin_name = _first_str(*name_candidates, limit=120) or "plugin"

    display_candidates = []
    for m in primary_manifests:
        display_candidates.extend(
            [
                m.get("displayName"),
                m.get("display_name"),
                m.get("interface", {}).get("displayName")
                if isinstance(m.get("interface"), dict)
                else None,
                m.get("extensions", {}).get("com.openai", {}).get("displayName")
                if isinstance(m.get("extensions"), dict)
                and isinstance(m.get("extensions", {}).get("com.openai"), dict)
                else None,
            ]
        )
    display_name = _first_str(*display_candidates, plugin_name, limit=160)

    version_candidates = []
    for m in primary_manifests:
        version_candidates.extend(
            [
                m.get("version"),
                m.get("metadata", {}).get("version")
                if isinstance(m.get("metadata"), dict)
                else None,
            ]
        )
    version_candidates.append(first_mp_plugin.get("version"))
    version = _first_str(*version_candidates, limit=64)

    desc_candidates = []
    for m in primary_manifests:
        iface = m.get("interface") if isinstance(m.get("interface"), dict) else {}
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        desc_candidates.extend(
            [
                m.get("description"),
                iface.get("longDescription"),
                iface.get("shortDescription"),
                meta.get("description"),
            ]
        )
    desc_candidates.append(first_mp_plugin.get("description"))
    description = _first_str(*desc_candidates, limit=1000)

    license_candidates = [m.get("license") for m in primary_manifests] + [
        first_mp_plugin.get("license")
    ]
    license_id = _first_str(*license_candidates, limit=128)

    suggested_prompts = _collect_prompts(primary_manifests)
    has_logo = _detect_logo(root, root_resolved, primary_manifests, notes_state)

    corpus_parts = []
    corpus_len = [0]
    _add_corpus(corpus_parts, corpus_len, f"{plugin_name} {display_name} {description}")
    for prompt in suggested_prompts:
        _add_corpus(corpus_parts, corpus_len, f"\n{prompt}")
    for m in primary_manifests:
        for field in ("keywords", "category", "categories"):
            val = m.get(field)
            if isinstance(val, list):
                _add_corpus(
                    corpus_parts,
                    corpus_len,
                    " " + " ".join(str(x) for x in val if isinstance(x, str)),
                )
            elif isinstance(val, str):
                _add_corpus(corpus_parts, corpus_len, f" {val}")

    # Collect MCP configs
    mcp_sources = [
        manifest_map[k]
        for k in ("mcp_config.json", "mcp.json", ".mcp.json")
        if k in manifest_map
    ]
    for m in primary_manifests:
        mcp_field = m.get("mcpServers")
        if isinstance(mcp_field, dict):
            mcp_sources.append({"mcpServers": mcp_field})
        elif isinstance(mcp_field, str) and mcp_field.strip():
            rel_mcp = mcp_field.strip().lstrip("./")
            if rel_mcp not in manifest_map:
                extra_mcp, _ = _read_json_capped(root, root_resolved, mcp_field, notes_state)
                if extra_mcp is not None:
                    mcp_sources.append(extra_mcp)
    mcp_servers, stdio_names, https_urls, http_urls, auth_names = _extract_mcp_servers(
        mcp_sources, corpus_parts, corpus_len
    )

    # Collect hook configs
    hook_sources = [
        manifest_map[k]
        for k in ("hooks.json", "hooks/hooks.json")
        if k in manifest_map
    ]
    for m in primary_manifests:
        hooks_field = m.get("hooks")
        if isinstance(hooks_field, dict):
            hook_sources.append({"hooks": hooks_field})
        elif isinstance(hooks_field, str) and hooks_field.strip():
            extra_hooks, _ = _read_json_capped(root, root_resolved, hooks_field, notes_state)
            if extra_hooks is not None:
                hook_sources.append(extra_hooks)
    hook_events, has_hook_commands = _extract_hooks(hook_sources)

    has_hook_scripts = False
    hooks_dir, hooks_linked = _safe_child(root, root_resolved, "hooks")
    if hooks_linked:
        notes_state["symlink"] = True
    elif hooks_dir is not None and hooks_dir.exists() and hooks_dir.is_dir():
        for entry in _iter_safe_entries(hooks_dir, root_resolved, notes_state):
            if entry.is_file() and entry.suffix.lower() in (
                ".sh",
                ".bash",
                ".zsh",
                ".py",
                ".js",
                ".mjs",
                ".ts",
                ".ps1",
                ".cmd",
                ".bat",
            ):
                has_hook_scripts = True
                break

    # Collect skills
    skill_names = set()

    def scan_skill_file(skill_file, fallback_name, rel_label):
        if len(skill_names) >= _MAX_COMPONENT_ITEMS:
            return
        if _is_linked(skill_file):
            notes_state["symlink"] = True
            return
        if not skill_file.exists() or not skill_file.is_file():
            return
        try:
            if not skill_file.resolve().is_relative_to(root_resolved):
                notes_state["symlink"] = True
                return
        except OSError:
            return
        raw_text = _read_text_capped(skill_file, rel_label, notes_state)
        fm, body = _parse_frontmatter(raw_text)
        skill_name = _first_str(fm.get("name"), fallback_name, limit=120)
        if skill_name:
            skill_names.add(skill_name)
        desc = fm.get("description", "") if isinstance(fm.get("description"), str) else ""
        _add_corpus(corpus_parts, corpus_len, f"\nSkill {skill_name}: {desc}\n{body}")

    def scan_skills_root(skills_dir, rel_base):
        for entry in _iter_safe_entries(skills_dir, root_resolved, notes_state):
            if len(skill_names) >= _MAX_COMPONENT_ITEMS:
                break
            if entry.is_dir():
                for candidate in ("SKILL.md", "skill.md"):
                    target = entry / candidate
                    if _is_linked(target):
                        notes_state["symlink"] = True
                        break
                    if target.exists() and target.is_file():
                        scan_skill_file(
                            target, entry.name, f"{rel_base}/{entry.name}/{candidate}"
                        )
                        break
            elif entry.is_file() and entry.suffix.lower() == ".md":
                scan_skill_file(entry, entry.stem, f"{rel_base}/{entry.name}")

    default_skills, skills_linked = _safe_child(root, root_resolved, "skills")
    if skills_linked:
        notes_state["symlink"] = True
    elif default_skills is not None:
        scan_skills_root(default_skills, "skills")

    for m in primary_manifests:
        declared = m.get("skills")
        items = [declared] if isinstance(declared, str) else declared if isinstance(declared, list) else []
        for item in items[:32]:
            if not isinstance(item, str):
                continue
            target, linked = _safe_child(root, root_resolved, item)
            if linked:
                notes_state["symlink"] = True
                continue
            if target is None or not target.exists():
                continue
            if target.is_dir():
                direct_md = next(
                    (target / cand for cand in ("SKILL.md", "skill.md") if (target / cand).exists()),
                    None,
                )
                if direct_md is not None:
                    scan_skill_file(direct_md, target.name, f"{target.name}/{direct_md.name}")
                else:
                    scan_skills_root(target, target.name)
            elif target.is_file() and target.suffix.lower() == ".md":
                scan_skill_file(target, target.stem, target.name)

    # Collect agents
    agent_names = set()
    reviewer_agent_found = False

    def scan_agent_file(agent_file, rel_label):
        nonlocal reviewer_agent_found
        if len(agent_names) >= _MAX_COMPONENT_ITEMS:
            return
        if _is_linked(agent_file):
            notes_state["symlink"] = True
            return
        if not agent_file.exists() or not agent_file.is_file():
            return
        try:
            if not agent_file.resolve().is_relative_to(root_resolved):
                notes_state["symlink"] = True
                return
        except OSError:
            return
        raw_text = _read_text_capped(agent_file, rel_label, notes_state)
        fm, body = _parse_frontmatter(raw_text)
        agent_name = _first_str(fm.get("name"), agent_file.stem, limit=120)
        if agent_name:
            agent_names.add(agent_name)
        desc = fm.get("description", "") if isinstance(fm.get("description"), str) else ""
        if re.search(
            r"\b(?:review\w*|audit\w*|verif\w*|inspect\w*|critic\w*|qa)\b",
            f"{agent_name} {desc}".lower(),
        ):
            reviewer_agent_found = True
        _add_corpus(corpus_parts, corpus_len, f"\nAgent {agent_name}: {desc}\n{body}")

    default_agents, agents_linked = _safe_child(root, root_resolved, "agents")
    if agents_linked:
        notes_state["symlink"] = True
    elif default_agents is not None:
        for entry in _iter_safe_entries(default_agents, root_resolved, notes_state):
            if entry.is_file() and entry.suffix.lower() == ".md":
                scan_agent_file(entry, f"agents/{entry.name}")

    for m in primary_manifests:
        declared = m.get("agents")
        items = [declared] if isinstance(declared, str) else declared if isinstance(declared, list) else []
        for item in items[:32]:
            if not isinstance(item, str):
                continue
            target, linked = _safe_child(root, root_resolved, item)
            if linked:
                notes_state["symlink"] = True
                continue
            if target is None or not target.exists():
                continue
            if target.is_dir():
                for entry in _iter_safe_entries(target, root_resolved, notes_state):
                    if entry.is_file() and entry.suffix.lower() == ".md":
                        scan_agent_file(entry, f"{target.name}/{entry.name}")
            elif target.is_file() and target.suffix.lower() == ".md":
                scan_agent_file(target, target.name)

    # Collect rules
    rule_names = set()

    def scan_rule_file(rule_file, rel_label):
        if len(rule_names) >= _MAX_COMPONENT_ITEMS:
            return
        if _is_linked(rule_file):
            notes_state["symlink"] = True
            return
        if not rule_file.exists() or not rule_file.is_file():
            return
        try:
            if not rule_file.resolve().is_relative_to(root_resolved):
                notes_state["symlink"] = True
                return
        except OSError:
            return
        raw_text = _read_text_capped(rule_file, rel_label, notes_state)
        fm, body = _parse_frontmatter(raw_text)
        rule_name = _first_str(fm.get("name"), rule_file.stem, limit=120)
        if rule_name:
            rule_names.add(rule_name)
        desc = fm.get("description", "") if isinstance(fm.get("description"), str) else ""
        _add_corpus(corpus_parts, corpus_len, f"\nRule {rule_name}: {desc}\n{body}")

    if rules_dir_present:
        for entry in _iter_safe_entries(rules_dir_path, root_resolved, notes_state):
            if entry.is_file() and entry.suffix.lower() in (".md", ".mdc", ".txt"):
                scan_rule_file(entry, f"rules/{entry.name}")

    for m in primary_manifests:
        declared = m.get("rules")
        items = [declared] if isinstance(declared, str) else declared if isinstance(declared, list) else []
        for item in items[:32]:
            if not isinstance(item, str):
                continue
            target, linked = _safe_child(root, root_resolved, item)
            if linked:
                notes_state["symlink"] = True
                continue
            if target is None or not target.exists():
                continue
            if target.is_dir():
                for entry in _iter_safe_entries(target, root_resolved, notes_state):
                    if entry.is_file() and entry.suffix.lower() in (".md", ".mdc", ".txt"):
                        scan_rule_file(entry, f"{target.name}/{entry.name}")
            elif target.is_file() and target.suffix.lower() in (".md", ".mdc", ".txt"):
                scan_rule_file(target, target.name)

    # Read root documentation for capability inference only
    for doc_name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "README.md"):
        doc_path, linked = _safe_child(root, root_resolved, doc_name)
        if linked:
            notes_state["symlink"] = True
            continue
        if doc_path is not None and doc_path.exists() and doc_path.is_file():
            _add_corpus(
                corpus_parts,
                corpus_len,
                "\n" + _read_text_capped(doc_path, doc_name, notes_state),
            )

    corpus = "".join(corpus_parts)
    detected_capabilities = _detect_capabilities(
        corpus,
        hook_events=hook_events,
        has_hook_scripts=has_hook_scripts,
        reviewer_agent_found=reviewer_agent_found,
        mcp_servers=mcp_servers,
    )

    security_notes = []
    if hook_events and has_hook_commands:
        security_notes.append(
            f"Executes local shell command(s) via lifecycle hooks ({', '.join(hook_events)})."
        )
    elif hook_events or has_hook_scripts:
        detail = ", ".join(hook_events) if hook_events else "hooks/"
        security_notes.append(
            f"Defines lifecycle hooks or hook scripts ({detail}); review statically before enabling."
        )
    if stdio_names:
        security_notes.append(
            f"Launches local stdio MCP server process(es): {', '.join(stdio_names)}."
        )
    if https_urls:
        security_notes.append(
            f"Connects to external HTTPS MCP URL(s): {', '.join(https_urls)}."
        )
    if http_urls:
        security_notes.append(
            f"Connects to unencrypted external HTTP MCP URL(s): {', '.join(http_urls)}."
        )
    if auth_names:
        security_notes.append(
            f"Requires user API keys, OAuth tokens, or auth credentials for MCP server(s): {', '.join(auth_names)}."
        )
    elif https_urls and re.search(
        r"\b(?:oauth|api[- ]?key|bearer\s+token|access\s+token)\b",
        corpus,
        re.IGNORECASE,
    ):
        security_notes.append(
            "References OAuth or user API keys for external service access."
        )
    if notes_state["symlink"]:
        security_notes.append(
            "Skipped symlinked or junction entry during read-only inspection."
        )
    if notes_state["oversized"]:
        security_notes.append(
            f"Capped or skipped oversized file(s) (> 1 MiB): {', '.join(notes_state['oversized'][:8])}."
        )
    if notes_state["malformed"]:
        security_notes.append(
            f"Ignored malformed JSON manifest(s): {', '.join(notes_state['malformed'][:8])}."
        )

    result = {
        "plugin": {
            "name": plugin_name,
            "display_name": display_name,
            "version": version,
            "description": description,
            "license": license_id,
            "formats_detected": sorted(formats),
            "manifests": sorted(manifests_found),
        },
        "components": {
            "skills": sorted(skill_names)[:_MAX_COMPONENT_ITEMS],
            "mcp_servers": mcp_servers[:_MAX_MCP_SERVERS],
            "hooks": hook_events[:_MAX_HOOK_EVENTS],
            "agents": sorted(agent_names)[:_MAX_COMPONENT_ITEMS],
            "rules": sorted(rule_names)[:_MAX_COMPONENT_ITEMS],
            "suggested_prompts": suggested_prompts[:_MAX_PROMPTS],
            "has_logo": bool(has_logo),
        },
        "security_notes": [n[:300] for n in security_notes[:_MAX_NOTES]],
        "detected_capabilities": detected_capabilities,
    }
    return _scrub(result, roots)


def compare_with_workshop(inspection, *, baseline=None):
    """Compare an inspected plugin's capabilities against CAD Workshop's verified baseline."""
    require(isinstance(inspection, dict), "Provide an inspected plugin report.")
    for key in ("plugin", "components", "detected_capabilities", "security_notes"):
        require(key in inspection, f"Missing '{key}' in plugin inspection.")
    plugin_info = inspection["plugin"]
    components = inspection["components"]
    caps = inspection["detected_capabilities"]
    security_notes = list(inspection["security_notes"])
    require(
        isinstance(plugin_info, dict)
        and isinstance(components, dict)
        and isinstance(caps, dict)
        and isinstance(security_notes, list),
        "Invalid plugin inspection structure.",
    )

    base = (
        WORKSHOP_BASELINE
        if baseline is None
        else {key: bool(baseline.get(key)) for key in CAPABILITY_KEYS}
    )
    normalized_caps = {key: bool(caps.get(key)) for key in CAPABILITY_KEYS}
    both = [k for k in CAPABILITY_KEYS if normalized_caps[k] and base[k]]
    candidate_only = [
        k for k in CAPABILITY_KEYS if normalized_caps[k] and not base[k]
    ]
    workshop_only = [
        k for k in CAPABILITY_KEYS if not normalized_caps[k] and base[k]
    ]

    recommendations = []
    if candidate_only:
        recommendations.append(
            f"Candidate adds capabilities beyond the selected baseline ({', '.join(candidate_only)}); qualify with synthetic fixtures in an isolated environment."
        )
    if normalized_caps["viewer_3d_mcp_app"]:
        recommendations.append(
            "Candidate exposes an interactive MCP App 3D/waveform viewport; cross-check rendered views against CAD Workshop's deterministic STEP, SVG, and Web Studio exports."
        )
    if normalized_caps["lifecycle_hooks"]:
        recommendations.append(
            "Candidate relies on lifecycle shell hooks; inspect hook triggers statically and keep CAD Workshop's `cad validate` checks as the authoritative gate."
        )
    if normalized_caps["reviewer_subagent"]:
        recommendations.append(
            "Candidate includes a reviewer subagent; compare against CAD Workshop's explicit `cad review` and `cad ai review` second-reader packets."
        )
    if both:
        recommendations.append(
            f"Run side-by-side synthetic checks (`cad vet init --track step|dxf|benchmark`) across overlapping capabilities: {', '.join(both)}."
        )
    if workshop_only:
        recommendations.append(
            f"Keep CAD Workshop workflows active for unique capabilities: {', '.join(workshop_only)}."
        )

    formats = plugin_info.get("formats_detected") or []
    if isinstance(formats, list) and formats and "antigravity" not in formats:
        recommendations.append(
            f"Portability note: detected {', '.join(formats)} layout without Antigravity manifest files (`mcp_config.json`, `hooks.json`, `rules/`)."
        )
    if security_notes:
        recommendations.append(
            "Enforce isolation before trial runs: keep personal credentials, workshop write access, and unreviewed external MCP network traffic disabled."
        )
    if not recommendations:
        recommendations.append(
            "Plugin exposes static guidance without overlapping CAD capabilities; review skills and rules manually before enabling."
        )

    report = {
        "candidate": plugin_info,
        "components": components,
        "detected_capabilities": normalized_caps,
        "parity": {
            "both": both,
            "candidate_only": candidate_only,
            "workshop_only": workshop_only,
        },
        "security_notes": security_notes,
        "recommendations": [r[:600] for r in recommendations[:8]],
    }
    return _scrub(report, _plugin_roots(core.ROOT))


def _format_plugin_report(report):
    cand = report["candidate"]
    comp = report["components"]
    parity = report["parity"]
    title = cand.get("display_name") or cand.get("name") or "plugin"
    version = f" {cand['version']}" if cand.get("version") else ""
    formats = ", ".join(cand.get("formats_detected") or ()) or "none"
    lines = [
        f"Plugin: {title} ({cand.get('name', 'plugin')}{version})",
        f"Formats: {formats}",
        (
            f"Components: {len(comp.get('skills', []))} skill(s), "
            f"{len(comp.get('mcp_servers', []))} MCP server(s), "
            f"{len(comp.get('hooks', []))} hook event(s), "
            f"{len(comp.get('agents', []))} agent(s), "
            f"{len(comp.get('rules', []))} rule(s)"
        ),
        "Both: " + (", ".join(parity["both"]) or "none"),
        "Candidate only: " + (", ".join(parity["candidate_only"]) or "none"),
        "CAD Workshop only: " + (", ".join(parity["workshop_only"]) or "none"),
        "Security notes:",
    ]
    if report["security_notes"]:
        lines.extend(f"  - {note}" for note in report["security_notes"])
    else:
        lines.append("  - none")
    if report.get("recommendations"):
        lines.append("Recommendations:")
        lines.extend(f"  - {rec}" for rec in report["recommendations"])
    return "\n".join(lines)


def register(sub):
    group = sub.add_parser(
        "vet", help="test a tool through synthetic files without launching it"
    )
    actions = group.add_subparsers(dest="action", required=True)
    for action in ("init", "check"):
        p = actions.add_parser(action)
        if action == "init":
            p.add_argument("name")
            p.add_argument("--version", required=True)
            p.add_argument("--track", choices=TRACKS, required=True)
        else:
            p.add_argument("card", type=Path)
            p.add_argument("observations", nargs="+", type=Path)
            p.add_argument("--baseline", type=Path)
        p.add_argument("--artifact", type=Path, required=True)
        p.add_argument("--output", type=Path)
        p.add_argument("--json", action="store_true")
    inspect = actions.add_parser(
        "inspect-plugin",
        help="statically inspect an agent plugin directory and compare capabilities",
    )
    inspect.add_argument("directory", type=Path)
    inspect.add_argument("--json", action="store_true")


def run(args):
    if args.action == "inspect-plugin":
        report = compare_with_workshop(inspect_plugin(args.directory))
        if args.json:
            print(json.dumps(report, indent=2, allow_nan=False))
        else:
            print(_format_plugin_report(report))
        return 0
    if args.action == "init":
        files = issue(args.name, args.version, args.track, args.artifact)
        data = files["candidate.json"]
        status = 0
    else:
        data = evaluate(args.card, args.artifact, args.observations, args.baseline)
        files = {"decision.json": data, "index.html": render(data)}
        status = {"blocked": 1, "pending": 2, "ready_for_review": 0}[data["status"]]
    dest = write(files, "vet-" + args.action, args.output)
    if args.json:
        print(json.dumps({"directory": str(dest), **data}, indent=2))
    else:
        print(data.get("status", "Test kit prepared"), dest)
        for item in data.get("blocked", []) + data.get("pending", []):
            print("-", item)
    return status


def render(data):
    from .benchmark import report

    c = data["candidate"]
    title = escape(c["name"] + " · " + c["version"])
    body = f"<h1>{title}</h1><p>{escape(c['track'].upper())} · Review by {data['review_by']}</p>"
    body += f"<h2>{escape(data['status'].replace('_', ' ').capitalize())}</h2><p>{escape(data['scope'])}</p>"
    for section in ("blocked", "pending"):
        if data[section]:
            body += (
                "<h3>"
                + section.title()
                + "</h3><ul>"
                + "".join("<li>" + escape(v) + "</li>" for v in data[section])
                + "</ul>"
            )
    for trial in data["trials"]:
        body += (
            "<section><h2>"
            + escape(trial["trial"])
            + (" · Pass" if trial["ok"] else " · Failed")
            + "</h2>"
        )
        if "checks" in trial:
            body += "<table><tr><th>Measurement</th><th>Observed</th><th>Expected</th><th>Result</th></tr>"
            for row in trial["checks"]:
                body += f"<tr><td>{escape(row['field'])}</td><td>{row['observed']}</td><td>{escape(row['expected'])}</td><td>{'Pass' if row['passed'] else 'Fail'}</td></tr>"
            body += "</table>"
        else:
            body += f"<p>Technical {trial['technical']} / 70 · Change {trial['delta']:+g}</p>"
            body += "<pre>" + escape(json.dumps(trial["changes"], indent=2)) + "</pre>"
            body += "<p>" + escape(" · ".join(trial["corrections"])) + "</p>"
        body += "</section>"
    body += (
        "<h2>Candidate record</h2><pre>" + escape(json.dumps(c, indent=2)) + "</pre>"
    )
    css = Path(report.__file__).with_name("report.css").read_text(encoding="utf8")
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Tool review · {title}</title><style>{css} pre{{white-space:pre-wrap;overflow-wrap:anywhere}} table{{display:block;overflow:auto}}</style><header>CAD Workshop · Tool review</header><main>{body}</main></html>'
