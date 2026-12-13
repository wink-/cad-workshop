"""A pressure-driven, axisymmetric pipe segment for OpenCFD OpenFOAM icoFoam."""

import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ...parts.catalog import require

NR = 24
NZ = 6
ANGLE = math.radians(2)


def write_case(path, flow):
    """One cell across a 4° wedge. Generate only fixed dictionaries plus SI numbers."""
    radius = flow.radius
    x = radius * math.cos(ANGLE)
    y = radius * math.sin(ANGLE)
    length = flow.length
    nu = flow.viscosity / flow.density
    pressure = flow.dp / flow.density
    end = 4 * radius**2 / nu
    # Resolve radial diffusion and keep the peak axial Courant number below 0.45.
    steps = 2 * max(4 * NR**2, math.ceil(end * flow.speed * NZ / (0.45 * length)))
    require(
        steps <= 10000,
        "Lower the pressure difference for this aspect ratio. Native case exceeds 10000 time steps.",
    )
    for section in ("0", "constant", "system"):
        (path / section).mkdir(parents=True)

    def save(filename, text, cls="dictionary"):
        header = f"""FoamFile
{{
    version 2.0;
    format ascii;
    class {cls};
    object {Path(filename).name};
}}
"""
        (path / filename).write_text(header + text, encoding="ascii", newline="\n")

    save(
        "system/blockMeshDict",
        f"""
scale 1;
vertices
(
    (0 0 0)
    ({x} {-y} 0)
    ({x} {y} 0)
    (0 0 {length})
    ({x} {-y} {length})
    ({x} {y} {length})
);
blocks
(
    hex (0 1 2 0 3 4 5 3) ({NR} 1 {NZ}) simpleGrading (1 1 1)
);
edges ();
boundary
(
    inlet  {{ type patch; faces ((0 0 2 1)); }}
    outlet {{ type patch; faces ((3 4 5 3)); }}
    bore   {{ type wall; faces ((1 2 5 4)); }}
    front  {{ type wedge; faces ((0 1 4 3)); }}
    back   {{ type wedge; faces ((0 3 5 2)); }}
    axis   {{ type empty; faces ((0 3 3 0)); }}
);
mergePatchPairs ();
""",
    )
    save(
        "constant/transportProperties",
        f"""
nu [0 2 -1 0 0 0 0] {nu};
""",
    )
    save(
        "0/U",
        """
dimensions [0 1 -1 0 0 0 0];
internalField uniform (0 0 0);
boundaryField
{
    inlet  { type zeroGradient; }
    outlet { type zeroGradient; }
    bore   { type fixedValue; value uniform (0 0 0); }
    front  { type wedge; }
    back   { type wedge; }
    axis   { type empty; }
}
""",
        "volVectorField",
    )
    # A linear pressure initialization avoids an artificial step on the inlet.
    initial = "\n".join(
        str(pressure * (1 - (i + 0.5) / NZ)) for i in range(NZ) for _ in range(NR)
    )
    save(
        "0/p",
        f"""
dimensions [0 2 -2 0 0 0 0];
internalField nonuniform List<scalar>
{NR * NZ}
(
{initial}
);
boundaryField
{{
    inlet  {{ type fixedValue; value uniform {pressure}; }}
    outlet {{ type fixedValue; value uniform 0; }}
    bore   {{ type zeroGradient; }}
    front  {{ type wedge; }}
    back   {{ type wedge; }}
    axis   {{ type empty; }}
}}
""",
        "volScalarField",
    )
    save(
        "system/controlDict",
        f"""
application icoFoam;
startFrom startTime;
startTime 0;
stopAt endTime;
endTime {end};
deltaT {end / steps};
writeControl timeStep;
writeInterval {steps // 2};
purgeWrite 0;
writeFormat ascii;
writePrecision 12;
writeCompression off;
timeFormat general;
timePrecision 12;
runTimeModifiable false;
""",
    )
    save(
        "system/fvSchemes",
        """
ddtSchemes { default Euler; }
gradSchemes { default Gauss linear; }
divSchemes
{
    default none;
    div(phi,U) Gauss linear;
}
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default linear; }
snGradSchemes { default corrected; }
fluxRequired { default no; p; }
""",
    )
    save(
        "system/fvSolution",
        """
solvers
{
    "p(Final)?"
    {
        solver PCG;
        preconditioner DIC;
        tolerance 1e-10;
        relTol 0;
    }
    U
    {
        solver smoothSolver;
        smoother symGaussSeidel;
        tolerance 1e-10;
        relTol 0;
    }
}
PISO
{
    nCorrectors 2;
    nNonOrthogonalCorrectors 0;
}
""",
    )
    return {
        "steps": steps,
        "end_s": end,
        "cells": NR * NZ,
        "radial_cells": NR,
        "axial_cells": NZ,
        "angle_deg": 4,
    }


def executable(name):
    directory = os.environ.get("CAD_OPENFOAM_BIN")
    if directory:
        require(
            Path(directory).is_absolute()
            and os.pathsep not in directory
            and Path(directory).is_dir(),
            "CAD_OPENFOAM_BIN must be an absolute directory",
        )
    path = shutil.which(name, path=directory or None)
    require(
        path and Path(path).is_absolute(),
        f"Missing trusted {name}. Load the OpenFOAM environment or set CAD_OPENFOAM_BIN to its absolute bin directory.",
    )
    return path


