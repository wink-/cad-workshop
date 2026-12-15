"""Tests for wood [[keepouts]] envelopes/clash checks and explicit [[wings]] brackets."""

import json
import re
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, wood
from workshop.arsenal import intake


class WoodKeepoutsAndWingsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="wood-kw-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.example = core.ROOT / "examples/wood/saw-stand.toml"

    @staticmethod
    def _toml_val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, str):
            return f'"{v}"'
        if isinstance(v, list):
            return "[" + ", ".join(WoodKeepoutsAndWingsTests._toml_val(x) for x in v) + "]"
        return str(v)

    def _write_saw_stand(self, name="saw-kw", mutate=None):
        project = self.root / name
        project.mkdir()
        (project / "out").mkdir()
        (project / "src").mkdir()
        data = tomllib.loads(self.example.read_text(encoding="utf8"))
        data["name"] = name
        if mutate:
            mutate(data)
        lines = []
        scalars = {k: v for k, v in data.items() if not isinstance(v, (dict, list))}
        for k, v in scalars.items():
            lines.append(f"{k} = {self._toml_val(v)}")
        for table_name in ("frame", "case", "hardware", "prices", "casters"):
            if data.get(table_name) is not None:
                lines.append(f"\n[{table_name}]")
                for k, v in data[table_name].items():
                    lines.append(f"{k} = {self._toml_val(v)}")
        for array_name in (
            "notches",
            "extra_boards",
            "extra_panels",
            "wings",
            "grooves",
            "extra_hardware",
            "keepouts",
        ):
            for entry in data.get(array_name, ()):
                lines.append(f"\n[[{array_name}]]")
                for k, v in entry.items():
                    lines.append(f"{k} = {self._toml_val(v)}")
        (project / "design.toml").write_text("\n".join(lines) + "\n", encoding="utf8")
        return project

    def test_keepout_flush_on_top_passes_and_renders_viewer_mesh(self):
        def add_keepout(d):
            d["keepouts"] = [
                {
                    "id": "saw-body",
                    "label": "Jobsite Table Saw",
                    "origin_mm": [120.0, 50.0, 533.0],
                    "size_mm": [520.0, 510.0, 320.0],
                    "mode": "both",
                }
            ]

        project = self._write_saw_stand("flush-keepout", add_keepout)
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        self.assertEqual(report["checks"]["keepouts"], 1)
        self.assertEqual(report["checks"]["keepout_clashes"], 0)

        html = (dest / "model.html").read_text(encoding="utf8")
        self.assertIn("1 keep-outs", html)
        m = re.search(r"const sets=(.*?);\n", html)
        self.assertIsNotNone(m)
        sets = json.loads(m.group(1))
        self.assertEqual(len(sets), 2)
        ko = [entry for entry in sets[0] if entry["id"] == "saw-body"]
        self.assertEqual(len(ko), 1)
        self.assertEqual(ko[0]["role"], "keepout")
        self.assertEqual(ko[0]["color"], [0.88, 0.34, 0.16])
        self.assertEqual(ko[0]["offset"], [0.0, 0.0, 0.0])
        self.assertIn("Jobsite Table Saw", ko[0]["detail"])

    def test_keepout_penetrating_deployed_wood_fails(self):
        def add_clash(d):
            d["keepouts"] = [
                {
                    "id": "bad-saw",
                    "origin_mm": [120.0, 50.0, 525.0],
                    "size_mm": [200.0, 200.0, 100.0],
                    "mode": "deployed",
                }
            ]

        project = self._write_saw_stand("deployed-clash", add_clash)
        with self.assertRaisesRegex(
            ValueError, r"Wood solid top-01 interferes with keep-out bad-saw"
        ):
            wood.build(project)

    def test_keepout_folded_wing_clash_and_mode_filtering(self):
        # Placed in the folded envelope of infeed-wing (x in [-18, 0], z in [345.1, 745.1])
        # but clear of deployed infeed-wing (z in [745.1, 763.1]).
        def add_folded_clash(d):
            d["keepouts"] = [
                {
                    "id": "wall-obstruction",
                    "origin_mm": [-15.0, 100.0, 500.0],
                    "size_mm": [10.0, 50.0, 50.0],
                    "mode": "folded",
                }
            ]

        project = self._write_saw_stand("folded-clash", add_folded_clash)
        with self.assertRaisesRegex(
            ValueError,
            r"Folded wing infeed-wing \(infeed-wing\) interferes with keep-out wall-obstruction",
        ):
            wood.build(project)

        # Switching mode to "deployed" ignores the folded-only interference.
        def add_deployed_only(d):
            d["keepouts"] = [
                {
                    "id": "wall-obstruction",
                    "origin_mm": [-15.0, 100.0, 500.0],
                    "size_mm": [10.0, 50.0, 50.0],
                    "mode": "deployed",
                }
            ]

        project_ok = self._write_saw_stand("deployed-only-ok", add_deployed_only)
        _, report = wood.build(project_ok)
        self.assertEqual(report["checks"]["keepout_clashes"], 0)

    def test_keepout_resolves_arsenal_ref_dimensions(self):
        ws = self.root / "ws"
        ws.mkdir()
        (ws / ".cad").mkdir()
        item = {
            "id": "dewalt-dwe7491rs-saw",
            "name": "DeWalt DWE7491RS 10 in Table Saw",
            "category": "hardware",
            "verification": "datasheet",
            "solves": "Reference envelope for table saw clearance",
            "tags": ["table-saw"],
            "dimensions": {
                "overall_width_mm": 558.8,
                "overall_depth_mm": 558.8,
                "overall_height_mm": 330.2,
            },
            "evidence": ["Spec sheet"],
        }
        incomplete = {
            "id": "incomplete-tool",
            "name": "Incomplete Tool",
            "category": "hardware",
            "verification": "bookmark",
            "solves": "Missing dimensions",
            "tags": ["hardware"],
            "dimensions": {"width_mm": 100.0},
            "evidence": ["Spec sheet"],
        }
        intake.commit_draft({"schema": 1, "items": [item, incomplete]}, ws)

        def add_arsenal_keepout(d):
            d["keepouts"] = [
                {
                    "id": "saw-envelope",
                    "origin_mm": [100.0, 25.0, 533.0],
                    "arsenal_ref": "dewalt-dwe7491rs-saw",
                }
            ]

        project = self._write_saw_stand("arsenal-keepout", add_arsenal_keepout)
        with patch.object(core, "data_root", return_value=ws):
            dest, report = wood.build(project)
        self.assertEqual(report["checks"]["keepouts"], 1)
        self.assertEqual(report["checks"]["keepout_clashes"], 0)
        html = (dest / "model.html").read_text(encoding="utf8")
        self.assertIn("arsenal:dewalt-dwe7491rs-saw", html)

        # Missing dimensions on an arsenal item must raise a clear ValueError.
        bad_proj = self._write_saw_stand(
            "bad-arsenal-keepout",
            lambda d: d.__setitem__(
                "keepouts",
                [
                    {
                        "id": "bad-envelope",
                        "origin_mm": [100.0, 25.0, 533.0],
                        "arsenal_ref": "incomplete-tool",
                    }
                ],
            ),
        )
        with patch.object(core, "data_root", return_value=ws):
            with self.assertRaisesRegex(ValueError, r"missing.*dimensions"):
                wood.parse(core.read_toml(bad_proj / "design.toml"))

    def test_explicit_bracket_positions_and_solid_backing_pass_and_fail(self):
        # Corner risers span y=[0, 25.4] and y=[584.6, 610], z=[345.1, 745.1] (400 mm tall).
        # Placing brackets at [12.7, 597.3] puts both 200 mm vertical arms squarely on risers.
        def good_brackets(d):
            for w in d["wings"]:
                w.pop("bracket_count", None)
                w["bracket_positions_mm"] = [597.3, 12.7]  # unsorted input sorted cleanly
                w["bracket_arm_height_mm"] = 200.0

        project = self._write_saw_stand("good-brackets", good_brackets)
        dest, report = wood.build(project)
        self.assertEqual(wood.validate(project), (dest, report))
        self.assertEqual(report["checks"]["verified_wing_brackets"], 4)

        job = wood.parse(core.read_toml(project / "design.toml"))
        in_brackets = [h for h in job.hardware if h.id.startswith("infeed-wing-bracket-")]
        out_brackets = [h for h in job.hardware if h.id.startswith("outfeed-wing-bracket-")]
        self.assertEqual([h.at for h in in_brackets], [(0.0, 12.7, 745.1), (0.0, 597.3, 745.1)])
        self.assertEqual([h.at for h in out_brackets], [(762.0, 12.7, 745.1), (762.0, 597.3, 745.1)])
        self.assertEqual(job.wings[0].bracket_positions, (12.7, 597.3))
        self.assertEqual(job.wings[0].bracket_arm_height_mm, 200.0)

        # Case A: bracket falls in the 0.6 mm empty gap between riser-fl (25.4) and apron-left (26.0).
        def gap_bracket(d):
            d["wings"][0]["bracket_positions_mm"] = [25.7, 597.3]
            d["wings"][0]["bracket_arm_height_mm"] = 80.0

        bad_gap = self._write_saw_stand("gap-bracket", gap_bracket)
        with self.assertRaisesRegex(
            ValueError,
            r"Wing infeed-wing bracket 1 lacks solid wood backing across its 80 mm vertical arm",
        ):
            wood.build(bad_gap)

        # Case B: bracket sits on apron-left (z=[656.2, 745.1], height 88.9 mm),
        # but arm extends 150 mm downward (to z=595.1) into empty air below the apron.
        def too_tall_arm(d):
            d["wings"][0]["bracket_positions_mm"] = [200.0, 410.0]
            d["wings"][0]["bracket_arm_height_mm"] = 150.0

        bad_arm = self._write_saw_stand("too-tall-arm", too_tall_arm)
        with self.assertRaisesRegex(
            ValueError,
            r"Wing infeed-wing bracket 1 lacks solid wood backing across its 150 mm vertical arm",
        ):
            wood.build(bad_arm)

    def test_bracket_positions_and_imperial_clearances_validation(self):
        base = tomllib.loads(self.example.read_text(encoding="utf8"))

        # Mismatched bracket_count raises ValueError.
        bad_count = tomllib.loads(self.example.read_text(encoding="utf8"))
        bad_count["wings"][0]["bracket_positions_mm"] = [12.7, 305.0, 597.3]
        bad_count["wings"][0]["bracket_count"] = 2
        with self.assertRaisesRegex(ValueError, r"bracket_count"):
            wood.parse(bad_count)

        # Duplicate / within 1e-3 mm positions raise ValueError.
        near_dup = tomllib.loads(self.example.read_text(encoding="utf8"))
        near_dup["wings"][0]["bracket_positions_mm"] = [100.0, 100.0005]
        with self.assertRaisesRegex(ValueError, r"separated by more than 1e-3"):
            wood.parse(near_dup)

        # Out-of-bounds position raises ValueError.
        oob = tomllib.loads(self.example.read_text(encoding="utf8"))
        oob["wings"][0]["bracket_positions_mm"] = [0.0, 597.3]
        with self.assertRaisesRegex(ValueError, r"strictly inside"):
            wood.parse(oob)

        # _imperial_clearances internal flag is accepted cleanly by settings/parse.
        base["_imperial_clearances"] = True
        parsed_settings = wood.furniture.settings(base)
        self.assertTrue(parsed_settings["_imperial_clearances"])
        b = wood.furniture.stock.Builder(parsed_settings)
        self.assertTrue(b.imperial)
        job = wood.parse(base)
        self.assertEqual(len(job.pieces) > 0, True)
