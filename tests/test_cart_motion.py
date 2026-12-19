"""The two Studio mesh paths and the portable packet share the same cart motion."""

import json
import shutil
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from workshop import core, machine, wood
from workshop.app import Session, preview, projects
from workshop.intelligence import designer
from workshop.review import records


SOURCE = """name = "cart"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
stock_preset = "us-ply-nominal"
material = "ply"
width_in = 20
depth_in = 10
height_in = 12.75
[[extra_boards]]
id = "fixed"
material = "spf"
origin_in = [0,0,0]
size_in = [1.5,3.5,12]
[[extra_boards]]
id = "post"
material = "spf"
origin_in = [10,0,0]
size_in = [1.5,3.5,12]
[[extra_panels]]
id = "top"
material = "ply"
origin_in = [10,0,12]
size_in = [10,10,0.75]
[[extra_hardware]]
id = "pivot"
piece = "fixed"
kind = "lift-off-hinge"
at_in = [1.5,0,10]
unit_cost = 0
[[extra_hardware]]
id = "roller"
piece = "post"
kind = "caster"
at_in = [10.75,1.75,0]
unit_cost = 0
[cart_motion]
labels = ["Straight","Turned","Around"]
mounted_height_in = 4
wheel_diameter_in = 3
plate_in = [3,2]
[[cart_motion.swings]]
hinge = "pivot"
direction = -1
pieces = ["post","top"]
detached_in = [8,-4]
"""