def _execute(name, work):
    try:
        proc = subprocess.run(
            [executable(name)],
            cwd=work,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=90 if name == "icoFoam" else 30,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(
            f"OpenFOAM {name} could not complete. Check the solver installation and timeout."
        ) from exc
    output = proc.stdout.decode("utf8", errors="replace")
    require(
        proc.returncode == 0 and re.search(r"(?m)^End\s*$", output),
        f"OpenFOAM {name} failed or did not finish. Verify the OpenFOAM runtime, then try a lower pressure drop.",
    )
    return output


def _values(text, key, count, components=1):
    field = "vector" if components == 3 else "scalar"
    match = re.search(
        rf"\b{key}\s+nonuniform\s+List<{field}>\s+(\d+)\s*\((.*?)\)\s*;",
        text,
        re.DOTALL,
    )
    require(
        match and int(match[1]) == count, "Incorrect OpenFOAM field count or format"
    )
    tokens = match[2].replace("(", " ").replace(")", " ").split()
    require(len(tokens) == count * components, "Truncated OpenFOAM field")
    result = np.array(tokens, dtype=float)
    require(np.isfinite(result).all(), "Nonfinite OpenFOAM values")
    return result


def _field(path, dimensions):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size < 2_000_000,
        "Missing or invalid OpenFOAM field",
    )
    text = path.read_text(encoding="ascii")
    require(
        f"dimensions [{dimensions}];" in " ".join(text.split()),
        "Unexpected OpenFOAM field units",
    )
    return text


def _velocities(step):
    return _values(
        _field(step / "U", "0 1 -1 0 0 0 0"), "internalField", NZ * NR, 3
    ).reshape(NZ, NR, 3)


def _flux(text, patch):
    sub = re.search(rf"\b{patch}\s*\{{([^}}]+)\}}", text)
    require(sub, "Missing OpenFOAM boundary flux")
    # Divide by the planar wedge area and multiply by the circular pipe area.
    return (
        float(_values(sub[1], "value", NR).sum())
        * math.pi
        / (math.cos(ANGLE) * math.sin(ANGLE))
    )


def read_results(work, case, flow):
    """Independently check continuity, profile, pressure field and steady state."""
    dirs = sorted(
        (float(p.name), p)
        for p in work.iterdir()
        if p.is_dir()
        and not p.is_symlink()
        and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", p.name)
        and p.name != "0"
    )
    require(
        len(dirs) == 2
        and all(
            math.isclose(t, case["end_s"] * f, rel_tol=1e-8)
            for (t, _), f in zip(dirs, [0.5, 1], strict=True)
        ),
        "Missing half-time or final OpenFOAM solution",
    )
    half = _velocities(dirs[0][1])
    final = dirs[1][1]
    velocity = _velocities(final)
    p = (
        _values(
            _field(final / "p", "0 2 -2 0 0 0 0"), "internalField", NR * NZ
        ).reshape(NZ, NR)
        * flow.density
    )
    flux = _field(final / "phi", "0 3 -1 0 0 0 0")
    inflow = -_flux(flux, "inlet")
    outflow = _flux(flux, "outlet")
    # Structured blockMesh ordering is radius first, then axial stations.
    f = np.arange(NR, dtype=float)
    radial = (
        flow.radius
        * math.cos(ANGLE)
        * 2
        / 3
        * ((f + 1) ** 3 - f**3)
        / ((f + 1) ** 2 - f**2)
        / NR
    )
    axial = (np.arange(NZ) + 0.5) * flow.length / NZ
    exact = flow.profile(radial)
    expected_p = flow.dp * (1 - axial / flow.length)
    errors = {
        "Volume flow vs Poiseuille": abs(outflow / flow.rate - 1),
        "Inlet vs outlet flux": abs(inflow - outflow) / flow.rate,
        "Axial velocity vs parabola": float(np.max(np.abs(velocity[:, :, 2] - exact)))
        / (2 * flow.speed),
        "Cross-flow vs peak speed": float(np.max(np.abs(velocity[:, :, :2])))
        / (2 * flow.speed),
        "Pressure vs linear drop": float(np.max(np.abs(p - expected_p[:, None])))
        / flow.dp,
        "Velocity change since half-time": float(np.max(np.abs(velocity - half)))
        / (2 * flow.speed),
    }
    limits = [0.01, 1e-5, 0.01, 0.001, 0.001, 0.0001]
    for (label, error), limit in zip(errors.items(), limits, strict=True):
        require(
            error <= limit,
            f"OpenFOAM validation failed. {label} error {error:.4%} exceeds {limit:.4%}.",
        )
    return {
        "errors": errors,
        "inflow_m3_s": inflow,
        "outflow_m3_s": outflow,
        "r_m": radial.tolist(),
        "u_m_s": velocity[:, :, 2].mean(axis=0).tolist(),
        "z_m": axial.tolist(),
        "p_pa": p.mean(axis=1).tolist(),
    }


def solve(case, flow):
    # OpenFOAM rejects whitespace in case names. Isolate native side effects
    # and rebuild fixed input files instead of running anything from a project.
    with TemporaryDirectory(prefix="cadfoam-") as tmp:
        work = Path(tmp)
        require(
            not any(c.isspace() for c in tmp),
            "Set TMPDIR to a path without spaces for OpenFOAM.",
        )
        write_case(work, flow)
        _execute("blockMesh", work)
        check = _execute("checkMesh", work)
        require("Mesh OK." in check, "OpenFOAM rejected the mesh")
        log = _execute("icoFoam", work)
        version = re.search(r"OPENFOAM=(\d+)(?: patch=(\d+))?", log) or re.search(
            r"Version:\s*v?(\d+)", log
        )
        require(version, "Unknown OpenFOAM build")
        courants = [
            float(n) for n in re.findall(r"Courant Number mean: \S+ max: (\S+)", log)
        ]
        require(
            len(courants) == case["steps"]
            and all(0 <= c < 1 for c in courants)
            and max(courants) > 0,
            "Check OpenFOAM time steps or Courant number",
        )
        result = read_results(work, case, flow)
        result.update(version=version[1], max_courant=max(courants))
        return result
