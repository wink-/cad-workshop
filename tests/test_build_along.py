"""Synthetic contract checks. No workstation project or provider needed."""
import base64
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from pypdf import PdfReader, PdfWriter, Transformation

from workshop import core, cutting, packet, wood
from workshop.wood import compact, templates
from workshop.wood.types import Job, Op, Piece


class GuideTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="guide tests ")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    @skipUnless(shutil.which("node"), "requires Node for stock layout math")
    def test_measure_from_original_datum_and_mark_only_placed_edges(self):
        url = (core.ROOT / "workshop/app/js/build-along.js").as_uri()
        script = """
import assert from "node:assert/strict";
const {stockLayout, markPosition} = await import(process.argv[1]);
const cut = {id:"rail", x_mm:"452.375", x_span_mm:"400", y_mm:"", y_span_mm:""};
const board = {x_mm:"1200", y_mm:"", trim:"0.0127", kerf:"0.003175",
  cuts:[{...cut,id:"first",x_mm:"6.35",x_span_mm:"442.85"},cut]};
const part = {id:"rail",stock:[400,88.9,19.05]};
const plan = stockLayout({board,cut},part);
assert.equal(plan.depth,88.9);
assert.equal(plan.thickness,19.05);
assert.deepEqual(plan.marks.map(m=>m.offset),[452.375,852.375]);
const end = plan.marks[1];
assert.deepEqual(markPosition(end,.22).tape,[426.1875,0]);
assert.equal(markPosition(end,.22).ready,false);
assert.deepEqual(markPosition(end,1).tip,[852.375,88.9]);
// Sheet placement already has its axes swapped. Y is measured from the top
// of the full sheet, even when another row of blanks sits above this one.
const panel = {id:"panel",stock:[600,320,12]};
const placed = {id:"panel",x_mm:"30",y_mm:"410",x_span_mm:"320",y_span_mm:"600",rotated_90:"yes"};
const sheet = {x_mm:"1220",y_mm:"2440",cuts:[placed]};
const result=stockLayout({board:sheet,cut:placed},panel);
assert.deepEqual(result.marks.map(m=>[m.axis,m.offset]),
    [["X",30],["X",350],["Y",410],["Y",1010]]);
const bottom=result.marks[3];
assert.deepEqual(markPosition(bottom,1),{tape:[0,1010],ready:true,
  from:[30,1010],tip:[350,1010],to:[350,1010]});
assert.deepEqual(markPosition(result.marks[0],1).tip,[30,1010]);
placed.x_mm="0";
const zero=stockLayout({board:sheet,cut:placed},panel).marks[0];
assert.equal(markPosition(zero,0).ready,true);
assert.deepEqual(markPosition(zero,.44).tip,[0,710]);
assert.equal(stockLayout(null,panel),null);
assert.equal(stockLayout({board,cut},panel),null);
for (const invalid of ["",null,"NaN",-1,2300]) {
  placed.y_mm=invalid;
  assert.equal(stockLayout({board:sheet,cut:placed},panel),null);
}
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    @skipUnless(shutil.which("node"), "requires Node for the operation locator")
    def test_operation_locations_are_in_assembly_coordinates_on_all_six_faces(self):
        url = (core.ROOT / "workshop/app/js/build-along.js").as_uri()
        script = """
