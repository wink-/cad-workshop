"""Regression tests for wood CAD & SVG dogfood QA fixes (P1-3, P1-6a, P1-6b)."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import cutting, wood
from workshop.wood import furniture, sheet


def _write_toml(path: Path, text: str) -> None:
    (path / "design.toml").write_text(text, encoding="utf8")


def _load_wood(proj: Path):
    _, job, data = wood.inputs(proj, None, None)
    return data, job


class WoodQaFixesTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="wood qa fixes ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_p1_3_wide_garage_rack_splits_case_back_and_packs_cleanly(self):
        # 2442 mm wide 4x2 27-gal tote rack exceeds 2420 mm usable width on a single back sheet.
        proj = self.root / "wide-rack"
        proj.mkdir()
        _write_toml(
            proj,
            "\n".join(
                [
                    'name = "wide-rack"',
                    'kind = "wood"',
                    'family = "garage"',
                    'units = "mm"',
                    'currency = "USD"',
                    "width_mm = 2442",
                    "depth_mm = 820",
                    "height_mm = 900",
                    'material = "birch-ply"',
                    "thickness_mm = 18",
                    "",
                    "[case]",
                    'fronts = "shelves"',
                    "plinth_mm = 60",
                    "toe_mm = 50",
                    'back_material = "hardboard"',
                    "back_mm = 6",
                    "shelves = 1",
                ]
            )
            + "\n",
        )
        (proj / "src").mkdir()
        (proj / "src" / "cutting.toml").write_text(
            "sheet_size_mm = [2440, 1220]\ntrim_mm = 10\nkerf_mm = 3.2\n",
            encoding="utf8",
        )

        dest, report = wood.build(proj)
        self.assertEqual(wood.validate(proj), (dest, report))

        data, job = _load_wood(proj)
        backs = [p for p in job.pieces if p.role == "back"]
        self.assertEqual([p.id for p in backs], ["case-back-01", "case-back-02"])
        self.assertAlmostEqual(backs[0].size[0], 1221.0)
        self.assertAlmostEqual(backs[1].size[0], 1221.0)
        self.assertAlmostEqual(backs[0].origin[0], 0.0)
        self.assertAlmostEqual(backs[1].origin[0], 1221.0)
        self.assertEqual(backs[0].grain, "none")

        cut_dest, cut_report = cutting.build(proj)
        self.assertEqual(cutting.validate(proj), (cut_dest, cut_report))
        self.assertGreater(cut_report["pieces"], 0)

        # Boundary check: w <= 2400 and h <= 1200 keeps the single "case-back" identifier.
        narrow = dict(data)
        narrow["width_mm"] = 2400.0
        narrow["height_mm"] = 1000.0
        narrow_job = wood.parse(narrow)
        narrow_backs = [p for p in narrow_job.pieces if p.role == "back"]
        self.assertEqual([p.id for p in narrow_backs], ["case-back"])

        # Tall+wide cabinet (e.g. 3x3 tote shelf 1836 x 1323 mm) splits back to fit 4x8 sheets.
        tall_wide = dict(data)
        tall_wide["width_mm"] = 1836.0
        tall_wide["height_mm"] = 1323.0
        tw_job = wood.parse(tall_wide)
        tw_backs = [p for p in tw_job.pieces if p.role == "back"]
        self.assertEqual([p.id for p in tw_backs], ["case-back-01", "case-back-02"])
        self.assertAlmostEqual(tw_backs[0].size[0], 918.0)
        self.assertAlmostEqual(tw_backs[0].size[2], 1323.0 - data["case"]["plinth_mm"])

    def _workbench_toml(self, name: str, *, casters_count: int, bays: str) -> str:
        return (
            "\n".join(
                [
                    f'name = "{name}"',
                    'kind = "wood"',
                    'family = "workbench"',
                    'units = "mm"',
                    'currency = "USD"',
                    "width_mm = 1800",
                    "depth_mm = 700",
                    "height_mm = 860",
                    'material = "birch-ply"',
                    "thickness_mm = 18",
                    "",
                    "[frame]",
                    'material = "spf"',
                    "thickness_mm = 38.1",
                    "width_mm = 88.9",
                    "inset_mm = 38",
                    f"bays = {bays}",
                    "top_sections = 2",
                    "lower_rail_z_mm = 100",
                    "",
                    "[case]",
                    'back_material = "hardboard"',
                    "back_mm = 6",
                    "shelves = 1",
                    "",
                    "[casters]",
                    f"count = {casters_count}",
                    "mounted_height_mm = 127",
                    "plate_mm = [95, 67]",
                    "load_rating_kg = 136",
                    'block_material = "birch-ply"',
                    "block_thickness_mm = 18",
                    "unit_cost = 18.0",
                ]
            )
            + "\n"
        )

    def test_p1_6a_interior_post_stops_at_lower_rail_without_center_caster(self):
        proj4 = self.root / "bench-4-casters"
        proj4.mkdir()
        _write_toml(
            proj4,
            self._workbench_toml(
                "bench-4-casters",
                casters_count=4,
                bays='["shelves", "shelves"]',
            ),
        )
        dest4, report4 = wood.build(proj4)
        self.assertEqual(wood.validate(proj4), (dest4, report4))
        self.assertEqual(report4["checks"]["clashes"], 0)

        _, job4 = _load_wood(proj4)
        by_id4 = {p.id: p for p in job4.pieces}
        for corner_id in ("post-01-front", "post-01-rear", "post-03-front", "post-03-rear"):
            self.assertAlmostEqual(by_id4[corner_id].origin[2], 18.0)
        for mid_id in ("post-02-front", "post-02-rear"):
            self.assertAlmostEqual(by_id4[mid_id].origin[2], 100.0)
            self.assertAlmostEqual(
                by_id4[mid_id].origin[2] + by_id4[mid_id].size[2],
                by_id4["rail-front"].origin[2],
            )

        # With 6 casters, the center caster block supports post-02-* from bt (18 mm).
        proj6 = self.root / "bench-6-casters"
        proj6.mkdir()
        _write_toml(
            proj6,
            self._workbench_toml(
                "bench-6-casters",
                casters_count=6,
                bays='["shelves", "shelves"]',
            ),
        )
        _, job6 = _load_wood(proj6)
        by_id6 = {p.id: p for p in job6.pieces}
        for mid_id in ("post-02-front", "post-02-rear"):
            self.assertAlmostEqual(by_id6[mid_id].origin[2], 18.0)

        # Open bays have no lower rail at sill, so interior posts still start at leg_z0.
        proj_open = self.root / "bench-open-4-casters"
        proj_open.mkdir()
        _write_toml(
            proj_open,
            self._workbench_toml(
                "bench-open-4-casters",
                casters_count=4,
                bays='["open", "open"]',
            ),
        )
        _, job_open = _load_wood(proj_open)
        by_id_open = {p.id: p for p in job_open.pieces}
        for mid_id in ("post-02-front", "post-02-rear"):
            self.assertAlmostEqual(by_id_open[mid_id].origin[2], 18.0)

    def test_p1_6b_review_svg_honors_appearance_colors_and_dark_stroke(self):
        proj = self.root / "matte-bench"
        proj.mkdir()
        _write_toml(
            proj,
            self._workbench_toml(
                "matte-bench",
                casters_count=4,
                bays='["shelves", "shelves"]',
            )
            + '\n[appearance]\nframe_color = "matte-black"\n',
        )
        data, job = _load_wood(proj)
        svg_dark = sheet.sheet(job, data).decode("utf8")
        self.assertIn('fill="#22252a"', svg_dark)
        self.assertIn('stroke="#cbd5e1"', svg_dark)
        self.assertIn('fill="#d0dcdf"', svg_dark)

        # When appearance is None, default wood colors and ink stroke remain untouched.
        data_plain = dict(data)
        data_plain["appearance"] = None
        job_plain = wood.parse(data_plain)
        self.assertIsNone(job_plain.appearance)
        svg_plain = sheet.sheet(job_plain, data_plain).decode("utf8")
        self.assertIn('fill="#dfb889"', svg_plain)
        self.assertNotIn('fill="#22252a"', svg_plain)
        self.assertNotIn('stroke="#cbd5e1"', svg_plain)
