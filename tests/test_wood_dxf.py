"""The machining map records ascending UV coordinates on both stock faces."""

import json
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import ezdxf
from ezdxf import bbox, units
from shapely import box

from workshop.wood import drawing
from workshop.wood.types import Job, Op, Piece


def sample():
    pieces = [
        Piece("rail", (105, 90, 40), (199.75, 32.25, 72), "maple", "board", (0, 2, 1)),
        Piece("blank", (22, 95, 110), (12, 98.125, 146.625), "ply", axes=(2, 1, 0)),
    ]
    ops = [
        Op(
            "left-bore",
            "rail",
            "x-",
            (6.234567, 23.455432),
            (5.501,),
            10.123456,
            "pilot",
        ),
        Op(
            "right-bore",
            "rail",
            "x+",
            (6.234567, 23.455432),
            (5.501,),
            10.123456,
            "pilot",
        ),
        Op("second-bore", "rail", "x+", (21, 36.5), (4,), 12, "pilot"),
        Op("cheek", "rail", "y-", (0, 18), (21, 44.775), 8, "tenon-cheek"),
        Op("mortise", "rail", "z+", (58.125, 8.25), (12.25, 15.75), 16, "mortise"),
    ]
    return Job(pieces, ops, [], [])


class WoodDXF(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="Wood DXF ")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "machining.dxf"
        self.job = sample()
        drawing.write(self.path, self.job)

    def test_stock_and_ops_in_face_coordinates(self):
        result = drawing.verify(self.path, self.job)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["dxf_faces"], 5)
        self.assertEqual(result["dxf_pieces"], 2)
        self.assertEqual(result["dxf_operations"], 5)
        self.assertEqual(result["dxf_bores"], 3)
        self.assertEqual(result["dxf_pockets"], 2)
        doc = ezdxf.readfile(self.path)
        self.assertEqual(doc.units, units.MM)
        model = doc.modelspace()
        sizes = {
            ("rail", "x-"): (32.25, 72),
            ("rail", "x+"): (32.25, 72),
            ("rail", "y-"): (199.75, 72),
            ("rail", "z+"): (199.75, 32.25),
            ("blank", "x+"): (98.125, 146.625),
        }
        origins = {}
        for poly in model.query('LWPOLYLINE[layer=="STOCK"]'):
            key = tuple(tag.value for tag in poly.get_xdata(drawing.APPID))
            pts = poly.get_points("xy")
            self.assertTrue(poly.closed)
            x, y = pts[0]
            self.assertAlmostEqual(pts[2][0] - x, sizes[key][0])
            self.assertAlmostEqual(pts[2][1] - y, sizes[key][1])
            origins[key] = (x, y)
        self.assertEqual(set(origins), set(sizes))
        operations = {o.id: o for o in self.job.operations}
        for entity in model.query('CIRCLE LWPOLYLINE[layer!="STOCK"]'):
            piece, side, name, kind, depth = [
                t.value for t in entity.get_xdata(drawing.APPID)
            ]
            op = operations.pop(name)
            self.assertEqual(
                (op.piece, op.face, op.kind, op.depth), (piece, side, kind, depth)
            )
            x, y = origins[(piece, side)]
            if len(op.size) == 1:
                u, v, _ = entity.dxf.center
                self.assertAlmostEqual(2 * entity.dxf.radius, op.size[0])
            else:
                pts = entity.get_points("xy")
                u, v = pts[0]
                self.assertAlmostEqual(pts[2][0] - u, op.size[0])
                self.assertAlmostEqual(pts[2][1] - v, op.size[1])
            self.assertAlmostEqual(u - x, op.uv[0], places=7)
            self.assertAlmostEqual(v - y, op.uv[1], places=7)
        self.assertFalse(operations)

    def test_labels_clear_stock_and_each_other(self):
        model = ezdxf.readfile(self.path).modelspace()
        labels = model.query("TEXT")
        text = {e.dxf.text for e in labels}
        self.assertTrue(all(op.id in text for op in self.job.operations))
        self.assertIn("10.123456", text)
        self.assertIn("Plain stock", text)
        entities = [*labels, *model.query('LWPOLYLINE[layer=="STOCK"]')]
        boxes = []
        for item in entities:
            bounds = bbox.extents([item])
            boxes.append(
                box(bounds.extmin.x, bounds.extmin.y, bounds.extmax.x, bounds.extmax.y)
            )
        self.assertFalse(any(a.intersects(b) for a, b in combinations(boxes, 2)))

    def test_readback_rejects_changes_to_geometry_ids_and_schedule(self):
        path = self.path.with_name("edited.dxf")
        for case in (
            "datum",
            "size",
            "radius",
            "center",
            "arc",
            "depth",
            "swap",
            "label",
            "extra",
            "units",
        ):
            with self.subTest(case):
                doc = ezdxf.readfile(self.path)
                model = doc.modelspace()
                bore = model.query("CIRCLE").first
                slot = model.query('LWPOLYLINE[layer=="POCKETS"]').first
                if case == "datum":
                    model.query('LWPOLYLINE[layer=="STOCK"]').first.translate(
                        0.001, 0, 0
                    )
                elif case == "size":
                    slot[1] = (slot[1][0] + 0.001, slot[1][1])
                elif case == "radius":
                    bore.dxf.radius += 0.001
                elif case == "center":
                    bore.translate(0, 0.001, 0)
                elif case == "arc":
                    slot[0] = (*slot[0][:4], 0.01)
                elif case in ("depth", "swap"):
                    tags = bore.get_xdata(drawing.APPID)
                    if case == "swap":
                        tags[2] = (1000, "wrong-id")
                    else:
                        tags[-1] = (1040, 7.5)
                    bore.set_xdata(drawing.APPID, tags)
                elif case == "label":
                    model.query('TEXT[layer=="SCHEDULE"]').first.dxf.text = "altered"
                elif case == "extra":
                    model.add_circle((1, 2), 3)
                else:
                    doc.units = units.IN
                doc.saveas(path)
                with self.assertRaises(ValueError):
                    drawing.verify(path, self.job)

    def test_refuse_bad_operation_references(self):
        original = self.job.operations[0]
        for changes in (
            {"piece": "unknown"},
            {"face": "a+"},
            {"depth": 215},
            {"uv": (-1, 5)},
            {"id": "second-bore"},
        ):
            with self.subTest(changes), self.assertRaises(ValueError):
                self.job.operations[0] = replace(original, **changes)
                drawing.write(self.path, self.job)
