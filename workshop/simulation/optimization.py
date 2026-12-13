"""Select stock thickness with a monotone beam screen and optional 3D recheck."""

import csv
import math
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import scipy
from scipy.optimize import brentq

from .. import core, variants
from ..parts.catalog import number, require, schema
from . import check_result, read, write

KINDS = ("part",)
ENGINE = "SciPy"
BOUNDS = {
    "density_kg_m3": (1, 30000),
    "young_mpa": (1, 1e6),
    "poisson_ratio": (0, 0.49),
    "yield_mpa": (0.1, 10000),
    "yield_factor": (1, 100),
    "load_n": (0.001, 1e6),
    "displacement_limit_mm": (0.0001, 100),
    "mesh_mm": (0.1, 50),
    "refinement": (0.4, 0.9),
}


def settings(c):
    schema(c, [*BOUNDS, "material", "gauges_mm"], "plate study")
    for name, bounds in BOUNDS.items():
        number(c[name], name, *bounds)
    from . import structural

    structural.settings(parameters(c))
    stock = c["gauges_mm"]
    require(
        isinstance(stock, list) and 2 <= len(stock) <= 16,
        "Use 2 to 16 available stock gauges",
    )
    gauges = sorted(number(g, "gauge (mm)", 0.1, 100) for g in stock)
    require(len(gauges) == len(set(gauges)), "Duplicate stock thickness")
    return gauges


def screen(c, length, breadth, area, height):
    # Units N and mm, 1 MPa = 1 N/mm². End force on a prismatic cantilever.
    delta = 4 * c["load_n"] * length**3 / (c["young_mpa"] * breadth * height**3)
    stress = 6 * c["load_n"] * length / (breadth * height**2)
    utilization = max(
        delta / c["displacement_limit_mm"], stress * c["yield_factor"] / c["yield_mpa"]
    )
    return {
        "height_mm": height,
        "mass_g": area * height * c["density_kg_m3"] * 1e-6,
        "deflection_mm": delta,
        "stress_mpa": stress,
        "utilization": utilization,
    }


def build_candidate(source, dest, data, height):
    workflow = core.workflow("part")
    dest.mkdir()
    master = (source / "design.toml").read_bytes()
    revised = variants.change(master, "dimensions.height_mm", str(height))
    (dest / "design.toml").write_bytes(revised)
    workflow.build(dest, data["profile"])
    path, report, *_ = workflow.validate(dest)
    original = data["checks"]["step"]["volume_mm3"]
    new = report["checks"]["step"]
    require(
        new["verified_bores"] == 4
        and report["target_bores_mm"] == data["target_bores_mm"]
        and report["envelope_mm"] == [*data["envelope_mm"][:2], height]
        and math.isclose(
            new["volume_mm3"], original * height / data["envelope_mm"][2], rel_tol=1e-6
        ),
        "Rebuilt candidate failed the volume, hole or envelope check",
    )
    return path


def parameters(c):
    return {
        k: v
        for k, v in c.items()
        if k not in ("yield_factor", "density_kg_m3", "gauges_mm")
    } | {"direction": "-z"}


def fem(c, source, output):
    from . import structural

    output.mkdir()
    result = structural.run(parameters(c), source, output, native=True)
    check_result(result)
    write(output / "fem.json", result)
    return result


def chart(rows, path):
    height = 130 + len(rows) * 38
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 690 {height}" width="690" height="{height}"><rect width="100%" height="100%" fill="white"/><g font-family="system-ui,sans-serif" fill="#193b43" font-size="15">',
        '<text x="12" y="33" font-size="22" font-weight="bold">Plate stock comparison</text>',
        '<text x="12" y="60">Mass in grams  ·  Beam demand at or below 100% passes the screen</text>',
        '<g font-size="13" font-weight="bold"><text x="12" y="96">STOCK</text><text x="104" y="96">MASS</text><text x="414" y="96">DEMAND</text><text x="534" y="96">REVIEW</text></g>',
    ]
    maximum = max(r["mass_g"] for r in rows)
    for i, r in enumerate(rows):
        color = {
            "candidate": "#046d60",
            "screened": "#66948a",
            "over limit": "#ac512e",
            "FEM review": "#ac512e",
        }[r["status"]]
        y = 127 + i * 38
        width = r["mass_g"] * 207 / maximum
        svg.append(
            f'<text x="12" y="{y}">{r["height_mm"]:g} mm</text><rect x="104" y="{y - 13}" width="{width:.3f}" height="15" rx="3" fill="{color}"/><text x="321" y="{y}">{r["mass_g"]:.2f} g</text>'
            f'<text x="414" y="{y}">{r["utilization"]:.1%}</text><text x="534" y="{y}" fill="{color}" font-weight="bold">{r["status"]}</text>'
        )
    path.write_text("".join(svg) + "</g></svg>", encoding="utf8")


