"""Check a separately recorded brief against a verified CAD revision."""

import json
import math

from . import core
from .app import dimensions
from .parts.catalog import require
from .review import records
from .review.delta import step_solids

LIMIT = 128 * 1024
NAME = "intent.json"


def number(n):
    return type(n) in (int, float) and abs(n) <= 1e15 and math.isfinite(n)


def decode(raw):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), "Duplicate JSON key.")
        return data

    require(len(raw) <= LIMIT, "Review file is too large.")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError) as exc:
        raise ValueError("Expected finite, unique fields in UTF-8 JSON.") from exc
    require(isinstance(data, dict), "Expected a JSON object.")
    return data


def read(path):
    with records.regular(path).open("rb") as f:
        return decode(f.read(LIMIT + 1))


def current(folder):
    path = folder / NAME
    if not (path.exists() or path.is_symlink() or path.is_junction()):
        return None
    return read(path)


def digest(spec):
    return (
        records.sha(json.dumps(spec, sort_keys=True, allow_nan=False).encode())
        if spec is not None
        else None
    )


def measure(rec):
    """Separate input units, verified schedules and directly reopened solid extents."""
    values = {
        "source." + k: v
        for k, v in dimensions.editable(rec.files["design.toml"], rec.data).items()
    }
    review = records.describe(rec)

    def flatten(key, v):
        if isinstance(v, dict):
            for field, item in v.items():
                flatten(key + "." + field, item)
        elif isinstance(v, list):
            for i, item in enumerate(v):
                flatten(key + "." + str(i), item)
        elif number(v):
            require(key not in values, "Ambiguous measurement name.")
            values[key] = v

    flatten("metric", review["metrics"])
    flatten("feature", review.get("features", {}))
    values["review.findings"] = len(review["findings"])
    if "access" in review:
        values["review.unreachable"] = len(review["access"]["unreachable"])
    if "model.step" in rec.files:
        shapes = step_solids(rec.files["model.step"])
        bounds = [s.bounding_box() for s in shapes]
        values["step.solids"] = len(shapes)
        for i, axis in enumerate("xyz"):
            high = max(tuple(box.max)[i] for box in bounds)
            low = min(tuple(box.min)[i] for box in bounds)
            values[f"step.{axis}_mm"] = round(high - low, 6)
    return values


def assess(values, rules):
    """A bounded weighted sum allows clearances without evaluating expressions."""
    require(
        isinstance(rules, dict) and 1 <= len(rules) <= 512,
        "Supply 1 to 512 requirements (e.g. --target metric.height_mm=10 or --lock source.dimensions.outside_mm).",
    )
    checks = []
    for key, rule in rules.items():
        require(
            isinstance(key, str)
            and key.strip()
            and key.isprintable()
            and len(key) <= 160,
            "Invalid requirement name.",
        )
        if number(rule):
            rule = {"target": rule}
        require(
            isinstance(rule, dict)
            and rule.keys() <= {"target", "tolerance", "min", "max", "terms", "offset"},
            f"Invalid rule for {key}.",
        )
        terms = rule.get("terms", {key: 1})
        offset = rule.get("offset", 0)
        require(
            isinstance(terms, dict)
            and 1 <= len(terms) <= 16
            and number(offset)
            and all(
                name in values
                and number(values[name])
                and number(weight)
                and weight != 0
                for name, weight in terms.items()
            ),
            f"Unknown or invalid measurement for {key}. Use intent list.",
        )
        value = offset + sum(values[name] * weight for name, weight in terms.items())
        require(number(value), f"Measurement out of range for {key}.")
        if "target" in rule:
            target = rule["target"]
            tol = rule.get("tolerance", 0)
            require(
                number(target)
                and number(tol)
                and tol >= 0
                and not {"min", "max"}.intersection(rule),
                f"Invalid target for {key}.",
            )
            lo, hi = target - tol, target + tol
            expected = f"{target:.15g}" if tol == 0 else f"{target:.15g} ± {tol:.15g}"
        else:
            require(
                "tolerance" not in rule
                and ("min" in rule or "max" in rule)
                and all(number(rule[k]) for k in ("min", "max") if k in rule),
                f"Supply a target or limits for {key}.",
            )
            lo, hi = rule.get("min", -math.inf), rule.get("max", math.inf)
            require(lo <= hi, f"Reversed range for {key}.")
            expected = " and ".join(
                f"{k} {rule[k]:.15g}" for k in ("min", "max") if k in rule
            )
        passed = lo <= value <= hi
        checks.append(
            {
                "field": key,
                "observed": value,
                "expected": expected,
                "passed": passed,
                "inputs": list(terms),
            }
        )
    missing = [c for c in checks if not c["passed"]]
    return {
        "ok": not missing,
        "checks": checks,
        "corrections": [
            f"{c['field']} measured {c['observed']:.15g}, required {c['expected']}. Recheck {', '.join(c['inputs'])}."
            for c in missing
        ],
    }