import assert from "node:assert/strict";
const {operationLocation} = await import(process.argv[1]);
const piece = {origin:[-30,10,55], size:[120,75,18]};
for (const [face,camera,at] of [
  ["x-","left",[-30,23,62]], ["x+","right",[90,23,62]],
  ["y-","front",[-17,10,62]], ["y+","back",[-17,85,62]],
  ["z-","bottom",[-17,17,55]], ["z+","top",[-17,17,73]]
]) {
  assert.deepEqual(operationLocation(piece,{face,uv:[13,7],size:[6]}),{camera,at});
  assert.deepEqual(operationLocation(piece,{face,uv:[10,5],size:[6,4]}),{camera,at});
}
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    @skipUnless(shutil.which("node"), "requires Node for process geometry")
    def test_process_geometry_and_blocked_approaches(self):
        url = (core.ROOT / "workshop/app/js/shop-motion.js").as_uri()
        script = """
import assert from "node:assert/strict";
const {cutPasses, drillOps, drillTravel, approach} = await import(process.argv[1]);
const box = (x,y,z)=>({role:"rail", origin:[x,y,z],size:[10,10,10]});
const part = box(0,0,0);
assert.deepEqual(approach([box(0,0,-10),part],1), [0,0,3.8]);
const ends = [box(0,0,10),box(0,0,-10)];
assert.deepEqual(approach([...ends,part],2), [0,-3.8,0]);
const surround = [...ends,box(-10,0,0),box(10,0,0),box(0,-10,0),box(0,10,0)];
assert.equal(approach([...surround,part],6),null);
const bore = {face:"x+",kind:"pilot",depth:6,size:[3]};
const ops=drillOps({...part,ops:[bore,{...bore,kind:"pocket-hole"},
 { ...bore,size:[1,3] },{ ...bore,depth:11 }]});
assert.equal(ops.length,2);
assert.equal(drillTravel(ops[1],.5),null);
assert.deepEqual(drillTravel(ops[0],.7),{tip:6,bored:6});
assert.equal(drillTravel(ops[0],0).bored,0);
assert.ok(drillTravel(ops[0],1).tip<0);
assert.equal(drillTravel(ops[0],1).bored,6);
const strip={id:"B",axis:"Y",x:50,y:0,w:2,h:null};
const layout={board:{passes:[strip]},width:90,depth:20,target:{cut:{id:"B"}}};
assert.equal(cutPasses(layout)[0].h,20);
assert.equal(cutPasses(null).length,0);
strip.x=89;
assert.equal(cutPasses(layout).length,0);
const split={id:"S",axis:"X",x:20,y:13,w:70,h:2};
layout.sheet=true;
layout.board.passes=[split,{...strip,x:50,h:13}];
assert.deepEqual(cutPasses(layout),[{...strip,i:1,x:50,h:13}]);
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    @skipUnless(shutil.which("node"), "requires Node for workbench geometry")
    def test_bench_replays_real_splits_bore_history_and_rigid_parts(self):
        url = (core.ROOT / "workshop/app/js/shop-world.js").as_uri()
        script = """
import assert from "node:assert/strict";
const {stockRegion,faceStock,sawTravel,benchLayout}=await import(process.argv[1]);
const sheet={board:{usable:[3,4,90,70],passes:[
  {x:3,y:44,w:90,h:3,axis:"X"},{x:33,y:4,w:2,h:40,axis:"Y"},
  {x:35,y:34,w:58,h:1,axis:"X"}]}};
assert.deepEqual(stockRegion(sheet,{i:2}),{before:30,after:9,span:58,kerf:1,vertical:false});
sheet.board.passes[1].h=70;
assert.equal(stockRegion(sheet,{i:2}),null);
const board={depth:89,board:{usable:[6,0,400,null],passes:[
 {x:206,y:0,w:3,h:null,axis:"Y"},{x:405,y:0,w:1,h:null,axis:"Y"}]}};
const end=stockRegion(board,{i:1});
assert.deepEqual(end,{before:196,after:0,kerf:1,span:89,vertical:true});
for(const t of [0,.3,.5,.97,1]){
 const p=sawTravel(end,38,t);
 assert.ok(p.front>=0&&p.front<=89);
 if(p.separation>0)assert.ok(p.center-p.reach>=89-1e-7);
 assert.ok(p.z-p.radius < -38);
}
const op={face:"x-",kind:"pilot",uv:[12,25],size:[5],depth:11};
const part={size:[18,80,200],ops:[{...op,face:"x+"},{...op,kind:"pocket-hole"},
   {...op,uv:[30,40]},op,{...op,uv:[45,72]}]};
