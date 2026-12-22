"""Tests for native 1/16" Imperial toggle and interactive cut checklists in cutting.html and labels.html."""

import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests import fixtures
from tests.test_wood_cut import sample
from workshop import cutting


class CuttingImperialViewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cut imperial ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _assert_common_interactive_ui(self, html, revision, *, expect_pieces, labels_page=False):
        self.assertIn('id="unit-toggle"', html)
        self.assertIn("Units: Imperial (in)", html)
        self.assertIn('id="print-btn"', html)
        self.assertIn("Print labels" if labels_page else "Print", html)
        self.assertIn(f'data-cut-rev="{revision}"', html)
        self.assertIn("localStorage.getItem('cad_workshop_units')", html)
        self.assertIn("e.data && e.data.type === 'cad-units'", html)
        self.assertIn("'cad_cut_checks_'", html)
        self.assertIn("function fmtIn(", html)
        self.assertIn("tr.checked td,article.checked", html)
        self.assertIn(".cut-toolbar,.cut-chk{display:none}", html)
        self.assertEqual(html.count('class="cut-chk"'), expect_pieces)
        self.assertEqual(len(re.findall(r'data-cut-id="[^"]+:\d+:[^"]+"', html)), expect_pieces)

    def test_sheet_render_and_labels_preserve_metric_and_tag_imperial(self):
        proj = fixtures.copy_built(self.root, "cabinet", "case")
        dest, report = cutting.build(proj)
        html = (dest / "cutting.html").read_text(encoding="utf8")
        lbl = (dest / "labels.html").read_text(encoding="utf8")

        self._assert_common_interactive_ui(html, report["revision"], expect_pieces=report["pieces"])
        self._assert_common_interactive_ui(
            lbl, report["revision"], expect_pieces=report["pieces"], labels_page=True
        )

        # Initial server render stays metric.
        self.assertIn('<span data-unit-note="1">Dimensions in millimetres</span>', html)
        self.assertIn('<th data-col-mm="Size (mm)">Size (mm)</th>', html)
        self.assertIn('<th data-col-mm="X, Y">X, Y</th>', html)
        self.assertIn('<th data-col-mm="Placed size">Placed size</th>', html)
        self.assertIn("<th>Done</th><th>Slot</th>", html)
        self.assertRegex(html, r'<span data-m2-val="[0-9.]+">[0-9.]+ m²</span> purchased')
        self.assertRegex(html, r'<span data-mm-val="[0-9.]+">[0-9.]+ mm</span> trim per edge')
        self.assertRegex(html, r'<span data-mm-val="[0-9.]+">[0-9.]+ mm</span> kerf')
        self.assertRegex(html, r'<small><span data-mm-size="[0-9.]+,[0-9.]+" data-mm-unit="in">[0-9.]+ × [0-9.]+ mm</span>')
        self.assertRegex(html, r'<span data-mm-pos="[0-9.]+,[0-9.]+">[0-9.]+, [0-9.]+</span>')

        # Rotated 90° marker must remain strictly outside <span data-mm-size=...>.
        self.assertRegex(html, r'<td>90° · <span data-mm-size="[0-9.]+,[0-9.]+">[0-9.]+ × [0-9.]+</span></td>')
        self.assertNotRegex(html, r'<span data-mm-size="[^"]*90°')

        # Sheet labels carry data-mm-size with data-mm-unit="in" and preserve literal <article>.
        self.assertEqual(lbl.count("<article>"), report["pieces"])
        self.assertRegex(lbl, r'<span data-mm-size="[0-9.]+,[0-9.]+" data-mm-unit="in">[0-9.]+ × [0-9.]+ mm</span> · grain ')
        self.assertIn("article span[data-mm-size],article span[data-mm-val],article span[data-mm-group]{float:none;font-weight:inherit}", lbl)
        self.assertIn("data-mm-group=", html)
        self.assertIn("data-mm-group=", lbl)
        self.assertIn("function fmtGroupIn(", html)
        self.assertIn("function fmtOffcutIn(", html)

    def test_board_render_and_labels_tag_lengths_and_plumb_allowance(self):
        proj = fixtures.copy_built(self.root, "building", "shed")
        dest, report = cutting.build(proj)
        html = (dest / "cutting.html").read_text(encoding="utf8")
        lbl = (dest / "labels.html").read_text(encoding="utf8")

        self._assert_common_interactive_ui(html, report["revision"], expect_pieces=report["pieces"])
        self._assert_common_interactive_ui(
            lbl, report["revision"], expect_pieces=report["pieces"], labels_page=True
        )

        self.assertIn('<span data-unit-note="1">Dimensions in millimetres</span>', html)
        self.assertIn('<th data-col-mm="Size (mm)">Size (mm)</th>', html)
        self.assertIn('<th data-col-mm="X">X</th>', html)
        self.assertIn('<th data-col-mm="Blank length">Blank length</th>', html)
        self.assertRegex(html, r'<span data-m-val="[0-9.]+">[0-9.]+ m</span> purchased')
        self.assertRegex(html, r'extra <span data-m-val="[0-9.]+">[0-9.]+ m</span> for rafter plumb cuts')
        self.assertRegex(html, r'<small><span data-mm-size="[0-9.]+" data-mm-unit="in">[0-9.]+ mm</span>')
        self.assertRegex(html, r'<td><span data-mm-pos="[0-9.]+">[0-9.]+</span></td><td><span data-mm-val="[0-9.]+">[0-9.]+</span></td>')

        # Building board labels tag both blank and long lengths.
        self.assertEqual(lbl.count("<article>"), report["pieces"])
        self.assertRegex(
            lbl,
            r'<span data-mm-val="[0-9.]+">[0-9.]+ mm</span> blank · <span data-mm-val="[0-9.]+">[0-9.]+ mm</span> long',
        )

    def test_mixed_wood_render_and_labels(self):
        (self.root / "out").mkdir()
        (self.root / "src").mkdir()
        rec = sample(self.root)
        cfg = cutting.options(self.root, {})
        files, report = cutting.layouts(rec, cfg)
        html = files["cutting.html"].decode("utf8")
        lbl = files["labels.html"].decode("utf8")

        self._assert_common_interactive_ui(html, report["revision"], expect_pieces=report["pieces"])
        self._assert_common_interactive_ui(
            lbl, report["revision"], expect_pieces=report["pieces"], labels_page=True
        )

        self.assertIn('<span data-unit-note="1">Dimensions in millimetres</span>', html)
        self.assertIn('<th data-col-mm="Size (mm)">Size (mm)</th>', html)
        # Hardware rows have no size and keep plain em-dash.
        self.assertIn("<td>—</td>", html)
        self.assertRegex(html, r'<td><span data-mm-size="[0-9.]+(?:,[0-9.]+)?">[0-9.]+(?: × [0-9.]+)?</span></td>')
        self.assertRegex(html, r'<span data-m-val="[0-9.]+">[0-9.]+ m</span> purchased')
        self.assertRegex(html, r'<span data-m2-val="[0-9.]+">[0-9.]+ m²</span> purchased')
        self.assertRegex(html, r'<span data-mm-val="[0-9.]+">[0-9.]+ mm</span> trim per edge or end')
        self.assertRegex(html, r'<td>90° · <span data-mm-size="[0-9.]+,[0-9.]+">[0-9.]+ × [0-9.]+</span></td>')

        # Wood labels cover both sheet panels and square-ended boards.
        self.assertEqual(lbl.count("<article>"), report["pieces"])
        self.assertRegex(lbl, r'<span data-mm-size="[0-9.]+,[0-9.]+" data-mm-unit="in">[0-9.]+ × [0-9.]+ mm</span> · grain ')
        self.assertRegex(lbl, r'<span data-mm-val="[0-9.]+">[0-9.]+ mm</span> long · square ends')


if __name__ == "__main__":
    unittest.main()
