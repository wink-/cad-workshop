"""End-to-end stock layout contracts. Synthetic fixtures, no provider access."""

import base64
import copy
import io
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from examples.wood.side_table import side_table
from workshop import machine, wood
from workshop.app import Session
from workshop.intelligence import designer, intake
from workshop.intelligence._designer.measurements import read_cut_schedule
from workshop.intelligence._designer.wood_prompt import has_cut_sheet
from workshop.intelligence._intake_extract import _offline_build_wood
from workshop.intelligence._intake_vision import _reconcile_vision_payload
from workshop.review import records
from workshop.wood.program import WoodProgram, check, resolve


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "wood" / "slatted-panel.json"


def screen():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def frame():
    p = WoodProgram(units="in", material="maple", params={"width": 20, "leg": 1.5})
    p.stock("strip", "=leg", 2)
    p.board("post", (0, 0, 0), stock="strip", length=12, axes="zxy", role="post",
            count=2, end=("=width-leg", 0, 0))
    p.board("cap", (0, 0, 12), ("=width", 2, 0.75), role="rail")
    return p


def joined_frame():
    p = WoodProgram(units="mm", material="ash", params={"width": 650})
    p.board("post", (0, 0, 0), (40, 40, 350), count=2, end=("=width-40", 0, 0), role="leg")
    p.board("apron", (p.face("post-01.x+"), 10, 260),
            (p.between("post-01.x+", "post-02.x-"), 20, 90), role="rail")
    for i, side in enumerate(("-", "+"), 1):
        p.pocket("join-" + str(i), "apron", f"post-{i:02d}", face="y+", edge="x" + side,
                 offsets=[22, 68])
    return p