def evaluate(rec, spec):
    require(
        isinstance(spec, dict)
        and set(spec) == {"schema", "project", "kind", "units", "rules"}
        and type(spec["schema"]) is int
        and spec["schema"] == 1
        and spec["project"] == rec.folder.name
        and spec["kind"] == rec.kind
        and spec["units"] == rec.data.get("units", "mm"),
        "Requirements must match the project, kind and source units.",
    )
    return {
        **rec.identity(),
        "intent_sha256": digest(spec),
        **assess(measure(rec), spec["rules"]),
    }


def enforce(rec, spec):
    if spec is not None:
        report = evaluate(rec, spec)
        require(
            report["ok"], "Correction required. " + " ".join(report["corrections"][:4])
        )


def checked(rec):
    path, report = core.workflow(rec.kind).validate(rec.folder)[:2]
    require(
        path == rec.directory
        and report == rec.report
        and records.read(rec.folder).digest == rec.digest,
        "Build changed during validation.",
    )


def create(rec, targets, locks):
    values = measure(rec)
    rules = {}
    for k in locks:
        require(k in values and k not in rules, f"Unknown or duplicate lock {k}.")
        rules[k] = values[k]
    for k, v in targets.items():
        require(k not in rules and number(v), f"Invalid or locked target {k}.")
        rules[k] = v
    assess(values, rules)
    spec = {
        "schema": 1,
        "project": rec.folder.name,
        "kind": rec.kind,
        "units": rec.data.get("units", "mm"),
        "rules": rules,
    }
    raw = (json.dumps(spec, indent=2, allow_nan=False) + "\n").encode()
    require(
        len(raw) <= LIMIT and records.read(rec.folder).digest == rec.digest,
        "Requirements too large or revision changed.",
    )
    with (rec.folder / NAME).open("xb") as f:
        f.write(raw)
    return spec