const face=faceStock(part,{op,i:3});
assert.deepEqual([face.x,face.y,face.w,face.h],[28,-75,80,200]);
assert.deepEqual(face.bores.map(b=>b.active),[false,true]);
const parts=[part,{size:[72,19,600]},{size:[15,12,12]},{size:[120,240,18]}];
const copy=structuredClone(parts);
const {slots,width,depth}=benchLayout(parts);
assert.deepEqual(parts,copy);
for(const [i,s] of slots.entries()){
 assert.ok(Math.abs(s.center.x)+s.w/2<=width/2+1e-6);
 assert.ok(Math.abs(s.center.y)+s.d/2<=depth/2+1e-6);
 const v=s.center.clone().fromArray(parts[i].size).applyQuaternion(s.rotation);
 assert.ok(v.toArray().every((x,j)=>Math.abs(Math.abs(x)-[s.w,s.d,s.h][j])<1e-6));
 for(const t of slots.slice(0,i))assert.ok(Math.abs(t.center.x-s.center.x)>=(s.w+t.w)/2 ||
    Math.abs(t.center.y-s.center.y)>=(s.d+t.d)/2);
}
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    def test_passes_reconcile_with_verified_kerf_and_ignore_unrecorded_cuts(self):
        project = core.new_project("wood", "mixed", base=self.home, family="workbench")
        wood.build(project)
        cutting.build(project, kerf_mm=2.75)
        guide = packet._build_guide(packet.collect(project))
        warm = packet._build_guide(packet.collect(project))
        self.assertEqual(guide["boards"], warm["boards"])
        self.assertEqual({b["unit"] for b in guide["boards"]}, {"m", "m2"})
        for board in guide["boards"]:
            self.assertEqual(len(board["usable"]), 4)
            pieces = {cut["id"]: cut for cut in board["cuts"]}
            loss = 0
            for strip in board.get("passes", []):
                cut = pieces[strip["id"]]
                axis = "x" if strip["axis"] == "Y" else "y"
                self.assertAlmostEqual(strip[axis], float(cut[axis + "_mm"]) + float(cut[axis + "_span_mm"]))
                self.assertLessEqual(strip["w" if axis == "x" else "h"], 2.75)
                if board["unit"] == "m":
                    self.assertIsNone(strip["h"])
                    loss += strip["w"] / 1000
                else:
                    loss += strip["w"] * strip["h"] / 1e6
            self.assertAlmostEqual(loss, float(board["kerf"]))
        cutting.build(project, kerf_mm=0)
        bare = packet._build_guide(packet.collect(project))
        self.assertFalse(any(b.get("passes") for b in bare["boards"]))

    def test_drawing_and_unit_changes_retain_mark_in_studio(self):
        from workshop.app import studio_capture as capture

        browser = capture.find_browser()
        if not browser:
            self.skipTest("No local Chrome or Edge browser installed")

        def setup(projects):
            project = core.new_project("wood", "sample", base=projects, family="workbench")
            wood.build(project)
            cutting.build(project)
            return project.name

        demo, profile = self.home / "demo", self.home / "browser"
        demo.mkdir()
        profile.mkdir()
        _, server, proc, client, name = capture._open_cdp_session(
            demo, profile, browser, setup_projects=setup
        )
        self.addCleanup(capture._close_cdp_session, server, proc, client)
        client.send("Page.navigate", {"url": f"http://{server.host}/?tab=packet&project={name}"})
        client.wait_for("""!!document.querySelector('#packetGuide [data-pose="mark"]:enabled')""")
        client.evaluate("""(() => {
          const g = s => document.querySelector('#packetGuide ' + s);
          g('[data-pose="mark"]').click();
          g('[data-mark-edge="1"]').click();
          g('[data-drawing]').click();
          window.originalGuide = g('[data-mark-view]');
          window.edgeText = g('[data-mark-status]').textContent;
          document.getElementById('packetUnitsBtn').click();
        })()""")
        client.wait_for("""document.querySelector('#packetGuide [data-mark-status]')?.textContent
            && document.querySelector('#packetGuide [data-mark-status]').textContent !== window.edgeText""")
        self.assertTrue(client.evaluate("""(() => {
          const g = s => document.querySelector('#packetGuide ' + s);
          if (g('[data-mark-view]') !== window.originalGuide || g('[data-pencil]')) return false;
          g('[data-drawing]').click();
          return !!g('[data-pencil]') && !!g('[data-mark-edge="1"][aria-pressed="true"]')
            && !g('[data-check]').checked;
        })()"""))
        self.assertTrue(client.evaluate("""(() => {
          const g = s => document.querySelector('#packetGuide ' + s);
          const tools = g('[data-tool-motion]');
          if (tools.checked) return false;
          g('[data-motion="cut"]').click();
          if (!Number(g('[data-kerf]').getAttribute('width')) || g('[data-saw]')) return false;
          g('[data-motion="drill"]').click();
          const pass = g('[data-pass]');
          if (pass.options.length < 2) return false;
          pass.value = "1";
          pass.dispatchEvent(new Event('change'));
          if (!Number(g('[data-bore]').getAttribute('height')) || g('[data-bit]') ||
              !g('[data-workbench]').hidden || !g('[data-motion-transport]').hidden ||
              !g('[data-diagram]').hidden || g('[data-process-view]').hidden ||
              performance.getEntriesByType("resource").some(r=>r.name.includes("shop-world.js"))) return false;
          tools.click();
          return g('[data-pass]').value === "1" && !!g('[data-bit]') && !g('[data-motion-transport]').hidden;
        })()"""))
        self.assertTrue(client.evaluate("""(() => {
          const g = s => document.querySelector('#packetGuide ' + s);
          const seek = value => {
            const range = g('[data-motion-time]');
            range.value = value;
            range.dispatchEvent(new Event('input'));
          };
          g('[data-motion="cut"]').click();
          seek(500);
          const half = Number(g('[data-kerf]').getAttribute('width'));
          seek(1000);
          if (!half || Number(g('[data-kerf]').getAttribute('width')) !== 2*half) return false;
          g('[data-motion="drill"]').click();
          seek(700);
          const bit = g('[data-bit]').getAttribute('transform');
          const depth = Number(g('[data-bore]').getAttribute('height'));
          seek(1000);
          if (!depth || Number(g('[data-bore]').getAttribute('height')) !== depth ||
              g('[data-bit]').getAttribute('transform') === bit) return false;
          g('[data-motion="fit"]').click();
          seek(1000);
          return g('[data-motion-status]').textContent === "In position"
            && !g('[data-check]').checked && g('[data-process-view]').hidden
            && !g("canvas").hidden && g('[data-stage="1"]').getAttribute('aria-pressed')==='true';
        })()"""))
        client.wait_for("""document.querySelector('#packetGuide [data-workbench] canvas')
            ?.dataset.scene === 'fit'""", timeout=30)
        self.assertTrue(client.evaluate("""(() => {
          const g = s => document.querySelector('#packetGuide ' + s);
          const canvas = g('[data-workbench] canvas');
          const select = name => {
            g('[data-motion='+name+']').click();
            const time = g('[data-motion-time]');
            time.value = 500;
            time.dispatchEvent(new Event("input"));
          };
          select("cut");
          if (canvas.dataset.tool !== 'saw' || !canvas.clientWidth) return false;
          const owner = canvas.dataset.owner;
          select("drill");
          if (canvas.dataset.tool !== 'drill' || canvas.dataset.owner !== owner) return false;
          g('[data-diagram]').click();
          if (!g('[data-workbench]').hidden || !g('[data-bit]')) return false;
          g('[data-diagram]').click();
          if (g('[data-motion-time]').value !== '500') return false;
          g('[data-tool-motion]').click();
          if (!g('[data-workbench]').hidden || g('[data-bit]') ||
              !Number(g('[data-bore]').getAttribute('height'))) return false;
          g('[data-bench]').click();
          return canvas === g('[data-workbench] canvas') && canvas.dataset.scene === 'bench'
            && !g('[data-check]').checked;
        })()"""))
        self.assertFalse(client.exceptions)

    def test_register_shared_faces_without_merging_mismatches(self):
        parts = [Piece(str(i), (i*200,0,0), (150,30,18), "birch") for i in range(5)]
        ops = [Op(f"b{i}",str(i),side,(x,15),(6,),depth,"bore")
               for i,(side,x,depth) in enumerate(
                   [("z+",20,8),("z-",130,8),("z-",20,8),("z+",20,7)])]
        guides = templates.layout(Job(parts,ops,[],[]), paper="letter")
        dest = self.home/"compact.pdf"
        result = compact.render(dest,"synthetic",guides,"letter")
        self.assertEqual(result["patterns"],3)
        self.assertEqual(len(result["faces"]),4)
        a,b,c,d = result["faces"]
        self.assertEqual(a["pattern"],b["pattern"])
        self.assertNotEqual(a["reverse_u"],b["reverse_u"])
        self.assertNotEqual(a["pattern"],c["pattern"])
        self.assertNotEqual(a["pattern"],d["pattern"])
        self.assertLess(result["pages"]-result["index_pages"],3)
        self.assertGreater(result["verified_segments"], 10)
        sheets,index=compact.plan(guides,"letter")
        writer=PdfWriter()
        for page in PdfReader(dest).pages:
            writer.add_page(page)
        writer.pages[-1].add_transformation(Transformation().scale(0.95))
        bad = self.home/"changed.pdf"
        writer.write(bad)
        with self.assertRaises(ValueError):
            compact.verify(bad,sheets,index,"letter")
        with self.assertRaisesRegex(ValueError,"No machined"):
            compact.plan([guides[-1]],"letter")

    def test_guide_matches_checked_build_and_purchases(self):
        project=core.new_project("wood","sample",base=self.home,family="workbench")
        wood.build(project)
        bundle=packet.collect(project)
        bare=packet._build_guide(bundle,paper=True)
        self.assertEqual(bare["boards"],[])
        self.assertTrue(all(r["category"]=="hardware" for r in bare["buys"]))
        cutting.build(project)
        bundle=packet.collect(project)
        payload=packet.packet_payload(project,bundle)
        guide=payload["guide"]
        self.assertEqual(guide["digest"],bundle["rec"].digest)
        self.assertTrue(guide["cutId"])
        ids=[p["id"] for p in guide["parts"]]
        self.assertCountEqual(ids,[m["id"] for m in guide["meshes"] if not m["fitting"]])
        self.assertCountEqual(ids,[c["id"] for b in guide["boards"] for c in b["cuts"]])
        self.assertEqual(sum(len(p["hardware"]) for p in guide["parts"]),len(payload["tables"]["hardware"]))
        self.assertEqual(sum(len(p["ops"]) for p in guide["parts"]),len(bundle["rec"].table("operations.csv")))
        self.assertNotIn(str(self.home),json.dumps(guide))
        self.assertIn("Build Along",packet.render_index(bundle))
        self.assertIn("Board layouts",packet.render_shop_packet(bundle))
        (bundle["allowed_files"]["shop.csv"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"changed"):
            packet.render_index(bundle)

    def test_template_download_and_cli_are_checked(self):
        project=core.new_project("wood","pins",base=self.home,family="dowel")
        wood.build(project)
        payload=packet.packet_payload(project)
        pdf=payload["guide"]["templates"]
        self.assertTrue(base64.b64decode(pdf["pdf"]).startswith(b"%PDF-"))
        folder, report=templates.build(project,paper=pdf["paper"],compact=True)
        self.assertEqual(report["pages"],pdf["pages"])
        self.assertEqual(report["faces"],pdf["faces"])
        self.assertEqual((folder/"templates.pdf").read_bytes(),base64.b64decode(pdf["pdf"]))

    def test_each_download_contains_only_the_selected_pieces_machined_faces(self):
        project = core.new_project("wood", "pins", base=self.home, family="dowel")
        wood.build(project)
        bundle = packet.collect(project)
        job = templates.checked_job(bundle["rec"])
        pdf = packet._build_guide(bundle)["templates"]
        self.assertEqual(set(pdf["pieces"]), {o.piece for o in job.operations})
        self.assertTrue(pdf["pieces"])
        for piece, file in pdf["pieces"].items():
            guides = templates.layout(job, piece=piece, paper=pdf["paper"])
            path = self.home / "one-piece.pdf"
            path.write_bytes(base64.b64decode(file["pdf"]))
            self.assertEqual(len(PdfReader(path).pages), file["pages"])
            self.assertEqual(file["overlap_mm"], templates.OVERLAP)
            self.assertEqual(file["faces"], templates.face_index(guides))
            for row in file["faces"]:
                header = PdfReader(path).pages[row["first_page"] - 1].extract_text()
                self.assertIn(row["face"].upper() + " face", header)
                self.assertIn("lower right" if row["reverse_u"] else "lower left", header)
            templates.verify(path, guides)