class ProgramTests(TestCase):
    def test_pockets_require_backing_at_each_station_in_both_units(self):
        p = joined_frame()
        self.assertEqual(p.check()["pocket_count"], 4)
        for units in ("mm", "in"):
            data = tomllib.loads(designer.compile_for_wood("assembly", p.spec(), units=units))
            job = wood.parse(data)
            self.assertEqual(len(job.operations), 4)
            self.assertEqual(len(job.hardware), 4)
            self.assertAlmostEqual(job.operations[-1].uv[-1], 68, places=4)
            data["pocket_holes"][1]["mate"] = "post-01"
            with self.assertRaisesRegex(ValueError, "does not meet"):
                wood.parse(data)
        p.data["parts"][0]["size"][2] = 310
        self.assertIn("misses post-01", " ".join(p.check()["issues"]))
        for opts in (dict(mate="missing"), dict(mate="apron"), dict(face="x+"),
                     dict(edge="z+"), dict(count=2), dict(offsets=[]), dict(offsets=[22, 23]),
                     dict(offsets=[0]), dict(setback=3000), dict(setback=True)):
            with self.subTest(opts=opts):
                p = joined_frame()
                p.data["pockets"][0].update(opts)
                self.assertFalse(p.check()["ok"])

    def test_complete_independent_cut_list(self):
        a = screen()
        layout = resolve(a, "ash").checked()
        self.assertEqual(layout.size_mm, (800, 55, 500))
        self.assertEqual(layout.contacts, 12)
        self.assertEqual(len(layout.pieces), 8)
        self.assertEqual(layout.pieces[0].id, "face-01")
        self.assertEqual(layout.pieces[2].origin, (288, 0, 0))
        self.assertEqual(layout.pieces[-1].origin, (0, 20, 415))
        self.assertEqual(layout.pieces[-1].size, (800, 35, 55))
        a["cuts"][0]["qty"] = 5
        wrong = check(a)
        self.assertFalse(wrong["ok"])
        self.assertIn("expects 5", wrong["issues"][0])
        self.assertIn("Found 6", wrong["issues"][0])
        a["cuts"][0]["qty"] = 6
        a["cuts"][0]["size"] = [80, 20, 500]
        self.assertTrue(check(a)["ok"])
        a["cuts"].pop()
        self.assertFalse(check(a)["ok"])

    def test_imperial_and_axes_survive_native_round_trips(self):
        p = frame()
        p.expect(1, [0.75, 2, 20]).expect(2, [2, 1.5, 12])
        spec = p.spec("Post pair")
        self.assertEqual(designer.normalize_spec(spec), spec)
        self.assertEqual(spec["appearance"]["frame_color"], "maple")
        self.assertEqual(p.check()["size_mm"], [508, 50.8, 323.85])
        for units in ("mm", "in"):
            data = tomllib.loads(designer.compile_for_wood("pair", spec, units=units))
            self.assertEqual((data["units"], data["frame"]), (units, "explicit"))
            self.assertNotIn("case", data)
            job = wood.parse(data)
            self.assertEqual(len(job.pieces), 3)
            by_id = {piece.id: piece for piece in job.pieces}
            for piece in resolve(p.data, p.material).pieces:
                other = by_id[piece.id]
                self.assertEqual(other.axes, piece.axes)
                self.assertEqual(other.material, "maple")
                for x, y in zip((*other.origin, *other.size), (*piece.origin, *piece.size)):
                    self.assertAlmostEqual(x, y, places=5)

    def test_contact_requires_a_face(self):
        for at, issue in [
            ((0, 39, 0), "overlaps b by 1 mm on Y"),
            ((0, 42, 0), "2 mm apart on Y"),
            ((40, 40, 0), "disconnected"),
            ((40, 40, 40), "disconnected"),
        ]:
            p = WoodProgram(units="mm")
            p.board("a", (0, 0, 0), (40, 40, 40)).board("b", at, (40, 40, 40))
            report = p.check()
            self.assertFalse(report["ok"])
            self.assertIn(issue, " ".join(report["issues"]))
            with self.assertRaises(ValueError):
                p.toml("invalid")

    def test_live_faces_spans_and_offsets_in_native_units(self):
        p = frame()
        p.board("rail", (p.face("post-01.x+"), 0, p.face("cap.z-", -3)),
                stock="strip", axes="xyz", length=p.between("post-01.x+", "post-02.x-"))
        for width in (20, 25):
            p.data["params"]["width"] = width
            result = p.check(include_parts=True)
            self.assertTrue(result["ok"], result["issues"])
            rail = result["parts"][-1]
            self.assertEqual(rail["axes"], "xyz")
            self.assertEqual(rail["min_mm"], [38.1, 0, 228.6])
            self.assertAlmostEqual(rail["max_mm"][0], (width - 1.5) * 25.4)
            self.assertEqual(rail["size_mm"][0], round((width - 3) * 25.4, 6))
        for reference in (p.face("post.x+"), p.face("rail.x+"), p.face("cap.z+"),
                          p.between("post-02.x-", "post-01.x+"), p.face("cap.unknown"),
                          {"between": ["post-01.x+"], "face": "post-01.x+"}):
            with self.subTest(reference=reference):
                p.data["parts"][-1]["length"] = reference
                self.assertFalse(p.check()["ok"])

    def test_reference_cuts_do_not_change_with_parameters(self):
        p = frame()
        p.expect(2, [12, 2, "=3/2"]).expect(1, ["=width", 2, 0.75])
        self.assertFalse(p.check()["ok"])
        p.data["cuts"][1]["size"][0] = 20
        self.assertTrue(p.check()["ok"])
        p.data["params"]["width"] = 22
        self.assertIn("Cut list", " ".join(p.check()["issues"]))

    def test_untrusted_fields_counts_and_expressions(self):
        bad_rows = [
            {"id": "bad/id"}, {"material": "Pine"}, {"role": "extra space"},
            {"count": True}, {"count": 2.3}, {"count": 101}, {"count": 1},
            {"step": [0, 0, 10]}, {"axes": "xyy"}, {"axes": []}, {"grain": False},
            {"kind": "javascript"}, {"script": "ignored()"}, {"at": [0, 0]},
            {"size": ["=__import__('os')", 1, 1]}, {"size": ["=width.real", 1, 1]},
            {"size": ["=width/0", 1, 1]}, {"size": ["=width**2", 1, 1]},
            {"size": ["=unknown", 1, 1]}, {"size": [True, 1, 1]},
            {"size": [float("inf"), 1, 1]}, {"size": [-2, 1, 1]},
            {"size": [10001, 1, 1]}, {"at": [0, -1, 0]}, {"at": [1, 1, 1]},
        ]
        for fields in bad_rows:
            with self.subTest(fields=fields):
                d = screen()
                d["parts"][0].update(fields)
                self.assertFalse(check(d)["ok"])
        for updates in (
            {"units": "cm"}, {"params": {"a": "=b", "b": "=a"}}, {"parts": []},
            {"params": {"x": "=" + "0" * 66000}}, {"cuts": None}, {"drawers": None},
            {"script": "start()"}, {"stock": {}}, {"stock": {"rail": [55]}},
        ):
            with self.subTest(fields=tuple(updates)):
                self.assertFalse(check({**screen(), **updates})["ok"])
        p = frame()
        p.board("post-02", (0, 0, 0), (1, 1, 1))
        self.assertIn("Duplicate piece", p.check()["issues"][0])
        p = WoodProgram(units="mm")
        p.panel("strips", (0, 0, 0), (10, 50, 100), count=100, step=(10, 0, 0))
        self.assertTrue(p.check()["ok"])
        p.panel("extra", (1000, 0, 0), (10, 50, 100))
        self.assertFalse(p.check()["ok"])

    def test_dimensions_change_driving_parameters_only(self):
        spec = frame().spec()
        applied = designer.apply_dimension_overrides(spec, {"width_mm": 533.4}, units="mm")
        after = applied["spec"]
        self.assertEqual(after["units"], "mm")
        self.assertEqual(after["wood_program"]["units"], "in")
        self.assertAlmostEqual(after["wood_program"]["params"]["width"], 21)
        self.assertEqual(after["dimension_provenance"]["width_mm"]["provenance"], "measured")
        self.assertEqual(spec["wood_program"]["params"]["width"], 20)
        self.assertEqual({d["key"] for d in applied["dimensions"]}, {"width_mm", "depth_mm", "height_mm"})
        with self.assertRaisesRegex(ValueError, "Stock sizes are fixed"):
            designer.apply_dimension_overrides(spec, {"depth_mm": 70})
        with self.assertRaisesRegex(ValueError, "Cut list"):
            designer.apply_dimension_overrides({"wood_program": screen()}, {"width_mm": 880})
        with self.assertRaises(ValueError):
            designer.normalize_spec({**spec, "casters": True})
        with self.assertRaises(ValueError):
            designer.normalize_spec({**spec, "width_mm": 450})

    def test_program_cannot_silently_replace_a_drawing_packet(self):
        with self.assertRaisesRegex(ValueError, "wood_program or wood_packet"):
            designer.normalize_spec({**frame().spec(), "wood_packet": {"family": "workshop"}})

    def test_prompt_edits_move_referenced_faces_and_preserve_source_cuts(self):
        for prompt in ("Make it 540 mm wide", "540 mm overall width", "Change the width to 540 mm"):
            s = designer.interpret_prompt(prompt, side_table().spec())["spec"]
            self.assertEqual(s["width_mm"], 540)
            parts = check(s["wood_program"], include_parts=True)["parts"]
            self.assertEqual(next(p for p in parts if p["id"] == "shelf")["size_mm"][0], 460)
        s = designer.normalize_spec({"kind": "wood", "wood_program": screen()})
        changed = screen()
        changed["params"]["width"] = 850
        del changed["cuts"]
        reply = {"spec_patch": {"wood_program": changed}}
        with patch.object(designer.engines, "run_engine_turn", return_value={"text": json.dumps(reply)}):
            result = designer.interpret_with_engine("make it 850 mm wide", s, engine="codex")
        self.assertTrue(result["no_design"])
        self.assertIn("Cut list", result["reply"])
        self.assertEqual(result["spec"], s)

    def test_cli_stdin_compile_and_file_input(self):
        with TemporaryDirectory(prefix="Dry run ") as folder:
            def invoke(*args, data=None):
                return subprocess.run(
                    [sys.executable, "-X", "utf8", "-Es", "-m", "workshop", "wood", *args, "--json"],
                    cwd=ROOT, input=json.dumps(data) if data else None, capture_output=True,
                    text=True, encoding="utf-8", env={**os.environ, "CAD_WORKSPACE": folder},
                    timeout=40, check=False,
                )
            report = invoke("check", "--input", str(SAMPLE))
            self.assertEqual(report.returncode, 0, report.stderr)
            self.assertEqual(json.loads(report.stdout)["piece_count"], 8)
            out = invoke("compile", "sample", "--material", "ash", data=screen())
            self.assertEqual(out.returncode, 0, out.stderr)
            job = wood.parse(tomllib.loads(json.loads(out.stdout)["toml"]))
            self.assertEqual({p.material for p in job.pieces}, {"ash"})
            self.assertEqual(len(job.pieces), 8)
            portable = invoke("compile", "table", "--parts", data=side_table().document())
            self.assertEqual(portable.returncode, 0, portable.stderr)
            self.assertEqual(len(json.loads(portable.stdout)["parts"]), 18)
            wrong = invoke("check", data={"units": "mm", "parts": []})
            self.assertNotEqual(wrong.returncode, 0)
            self.assertFalse(json.loads(wrong.stdout)["ok"])
            self.assertFalse((Path(folder) / "projects" / "sample").exists())