def propose(folder, rec, spec, variables):
    """Estimate a local sensitivity matrix. Only a rebuilt solution may be proposed."""
    import numpy as np

    from . import machine
    from .app import projects

    info = projects.describe(folder)
    require(
        info.get("digest") == rec.digest and info.get("intent_sha") == digest(spec),
        "Refresh the design and its requirements.",
    )
    require(
        1 <= len(variables) <= 8
        and len(set(variables)) == len(variables)
        and all(v in info["parameters"] for v in variables),
        "Choose one to eight distinct editable parameters.",
    )
    start = evaluate(rec, spec)
    initial = np.array([info["parameters"][v] for v in variables], dtype=float)
    config = machine.load()

    def observe(x):
        edits = {
            v: str(round(float(a), 8))
            for v, a, b in zip(variables, x, initial)
            if round(float(a), 8) != b
        }
        if not edits:
            return start, {}
        with projects.candidate(
            folder, {**info, "op": "preview", "changes": edits}, config
        ) as probe:
            return evaluate(probe, spec), edits

    def measurements(result):
        return np.array([r["observed"] for r in result["checks"]], dtype=float)

    def residual(check):
        if check["passed"]:
            return 0
        rule = spec["rules"][check["field"]]
        current = check["observed"]
        if number(rule):
            return rule - current
        if "target" in rule:
            return rule["target"] - current
        if "min" in rule and current < rule["min"]:
            return rule["min"] - current
        return rule["max"] - current

    current = initial.copy()
    result, edits = start, {}
    for _ in range(2):
        if result["ok"]:
            break
        columns = []
        for i, base in enumerate(current):
            step = max(0.01, abs(base) * 0.001)
            for direction in (1, -1):
                shift = current.copy()
                shift[i] += direction * step
                try:
                    proposal, _changes = observe(shift)
                except ValueError:
                    continue
                columns.append(
                    (measurements(proposal) - measurements(result)) / (direction * step)
                )
                break
            else:
                raise ValueError(
                    f"Cannot vary {variables[i]} continuously. Check constraints manually."
                )
        delta = np.linalg.lstsq(
            np.column_stack(columns),
            np.array([residual(c) for c in result["checks"]]),
            rcond=None,
        )[0]
        if (
            not np.isfinite(delta).all()
            or max(abs(delta)) > 1e5
            or max(abs(delta)) < 1e-8
        ):
            break
        current = np.round(current + delta, 8)
        try:
            result, edits = observe(current)
        except ValueError as exc:
            raise ValueError(
                "No validated suggestion. Review the requested changes and parameter limits."
            ) from exc
    projects.guard(folder, info)
    return {
        "ok": result["ok"],
        "temporary": True,
        "before": start,
        "review": result,
        "changes": edits if result["ok"] else {},
    }


def register(sub):
    group = sub.add_parser(
        "intent", help="record and verify a design brief against CAD evidence"
    )
    actions = group.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("suggest", "solve for selected continuous dimensions in temporary geometry"),
        ("list", "show available measurements"),
        ("init", "create intent.json once"),
        ("check", "check a build or isolated edit"),
    ):
        cmd = actions.add_parser(action, help=help_text)
        cmd.add_argument("name")
        cmd.add_argument("--json", action="store_true")
        if action == "init":
            cmd.add_argument(
                "--target", action="append", default=[], metavar="KEY=VALUE"
            )
            cmd.add_argument("--lock", action="append", default=[], metavar="KEY")
        if action == "suggest":
            cmd.add_argument(
                "--vary", action="append", required=True, metavar="PARAMETER"
            )
        if action == "check":
            cmd.add_argument(
                "--set", action="append", default=[], metavar="PARAMETER=VALUE"
            )


def assignments(items):
    result = {}
    for item in items:
        key, sep, value = item.rpartition("=")
        require(sep and key and key not in result, "Use unique KEY=VALUE settings.")
        result[key] = value
    return result


def run(args):
    from . import machine
    from .app import projects

    folder = records.project(args.name)
    rec = records.read(folder)
    checked(rec)
    status = 0
    if args.action == "list":
        report = measure(rec)
    elif args.action == "init":
        report = create(
            rec, {k: float(v) for k, v in assignments(args.target).items()}, args.lock
        )
    else:
        spec = current(folder)
        require(spec is not None, "Record requirements with cad intent init first.")
        if args.action == "suggest":
            report = propose(folder, rec, spec, args.vary)
        elif args.set:
            req = {
                **projects.describe(folder),
                "op": "preview",
                "changes": assignments(args.set),
            }
            with projects.candidate(folder, req, machine.load()) as proposed:
                report = evaluate(proposed, spec)
            report["temporary"] = True
        else:
            report = evaluate(rec, spec)
        require(
            digest(current(folder)) == digest(spec)
            and records.read(folder).digest == rec.digest,
            "Project or requirements changed. Recheck.",
        )
        status = int(not report["ok"])
    if args.json or args.action != "check":
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print(
            f"{len(report['checks'])} requirements · "
            + ("passed" if not status else "correction required")
        )
        for msg in report["corrections"]:
            print(msg)
    return status
