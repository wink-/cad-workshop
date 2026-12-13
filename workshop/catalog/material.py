"""Read-only material comparisons on the latest validated nominal solid."""

from .. import core
from ..parts.catalog import require
from ..review import records as revisions
from . import records


def mass(name: str, item: dict) -> dict:
    require(
        isinstance(item, dict) and item.get("category") == "material",
        "Select a material ID",
    )
    material = records.validate(item)
    props = material["properties"]
    density = props["density_kg_m3"]
    folder = revisions.project(name)
    kind = revisions.kind_of(folder)
    require(
        kind in ("part", "profile", "custom"),
        "Mass requires a part, profile or custom project",
    )
    baseline = revisions.read(folder)
    # Validation reopens nominal STEP and compares it to the current design.
    # The printed mesh can differ when the printer profile corrects bore sizes.
    path, report, *_ = core.workflow(kind).validate(folder)
    require(
        path == baseline.directory
        and report == baseline.report
        and revisions.read(folder).identity() == baseline.identity(),
        "CAD revision changed during validation. Rebuild and retry.",
    )
    step = report["checks"]["step"]
    require(step["solids"] == 1, "Expected one nominal STEP solid")
    volume = records.numeric(step["volume_mm3"], "STEP volume")
    # mm³ × (1 m³ / 10⁹ mm³) × kg/m³ × (10³ g/kg)
    result = {
        **baseline.identity(),
        "project": name,
        "material": material["id"],
        "material_sha256": records.digest(material),
        "source": material["source"],
        "step_sha256": report["sha256"]["model.step"],
        "density_kg_m3": density,
        "volume_mm3": volume,
        "mass_g": volume * density / 1_000_000,
        "warnings": [
            material["notes"],
            "Assumes one fully dense nominal STEP solid. Ignores printer compensation, infill settings, supports, coatings and hardware.",
            "Verify the grade, density and actual mass before using this estimate for a load or purchasing decision.",
        ],
    }
    low, high = props.get("density_low_kg_m3"), props.get("density_high_kg_m3")
    if low is not None or high is not None:
        require(
            low is not None and high is not None and low <= density <= high,
            "Density range must contain the nominal value",
        )
        result.update(
            mass_low_g=volume * low / 1_000_000, mass_high_g=volume * high / 1_000_000
        )
    return result