class DrawerTests(TestCase):
    def test_box_slides_and_parts_derive_from_the_same_opening(self):
        p = side_table()
        report = p.check()
        self.assertTrue(report["ok"], report)
        self.assertIn("pull-bolt", report["review"])
        self.assertEqual((report["piece_count"], report["drawer_count"]), (18, 1))
        for units in ("mm", "in"):
            spec = p.spec()
            spec["units"] = units
            preview = designer.preview_spec(spec)
            job = wood.parse(tomllib.loads(preview["toml_preview"]))
            self.assertEqual({h.piece for h in job.hardware if h.kind == "slide"},
                             {"slide-side-01", "slide-side-02"})
            stock = preview["metrics"]["wood_cuts"]
            self.assertEqual(sum(r["qty"] for r in stock["rows"]), 18)
            self.assertEqual(sum(r["qty"] for r in stock["hardware"]), 3)
            self.assertEqual({i for r in stock["rows"] for i in r["ids"]}, {p.id for p in job.pieces})
            self.assertEqual([r["qty"] for r in stock["rows"] if r["role"] == "leg"], [4])
            study = preview["meshes"][0]["draftStudy"]
            self.assertTrue(study["groups"])
            scenario, = study["scenarios"]
            self.assertEqual(scenario["kind"], "drawer")
            self.assertAlmostEqual(scenario["offset"][1], -350, places=4)
            self.assertEqual(len(scenario["members"]), 7)
            self.assertIn("upper-01-handle", scenario["members"])
            self.assertTrue(all("slide" not in member for member in scenario["members"]))

    def test_reject_missing_backing_and_blocked_opening(self):
        p = side_table()
        p.data["parts"][4]["size"][1] = 280
        self.assertIn("continuous side backing", " ".join(p.check()["issues"]))
        p = side_table()
        p.data["drawers"][0].update(at=[58, 30, 435], size=[364, 352, 145], slide_length=300)
        self.assertTrue(p.check()["ok"])
        p.board("bar", (58, 0, 455), (364, 15, 30), role="rail")
        self.assertIn("intersects bar", " ".join(p.check()["issues"]))
        with self.assertRaises(ValueError):
            p.preview()

    def test_invalid_drawer_inputs(self):
        for changes in (
            {"size": [10000, 100, 30]}, {"slide_length": 400}, {"count": -1},
            {"handles": 1}, {"slide_clearance": 4}, {"slide_length": True},
            {"at": [-10, 0, 45]}, {"size": [30, 125, 12]}, {"handle": "pull"},
        ):
            with self.subTest(changes=changes):
                p = side_table()
                p.data["drawers"][0].update(changes)
                self.assertFalse(p.check()["ok"])
        p = side_table()
        p.data["drawers"] *= 2
        self.assertIn("Duplicate drawer ID", " ".join(p.check()["issues"]))

    def test_two_drawers_without_handles(self):
        p = side_table()
        p.data["drawers"][0].update(count=2, handles=False)
        self.assertTrue(p.check()["ok"], p.check())
        self.assertEqual(p.check()["piece_count"], 24)
        result = designer.apply_dimension_overrides(p.spec(), {"width_mm": 520})
        scenarios = result["preview_meshes"][0]["draftStudy"]["scenarios"]
        self.assertEqual(len(scenarios), 2)
        self.assertTrue(all(len(row["members"]) == 6 for row in scenarios))