class CartMotionTests(TestCase):
    def test_offset_swivel_moves_housing_and_wheel_but_keeps_plate_fixed(self):
        spec = tomllib.loads(SOURCE)
        settings = spec["cart_motion"]
        settings["swivel_offsets"] = [{"caster": "roller", "offset_in": [0, -.25]}]
        with TemporaryDirectory() as tmp:
            parts = {m["id"]: m for m in preview._preview_wood(spec, Path(tmp))[2]}
        def mid_y(points):
            ys = [p[1] for p in points]
            return (min(ys) + max(ys)) / 2

        base = parts["roller"]["points"]
        wheel = parts["roller-wheel"]
        self.assertAlmostEqual(mid_y(base[:8]), 1.75 * 25.4)
        self.assertAlmostEqual(mid_y(base[8:16]), 1.5 * 25.4)
        self.assertAlmostEqual(mid_y(wheel["points"]), 1.5 * 25.4)
        self.assertEqual(wheel["cartSwivelOffset"], [0, -6.35])
        self.assertEqual(wheel["cartSwivelTop"], -5)
        for key, dy in (("pivot", 0), ("missing", .1), ("roller", .9)):
            settings["swivel_offsets"] = [{"caster":key, "offset_in":[0,dy]}]
            with self.assertRaises(ValueError):
                wood.parse(spec)
        entry = {"caster":"roller", "offset_in":[0,.15]}
        settings["swivel_offsets"] = [entry,entry]
        with self.assertRaisesRegex(ValueError, "distinct caster"):
            wood.parse(spec)

    def test_spacers_use_rail_faces_and_radius_is_preserved(self):
        fittings = """
[[extra_hardware]]
id = "spacer"
kind = "field-fit-spacer"
piece = "post"
at_in = [10.75,0,8]
unit_cost = 0
"""
        data = tomllib.loads(SOURCE.replace("[cart_motion]", fittings + "[cart_motion]"))
        data["cart_motion"].update(spacer_in=[1, .5, 2], swivel_radius_mm=50)
        for face, limits in ((0, (-.5, 0)), (3.5, (3.5, 4))):
            data["extra_hardware"][-1]["at_in"][1] = face
            with TemporaryDirectory() as tmp:
                meshes = preview._preview_wood(data, Path(tmp))[2]
            parts = {m["id"]: m for m in meshes}
            self.assertIn("spacer", meshes[0]["cartStations"])
            self.assertEqual(parts["roller-wheel"]["cartSwivelRadius"], 50)
            spacer = parts["spacer"]
            self.assertEqual(spacer["swing"], parts["post"]["swing"])
            yy = [p[1] for p in spacer["points"]]
            self.assertAlmostEqual(min(yy), limits[0] * 25.4)
            self.assertAlmostEqual(max(yy), limits[1] * 25.4)
        data["extra_hardware"][-1]["at_in"][1] = 1
        with self.assertRaisesRegex(ValueError, "Seat spacer"):
            wood.parse(data)
        data["cart_motion"]["swivel_radius_mm"] = -1
        with self.assertRaisesRegex(ValueError, "swivel radius"):
            wood.parse(data)

    def test_released_latch_and_keeper_follow_separate_rails(self):
        fittings = """
[[extra_hardware]]
id = "draw"
kind = "released-toggle-latch"
piece = "post"
at_in = [11.5,1.75,8]
unit_cost = 0
[[extra_hardware]]
id = "catch"
kind = "toggle-latch-keeper"
piece = "fixed"
at_in = [1.5,1.75,8]
unit_cost = 0
"""
        data = tomllib.loads(SOURCE.replace("[cart_motion]", fittings + "[cart_motion]"))
        with TemporaryDirectory() as tmp:
            meshes = preview._preview_wood(data, Path(tmp))[2]
        parts = {m["id"]: m for m in meshes}
        self.assertEqual(parts["draw"]["swing"], parts["post"]["swing"])
        self.assertNotIn("swing", parts["catch"])
        for key, face, dims in (("draw", 11.5, [20, 32, 42]), ("catch", 1.5, [14, 24, 18])):
            part = parts[key]
            self.assertEqual(part["cartHardware"]["id"], key)
            self.assertEqual(part["role"], "hardware")
            axes = list(zip(*part["points"]))
            self.assertAlmostEqual(min(axes[0]), face * 25.4)
            for axis, size in zip(axes, dims):
                self.assertAlmostEqual(max(axis) - min(axis), size)

    def test_concept_promotion_cannot_replace_a_custom_frame(self):
        with TemporaryDirectory() as tmp:
            session = Session(Path(tmp), machine.defaults(), demo=True)
            folder = session.projects / "cart"
            folder.mkdir(parents=True)
            master = folder / "design.toml"
            master.write_bytes(SOURCE.encode())
            with self.assertRaisesRegex(ValueError, "explicit frame"):
                session._handle_designer(
                    {"action": "promote", "name": "cart", "spec": designer.default_spec()},
                    projects,
                )
            self.assertEqual(master.read_bytes(), SOURCE.encode())

    def test_checked_mesh_preview_and_packet(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "cart"
            (folder / "out").mkdir(parents=True)
            (folder / "src").mkdir()
            (folder / "design.toml").write_text(SOURCE, encoding="utf8")
            dest, report = wood.build(folder)
            self.assertEqual(wood.validate(folder), (dest, report))
            self.assertEqual(report["checks"]["step_solids"], 3)
            with patch.object(projects.cache, "get_revision_mesh", return_value=None), \
                 patch.object(projects.cache, "put_revision_mesh"):
                checked = projects.mesh(records.read(folder))
            draft = preview._preview_wood(tomllib.loads(SOURCE), Path(tmp))[2]
            html = (dest / "model.html").read_text(encoding="utf8")
            self.assertIn("function mountCartMotion(", html)
            self.assertNotIn("export function", html)
            self.assertIn("function cartCollisions(", html)
            self.assertNotIn('from "./cart-collisions.js"', html)
            packet = json.JSONDecoder().raw_decode(html.split("const sets=", 1)[1])[0][0]
            for meshes in (checked, draft, packet):
                self.assertEqual(meshes[0]["cartLayouts"], ["Straight", "Turned", "Around"])
                by_id = {m["id"]: m for m in meshes}
                self.assertTrue(by_id["top"]["cartPanel"])
                self.assertNotIn("swing", by_id["fixed"])
                self.assertNotIn("swing", by_id["pivot"])
                self.assertEqual(by_id["pivot"]["cartHardware"]["kind"], "lift-off-hinge")
                self.assertEqual(by_id["roller-wheel"]["cartHardware"]["id"], "roller")
                self.assertTrue(by_id["roller-wheel"]["cartWheel"])
                for key in ("top", "post", "roller", "roller-wheel"):
                    move = by_id[key]["swing"]
                    self.assertEqual(move["group"], "pivot")
                    self.assertEqual(move["direction"], -1)
                    self.assertAlmostEqual(move["pivot"][0], 38.1)
                    self.assertEqual(list(move["detached"]), [203.2, -101.6])
                self.assertAlmostEqual(min(p[2] for p in by_id["roller-wheel"]["points"]), -101.6)

    def test_reject_invalid_bindings(self):
        for changes in ({"hinge": "roller"}, {"pieces": ["missing"]},
                        {"pieces": ["post", "post"]}, {"pieces": ["fixed"]},
                        {"direction": 0}, {"direction": True}, {"detached_in": [2]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                spec = tomllib.loads(SOURCE)
                spec["cart_motion"]["swings"][0].update(changes)
                wood.parse(spec)

    @skipUnless(shutil.which("node"), "requires Node for browser math")
    def test_collision_screen_uses_z_real_axes_and_independent_swings(self):
        url = (core.ROOT / "workshop/app/js/cart-collisions.js").as_uri()
        script = """
import assert from 'node:assert/strict';
const {cartCollisions} = await import(process.argv[1]);
const swing = {group:'near',pivot:[0,0],direction:1,detached:[50,0]};
const box = (id,x,y,z,move,u=1,v=1) => ({
  id, swing:move, points:[[x-u,y-v,z],[x+u,y+v,z+2]],
});
const hits = (a,b,angle=0) => cartCollisions([a,b]).at(angle);
const moving = box('moving',10,0,0,swing);
const test = cartCollisions([moving,box('fixed',0,10,0)]);
assert.equal(test.at(0).length,0);
assert.equal(test.at(180).length,0);
assert.equal(test.at(90)[0].type,'Wood');
assert.equal(test.at(90,true).length,0);
const ranges = test.sweep();
assert.equal(ranges.length,1);
assert.equal(ranges[0].peak,90);
assert.ok(ranges[0].start<90 && ranges[0].end>90);
assert.equal(hits(moving,box('mate',10,0,0,{...swing})).length,0);
assert.equal(hits(moving,box('face',12,0,0)).length,0);
assert.equal(hits(moving,box('above',10,0,2)).length,0);
assert.equal(hits(moving,box('above',10,0,1.75))[0].depth,.25);
assert.equal(hits(moving,box('other',-10,0,0,{...swing,group:'far',direction:-1}),90).length,1);
// An axis-aligned world box would produce a false positive in this corner.
assert.equal(hits(box('beam',0,0,0,swing,5,.5),box('near',3,-3,0),45).length,0);
const pin = {...box('pin',0,0,0),cartHardware:{id:'pin',kind:'lift-off-hinge'}};
assert.equal(hits(pin,box('corner',1.8,1.8,0,swing)).length,0);
assert.equal(hits(pin,box('corner',1.6,1.6,0,swing))[0].type,'Hinge');
const caster = (id,x,move) => ({...box(id,x,0,0,move),cartWheel:true,
  cartHardware:{id,kind:'caster'}});
assert.equal(hits(caster('one',0),caster('two',2.5,swing))[0].risk,true);
assert.equal(hits(caster('one',0,swing),caster('two',2.5,swing))[0].risk,true);
const brake = {...caster('one',0),cartSwivelTop:4};
assert.equal(hits(brake,box('lip',1,0,3,swing))[0].type,'Swivel');
assert.equal(hits(brake,box('top',1,0,4,swing)).length,0);
assert.equal(hits(caster('one',0),caster('two',3,swing)).length,0);
assert.equal(hits(caster('one',0),caster('two',1.5,swing))[0].type,'Caster');
const double = cartCollisions([caster('one',0),caster('two',1.5,swing),
  {...caster('two',1.5,swing),cartWheel:false}]).at(0);
assert.equal(double.length,1);
assert.equal(double[0].right.meshes.length,2);
// A fork is a compound fitting. Its central void must remain open.
const fork = {id:'fork',cartHardware:{id:'fork',kind:'caster'},
  points:[[-4,-1,0],[-3,1,2],[-4,1,0],[3,-1,0],[4,1,2],[3,1,0]],
  faces:[[0,1,2],[3,4,5]]};
assert.equal(hits(fork,box('leg',0,0,0,swing)).length,0);
assert.equal(hits(fork,box('leg',3,0,0,swing)).length,1);
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    @skipUnless(shutil.which("node"), "requires Node for browser math")
    def test_refinement_gaps_routes_and_local_radius(self):
        url = (core.ROOT / "workshop/app/js/cart-motion.js").as_uri()
        script = """
import assert from 'node:assert/strict';
const {cartScene} = await import(process.argv[1]);
const arm = {group:'front',pivot:[0,0],direction:1,detached:[5,0]};
const box = (id,x,y,swing,w=1) => ({
  id,swing,points:[[x-w,y-w,0],[x+w,y+w,2]],cartLayouts:['Long','T','Wide']
});
// Together they stay apart. Front first crosses twice, once on each leg.
const sequential = cartScene([box('one',10,0,arm),box('two',0,10,{...arm,group:'rear'})]);
assert.deepEqual(sequential.check.sweep(),[]);
assert.deepEqual(sequential.check.sweep('front').map(row=>row.peak),[90,270]);
assert.deepEqual(sequential.check.sweep('rear'),[]);
for (const angle of [0,90,180,270,360]) {
  sequential.place(angle,false,false,'front');
  const hit = sequential.check.at(angle,false,'front')[0];
  assert.equal(Boolean(hit),angle===90 || angle===270);
  if(hit) {
    const detail=sequential.check.detail(hit,angle,'front');
    for(const [i,d] of detail.entries()){
      const [p,q]=sequential.bodies[i].points;
      assert.ok(Math.hypot(d.x-(p[0]+q[0])/2,d.y-(p[1]+q[1])/2)<1e-8);
    }
  }
}
// A short crossing between quarter-degree samples.
const a=.0625*Math.PI/180;
const needle=cartScene([box('one',1000,0,arm,.1),
  box('two',1000*Math.cos(a),1000*Math.sin(a),null,.1)]).check;
assert.deepEqual(needle.at(0),[]);
assert.deepEqual(needle.at(.25),[]);
const fine=needle.scan();
assert.ok(fine.samples>721);
assert.equal(fine.ranges.length,1);
assert.ok(fine.ranges[0].peak>0 && fine.ranges[0].peak<.25);
const gap=cartScene([box('a',0,0,arm),box('b',5,6)]).check;
const detail=gap.detail(gap.scan().gaps[0],0);
assert.equal(gap.planGap(...detail),5);
const caster=(id,x,swing)=>({...box(id,x,0,swing),cartHardware:{id,kind:'caster'},
  cartWheel:true,cartSwivelRadius:2});
const model=[caster('a',0,arm),caster('b',5)];
model[0].cartStations=['a','b','unknown'];
const check=cartScene(model).check;
assert.deepEqual(check.missing,['unknown']);
assert.equal(check.scan().gaps[0].gap,1);
assert.throws(()=>check.setRadius(1),RangeError);
check.setRadius(3);
assert.equal(check.at(0)[0].type,'Swivel');
assert.equal(check.sweep()[0].depth,1);
assert.equal(model[0].cartSwivelRadius,2);
check.setRadius(null);
assert.equal(check.scan().gaps[0].gap,1);
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    @skipUnless(shutil.which("node"), "requires Node for browser math")
    def test_native_swing_comparison_checks_angles_pairs_and_route(self):
        url = (core.ROOT / "workshop/app/js/cart-motion.js").as_uri()
        script = """
import assert from 'node:assert/strict';
const {compareCartScan, cartSampleIndices} = await import(process.argv[1]);
const samples = [[0], [.008], [.25], [180]];
for (const [angle, previous, nearest, next] of [
  [0,-1,0,1], [.001,0,0,1], [.007,0,1,1], [.008,0,1,2],
  [.009,1,1,2], [179,2,3,3], [180,2,3,4],
]) {
  assert.deepEqual(cartSampleIndices(samples,angle), {previous,nearest,next});
}
const check = { missing: [], scan(first, see) {
  see?.(0, [{left:{id:'z'},right:{id:'a'}}]);
  see?.(first?360:180, []);
  return {samples:2,ranges:[],gaps:[]};
}};
const rows = [[0,-1,['a|z']], [360,2,[]]];
const data = {runs:[{first:'left', radius:31, rows}]};
const compare = () => compareCartScan(check,data,'left',31);
assert.equal(compare().differences,0);
assert.equal(compareCartScan(check,data,null,31).unavailable,'missing');
assert.equal(compareCartScan(check,data,'left',32).unavailable,'missing');
rows[0][2]=['a|x'];
assert.equal(compare().differences,1);
assert.equal(compare().mismatch,0);
rows[1][0]=359;
assert.equal(compare().unavailable,'grid');
rows.pop();
assert.equal(compare().unavailable,'grid');
check.missing.push('b');
assert.equal(compare().unavailable,'invalid');
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)

    def test_native_motion_evidence_is_optional_revision_bound_and_outside_mesh_cache(self):
        from workshop.app import cache

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = base / "out" / "wood-checked"
            dest.mkdir(parents=True)
            source = b"example"
            rec = records.Record(base, dest, {"kind": "wood"}, {}, {"design.toml": source}, "c"*64)
            meshes = [{"cartLayouts": ["A", "B", "C"], "cartStations": ["a", "b"]}]
            data = dict(schema=1, source_sha256=records.sha(source), revision=dest.name,
                        record_sha256=rec.digest, excluded=0, unchecked=0,
                        detector_sha256=records.sha((core.ROOT/"workshop/app/js/cart-collisions.js").read_bytes()),
                        assembly_sha256="0"*64, swivels_sha256="1"*64, engine_sha256="2"*64,
                        runs=[dict(radius=40, first=None, rows=[[0,-1,["a|b"]],[180,1,[]]])])
            file = dest.parent/"solidcraft-comparison.json"
            with patch.object(cache, "get_revision_mesh", return_value=meshes):
                self.assertNotIn("cartComparison",projects.mesh(rec)[0])
                file.write_text(json.dumps(data))
                self.assertEqual(projects.mesh(rec)[0]["cartComparison"]["runs"],data["runs"])
                self.assertNotIn("cartComparison",meshes[0])
                native = base / "src" / "assembly.sc"
                native.parent.mkdir()
                native.write_bytes(b"native")
                versioned = dict(data, engine_version="0.68.0", assembly_sha256=records.sha(b"native"))
                file.write_text(json.dumps(versioned))
                self.assertEqual(projects.mesh(rec)[0]["cartComparison"]["engineVersion"], "0.68.0")
                native.write_bytes(b"changed")
                self.assertTrue(projects.mesh(rec)[0]["cartComparison"]["invalid"])
                file.write_text(json.dumps(dict(versioned, engine_version="bad", assembly_sha256=records.sha(b"changed"))))
                self.assertTrue(projects.mesh(rec)[0]["cartComparison"]["invalid"])
                for change in (dict(assembly_sha256="bad"),dict(revision="old"),dict(unchecked=1),
                               dict(record_sha256="bad"),dict(source_sha256="bad"),dict(excluded=1),
                               dict(detector_sha256="bad"),dict(runs=[]),dict(runs=[None]),
                               dict(runs=[dict(radius=40, first=None, rows=[[0,0,[]],[180,2,["a|q"]]])])):
                    file.write_text(json.dumps(data | change))
                    self.assertTrue(projects.mesh(rec)[0]["cartComparison"]["invalid"])
                file.write_text("{")
                self.assertTrue(projects.mesh(rec)[0]["cartComparison"]["invalid"])
                file.unlink()
                self.assertNotIn("cartComparison",projects.mesh(rec)[0])

    @skipUnless(shutil.which("node"), "requires Node for browser math")
    def test_pose_is_reversible_and_local_to_viewer(self):
        url = (core.ROOT / "workshop/app/js/cart-motion.js").as_uri()
        script = """
import assert from 'node:assert/strict';
const {cartScene} = await import(process.argv[1]);
assert.equal(cartScene([{points: []}]), null);
const stock = [
  {points: [[0,0,0],[2,2,1]], cartLayouts: ['A','B','C']},
  {points: [[4,0,1]], swing:{pivot:[2,0],direction:-1,detached:[5,1]}, cartPanel:true},
  {points: [[4,2,1]], swing:{pivot:[2,2],direction:1,detached:[5,-1]}},
  {role:'hardware',points:[[50,50,0]]},
];
const raw = JSON.stringify(stock);
const scene = cartScene(stock);
assert.deepEqual(scene.place(90,false,true), [2,6]);
assert.equal(scene.bodies[1].cartHidden,true);
assert.deepEqual(scene.bodies[1].points[0], [2,-2,1]);
assert.deepEqual(scene.bodies[2].points[0], [2,4,1]);
scene.previewFinish('#ff0000');
assert.deepEqual(scene.bodies[1].color, [1,0,0]);
assert.equal(scene.bodies[3].color, undefined);
assert.deepEqual(scene.bodies[1].points[0], [2,-2,1]);
scene.previewFinish();
assert.equal(scene.bodies[1].color, undefined);
scene.place(180,false,false);
assert.ok(Math.abs(scene.bodies[1].points[0][0]) < 1e-8);
assert.deepEqual(scene.place(0,true,false), [9,2]);
assert.deepEqual(scene.place(0,false,false), [4,2]);
assert.equal(scene.bodies[1].cartHidden,false);
assert.deepEqual(scene.bodies[1].points,stock[1].points);
assert.equal(JSON.stringify(stock),raw);
"""
        subprocess.run(["node", "--input-type=module", "-e", script, url], check=True)
