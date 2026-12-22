"""Tests for viewable HTML assembly instructions, backward-compatible manifests, and cad view packet."""

import json
import re
import threading
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from workshop import core, cutting, packet, packet_params, wood
from workshop.buildings import viewer
from workshop.review import records
from workshop.wood import instructions_html, params as wood_params, sheet
from workshop.wood.types import Hardware, Job, Piece


class WoodHtmlAndPacketTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="wood packet ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_clip_callouts_count_fittings_without_prescribing_generic_bores(self):
        rail = Piece("rail", (0, 0, 0), (600, 18, 90), "oak", role="apron")
        top = Piece("top", (0, 0, 90), (600, 400, 18), "oak", role="top")
        fittings = [
            Hardware("clip", "figure-8-clip", "rail", (90, 9, 90), 2),
            Hardware("s1", "clip-screw", "rail", (90, 9, 90), 0.2),
            Hardware("s2", "clip-screw", "top", (90, 24, 90), 0.2),
        ]
        job = Job(pieces=[rail, top], operations=[], hardware=fittings, steps=[])
        rail_notes = instructions_html._joinery_callout(
            job, SimpleNamespace(pieces=[rail]), [], fittings[:2]
        )
        self.assertEqual(rail_notes.count('data-mm-vec="90,9"'), 1)
        self.assertNotIn("19.05 mm", rail_notes)
        top_notes = instructions_html._joinery_callout(
            job, SimpleNamespace(pieces=[top]), [], fittings[2:]
        )
        self.assertNotIn("Tabletop/shelf clips", top_notes)
        self.assertIn("2 × clip-screw", list(instructions_html._fitting_labels(fittings)))

    def test_html_assembly_guide_deterministic_and_verified(self):
        out_html = self.root / "assembly.html"
        dup_html = self.root / "assembly-dup.html"
        for family in ("bench", "dowel", "workbench"):
            with self.subTest(family=family):
                data = tomllib.loads(wood.starter("html-" + family, family))
                job = wood.parse(data)
                instructions_html.write(out_html, job, data)
                instructions_html.write(dup_html, job, data)
                self.assertEqual(out_html.read_bytes(), dup_html.read_bytes())
                checks = instructions_html.verify(out_html, job, data)
                self.assertGreaterEqual(checks["assembly_html_plates"], 2)
                raw_html = out_html.read_text(encoding="utf8")
                self.assertIn("id='unit-toggle'", raw_html)
                self.assertIn('data-mm-vec="', raw_html)
                self.assertIn("table-wrap", raw_html)
                tampered = self.root / "tampered.html"
                tampered.write_text(
                    out_html.read_text(encoding="utf8").replace(
                        f'data-part="{job.pieces[0].id}"', 'data-part="missing"'
                    ),
                    encoding="utf8",
                )
                with self.assertRaisesRegex(ValueError, "Missing part"):
                    instructions_html.verify(tampered, job, data)

    def test_records_read_accepts_legacy_revision_without_optional_assembly_html(self):
        project = core.new_project("wood", "legacy-stand", base=self.root, family="bench")
        dest, report = wood.build(project)
        (dest / "assembly.html").unlink()
        report["sha256"].pop("assembly.html")
        (dest / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        rec = records.read(project)
        self.assertNotIn("assembly.html", rec.report["sha256"])
        self.assertIn("assembly.pdf", rec.report["sha256"])
        self.assertIn("panels.csv", rec.files)

    def test_packet_write_and_loopback_server_with_xss_escaping(self):
        project = core.new_project("wood", "packet-bench", base=self.root, family="bench")
        (project / "brief.md").write_text(
            "# Shop Stand\n\n- Check height\n\n<script>alert('xss')</script>\n",
            encoding="utf8",
        )
        dest, report = wood.build(project)
        self.assertTrue((dest / "assembly.html").is_file())
        self.assertGreaterEqual(report["checks"]["assembly_html_plates"], 2)
        self.assertEqual(wood.validate(project), (dest, report))
        cutting.build(project)

        packet_dir, summary = packet.write_packet(project)
        self.assertTrue((packet_dir / "index.html").is_file())
        self.assertIn("assembly.html", summary["files"])
        self.assertIn("cutting.html", summary["files"])

        bundle = packet.collect(project)
        with packet.Server(bundle, port=0) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            base = f"http://{srv.host}"
            try:
                with urllib.request.urlopen(base + "/") as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf8")
                self.assertIn("Assembly Guide", html)
                self.assertIn("3D Model", html)
                self.assertIn("Cut Plan &amp; Shopping", html)
                self.assertIn('id="unit-toggle"', html)
                self.assertIn('aria-pressed="true"', html)
                self.assertIn('data-mm-size="', html)
                self.assertIn('data-col-mm="width_mm"', html)
                self.assertIn('data-mm-val="', html)
                self.assertIn("&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;", html)
                self.assertNotIn("<script>alert('xss')</script>", html)
                self.assertNotIn(str(self.root), html)
                self.assertIn('<div class="box-body svg-wrap"><svg ', html)
                self.assertIn('data-unit-label="1"', html)
                self.assertIn('data-mm-size="', html)
                self.assertIn('data-mm-val="', html)
                self.assertIn('iframe[src="model.html"]', html)
                self.assertIn("[data-unit-label]", html)
                self.assertIn("ASSEMBLY REVIEW    /    IN", html)

                with urllib.request.urlopen(base + "/api/revision") as resp:
                    self.assertEqual(resp.status, 200)
                    rev_info = json.loads(resp.read().decode("utf8"))
                self.assertEqual(rev_info["project"], "packet-bench")
                self.assertEqual(rev_info["revision"], dest.name)
                self.assertTrue(rev_info["cutting"].startswith("cutting-"))

                for rel in ("assembly.html", "model.html", "cutting.html", "review.svg", "panels.csv"):
                    with urllib.request.urlopen(f"{base}/{rel}") as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertGreater(len(resp.read()), 0)

                for bad in ("/../design.toml", "/missing-file.txt"):
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(base + bad)
                    self.assertEqual(ctx.exception.code, 404)

                req = urllib.request.Request(base + "/", headers={"Host": "evil.example"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code, 404)
            finally:
                srv.shutdown()
                thread.join(timeout=5)

    def test_live_reloading_server_brief_and_new_revision(self):
        project = core.new_project("wood", "live-bench", base=self.root, family="bench")
        (project / "brief.md").write_text("# Initial Brief\n", encoding="utf8")
        dest1, _ = wood.build(project)

        with packet.Server(project, port=0) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            base = f"http://{srv.host}"
            try:
                with urllib.request.urlopen(base + "/api/revision") as resp:
                    rev1 = json.loads(resp.read().decode("utf8"))
                self.assertEqual(rev1["project"], "live-bench")
                self.assertEqual(rev1["revision"], dest1.name)
                self.assertIsNone(rev1["cutting"])

                with urllib.request.urlopen(base + "/") as resp:
                    html1 = resp.read().decode("utf8")
                self.assertIn("Initial Brief", html1)

                (project / "brief.md").write_text(
                    "# Updated Brief\n\nNew measurement verified.\n", encoding="utf8"
                )
                with urllib.request.urlopen(base + "/") as resp:
                    html2 = resp.read().decode("utf8")
                self.assertIn("Updated Brief", html2)
                self.assertIn("New measurement verified.", html2)

                dest2, _ = wood.build(project)
                self.assertNotEqual(dest1.name, dest2.name)
                with urllib.request.urlopen(base + "/api/revision") as resp:
                    rev2 = json.loads(resp.read().decode("utf8"))
                self.assertEqual(rev2["revision"], dest2.name)

                with urllib.request.urlopen(base + "/") as resp:
                    html3 = resp.read().decode("utf8")
                self.assertIn(dest2.name, html3)
            finally:
                srv.shutdown()
                thread.join(timeout=5)

    def test_sheet_and_instructions_html_keepout_overlay(self):
        data = tomllib.loads(wood.starter("keepout-bench", "bench"))
        job = wood.parse(data)
        base_svg = sheet.sheet(job, data).decode("utf8")
        self.assertIn('data-unit-label="1"', base_svg)
        self.assertIn('data-mm-size="', base_svg)
        self.assertIn('data-mm-val="', base_svg)

        job_with_keepout = SimpleNamespace(
            pieces=job.pieces,
            operations=job.operations,
            hardware=job.hardware,
            steps=job.steps,
            wings=job.wings,
            casters=job.casters,
            keepouts=[
                SimpleNamespace(
                    id="saw-zone",
                    origin=(100.0, 50.0, data["height_mm"]),
                    size=(400.0, 350.0, 380.0),
                    label="Miter saw",
                    arsenal_ref=None,
                    mode="both",
                )
            ],
        )
        ko_svg = sheet.sheet(job_with_keepout, data).decode("utf8")
        self.assertIn(
            'fill="#d97706" fill-opacity="0.10" stroke="#b54708" stroke-width="1.3" stroke-dasharray="6,4"',
            ko_svg,
        )
        dim_vals = re.findall(r'class="dim"[^>]*data-mm-val="([^"]+)"', ko_svg)
        self.assertIn(f"{data['width_mm']:g}", dim_vals)
        self.assertIn(f"{data['depth_mm']:g}", dim_vals)
        self.assertIn(f"{data['height_mm']:g}", dim_vals)

        ko_html = instructions_html.render(job_with_keepout, data)
        self.assertIn('class="keepout-group"', ko_html)
        self.assertIn(
            'fill="#d97706" fill-opacity="0.10" stroke="#b54708" stroke-width="1.2" stroke-dasharray="6,4"',
            ko_html,
        )

    def test_viewer_html_keepout_blending_and_unit_sync(self):
        meshes = [
            {
                "id": "top",
                "points": [[0, 0, 0], [100, 0, 0], [100, 100, 0], [0, 100, 0]],
                "faces": [[0, 1, 2], [0, 2, 3]],
                "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
                "role": "gable",
                "detail": "top  /  top  ·  100 × 100 × 20 mm",
            },
            {
                "id": "saw-zone",
                "points": [[10, 10, 20], [90, 10, 20], [90, 90, 20], [10, 90, 20]],
                "faces": [[0, 1, 2], [0, 2, 3]],
                "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
                "role": "keepout",
                "detail": "saw-zone  /  keep-out (Miter saw)  ·  80 × 80 × 50 mm",
            },
        ]
        html = viewer.page(json.dumps([meshes]), "keepout-bench", "100 × 100 × 20 mm")
        self.assertIn('<button id="keepouts" aria-pressed="true" hidden>Keep-outs on</button>', html)
        self.assertIn("uniform float alpha;", html)
        self.assertIn("gl_FragColor=vec4(tint,alpha);", html)
        self.assertIn("ghostFaces", html)
        self.assertIn("ghostLines", html)
        self.assertIn("gl.enable(gl.BLEND)", html)
        self.assertIn("gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA)", html)
        self.assertIn("gl.depthMask(false)", html)
        self.assertIn('e.data.type==="cad-units"', html)
        self.assertIn('localStorage.getItem("cad_workshop_units")', html)
        self.assertIn("renderUnitAwareText", html)


class PacketParamsAndShopPacketTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="packet params ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _make_parametric_bench(self, name="param-bench", *, with_cutting=False):
        project = self.root / name
        project.mkdir()
        (project / "brief.md").write_text("# Parametric Bench\n\n- Check clearances\n", encoding="utf8")
        (project / "design.toml").write_text(
            "\n".join(
                [
                    f'name = "{name}"',
                    'kind = "wood"',
                    'family = "workbench"',
                    'units = "in"',
                    'currency = "USD"',
                    'material = "birch-ply"',
                    'width_in = "=w"',
                    "depth_in = 24",
                    'height_in = "=h"',
                    "thickness_in = 0.75",
                    "",
                    "[params] # keep section comment",
                    "w = 36 # bench width in inches",
                    'half_w = "=w / 2"',
                    "h = 30",
                    "",
                    "[frame]",
                    'material = "spf"',
                    "thickness_in = 1.5",
                    "width_in = 3.5",
                    "inset_in = 1.5",
                    'bays = ["shelves"]',
                    "top_sections = 1",
                    "lower_rail_z_in = 4",
                    "",
                    "[case]",
                    "shelves = 1",
                ]
            )
            + "\n",
            encoding="utf8",
        )
        wood.build(project)
        if with_cutting:
            cutting.build(project)
        return project

    def test_parse_num_or_fraction(self):
        self.assertAlmostEqual(packet_params.parse_num_or_fraction("13-3/16"), 13.1875)
        self.assertAlmostEqual(packet_params.parse_num_or_fraction("23/32"), 23 / 32)
        self.assertAlmostEqual(packet_params.parse_num_or_fraction("13 3/16"), 13.1875)
        self.assertAlmostEqual(packet_params.parse_num_or_fraction("13.25"), 13.25)
        self.assertAlmostEqual(packet_params.parse_num_or_fraction("336.5"), 336.5)
        self.assertEqual(packet_params.parse_num_or_fraction(12), 12.0)
        self.assertEqual(packet_params.parse_num_or_fraction(0, allow_zero=True), 0.0)
        self.assertEqual(packet_params.parse_num_or_fraction("0", allow_zero=True), 0.0)

        for bad in (
            True,
            False,
            None,
            "",
            "   ",
            "NaN",
            float("inf"),
            0,
            "0",
            -4,
            "-1/2",
            "1/0",
            "13-1/0",
            "13abc",
            "1_0",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    packet_params.parse_num_or_fraction(bad)

    def test_read_and_update_design_params_preserves_comments_and_rolls_back(self):
        part_proj = core.new_project("part", "spacer-part", base=self.root)
        non_wood = packet_params.read_editable_params(part_proj)
        self.assertEqual(
            non_wood,
            {"editable": False, "reason": "Live editing is supported for wood projects only."},
        )

        project = self._make_parametric_bench("surgical-bench")
        meta = packet_params.read_editable_params(project)
        self.assertTrue(meta["editable"])
        self.assertEqual(meta["units"], "in")
        self.assertEqual([p["key"] for p in meta["base_params"]], ["w", "h"])
        self.assertEqual(len(meta["derived_params"]), 1)
        self.assertEqual(meta["derived_params"][0]["key"], "half_w")
        self.assertEqual(meta["derived_params"][0]["value"], 18.0)

        res = packet_params.update_design_params(project, {"w": "40-3/8"})
        self.assertAlmostEqual(res["updated"]["w"], 40.375)
        updated_toml = (project / "design.toml").read_text(encoding="utf8")
        self.assertIn("w = 40.375 # bench width in inches", updated_toml)
        self.assertIn("[params] # keep section comment", updated_toml)
        self.assertIn('half_w = "=w / 2"', updated_toml)

        # Validation failure (too narrow for frame bays, unknown key, formula key) must not touch disk.
        before = updated_toml
        for bad_updates in ({"w": "2"}, {"unknown": "10"}, {"half_w": "10"}, {"w": "bad"}):
            with self.assertRaises(ValueError):
                packet_params.update_design_params(project, bad_updates)
            self.assertEqual((project / "design.toml").read_text(encoding="utf8"), before)

        presets = getattr(wood_params, "STOCK_PRESETS", {})
        if presets:
            first_preset = next(iter(presets))
            packet_params.update_design_params(project, {}, stock_preset=first_preset)
            self.assertIn(f'stock_preset = "{first_preset}"', (project / "design.toml").read_text(encoding="utf8"))
            packet_params.update_design_params(project, {}, stock_preset="")
            self.assertNotIn("stock_preset =", (project / "design.toml").read_text(encoding="utf8"))

    def test_post_rebuild_csrf_origin_validation_and_shop_packet(self):
        project = self._make_parametric_bench("rebuild-bench", with_cutting=True)
        packet_dir, summary = packet.write_packet(project)
        self.assertTrue((packet_dir / "shop-packet.html").is_file())
        self.assertIn("shop-packet.html", summary["files"])
        static_index = (packet_dir / "index.html").read_text(encoding="utf8")
        self.assertNotIn('id="measurements-drawer"', static_index)
        self.assertNotIn('id="measurements-btn"', static_index)
        self.assertNotIn("data-csrf=", static_index)
        self.assertIn('href="shop-packet.html"', static_index)
        self.assertIn("cad_shop_checks_", static_index)
        self.assertIn("chk-counter", static_index)

        # Static server rejects POST /api/rebuild and reports editable=False on /api/params.
        static_bundle = packet.collect(project)
        with packet.Server(static_bundle, port=0) as static_srv:
            t_static = threading.Thread(target=static_srv.serve_forever, daemon=True)
            t_static.start()
            s_base = f"http://{static_srv.host}"
            try:
                with urllib.request.urlopen(s_base + "/api/params") as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf8")), {"editable": False})
                req = urllib.request.Request(
                    s_base + "/api/rebuild",
                    data=b"{}",
                    method="POST",
                    headers={
                        "Origin": s_base,
                        "X-CAD-Token": static_srv.csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code, 403)
            finally:
                static_srv.shutdown()
                t_static.join(timeout=5)

        # Live server supports /api/params, CSRF/Origin checks, /api/rebuild, and /shop-packet.html.
        with packet.Server(project, port=0) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            base = f"http://{srv.host}"
            try:
                with urllib.request.urlopen(base + "/api/params") as resp:
                    p_info = json.loads(resp.read().decode("utf8"))
                self.assertTrue(p_info["editable"])
                self.assertEqual(p_info["units"], "in")

                with urllib.request.urlopen(base + "/") as resp:
                    live_html = resp.read().decode("utf8")
                self.assertIn('id="measurements-btn"', live_html)
                self.assertIn('id="measurements-drawer"', live_html)
                self.assertIn(f'data-csrf="{srv.csrf_token}"', live_html)
                self.assertIn('href="shop-packet.html"', live_html)

                with urllib.request.urlopen(base + "/shop-packet.html") as resp:
                    self.assertEqual(resp.status, 200)
                    shop_html = resp.read().decode("utf8")
                self.assertIn("Full Shop Packet", shop_html)
                self.assertIn('id="unit-toggle"', shop_html)
                self.assertIn('id="print-packet-btn"', shop_html)
                self.assertIn('id="shop-cutting"', shop_html)
                self.assertIn('class="plate"', shop_html)
                self.assertIn("print-break", shop_html)
                self.assertIn("cad_shop_checks_", shop_html)
                self.assertIn("cad_asm_checks_", shop_html)

                # Reject bad Host, bad Origin, missing/bad CSRF token, oversized payload.
                bad_cases = [
                    {"Host": "evil.example", "Origin": base, "X-CAD-Token": srv.csrf_token},
                    {"Origin": "http://evil.example", "X-CAD-Token": srv.csrf_token},
                    {"Origin": base, "X-CAD-Token": "wrong-token"},
                    {"Origin": base},
                ]
                for hdrs in bad_cases:
                    req = urllib.request.Request(
                        base + "/api/rebuild",
                        data=b'{"updates":{"w":"40"}}',
                        method="POST",
                        headers={"Content-Type": "application/json", **hdrs},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req)
                    self.assertEqual(ctx.exception.code, 403)

                oversized = b'{"updates":{"w":"40"},"pad":"' + b"x" * 66000 + b'"}'
                req_big = urllib.request.Request(
                    base + "/api/rebuild",
                    data=oversized,
                    method="POST",
                    headers={
                        "Origin": base,
                        "X-CAD-Token": srv.csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_big)
                self.assertEqual(ctx.exception.code, 403)

                # Invalid rebuild payload returns 400 and preserves design.toml.
                before_toml = (project / "design.toml").read_text(encoding="utf8")
                req_bad = urllib.request.Request(
                    base + "/api/rebuild",
                    data=b'{"updates":{"w":"1"}}',
                    method="POST",
                    headers={
                        "Origin": base,
                        "X-CAD-Token": srv.csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_bad)
                self.assertEqual(ctx.exception.code, 400)
                err_body = json.loads(ctx.exception.read().decode("utf8"))
                self.assertFalse(err_body["ok"])
                self.assertEqual((project / "design.toml").read_text(encoding="utf8"), before_toml)

                # Valid POST /api/rebuild updates design.toml, builds wood & cutting, and updates server state.
                req_ok = urllib.request.Request(
                    base + "/api/rebuild",
                    data=b'{"updates":{"w":"40-1/2"}}',
                    method="POST",
                    headers={
                        "Origin": base,
                        "X-CAD-Token": srv.csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                with urllib.request.urlopen(req_ok) as resp:
                    self.assertEqual(resp.status, 200)
                    ok_body = json.loads(resp.read().decode("utf8"))
                self.assertTrue(ok_body["ok"])
                self.assertTrue(ok_body["revision"].startswith("wood-"))
                self.assertIsNotNone(ok_body["cutting"])
                self.assertIn("w = 40.5", (project / "design.toml").read_text(encoding="utf8"))

                with urllib.request.urlopen(base + "/api/revision") as resp:
                    rev_after = json.loads(resp.read().decode("utf8"))
                self.assertEqual(rev_after["revision"], ok_body["revision"])
                self.assertEqual(rev_after["cutting"], ok_body["cutting"])
            finally:
                srv.shutdown()
                thread.join(timeout=5)

    def test_instructions_html_checklists_and_fasteners_joinery_callouts(self):
        data = tomllib.loads(wood.starter("callout-bench", "workbench"))
        data["casters"] = {
            "count": 4,
            "mounted_height_mm": 100,
            "plate_mm": [64, 89],
            "load_rating_kg": 150,
            "block_material": "birch-ply",
            "block_thickness_mm": 38,
        }
        data["extra_boards"] = [
            {
                "id": "riser-post-left",
                "material": "spf",
                "origin_mm": [38, 38, data["height_mm"]],
                "size_mm": [88.9, 38.1, 300],
                "role": "riser-post",
            }
        ]
        data["wings"] = [
            {
                "id": "left-wing",
                "material": "birch-ply",
                "size_mm": [300, 400, 18],
                "hinge_edge": "x+",
                "hinge_origin_mm": [0, 100, data["height_mm"]],
                "bracket_positions_mm": [80, 320],
                "bracket_arm_height_mm": 140,
            }
        ]
        job = wood.parse(data)
        out_html = self.root / "assembly.html"
        instructions_html.write(out_html, job, data)
        checks = instructions_html.verify(out_html, job, data)
        self.assertGreaterEqual(checks["assembly_html_plates"], 3)

        html = out_html.read_text(encoding="utf8")
        # Interactive checklists + localStorage key + print hiding
        self.assertIn("cad_asm_checks_", html)
        self.assertIn('id="steps-progress"', html)
        self.assertIn('class="step-chk"', html)
        self.assertIn('class="part-chk"', html)
        self.assertIn("plate-progress", html)
        self.assertIn(".step-chk,.part-chk,.progress-pill{display:none}", html)

        # Concrete Fasteners & Joinery callout boxes
        self.assertIn("Fasteners &amp; Joinery", html)
        self.assertIn("<strong>Drilling:</strong>", html)
        self.assertIn('5/16" × 3" lag/carriage bolts', html)
        self.assertIn("<strong>Caster mounting:</strong>", html)
        self.assertIn("<strong>Wing left-wing:</strong>", html)
        self.assertIn('data-mm-val="80"', html)
        self.assertIn('data-mm-val="320"', html)
        self.assertIn('data-mm-val="140"', html)
        self.assertIn("toggle latches", html)
        self.assertIn("<strong>Slides &amp; hinges:</strong>", html)

    def test_missing_cutting_html_returns_friendly_404(self):
        from workshop import packet

        bundle = {
            "project": "demo-rack",
            "revision": "wood-1",
            "allowed_files": {},
        }
        sent = []

        class Dummy:
            path = "/cutting.html"
            headers = {"Host": "127.0.0.1:8771"}
            server = type("S", (), {"bundle": bundle, "folder": None, "revision": None, "host": "127.0.0.1:8771"})()

            def _bundle(self):
                return bundle

            def _send(self, status, body, ctype="text/plain"):
                sent.append((status, body, ctype))

        packet._Handler._serve_checked(Dummy(), "/cutting.html", bundle)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], 404)
        self.assertIn("text/html", sent[0][2])
        self.assertIn("cad cut demo-rack", sent[0][1])

    def test_shop_packet_print_polish_explicit_order_and_joinery_accuracy(self):
        project = self.root / "nightstand-pkt"
        project.mkdir()
        (project / "src").mkdir()
        (project / "brief.md").write_text(
            "# Nightstand\n\nFlush with the *inner* face of the **legs**.\n",
            encoding="utf8",
        )
        (project / "design.toml").write_text(
            """
name = "nightstand-pkt"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 20.0
depth_in = 14.5
height_in = 24.0
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "leg-fl"
material = "pine"
origin_in = [1.0, 1.0, 0.0]
size_in = [0.75, 1.5, 23.25]
role = "leg"

[[extra_boards]]
id = "apron-front"
material = "pine"
origin_in = [1.75, 1.0, 4.0]
size_in = [16.5, 0.75, 1.5]
role = "apron"

[[extra_boards]]
id = "top-a"
material = "pine"
origin_in = [0.0, 0.0, 23.25]
size_in = [20.0, 7.25, 0.75]
role = "top"

[[extra_boards]]
id = "drawer-01-front"
material = "pine"
origin_in = [2.0, 1.0, 17.0]
size_in = [16.0, 0.75, 5.5]
role = "drawer-front"

[[extra_panels]]
id = "drawer-01-bottom"
material = "hardboard"
origin_in = [2.25, 2.0, 17.25]
size_in = [15.5, 11.0, 0.25]
grain = "none"
role = "drawer-box"

[[pocket_holes]]
id = "ph-apron-l"
piece = "apron-front"
face = "y+"
edge = "x-"
setback_in = 1.0
offsets_in = [0.4, 1.1]

[[extra_hardware]]
id = "pull-01"
kind = "handle"
piece = "drawer-01-front"
at_in = [10.0, 1.0, 19.75]
""".strip()
            + "\n",
            encoding="utf8",
        )
        (project / "src/cutting.toml").write_text(
            """
kerf_in = 0.125
trim_in = 0.25
board_lengths_in = [48, 72, 96]
sheet_size_in = [96, 48]
sheet_sizes_in = [[96, 48], [48, 24], [24, 24]]
rotate = true
currency = "USD"
""".strip()
            + "\n",
            encoding="utf8",
        )
        wood.build(project)
        cutting.build(project)
        packet_dir, _ = packet.write_packet(project)
        shop_html = (packet_dir / "shop-packet.html").read_text(encoding="utf8")

        # Markdown italic rendered cleanly and no duplicate Shopping List table when What to buy is present.
        self.assertIn("<em>inner</em>", shop_html)
        self.assertIn("<h2>What to buy</h2>", shop_html)
        self.assertNotIn("<h2>Shopping List", shop_html)
        # Print layout stays 2-column and badges are high-contrast white-fill with dark text.
        self.assertIn("@media screen and (max-width:960px)", shop_html)
        self.assertIn('fill="#ffffff" stroke="#173645"', shop_html)
        # Logical build order: leg before apron before top before drawer-01 box before drawer-front.
        pos = [shop_html.index(f"<h2>{t}</h2>") for t in ("leg", "apron", "top", "drawer-01 box", "drawer-front")]
        self.assertEqual(pos, sorted(pos))
        # Accurate joinery callouts: no bogus 2x4 lag bolts on 1x pine legs or slides on handle-only drawer front.
        self.assertIn("<strong>Leg &amp; frame joints:</strong>", shop_html)
        self.assertNotIn("2×4 face/pocket screws", shop_html)
        self.assertIn("<strong>Drawer front &amp; pull:</strong>", shop_html)
        self.assertNotIn("<strong>Slides &amp; hinges:</strong>", shop_html)
        # Pocket holes are summarized once without redundant generic Drilling line.
        self.assertIn("<strong>Pocket holes:</strong>", shop_html)
        self.assertNotIn("<strong>Drilling:</strong>", shop_html)
        # Scoped review.svg styles prevent leaking dark text fill onto cut-map slot numbers.
        self.assertIn('class="review-sheet"', shop_html)
        self.assertIn(".review-sheet text{", shop_html)
        self.assertNotIn("<style>text{", shop_html)
        self.assertIn('style="fill:#ffffff"', shop_html)
        # Edge-profile count is surfaced in plate headers instead of misleading bare "0 operations".
        self.assertIsNotNone(re.search(r"<h2>top</h2>.*?edge profile", shop_html, re.DOTALL))
        # Embedded cutting SVG offcut tooltips and exact 1/32" inch fractions.
        self.assertIn("function fmtOffcutIn(", shop_html)
        self.assertIn("for (const denom of [16, 32])", shop_html)

    def test_solid_2x2_table_legs_do_not_get_2x4_lag_bolt_callout(self):
        project = self.root / "table-solid-legs"
        project.mkdir()
        (project / "design.toml").write_text(
            """name = "table-solid-legs"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 19.0
depth_in = 16.5
height_in = 24.25
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "leg-fl"
material = "pine"
origin_in = [1.0, 1.0, 0.0]
size_in = [1.5, 1.5, 23.5]
role = "leg"

[[extra_boards]]
id = "apron-front"
material = "pine"
origin_in = [2.5, 1.25, 4.0]
size_in = [14.0, 0.75, 1.5]
role = "apron"

[[extra_boards]]
id = "top-01"
material = "pine"
origin_in = [0.0, 0.0, 23.5]
size_in = [19.0, 16.5, 0.75]
role = "top"
""",
            encoding="utf8",
        )
        dest, _ = wood.build(project)
        asm_html = (dest / "assembly.html").read_text(encoding="utf8")
        self.assertIn("<strong>Leg &amp; frame joints:</strong>", asm_html)
        self.assertNotIn("2×4 face/pocket screws", asm_html)
        self.assertNotIn("lag/carriage bolts", asm_html)