class BrowserTests(TestCase):
    def test_open_local_layout_select_members_and_operate_drawer(self):
        from workshop.app import studio_capture as capture

        browser = capture.find_browser()
        if not browser:
            self.skipTest("No local Chrome or Edge browser installed")
        root = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        home, profile = root / "workspace", root / "browser"
        home.mkdir()
        profile.mkdir()
        with patch.object(designer.engines, "run_engine_turn") as engine:
            session, server, proc, cdp, _ = capture._open_cdp_session(
                home, profile, browser, window_size="1044,1022"
            )
            self.addCleanup(capture._close_cdp_session, server, proc, cdp)
            ev, wait = cdp.evaluate, cdp.wait_for
            wait("!!document.querySelector('#zenFileInput')", timeout=20, desc="Designer file input")
            ev("document.querySelector('#zenChatInput').value='unsent note';true")

            def drop(layout):
                ev("""(() => {
                  const d = new DataTransfer();
                  d.items.add(new File([""" + json.dumps(json.dumps(layout)) + """],
                                        "layout.wood.json", {type:"application/json"}));
                  const file = document.querySelector('#zenFileInput');
                  file.files = d.files;
                  file.dispatchEvent(new Event('change', {bubbles:true}));
                  return true;
                })()""")

            drop(side_table().document("Table"))
            wait("!!document.querySelector('[data-travel]')", timeout=25, desc="Drawer control")
            self.assertTrue(ev("""(() => {
                const bounds = q => document.querySelector(q).getBoundingClientRect();
                const canvas = bounds('#zenCanvas');
                return canvas.height >= 240 && bounds('.zenViewportTopBar').bottom <= canvas.top
                    && canvas.bottom <= bounds('.zenCanvasCamBar').top;
            })()"""))
            self.assertTrue(ev("document.querySelector('#zenChatInput').value==='unsent note'"))
            ev("document.querySelector('[data-wood-tab=parts]').click();"
               "document.querySelector('[data-wood-row]').click();true")
            self.assertTrue(ev("document.querySelector('[data-wood-row]').innerText.includes('4×')"))
            self.assertTrue(ev("document.querySelector('#zenParts').innerText.includes('Hardware')"))
            self.assertTrue(ev("!!document.querySelector('#zenProgramSave')"))
            ev("document.querySelector('#zenPartOnly').click();true")
            self.assertTrue(ev("document.querySelector('#zenPartOnly').ariaPressed==='true'"))
            ev("document.querySelector('#zenPartAll').click();true")
            self.assertTrue(ev("document.querySelector('#zenPartOnly').disabled"))
            span = ev("document.querySelector('[data-span]').innerText")
            ev("document.querySelector('[data-motion]').click();true")
            wait("document.querySelector('[data-travel]').value==='100'", timeout=10, desc="Drawer opening")
            self.assertNotEqual(span, ev("document.querySelector('[data-span]').innerText"))
            ev("document.querySelector('[data-restart]').click();"
               "document.querySelector('[data-wood-tab=chat]').click();true")
            self.assertEqual(span, ev("document.querySelector('[data-span]').innerText"))
            drop(joined_frame().document("Apron"))
            wait("!!document.querySelector('#zenParts')?.textContent.includes('Highlights mounting stock')",
                 timeout=20, desc="Hardware on stock")
            ev("document.querySelector('[data-wood-tab=parts]').click();"
               "Array.from(document.querySelectorAll('[data-wood-row]')).at(-1).click();true")
            self.assertTrue(ev("!document.querySelector('#zenPartOnly').disabled"))
            self.assertFalse(cdp.exceptions or cdp.console_errors or cdp.http_errors)
            self.assertFalse(list(session.projects.glob('*/design.toml')))
            engine.assert_not_called()


