"""Exercise the command boundary, trace evidence, optical and drawing inputs."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import contextlib
import io
import json
import shutil
import sys
import tomllib

from workshop import core, capture, handoff
from workshop.capture import image, dimensions
from workshop.review import records
from workshop.__main__ import main


class CaptureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        d = TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        cls._sample = Path(d.name) / "flat test.png"
        image.sample(cls._sample)

    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.src = self.root / "flat test.png"
        shutil.copyfile(self._sample, self.src)
        self.base = self.root / "projects"

    def test_calibrated_source_and_immutable_evidence(self):
        measured = self.root / "sample.toml"
        measured.write_text(
            "[measured]\nwidth_mm=80\nthickness_mm=5\nhole_2_diameter_mm=6.5\n"
        )
        original = self.src.read_bytes()
        folder, report = capture.capture(
            "drawing",
            self.src,
            "photo",
            measurements=measured,
            base=self.base,
            profile="generic-pla",
        )
        self.assertEqual(original, self.src.read_bytes())
        evidence = {row["field"]: row for row in report["evidence"]}
        self.assertEqual(evidence["depth_mm"]["basis"], "inferred")
        self.assertEqual(evidence["width_mm"]["basis"], "measured")
        self.assertEqual(evidence["hole_2_diameter_mm"]["adopted_mm"], 6.5)
        self.assertEqual(records.describe(records.read(folder))["metrics"]["holes"], 3)
        self.assertEqual(capture.check(folder)["matches_original"], True)
        self.assertTrue(handoff.release(folder)["verified"])
        baseline = folder / "references/capture/baseline.toml"
        self.assertEqual(baseline.read_bytes(), (folder / "design.toml").read_bytes())
        (folder / "design.toml").write_bytes(baseline.read_bytes() + b"\n# edited\n")
        core.workflow("profile").build(folder)
        self.assertFalse(capture.check(folder)["matches_original"])
        baseline.write_bytes(b"forged")
        with self.assertRaisesRegex(ValueError, "Changed capture"):
            capture.check(folder)

    def test_failed_input_never_publishes(self):
        self.base.mkdir()
        for kwargs in (
            {},
            {"width_mm": 80},
            {"mm_per_px": 1, "width_mm": 80, "thickness_mm": 6},
        ):
            with self.assertRaises(ValueError):
                capture.capture("bad", self.src, "photo", base=self.base, **kwargs)
            self.assertEqual(list(self.base.iterdir()), [])
        folder = self.base / "mine"
        folder.mkdir()
        with self.assertRaisesRegex(ValueError, "new project"):
            capture.capture(
                "mine", self.src, "photo", base=self.base, width_mm=80, thickness_mm=5
            )
        self.assertEqual(list(folder.iterdir()), [])

    def test_pdf_plan_and_cli(self):
        from workshop.capture import floorplan
        from reportlab.pdfgen.canvas import Canvas

        raster = self.root / "floor.png"
        floorplan.sample(raster)
        src = self.root / "plan.pdf"
        c = Canvas(str(src), pagesize=(680, 480))
        c.drawString(12, 30, "Dimensions on page two")
        c.showPage()
        c.drawImage(str(raster), 0, 0, 680, 480)
        c.save()
        # Keep templates in the real checkout and redirect only the project destination.
        real_capture = capture.capture

        def local(**kwargs):
            return real_capture(**kwargs, base=self.base)

        output = io.StringIO()
        with (
            patch.object(capture, "capture", side_effect=local),
            patch.object(
                sys,
                "argv",
                [
                    "cad",
                    "capture",
                    "plan",
                    "studio",
                    str(src),
                    "--width-mm",
                    "7200",
                    "--page",
                    "2",
                    "--json",
                ],
            ),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(main(), 0)
        data = json.loads(output.getvalue())
        self.assertEqual(data["trace"]["room_count"], 3)
        self.assertTrue(Path(data["review"]).is_file())
        self.assertEqual(
            core.workflow("plan").validate(self.base / "studio")[1]["rooms"], 3
        )

    def test_rectify_measured_frame(self):
        path = self.root / "grid.toml"
        path.write_text(
            "[rectify]\npixels=[[0,0],[899,0],[899,579],[0,579]]\nsize_mm=[89.9,57.9]\n[measured]\nthickness_mm=6\n"
        )
        folder, report = capture.capture(
            "disk",
            self.src,
            "photo",
            base=self.base,
            measurements=path,
            scale=0.5,
            profile="generic-pla",
        )
        design = tomllib.loads((folder / "design.toml").read_text(encoding="utf8"))
        self.assertEqual(design["thickness_mm"], 3)
        self.assertAlmostEqual(max(x for x, y in design["outline_mm"]), 40, places=3)
        self.assertIn("rectified.png", report["files"])

    def test_drawing_units_and_callouts(self):
        from reportlab.pdfgen.canvas import Canvas

        path = self.root / "part.pdf"
        p = Canvas(str(path))
        p.drawString(10, 760, "1 1/2 in")
        p.drawString(10, 730, "DIA 32 mm")
        p.drawString(10, 700, "R4")
        p.save()
        dest, result = dimensions.write(path, out=self.root)
        values = result["candidates"]
        self.assertEqual([v["mm"] for v in values], [38.1, 32, None])
        self.assertEqual(
            [v["kind"] for v in values], ["dimension", "diameter", "radius"]
        )
        self.assertEqual(dimensions.extract(path, units="mm")[2]["mm"], 4)
        self.assertTrue((dest / "dimensions.csv").is_file())
        with self.assertRaises(ValueError):
            dimensions.extract(path, page=2)
        txt = list(dimensions.labels("100 ±0.2 mm", units="mm"))
        self.assertEqual(txt[-1]["kind"], "tolerance")

    def test_dxf_true_measurement_and_label(self):
        import ezdxf

        doc = ezdxf.new("R2010", setup=True, units=4)
        msp = doc.modelspace()
        msp.add_linear_dim(base=(0, 15), p1=(0, 0), p2=(36.4, 0)).render()
        msp.add_text("R6 mm")
        path = self.root / "measure.dxf"
        doc.saveas(path)
        rows = dimensions.extract(path)
        self.assertEqual([r["mm"] for r in rows], [36.4, 6])
        self.assertEqual(rows[0]["unit_basis"], "DXF")

    def test_raster_ocr_evidence_and_no_untrusted_html(self):
        payload = b"block_num\tpar_num\tline_num\tconf\tleft\ttop\ttext\n1\t1\t1\t83.2\t50\t120\t<script> 10 mm\n"
        from subprocess import CompletedProcess

        with (
            patch("shutil.which", return_value="tesseract"),
            patch(
                "subprocess.run", return_value=CompletedProcess([], 0, stdout=payload)
            ),
        ):
            dest, r = dimensions.write(self.src, out=self.root)
        self.assertEqual(r["candidates"][0]["confidence"], 83.2)
        self.assertNotIn("<script>", (dest / "index.html").read_text(encoding="utf8"))
