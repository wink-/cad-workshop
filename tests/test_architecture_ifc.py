"""Round-trip architectural elements, topology and an independent metric IFC."""

import json
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import ifcopenshell
import ifcopenshell.validate
import numpy as np
from ifcopenshell.api import aggregate, context, geometry, root, spatial, unit

from workshop.architecture import ifc
from workshop.architecture.types import Element, Level, Model, box, prism

SOURCE = b"""# Preserve the original editable sheet notes.
name = "house"
kind = "architecture"
units = "mm"
[site]
epsg = 32618
origin_m = [500000, 4200000, 50]
boundary = [[0,0],[5000,0],[5000,7000],[0,7000]]
setbacks = 300
terrain = [[0,0,100],[5000,0,160],[5000,7000,80],[0,7000,120]]
"""


def sample():
    outline = ((0, 0), (5000, 0), (5000, 7000), (0, 7000))
    model = Model(tomllib.loads(SOURCE.decode()), source=SOURCE)
    for name, z in (("base", -120), ("loft", 3000)):
        model.levels[name] = Level(name, z, 2700, 140, 160, outline)
    model.add(
        box(
            "west",
            "wall",
            "base",
            "clay",
            100,
            200,
            -120,
            200,
            4000,
            2700,
            {"wall": "west", "exterior": True},
        )
    )
    model.add(
        prism(
            "l-floor",
            "slab",
            "loft",
            "oak",
            [(0, 0), (0, 2000), (1300, 2000), (1300, 1100), (2000, 1100), (2000, 0)],
            2860,
            140,
        )
    )
    model.add(
        Element(
            "shed",
            "roof",
            "loft",
            "zinc",
            ((0, 0, 6000), (0, 5000, 6000), (4000, 5000, 7000), (4000, 0, 7000)),
            (0, 0, 85),
            {"style": "lean-to", "pitch": 3.0},
        )
    )
    model.add(
        Element(
            "angled",
            "handrail",
            "loft",
            "oak",
            ((0, 0, 4000), (0, 30, 4000), (0, 30, 4050), (0, 0, 4050)),
            (1000, 0, -800),
        )
    )
    return model


def external(path):
    """Use the IfcOpenShell authoring API directly with unprefixed SI units."""
    f = ifcopenshell.file(schema="IFC4")
    project = root.create_entity(f, ifc_class="IfcProject", name="Metric reference")
    unit.assign_unit(f, units=[unit.add_si_unit(f, unit_type="LENGTHUNIT")])
    ctx = context.add_context(f, context_type="Model")
    body = context.add_context(
        f,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=ctx,
    )
    level = root.create_entity(f, ifc_class="IfcBuildingStorey", name="Second")
    aggregate.assign_object(f, products=[level], relating_object=project)
    wall = root.create_entity(f, ifc_class="IfcWall", name="East </script>")
    wall.Tag = "E2"
    spatial.assign_container(f, products=[wall], relating_structure=level)
    where = np.eye(4)
    where[2, 3] = 3
    geometry.edit_object_placement(f, product=level, matrix=where)
    rep = geometry.add_wall_representation(
        f, context=body, length=4, height=2.5, thickness=0.2
    )
    geometry.assign_representation(f, product=wall, representation=rep)
    where[:2, 3] = [1.0, 2.0]
    where[:2, :2] = [[0, -1], [1, 0]]
    geometry.edit_object_placement(f, product=wall, matrix=where)
    f.write(path)


class ArchitectureExchange(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="architectural exchange ")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "model.ifc"

    def test_native_sweeps_storeys_materials_and_source(self):
        model = sample()
        ifc.write(self.path, model)
        stats = ifc.verify(self.path, model)
        self.assertEqual(stats["elements"], 4)
        self.assertEqual(stats["storeys"], 2)
        self.assertEqual(stats["terrain_triangles"], 2)
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(ifcopenshell.open(self.path), logger)
        self.assertEqual(logger.statements, [])
        design, report = ifc.read(self.path)
        json.dumps(report, allow_nan=False)
        self.assertEqual(design, model.data)
        self.assertEqual(ifc.source_bytes(self.path), SOURCE)
        self.assertEqual([level["z_mm"] for level in report["levels"]], [-120, 3000])
        self.assertEqual(report["map_conversion"]["crs"], "EPSG:32618")
        self.assertEqual(report["map_conversion"]["scale"], 0.001)
        by_id = {row["id"]: row for row in report["elements"]}
        for item in model.elements:
            row = by_id[item.id]
            self.assertEqual(row["material"], item.material)
            self.assertEqual(row["props"], item.props)
            self.assertEqual(row["bounds_mm"], list(item.bounds))
            self.assertEqual(row["level"], item.level)
        self.assertEqual(by_id["angled"]["ifc_class"], "IfcRailing")
        self.assertEqual(by_id["shed"]["ifc_class"], "IfcRoof")
        self.assertEqual(len(ifc.read_meshes(self.path)), 5)
        model.elements.reverse()
        ifc.write(self.path, model)
        after = ifc.read(self.path)[1]["elements"]
        self.assertEqual(
            {row["id"]: row["global_id"] for row in after},
            {key: row["global_id"] for key, row in by_id.items()},
        )

    def test_reject_edited_geometry_and_changed_snapshot(self):
        model = sample()
        ifc.write(self.path, model)
        f = ifcopenshell.open(self.path)
        f.by_type("IfcWall")[0].Representation.Representations[0].Items[0].Depth += 100
        f.write(self.path)
        with self.assertRaisesRegex(ValueError, "bounds or volume"):
            ifc.verify(self.path, model)
        prop = next(
            p for p in f.by_type("IfcPropertySingleValue") if p.Name == "SHA256"
        )
        prop.NominalValue = f.createIfcText("0" * 64)
        f.write(self.path)
        with self.assertRaisesRegex(ValueError, "digest"):
            ifc.read(self.path)

    def test_foreign_world_geometry_and_units(self):
        external(self.path)
        design, report = ifc.read(self.path)
        self.assertIsNone(design)
        self.assertEqual(report["unit_scale_mm"], 1000)
        self.assertEqual(report["levels"][0]["z_mm"], 3000)
        (row,) = report["elements"]
        self.assertEqual(row["level"], "Second")
        self.assertEqual(row["bounds_mm"], [800, 2000, 3000, 1000, 6000, 5500])
        (mesh,) = ifc.read_meshes(self.path)
        self.assertNotIn("</script>", json.dumps(mesh))
        self.assertEqual(mesh["id"], "E2")
        self.assertEqual(len(mesh["faces"]), 12)
        self.assertEqual(len(mesh["edges"]), 12)
        self.assertEqual(np.min(mesh["points"], axis=0).tolist(), [800, 2000, 3000])

    def test_reject_non_step_input(self):
        self.path.write_bytes(b"unrelated uploaded text")
        with self.assertRaisesRegex(ValueError, "IFC STEP"):
            ifc.read(self.path)