class DesignerTests(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory(prefix="Stock draft ")))
        self.enterContext(patch.dict(os.environ, CAD_WORKSPACE=str(self.home)))
        self.app = Session(self.home, machine.defaults(), demo=False)
        self.app.projects.mkdir(exist_ok=True)

    def draft(self, text, proposal, **kwargs):
        answer = {"reply": "Invented 200 boards.", "spec_patch": proposal}
        with patch.object(designer.engines, "run_engine_turn",
                          return_value={"text": json.dumps(answer), "model": "test"}) as turn:
            out = self.app.dispatch(dict(op="designer", action="prompt", message=text,
                                         engine="codex", mode="grounded3d", **kwargs))
        self.assertEqual(turn.call_count, 1)
        self.assertIn("wood_program", turn.call_args.args[1])
        return out

    def test_first_prompt_sizes_roles_cuts_and_no_placeholder(self):
        result = self.draft("A maple privacy screen, 800 mm overall width, 500 mm tall, "
                            "six vertical slats and two rails.",
                            {"domain": "wood", "wood_program": screen(), "material": "maple"})
        self.assertNotIn("no_design", result, result.get("reply"))
        spec = result["spec"]
        self.assertIsNone(spec["prop"])
        self.assertEqual(spec["appearance"]["frame_color"], "maple")
        self.assertEqual(len(result["preview_meshes"]), 8)
        self.assertTrue(result["preview_metrics"]["wood_cuts"]["compared"])
        self.assertNotIn("200 boards", result["reply"])
        self.assertFalse(list(self.app.projects.iterdir()))
        changed = designer.interpret_prompt("paint it blue", spec)["spec"]
        self.assertEqual(changed["wood_program"], spec["wood_program"])
        self.assertNotEqual(changed["appearance"], spec["appearance"])

    def test_typed_cut_list_is_separate_evidence_from_the_model_transcription(self):
        text = ("Wood display stand, 20 inches wide. Complete cut list in inches: "
                "2 posts 1 1/2 x 2 x 12, 1 cap 20 x 2 x 3/4.")
        p = frame()
        p.expect(2, [12, 2, 1.5]).expect(1, [20, 2, 0.75])
        spec = {"wood_program": p.data, "material": p.material}
        good = self.draft(text, spec)
        self.assertEqual(len(good["preview_meshes"]), 3)
        for mistake in (text.replace("cap 20", "cap 21"), text.replace("1 cap", "2 caps")):
            rejected = self.draft(mistake, spec)
            self.assertTrue(rejected["no_design"])
            self.assertIn("Your cut list", rejected["reply"])
        del p.data["cuts"]
        rejected = self.draft(text, spec)
        self.assertIn("omitted the supplied cut list", rejected["reply"])
        self.assertFalse(has_cut_sheet("Build a desk and give me a complete cut list in mm."))

    def test_standard_drawer_case_stays_available_offline(self):
        result = designer.interpret_prompt("A nightstand with a drawer")
        self.assertEqual(result["spec"]["case_drawers"], 1)
        self.assertIsNone(result["spec"]["prop"])
        table = designer.interpret_prompt("A table without pocket holes")
        self.assertEqual(table["spec"]["family"], "table")

    def test_complete_table_rejects_unlisted_boards_partial_table_retains_known_rows(self):
        program = frame()
        program.expect(2, [12, 2, 1.5]).expect(1, [20, 2, 0.75])
        table = "Wood frame. Complete cut list (in): 2 posts 12 x 2 x 1 1/2"
        self.assertTrue(read_cut_schedule(table)[1])
        result = self.draft(table, {"wood_program": program.data})
        self.assertTrue(result.get("no_design"))
        self.assertIn("layout has 3", result["reply"])
        rows, complete = read_cut_schedule(table + ", plus a cap with unknown thickness")
        self.assertFalse(complete)
        self.assertEqual(rows, [(2, (304.8, 50.8, 38.1))])

    def test_vision_cross_checks_summary_and_independent_sheet_count(self):
        obj = dict(domain="wood", title="Slatted screen", summary="Six upright slats and two rails.",
                   spec_fields=dict(wood_program=screen(), material="ash", cut_piece_count=8))
        opts = dict(domain_override="auto", fallback_domain="custom", base_spec=None, prov_seed={})
        spec, _ = _reconcile_vision_payload(obj, **opts)
        self.assertEqual(spec["piece_count"], 8)
        for change, error in (
            ({"summary": "Seven evenly spaced upright slats and two rails."}, "7 slat"),
            ({"spec_fields": {**obj["spec_fields"], "cut_piece_count": 9}}, "reports 9"),
            ({"spec_fields": {**obj["spec_fields"], "cut_piece_count": True}}, "total quantity"),
            ({"spec_fields": {"wood_program": {"units": "mm", "parts": [
                {"id": "single", "at": [0, 0, 0], "size": [300, 100, 200]}]}}}, "single blank"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                _reconcile_vision_payload({**obj, **change}, **opts)
        del obj["spec_fields"]["wood_program"]["cuts"]
        with self.assertRaisesRegex(ValueError, "actual cuts"):
            _reconcile_vision_payload(obj, **opts)

    def test_pdf_rows_override_an_internally_consistent_but_wrong_transcription(self):
        from reportlab.pdfgen.canvas import Canvas

        def draft(width):
            stream = io.BytesIO()
            sheet = Canvas(stream, pagesize=(400, 400))
            for index, line in enumerate(("Complete cut list in mm:", "6 slats 500 x 80 x 20",
                                          f"2 rails {width} x 55 x 35")):
                sheet.drawString(20, 350 - 30 * index, line)
            sheet.save()
            data = base64.b64encode(stream.getvalue()).decode("ascii")
            return intake.process_intake(filename="drawing.pdf", mime_type="application/pdf",
                                         data_url="data:application/pdf;base64," + data,
                                         vision_provider="codex", home=self.home, save_reference=False)

        answer = dict(domain="wood", title="Slatted screen", spec_fields=dict(wood_program=screen()))
        with patch.object(intake, "_call_vision_provider", return_value=answer):
            self.assertEqual(len(draft(800)["preview_meshes"]), 8)
            with self.assertRaisesRegex(ValueError, "Your cut list specifies 2 at 825"):
                draft(825)

    def test_estimated_scale_and_cabinet_features_in_photos(self):
        base, prov, _ = _offline_build_wood("A cabinet", "image.png",
                                             {"span_mm": 300, "mm_per_px": 1}, 900, 500)
        self.assertEqual(prov["width_mm"]["provenance"], "estimated")
        obj = dict(domain="wood", title="Upper cabinet",
                   spec_fields=dict(family="cabinet", case_doors=1, hinge_side="right", rows=3,
                                    wall_case=True, width_mm=600, depth_mm=300, height_mm=760))
        spec, _ = _reconcile_vision_payload(obj, domain_override="auto", fallback_domain="custom",
                                            base_spec=base, prov_seed=prov)
        self.assertEqual((spec["width_mm"], spec["rows"], spec["case_doors"]), (600, 3, 1))
        self.assertEqual(spec["hinge_side"], "right")
        self.assertTrue(spec["wall_case"])
        self.assertIsNone(spec["prop"])

    def test_unsupported_template_or_wrong_counts_cannot_pass(self):
        for text, patch_data in (
            ("A slatted screen", {"family": "shelves", "cols": 2}),
            ("A slatted screen with seven slats", {"wood_program": screen()}),
            ("A screen with six slats and three rails", {"wood_program": screen()}),
            ("An 850 mm wide slatted screen", {"wood_program": screen()}),
            ("A wooden crate", {"wood_program": {"units": "in", "script": "run()"}}),
            ("A four leg nightstand with two drawers", {"wood_program": side_table().data}),
        ):
            with self.subTest(text=text):
                res = self.draft(text, patch_data)
                self.assertTrue(res.get("no_design"), res.get("reply"))
                self.assertNotIn("preview_meshes", res)

    def test_wood_drawer_cannot_be_replaced_by_a_fixed_front(self):
        prompt = "An ash nightstand with four legs, an open lower shelf and one drawer"
        p = side_table()
        ok = self.draft(prompt, {"wood_program": p.data, "material": p.material})
        self.assertEqual(len(ok["preview_meshes"][0]["draftStudy"]["scenarios"]), 1)
        del p.data["drawers"]
        wrong = self.draft(prompt, {"wood_program": p.data})
        self.assertTrue(wrong["no_design"])
        self.assertIn("working drawers", wrong["reply"])

    def test_promote_reopen_paint_and_protect_manual_edits(self):
        from workshop.intelligence._designer.review import is_program_source

        def promote(spec, **args):
            return self.app.dispatch(dict(op="designer", action="promote", spec=spec,
                                          units=spec["units"], **args))

        def identity(project):
            keys = ("name", "revision", "digest", "sha", "intent_sha")
            return {key: project[key] for key in keys if key in project}

        spec = frame().spec("Frame")
        saved = promote(spec, create_only=True)
        project = saved["project"]
        target = self.app.projects / project["name"]
        self.assertTrue(is_program_source(target))
        self.assertEqual(designer.spec_from_project(target), spec)
        changed = designer.interpret_prompt("Paint it navy blue", spec)["spec"]
        self.assertNotEqual(changed["appearance"], spec["appearance"])
        self.assertEqual(changed["wood_program"], spec["wood_program"])
        with self.assertRaises(ValueError):
            promote(changed, name=project["name"])
        revised = promote(changed, **identity(project))
        self.assertEqual(len(revised["mesh"]), 3)
        self.assertNotEqual(revised["project"]["revision"], project["revision"])
        master = target / "design.toml"
        manual = master.read_bytes() + b"\n# manual revision\n"
        master.write_bytes(manual)
        self.assertFalse(is_program_source(target))
        with self.assertRaises(ValueError):
            promote(spec, **identity(revised["project"]))
        self.assertEqual(master.read_bytes(), manual)

    def test_joint_direction_survives_step_drawing_and_review(self):
        import ezdxf

        program = joined_frame()
        res = self.draft("An ash frame with pocket holes and two legs",
                         {"wood_program": program.data, "material": "ash"})
        self.assertNotIn("no_design", res, res.get("reply"))
        fasteners, = res["preview_metrics"]["wood_cuts"]["hardware"]
        self.assertEqual(fasteners["qty"], 4)
        self.assertEqual(fasteners["mounts"], ["apron"])
        saved = self.app.dispatch(dict(op="designer", action="promote", spec=res["spec"],
                                       units="mm", create_only=True))
        rec = records.read(self.app.projects / saved["project"]["name"])
        self.assertEqual(rec.report["checks"]["verified_operations"], 4)
        self.assertEqual(rec.report["checks"]["step_solids"], 3)
        self.assertEqual(len(rec.table("operations.csv")), 4)
        self.assertEqual(len(rec.table("hardware.csv")), 4)
        drawing = ezdxf.readfile(rec.directory / "machining.dxf")
        bores = [e for e in drawing.modelspace().query("CIRCLE") if e.dxf.layer == "BORES"]
        self.assertEqual(len(bores), 4)
        for e in bores:
            self.assertAlmostEqual(e.dxf.radius * 2, 9.525)
        self.assertTrue(saved["fff"]["overall_ok"])
        self.assertIn("Verify", saved["fff"]["function"]["summary"])
        # The old projection confused the smaller offsets with screw setbacks.
        # Removing one joint should now flag only its unsupported leg.
        program.data["pockets"].pop()
        other = self.app.dispatch(dict(op="designer", action="promote",
                                       spec=program.spec("Partial"), units="mm", create_only=True))
        self.assertFalse(other["fff"]["overall_ok"])
        self.assertIn("post-02", str(other["fff"]["function"]["items"]))

    def test_brief_wide_units_and_member_length_do_not_override_outer_dimensions(self):
        prompt = ("An ash frame with pocket holes, in mm. Two posts 40 x 40 x 350. "
                  "Overall width of 650 and outside depth of 40. One apron 20 mm thick "
                  "and 90 mm tall. Use the post faces to set the apron length.")
        result = self.draft(prompt, {"wood_program": joined_frame().data, "material": "ash"})
        self.assertEqual(result["preview_metrics"]["size_mm"], [650, 40, 350])
        self.assertEqual(result["spec"]["dimension_provenance"]["width_mm"]["provenance"], "measured")
        self.assertNotIn("height_mm", result["spec"]["dimension_provenance"])
        unjoined = joined_frame().data
        del unjoined["pockets"]
        self.assertTrue(self.draft(prompt, {"wood_program": unjoined})["no_design"])

    def test_vision_reads_complete_boards_and_honors_measured_totals(self):
        obj = dict(domain="wood", title="Slatted screen", summary="Freestanding panel",
                   spec_fields=dict(wood_program=screen(), material="ash"),
                   dimensions=[dict(key="width_mm", value_mm=800, provenance="measured",
                                    evidence="Printed overall width"),
                               dict(key="height_mm", value_mm=550, provenance="estimated"),
                               dict(key="slat_length_mm", value_mm=500, provenance="measured")])
        opts = dict(domain_override="auto", fallback_domain="custom",
                    base_spec=designer.default_spec("wood"), prov_seed={})
        spec, _ = _reconcile_vision_payload(obj, **opts)
        self.assertEqual(spec["height_mm"], 500)
        self.assertEqual(spec["dimension_provenance"]["width_mm"]["provenance"], "measured")
        self.assertNotIn("slat_length_mm", spec["dimension_provenance"])
        self.assertIsNone(spec["prop"])
        bad = copy.deepcopy(obj)
        bad["dimensions"][0]["value_mm"] = 805
        with self.assertRaisesRegex(ValueError, "805"):
            _reconcile_vision_payload(bad, **opts)
        with self.assertRaisesRegex(ValueError, "individual boards"):
            _reconcile_vision_payload({**obj, "spec_fields": {"family": "shelves"}}, **opts)
        with self.assertRaises(ValueError):
            _reconcile_vision_payload(obj, **{**opts, "domain_override": "part"})
        bad = copy.deepcopy(obj)
        bad["spec_fields"]["width_mm"] = 805
        with self.assertRaisesRegex(ValueError, "Conflicting overall"):
            _reconcile_vision_payload(bad, **opts)
        bad["dimensions"] = []
        with self.assertRaisesRegex(ValueError, "805"):
            _reconcile_vision_payload(bad, **opts)
        with self.assertRaisesRegex(ValueError, "individual boards"):
            _reconcile_vision_payload({**obj, "domain": "custom", "spec_fields": {}}, **opts)
