"""Two-page synthetic plans only. No subscriptions, account data or external files."""

import base64
import copy
import io
import json
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from reportlab.pdfgen.canvas import Canvas

from workshop import cutting, packet, wood
from workshop.intelligence import _wood_packet, designer, engines, intake


def drawing():
    buf = io.BytesIO()
    pdf = Canvas(buf)
    pdf.drawString(42, 700, 'Shop bench 36" wide x 12" deep x 20" high')
    pdf.showPage()
    pdf.drawString(42, 700, 'Cap boards 2 1 36" (rough cut 36-3/4", trim after gluing)')
    pdf.drawString(42, 670, 'Supports 4 2 19-1/4"')
    pdf.save()
    return buf.getvalue()


def answer():
    return {
        "domain": "wood", "units": "in", "title": "Shop bench",
        "spec_fields": {
            "overall_page": 1, "overall": [36, 12, 20], "family": "bench", "kerf": .125,
            "cuts": [["Cap boards", 2, 1, "ash", "board", 36, 12, .75],
                     ["Supports", 2, 2, "ash", "board", 19.25, 12, .75]],
            "pieces": [
                ["cap", "top", 0, [0, 0, 19.25], [36, 12, .75], []],
                ["left", "leg", 1, [0, 0, 0], [.75, 12, 19.25], [["x+", "z+", 2]]],
                ["right", "leg", 1, [35.25, 0, 0], [.75, 12, 19.25], [["x-", "z+", 2]]],
            ],
            "fittings": [], "assumptions": ["Check actual stock."],
        },
    }


class DrawingPacket(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="drawing packet ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.params = dict(filename="bench.pdf", mime_type="application/pdf",
                           data_url="data:application/pdf;base64," + base64.b64encode(drawing()).decode(),
                           home=self.home, vision_provider="codex", wood_packet=True)

    def test_read_all_pages_to_verified_guide(self):
        with patch.object(engines, "run_engine_turn", return_value={"text": json.dumps(answer())}) as turn:
            result = intake.process_intake(**self.params)
        self.assertIn("Cap boards", turn.call_args.args[1])
        self.assertTrue(turn.call_args.kwargs["image_png"].startswith(b"\x89PNG"))
        self.assertEqual(turn.call_count, 1)
        spec = result["spec"]
        self.assertEqual(spec["wood_packet"]["rough"], {"0": 36.75})
        self.assertEqual(len(result["preview_meshes"]), 3)
        self.assertEqual(len(result["dimensions"]), 3)
        with self.assertRaisesRegex(ValueError, "individual"):
            designer.apply_dimension_overrides(spec, {"width_mm": 1000})
        folder = designer.scaffold_project("wood", "trial", self.home, spec, units="in")
        self.assertEqual(tomllib.loads((folder / "design.toml").read_text())["frame"], "explicit")
        wood.build(folder)
        _, checks = wood.validate(folder)
        self.assertEqual(checks["checks"]["step_solids"], 3)
        self.assertEqual(checks["checks"]["verified_operations"], 4)
        cutting.build(folder)
        _, report = cutting.validate(folder)
        self.assertAlmostEqual(report["boards"]["rough_allowance"], .01905)
        guide = packet._build_guide(packet.collect(folder))
        cuts = {c["id"]: c for b in guide["boards"] for c in b["cuts"]}
        self.assertAlmostEqual(float(cuts["cap"]["x_span_mm"]), 933.45)
        self.assertAlmostEqual(float(cuts["cap"]["long_mm"]), 914.4)

    def test_rough_length_cannot_spill_into_an_adjacent_cut_row(self):
        cuts = [["Rail", 1, 1, "ash", "board", 24, 2, 1],
                ["Side", 1, 1, "ash", "board", 24, 6, 1]]
        page = 'Rail 24" Side 24" (rough cut 25")'
        self.assertEqual(_wood_packet._printed_blanks(cuts, [page], "in"), {"1": 25})

    def test_reject_untrusted_geometry(self):
        raw = answer()["spec_fields"] | {"pages": 2, "units": "in"}
        for path, val in (
            (("cuts", 0, 1), 3), (("pieces", 1, 2), -1), (("pieces", 1, 0), "cap"),
            (("pieces", 0, 0), 'id"\n[[extra_hardware]]'), (("cuts", 0, 2), 2),
            (("pieces", 2, 3), [0, 0, 0]), (("pieces", 1, 4), [.75, 12, 20]),
            (("overall", 0), float("nan")), (("rough",), {"1": 12}),
            (("fittings",), [["handle", "cap", [-1, 0, 1]]]),
        ):
            test = copy.deepcopy(raw)
            row = test
            for k in path[:-1]:
                row = row[k]
            row[path[-1]] = val
            with self.subTest(path=path), self.assertRaises(ValueError):
                designer.normalize_spec({"units": "in", "wood_packet": test})

    def test_no_implicit_multi_page_upload(self):
        with patch.object(engines, "run_engine_turn") as turn:
            for flags in ({"vision_provider": "offline"}, {"demo": True}, {"wood_packet": 1},
                          {"additional_references": [{}]}, {"start_mode": "photoreal"}):
                with self.subTest(flags=flags), self.assertRaises(ValueError):
                    intake.process_intake(**(self.params | flags))
            turn.assert_not_called()
            turn.return_value = {"text": '{"domain":"wood","spec_fields":{"family":"table","prop":null}}'}
            intake.process_intake(**(self.params | {"wood_packet": False}))
            self.assertNotIn("Cap boards", turn.call_args.args[1])

    def test_rough_callout_must_match_its_row_and_unit(self):
        cuts = answer()["spec_fields"]["cuts"]
        for text in ('Cap boards 37" (rough cut 38")', 'Cap boards 36 mm (rough cut 40 mm)',
                     'Other stock 36" rough cut 38"', 'Cap boards 36" rough cut 1/0"'):
            self.assertFalse(_wood_packet._printed_blanks(cuts, ["", text], "in"))