def run(config, source, output, *, native=False):
    c = config
    gauges = settings(c)
    data = read(source / "checks.json")
    require(data.get("part") == "plate", "Select a mounting plate")
    length, width, current = data["envelope_mm"]
    d = core.read_toml(source / "design.toml")["dimensions"]
    breadth = width - max(2 * d["corner_mm"], 2 * max(data["target_bores_mm"]))
    require(
        breadth > 0 and length >= 10 * max(current, *gauges),
        "Use positive net breadth and a span of at least 10 times each thickness",
    )
    printer = data["printer"]
    require(
        printer["min_layers"] * printer["layer_mm"] <= gauges[0]
        and gauges[-1] <= printer["build_mm"][2],
        "Choose stock within the source profile height range",
    )
    area = data["checks"]["step"]["volume_mm3"] / current

    def evaluate(height):
        return screen(c, length, breadth, area, height)

    baseline = evaluate(current)
    # Positive monotone demand gives a unique threshold. Check against a closed form.
    minimum = brentq(lambda h: evaluate(h)["utilization"] - 1, 1e-8, 1e9, xtol=1e-12)
    expected = max(
        current * (baseline["deflection_mm"] / c["displacement_limit_mm"]) ** (1 / 3),
        current
        * math.sqrt(baseline["stress_mpa"] * c["yield_factor"] / c["yield_mpa"]),
    )
    require(
        math.isclose(expected, minimum, rel_tol=1e-7),
        "Thickness bound failed the independent check",
    )
    rows = [evaluate(h) for h in gauges]
    for row in rows:
        row["status"] = "screened" if row["utilization"] <= 1 else "over limit"
    candidate = next((r for r in rows if r["status"] == "screened"), None)
    checks = {
        "Continuous thickness agrees with the closed-form design limits": True,
        "All listed gauges checked against deflection and factored yield": True,
    }
    metrics = {"Original mass (g)": baseline["mass_g"]}
    warnings = []
    engine = f"SciPy {scipy.__version__} · bracketed beam solution"
    if native:
        original = fem(c, source, output / "baseline")
        engine += " + " + original["engine"]
        metrics["Original FEM tip travel (mm)"] = original["tip_displacement_mm"]
        metrics["Original FEM peak (MPa)"] = original["peak_stress_mpa"]
        warnings.extend(
            "Original plate · " + msg for msg in original.get("warnings", [])
        )
        if original["yield_ratio"] * c["yield_factor"] > 1:
            warnings.append("Original FEM peak exceeds the factored stress limit.")
        checks["Original plate passed the native calculation checks"] = True
    if candidate is not None:
        with TemporaryDirectory() as tmp:
            path = build_candidate(
                source, Path(tmp) / data["project"], data, candidate["height_mm"]
            )
            checks[
                "Regenerated STEP volume, envelope and four bore locations verified"
            ] = True
            if native:
                solved = fem(c, path, output / "trial")
                metrics["Trial FEM tip travel (mm)"] = solved["tip_displacement_mm"]
                metrics["Trial FEM peak (MPa)"] = solved["peak_stress_mpa"]
                checks["Trial plate passed the native calculation checks"] = True
                warnings.extend(
                    "Trial plate · " + msg for msg in solved.get("warnings", [])
                )
                if (
                    solved.get("warnings")
                    or solved["displacement_ratio"] > 1
                    or solved["yield_ratio"] * c["yield_factor"] > 1
                ):
                    candidate["status"] = "FEM review"
                    warnings.append(
                        "Withheld the trial after the 3D check. Review its results and rerun with revised stock choices."
                    )
                    candidate = None
            if candidate:
                shutil.copyfile(path / "design.toml", output / "candidate.toml")
                shutil.copyfile(path / "model.step", output / "candidate.step")
        if candidate:
            candidate["status"] = "candidate"
            metrics.update(
                {
                    "Candidate mass (g)": candidate["mass_g"],
                    "Candidate stock (mm)": candidate["height_mm"],
                    "Mass reduction (%)": 100
                    * (1 - candidate["mass_g"] / baseline["mass_g"]),
                    "Candidate beam travel (mm)": candidate["deflection_mm"],
                    "Candidate beam stress (MPa)": candidate["stress_mpa"],
                }
            )
            if candidate["height_mm"] >= current:
                warnings.append("No lighter listed gauge met the beam screen.")
    else:
        warnings.append(
            "No listed gauge met both beam limits. No candidate was exported."
        )
    metrics.update(
        {
            "Original stock (mm)": current,
            "Continuous beam minimum (mm)": minimum,
            "Gauges evaluated": len(rows),
        }
    )
    if baseline["utilization"] > 1:
        warnings.append("The original thickness exceeds a beam screening limit.")
    if not native and candidate:
        warnings.append(
            "Provisional beam selection. Run --native to check local 3D stresses and deflection before considering the change."
        )
    with (output / "gauges.csv").open("w", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    chart(rows, output / "plot.svg")
    return {
        "engine": engine,
        "metrics": metrics,
        "checks": checks,
        "warnings": warnings,
        "baseline": baseline,
        "gauges": rows,
        "candidate_mm": candidate["height_mm"] if candidate else None,
        "assumptions": [
            f"{c['material']}, density {c['density_kg_m3']:g} kg/m³, E {c['young_mpa']:g} MPa, yield {c['yield_mpa']:g} MPa.",
            f"Clamp X-min. Apply {c['load_n']:g} N downward across X-max. Limit travel to {c['displacement_limit_mm']:g} mm and multiply stress by {c['yield_factor']:g} before comparing to yield.",
            f"Beam screen uses {length:g} mm span and constant {breadth:g} mm breadth, subtracting the larger of two bore diameters or two corner radii. Mass uses the nominal STEP volume.",
        ],
        "limitations": [
            "The beam approximation omits local hole and clamp effects, shear and plate action. It gives no guaranteed bound.",
            "Only thickness varies. Check interfaces, bolt engagement, stock tolerances, material certificates, fatigue, deflection and local stress independently.",
            "Only the lightest beam-screened size is rebuilt. Native checks cover the original and that trial. Review mesh sensitivity before use."
            if native
            else "No 3D stress solution was run. Material is homogeneous and independent of the project's illustrative printer profile.",
        ],
    }
