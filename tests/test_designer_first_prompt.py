"""First-turn contracts for Studio Designer. No accounts or personal files required."""

import json
import os
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import machine, wood
from workshop.app import Session
from workshop.intelligence import designer
from workshop.wood.params import normalize


CABINET = (
    'Design a garage wall cabinet, 24" wide x 12" deep x 30" tall, one right-hinged door, '
    'two adjustable shelves, 3/4" plywood with a 1/4" back.'
)
DESK = "Build a 48 x 24 x 30 inch desk. Leave the space underneath open for a chair."
WORKBENCH = (
    'A garage workbench 72" W x 30" D x 36" H, split it into three bays with two drawers '
    "on the left, open knee room in the middle and a double door cabinet with one adjustable "
    "shelf on the right."
)


class PromptTests(TestCase):
    def check_mm(self, request, *millimetres):
        result = designer.interpret_prompt(request)
        spec = result["spec"]
        dims = designer.resolved_dimensions(spec)
        for key, value in zip(("width_mm", "depth_mm", "height_mm"), millimetres):
            self.assertAlmostEqual(dims[key], value, places=3)
        return spec

    def test_cabinet_size_not_grid(self):
        for size in ('24" × 12" × 30"', "24 x 12 x 30 inches", "24 by 12 by 30 in.",
                     "24”W x 12”D x 30”H", "30″H × 24″W × 12″D", "2' x 1' x 2' 6\"",
                     "24 x 30 x 12 in (W × H × D)", "W x H x D: 24 x 30 x 12in",
                     "L x W x H: 24 × 12 × 30 in",
                     "width: 24 inches, depth: 12 inches, height: 30 inches",
                     'width 24" depth 12" height 30"',
                     "60.96 cm W x 304.8mm D x 30 inches H", "24inX12inX30in"):
            with self.subTest(size=size):
                spec = self.check_mm(f"{size} wall cabinet, 1 door, 2 shelves", 609.6, 304.8, 762)
                self.assertEqual((spec["cols"], spec["rows"], spec["case_doors"]), (1, 3, 1))
                self.assertIsNone(spec["prop"])
                self.assertEqual(spec["dimension_provenance"]["width_mm"]["provenance"], "measured")

    def test_mixed_fractions_and_back_are_independent(self):
        for size in ('24-1/2" × 12 3/4" × 30⅛"', '24.5 x 12.75 x 30.125 in'):
            with self.subTest(size=size):
                spec = self.check_mm(f'Cabinet {size}, 23/32" birch plywood, 7/32" back',
                                     622.3, 323.85, 765.175)
                data = normalize(tomllib.loads(designer.compile_for_wood("sizing", spec, units="in")))
                self.assertAlmostEqual(data["thickness_mm"], 18.25625)
                self.assertAlmostEqual(data["case"]["back_mm"], 5.55625)

    def test_wall_case_handing_and_pull_location(self):
        right = designer.interpret_prompt("Cabinet with a right-hand door and two shelves on the wall")["spec"]
        self.assertEqual((right["wall_case"], right["case_doors"], right["hinge_side"]), (True, 1, "right"))
        left = designer.interpret_prompt("A wall cabinet with a left hinge and a right-hand pull")["spec"]
        self.assertEqual(left["hinge_side"], "left")

    def test_named_bays_and_tote_counts(self):
        cases = [
            ("six 27-gallon totes, three wide and two tall", 3, 2, "tote-27gal"),
            ("4 black totes", 2, 2, "tote-27gal"),
            ("A rack with no doors for six totes", 3, 2, "tote-27gal"),
            ("2 bay bookcase with four fixed shelves", 2, 5, None),
            ("3×2 shelves for 17 gallon bins", 3, 2, "tote-17gal"),
            ("Shelving for three totes across by two totes tall", 3, 2, "tote-27gal"),
            ('A rack for six 27 gallon totes no more than 48" wide', 2, 3, "tote-27gal"),
            ("A 3x2 shelf with no bins", 3, 2, None),
            ("A 36 x 12 x 72 inch bookcase with four adjustable shelves", 1, 5, None),
            ('2x4 workbench, 6 ft long, 28" deep, 36" tall', 1, 1, None),
        ]
        for text, cols, rows, prop in cases:
            with self.subTest(text=text):
                spec = designer.interpret_prompt(text, designer.default_spec())["spec"]
                self.assertEqual((spec["cols"], spec["rows"], spec["prop"]), (cols, rows, prop))

    def test_frame_storage_location_and_empty_space(self):
        for request, layout in (
            ("6 ft workbench with two drawers on the right", ["open", "drawers"]),
            ("desk with right hand drawer pedestal", ["open", "drawers"]),
            ("desk with two drawers on each side", ["drawers", "open", "drawers"]),
            ("desk with two drawers on the right and two drawers on the left", ["drawers", "open", "drawers"]),
            ("desk with two drawers on the left and two on the right", ["drawers", "open", "drawers"]),
            ("workbench with open space and a door on the left", ["doors", "open"]),
            ("2x4 workbench with a bottom shelf", ["lower-shelf"]),
            ("workbench with an open lower shelf", ["lower-shelf"]),
            ("workbench with an open back and one lower shelf", ["lower-shelf"]),
            ("A rolling desk without drawers or doors", ["open"]),
            ("An open workbench with a shelf near the bottom", ["lower-shelf"]),
            ("Workbench with a cabinet on the left and two drawers on the right", ["doors", "drawers"]),
            ("Workbench with two lower cabinets", ["doors", "doors"]),
            ("Desk with a cabinet containing three drawers on the right", ["open", "drawers"]),
            ("Desk with no cabinets", ["open"]),
            ("Desk with an open cabinet on the right", ["open", "shelves"]),
            ("Desk with two matching cabinets", ["doors", "open", "doors"]),
        ):
            with self.subTest(request=request):
                spec = designer.interpret_prompt(request)["spec"]
                self.assertEqual(spec["frame_bays"], layout)
                self.assertIsNone(spec["prop"])
        self.check_mm("36 inches long, 24 inches wide and 18 inches tall bench", 914.4, 609.6, 457.2)

    def test_visual_prompt_uses_real_layout(self):
        for message, phrases in (
            (WORKBENCH, ("a stack of 2 drawers", "empty knee space", "paired doors")),
            (CABINET, ("one right-hinged door", "2 internal shelves")),
        ):
            spec = designer.interpret_prompt(message)["spec"]
            description = designer._photoreal_prompt("", spec, is_edit=False)
            for phrase in phrases:
                self.assertIn(phrase, description)

    def test_mechanical_and_plan(self):
        plate = self.check_mm('M6 mounting plate, 4" x 2.5" x 1/4", holes 80 x 40 mm on center',
                              101.6, 63.5, 6.35)
        self.assertEqual(plate["hardware"], "M6")
        self.assertEqual(plate["dimensions"]["pitch_x_mm"], 80.0)
        self.assertEqual(plate["dimensions"]["pitch_y_mm"], 40.0)
        tray = self.check_mm("Electronics enclosure 12 cm × 80mm × 1.5 inches, 2.5mm walls and 3 mm floor",
                             120, 80, 38.1)
        self.assertEqual((tray["wall_mm"], tray["floor_mm"]), (2.5, 3.0))
        plan = self.check_mm('10\' x 12\' floor plan with a 32" entry door and two windows', 3048, 3657.6)
        self.assertEqual(plan["doors"][0]["width_mm"], 812.8)
        self.assertEqual(len(plan["windows"]), 2)
        pair = self.check_mm("12x12 ft floor plan with 2 3ft doors and no windows", 3657.6, 3657.6)
        self.assertEqual([door["width_mm"] for door in pair["doors"]], [914.4, 914.4])
        self.assertFalse(pair["windows"])

    def test_template_examples_do_not_add_unrequested_features(self):
        plate = self.check_mm("A 100x60x5mm solid plate without holes", 100, 60, 5)
        self.assertEqual(plate["shape_kind"], "box")
        self.assertFalse(plate["holes_mm"])
        profile = self.check_mm("Rectangular extruded profile 80×40×4 mm", 80, 40, 4)
        self.assertEqual(len(profile["outline_mm"]), 4)
        self.assertFalse(profile["holes_mm"])
        tray = self.check_mm("Electronics box 100 × 65 × 40 mm, 2.5mm walls, 3mm floor, no lid or mounting holes",
                             100, 65, 40)
        self.assertEqual((tray["wall_mm"], tray["floor_mm"], tray["holes_mm"]), (2.5, 3, []))
        for openings, doors, windows in (("no openings", 0, 0), ("no door and one window", 0, 1),
                                          ("two doors and three windows", 2, 3)):
            with self.subTest(openings=openings):
                plan = designer.interpret_prompt(f"12 × 16 ft floor plan with {openings}")["spec"]
                self.assertEqual((len(plan["doors"]), len(plan["windows"])), (doors, windows))
                self.assertTrue(designer.preview_spec(plan)["meshes"])

    def test_round_part_labels_and_hole_counts(self):
        self.check_mm("M6 spacer 14mm OD x 6mm long", 14, 14, 6)
        self.check_mm("M4 hex standoff 12 mm across flats, 20 mm long", 13.856, 12, 20)
        flange = self.check_mm("M6 flange 80mm OD, 6mm thick with six bolts on a 60mm bolt circle and "
                               "a 25mm center bore", 80, 80, 6)
        self.assertEqual(flange["dimensions"]["bolt_count"], 6)
        for thread in ("1/4-20", "¼-20"):
            plate = self.check_mm(f'Flat plate for four {thread} bolts, 4" x 2" x 1/4"', 101.6, 50.8, 6.35)
            self.assertEqual(plate["hardware"], "1/4-20")
        plate = self.check_mm("M6 plate 100 × 60 × 6 mm", 100, 60, 6)
        self.assertEqual((plate["dimensions"]["pitch_x_mm"], plate["dimensions"]["pitch_y_mm"]), (80, 40))

    def test_plan_window_width_and_scale(self):
        request = "16x24 ft floor plan with one 36 inch door and four 24 inch windows"
        spec = self.check_mm(request, 4876.8, 7315.2)
        self.assertEqual((spec["scale"], spec["paper"]), (48, "tabloid"))
        self.assertEqual([w["width_mm"] for w in spec["windows"]], [609.6] * 4)
        self.assertIn("drawing", designer.preview_spec(spec))
        specified = designer.interpret_prompt(request + " on Letter at 1:48")["spec"]
        self.assertEqual((specified["scale"], specified["paper"]), (48, "letter"))
        with self.assertRaisesRegex(ValueError, "does not fit"):
            designer.preview_spec(specified)
        metric = self.check_mm("4x5 m floor plan, one 90 cm door and 3 windows", 4000, 5000)
        self.assertEqual((metric["scale"], metric["paper"]), (50, "a4"))

    def test_conflicts_and_unsupported_requests(self):
        for request in (
            'A cabinet 24 inches wide, 36" wide', 'cabinet 1/0" wide', "cabinet 2 doors hinged right",
            "wall cabinet on casters", "cabinet with three doors", "cabinet with two fixed shelves",
            "cabinet with 2 drawers and 2 doors", "bookcase with 7 shelves",
            "2 bay bookcase with adjustable shelves",
            "bookcase with 2 adjustable shelves, no back", "three identical base cabinets",
            "workbench with two drawers on the left and three on the right",
            "desk with a filing cabinet to fit on the right",
            "3x4 rack for 27 gallon totes, 3 tall 4 wide",
            "3x2 rack for 8 totes", "a 9x5 tote shelf", "rack for 50 gallon totes",
            "cabinet 12 x 12 x 12 inches with 4 adjustable shelves", "M6 mounting plate 999 x 70 x 6 mm",
            "M4 plate with two mounting holes", "M7 mounting plate",
            "cabinet with drawer and shelf", "cabinet with two sliding doors",
            'A 3x2 tote shelf 48" wide for six 27 gallon totes', "desk lamp bracket", "design a red spaceship",
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                designer.interpret_prompt(request)

    def test_follow_up_preserves_explicit_sizes_and_stated_stock(self):
        initial = designer.interpret_prompt(CABINET)["spec"]
        revised = designer.interpret_prompt("Move the hinge from right to left", initial)["spec"]
        self.assertEqual(revised, {**initial, "hinge_side": "left"})
        changed = designer.interpret_prompt("Use three adjustable shelves", revised)["spec"]
        self.assertEqual(changed, {**revised, "rows": 4})
        self.assertEqual((initial["thickness_mm"], initial["back_mm"]), (19.05, 6.35))
        self.assertEqual(initial["hinge_side"], "right")
        rack = designer.interpret_prompt("change to a rack for 4 totes", initial)["spec"]
        self.assertEqual((rack["cols"], rack["rows"], rack["prop"]), (2, 2, "tote-27gal"))
        self.assertNotIn("width_mm", rack["dimension_provenance"])


class FirstPreviewTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="Studio first prompt ")
        self.addCleanup(tmp.cleanup)
        workspace = patch.dict(os.environ, CAD_WORKSPACE=tmp.name)
        workspace.start()
        self.addCleanup(workspace.stop)
        self.session = Session(Path(tmp.name), machine.defaults(), demo=False)
        self.session.projects.mkdir(exist_ok=True)

    def prompt(self, text, *, engine="offline", **kwargs):
        return self.session.dispatch(dict(op="designer", action="prompt", engine=engine, mode="grounded3d",
                                          message=text, **kwargs))

    def fake_turn(self, response):
        return patch.object(designer.engines, "run_engine_turn",
                            return_value={"text": response, "model": "test", "cancelled": False})

    def test_bad_proposal_cannot_outvote_user(self):
        proposal = {"family": "garage", "prop": "tote-27gal", "cols": 3, "rows": 2, "case_doors": 2,
                    "hinge_side": "left", "width_mm": 300, "depth_mm": 400, "height_mm": 500,
                    "thickness_mm": 18, "back_mm": 6, "title": "A tote shelf"}
        with self.fake_turn(json.dumps({"reply": "No pin holes are supported.", "spec_patch": proposal})) as run:
            draft = self.prompt(CABINET, engine="codex")
        self.assertEqual(run.call_count, 1)
        prompt = run.call_args.args[1]
        self.assertNotIn("3x3 27-gal Tote Shelf", prompt)
        self.assertIn("parsed_request", prompt)
        self.assertIn("frame_bays", prompt)
        self.assertNotIn("No pin holes", draft["reply"])
        self.assertIn("24 shelf-pin holes", draft["reply"])
        self.assertIn("right-hinged", draft["reply"])
        self.assertTrue(draft["warnings"])
        data = normalize(tomllib.loads(draft["toml_preview"]))
        self.assertEqual([data[k + "_mm"] for k in ("width", "depth", "height")], [609.6, 304.8, 762])
        self.assertEqual(data["case"]["single_hinge"], "right")
        self.assertEqual((data["case"]["shelves"], data["case"]["doors"]), (2, 1))
        self.assertEqual((data["thickness_mm"], data["case"]["back_mm"]), (19.05, 6.35))
        self.assertTrue(all(r["specified"] for r in draft["readings"]))
        self.assertFalse(list(self.session.projects.iterdir()))

    def test_prompt_assumptions_and_hardware_extents(self):
        self.session.dispatch({"op": "settings", "action": "set", "patch": {
            "wood.default_stock_preset": "us-ply-23-32", "units.display_units": "in"}})
        request = "24 × 12 × 30 in wall cabinet, one right-hinged door and two adjustable shelves"
        draft = self.prompt(request)
        specified = [r["label"] for r in draft["readings"] if r["specified"]]
        self.assertEqual(specified, ["Overall width", "Overall depth", "Overall height"])
        self.assertEqual([r["display"] for r in draft["readings"] if not r["specified"]],
                         ['23/32" (18.25625 mm)', '7/32" (5.55625 mm)'])
        meshes = draft["preview_meshes"]
        hinges = [m for m in meshes if "-hinge-" in m["id"]]
        self.assertEqual(len(hinges), 2)
        swing = meshes[0]["draftStudy"]["scenarios"][0]
        for hinge in hinges:
            self.assertIn(hinge["id"], swing["members"])
            self.assertAlmostEqual(min(p[1] for p in hinge["points"]), draft["spec"]["thickness_mm"] - 12, places=3)
        self.assertFalse(any(r["specified"] for r in self.prompt(request.replace(" in ", " "))["readings"]))
        self.assertFalse(list(self.session.projects.iterdir()))

    def test_preview_bounds_are_checked_before_accepting_a_draft(self):
        with patch.object(designer, "preview_spec", return_value={"metrics": {"size_mm": [1, 2, 3]}}):
            with self.assertRaisesRegex(ValueError, "preview bounds"):
                self.prompt(CABINET)
        self.assertFalse(list(self.session.projects.iterdir()))

    def test_fractional_stock_meets_without_overlap_in_both_output_units(self):
        self.session.dispatch({"op": "settings", "action": "set", "patch": {
            "wood.default_stock_preset": "us-ply-23-32"}})
        request = 'A rack for six 27 gallon totes no more than 48" wide'
        draft = self.prompt(request)
        self.assertEqual(draft["preview_metrics"]["tote_count"], 6)
        for units in ("in", "mm"):
            with self.subTest(units=units):
                name = "fractional-" + units
                saved = self.session.dispatch(dict(op="designer", action="promote", spec=draft["spec"],
                                                   create_only=True, name=name, units=units))
                self.assertTrue(saved["fff"]["overall_ok"])
                folder = self.session.projects / name
                _rev, report = wood.validate(folder)
                self.assertEqual(report["checks"]["clashes"], 0)
                job = wood.parse(tomllib.loads((folder / "design.toml").read_text(encoding="utf-8")))
                self.assertEqual(len(job.keepouts), 6)
                parts = {p.id: p for p in job.pieces}
                divider = parts["divider-01"]
                self.assertAlmostEqual(divider.size[0], 23 / 32 * 25.4)
                self.assertAlmostEqual(divider.origin[2] + divider.size[2], parts["case-cap"].origin[2])

    def test_keep_trial_overlaps_out_of_the_preview(self):
        from workshop.app.routes_designer import _check_draft_stock

        spec = designer.interpret_prompt("3×2 shelves for 27 gallon totes")["spec"]
        job = wood.parse(tomllib.loads(designer.compile_for_wood("grid", spec)))
        size = [max(p.origin[i] + p.size[i] for p in job.pieces) for i in range(3)]
        _check_draft_stock(job, size)
        job.pieces.append(job.pieces[0])
        with self.assertRaisesRegex(ValueError, "overlaps"):
            _check_draft_stock(job, size)

    def test_rolling_lower_shelf_and_finished_height(self):
        draft = self.prompt("Table 60 inches long and 28 inches wide with a single lower shelf, "
                            "36 inches finished height including four locking casters.")
        data = tomllib.loads(draft["toml_preview"])
        job = wood.parse(data)
        self.assertEqual(job.casters["count"], 4)
        self.assertAlmostEqual(draft["spec"]["height_mm"] + job.casters["mounted_height_mm"], 914.4, places=4)
        self.assertIn("Height with casters", [r["label"] for r in draft["readings"] if r["specified"]])
        shelves = [p for p in job.pieces if p.role == "shelf"]
        self.assertEqual(len(shelves), 1)
        supports = [p for p in job.pieces if p.role == "support"]
        self.assertEqual(len(supports), 2)
        for support in supports:
            self.assertAlmostEqual(support.origin[2] + support.size[2], shelves[0].origin[2])
        self.assertFalse(any(p.role in ("back", "side", "door") for p in job.pieces))
        self.assertFalse(any(op.kind == "pin-hole" for op in job.operations))

    def test_mixed_lower_shelf_instructions_follow_the_right_parts(self):
        from workshop.wood import instructions

        draft = self.prompt("72 × 30 × 36 in workbench with a lower shelf on the left and two doors on the right")
        data = normalize(tomllib.loads(draft["toml_preview"]))
        job = wood.parse(data)
        plates = {p.title: p for p in instructions._groups(job, data)}
        for title, action in (("Bay 02 panels", "Fit caps"), ("Bay 02 doors", "Fit hinge cups"),
                              ("Bay 01 lower shelf", "Fit the lower shelf"), ("Replaceable top", "Check the rail")):
            self.assertIn(action, job.steps[plates[title].step - 1])
        supports = plates["Bay 01 lower shelf"].context
        self.assertEqual({p.id for p in supports}, {"bay-01-support-front", "bay-01-support-rear"})

    def test_open_desk_is_not_a_cabinet(self):
        self.session.dispatch({"op": "settings", "action": "set", "patch": {"wood.default_stock_preset": "us-ply-nominal"}})
        with self.fake_turn(json.dumps({"spec_patch": {
            "family": "desk", "frame_bays": ["shelves"], "thickness_mm": 16.0}})):
            draft = self.prompt(DESK, engine="codex")
        self.assertEqual(draft["spec"]["thickness_mm"], 19.05)
        job = wood.parse(tomllib.loads(draft["toml_preview"]))
        self.assertFalse(any(p.id.startswith("bay-") for p in job.pieces))
        self.assertEqual(len([p for p in job.pieces if p.role == "leg"]), 4)
        self.assertEqual(len([p for p in job.pieces if p.id.startswith("top-")]), 1)

    def test_storage_cabinets_preserved_without_an_explicit_door_count(self):
        with self.fake_turn(json.dumps({"spec_patch": {"family": "workbench", "frame_bays": ["open"]}})):
            draft = self.prompt("A 72 inch workbench with two storage cabinets and an open center", engine="codex")
        self.assertEqual(draft["spec"]["frame_bays"], ["doors", "open", "doors"])
        self.assertTrue(any("Assumed two hinged doors" in w for w in draft["warnings"]))
        job = wood.parse(tomllib.loads(draft["toml_preview"]))
        self.assertEqual([p.id for p in job.pieces if p.role == "door"], [
            "bay-01-door-left", "bay-01-door-right", "bay-03-door-left", "bay-03-door-right",
        ])
        self.assertFalse(any(p.id.startswith("bay-02-") for p in job.pieces))

    def test_unusable_reply_never_creates_a_preview(self):
        for reply in ("no geometry", "{}", '{"reply":"How wide?", "spec_patch":{}}',
                      '{"spec_patch":{"title":"New cabinet"}}', '{"spec_patch":{"cols":99}}',
                      '{"spec_patch":{"domain":"wood","material":"birch-ply","units":"in"}}',
                      '{"spec_patch":{"domain":"part","part":"unsupported"}}',
                      '{"spec_patch":{"family":"desk", "unsupported_feature":true}}'):
            with self.subTest(reply=reply), self.fake_turn(reply):
                result = self.prompt("Design some storage", engine="codex")
                self.assertTrue(result["no_design"])
                self.assertNotIn("concept", result)
                self.assertNotIn("preview_meshes", result)
        self.assertFalse(list(self.session.projects.iterdir()))

    def test_first_edit_has_no_placeholder(self):
        missing = self.prompt("Paint it blue")
        self.assertTrue(missing["no_design"])
        self.assertNotIn("preview_meshes", missing)
        self.assertNotIn("concept", missing)
        self.assertFalse(list(self.session.projects.iterdir()))
        draft = self.prompt(DESK)
        painted = self.prompt("Paint it blue", spec=draft["spec"])
        self.assertEqual(painted["spec"]["appearance"]["frame_color"], "blue")
        self.assertEqual(painted["spec"]["frame_bays"], ["open"])

    def test_missing_or_invalid_cuts_cannot_silently_disappear(self):
        msg = "A 100 x 65 x 40 mm electronics enclosure with two mounting holes"
        body = {"domain": "custom", "shape_kind": "tray", "wall_mm": 2, "floor_mm": 3}
        for request, holes in (
            (msg, []),
            (msg, [[10, 10, 3], [10, 11, 3]]),
            (msg.replace("two mounting holes", "a USB port"), []),
            (msg.replace("two mounting holes", "a separate lid"), []),
            (msg.replace("two mounting holes", "no mounting holes"), [[10, 10, 3]]),
        ):
            proposal = {**body, "holes_mm": holes}
            with self.subTest(request=request, holes=holes), self.fake_turn(json.dumps({"spec_patch": proposal})):
                draft = self.prompt(request, engine="codex")
                self.assertTrue(draft["no_design"])
                self.assertNotIn("preview_meshes", draft)
        proposal = {**body, "holes_mm": [[10, 10, 3], [90, 10, 3]]}
        with self.fake_turn(json.dumps({"spec_patch": proposal})):
            draft = self.prompt(msg, engine="codex")
        self.assertEqual(draft["spec"]["holes_mm"], proposal["holes_mm"])
        self.assertEqual(len(tomllib.loads(draft["toml_preview"])["features"]), 3)
        self.assertFalse(list(self.session.projects.iterdir()))

    def test_preview_to_saved_mixed_workbench(self):
        draft = self.prompt(WORKBENCH)
        spec = draft["spec"]
        self.assertEqual(spec["frame_bays"], ["drawers", "open", "doors"])
        self.assertEqual(designer.suggest_project_name(spec, self.session.projects), "workbench-3-bays")
        study = draft["preview_meshes"][0]["draftStudy"]
        pieces = study["pieces"]
        self.assertFalse(any(key.startswith("bay-02-") for key in pieces))
        self.assertIn("bay-01-drawer-02-face", pieces)
        self.assertIn("bay-03-door-left", pieces)
        self.assertIn("bay-03-door-right", pieces)
        self.assertIn("bay-03-shelf-01", pieces)
        self.assertFalse(list(self.session.projects.iterdir()))
        saved = self.session.dispatch(dict(op="designer", action="promote", name="test-workbench",
                                           create_only=True, spec=spec))["project"]
        folder = self.session.projects / saved["name"]
        _rev, report = wood.validate(folder)
        self.assertEqual(report["checks"]["clashes"], 0)
        self.assertEqual(designer.spec_from_project(folder), spec)
        job = wood.parse(tomllib.loads((folder / "design.toml").read_text(encoding="utf-8")))
        self.assertEqual(job.pieces, wood.parse(tomllib.loads(draft["toml_preview"])).pieces)
        self.assertCountEqual(pieces, [p.id for p in job.pieces])
        for index, value in enumerate((72, 30, 36)):
            self.assertAlmostEqual(max(p.origin[index] + p.size[index] for p in job.pieces), value * 25.4, places=4)
