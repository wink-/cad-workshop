// Fixed public-fixture Psychoscript. Only geometry and declarative settings enter here.
const plan = JSON.parse(fs.read("plan.json"));
const scene = C.scene;
scene.unit_settings.system = "METRIC";
scene.unit_settings.length_unit = "MILLIMETERS";
scene.render.engine = "CYCLES";
scene.cycles.samples = params.samples;
scene.cycles.seed = 18;
scene.cycles.use_adaptive_sampling = false;
scene.cycles.use_denoising = true;
scene.cycles.max_bounces = 4;
scene.render.threads_mode = "FIXED";
scene.render.threads = params.animation ? 12 : 4;
scene.render.resolution_percentage = 100;
scene.render.image_settings.file_format = "PNG";
scene.render.image_settings.color_mode = "RGB";
scene.view_settings.view_transform = "AgX";
scene.world = D.worlds.new("Studio");
scene.world.color = [0.38, 0.42, 0.47];

function finish(name, rgb, grain, roughness) {
  const mat = D.materials.new(name);
  mat.use_nodes = true;
  mat.diffuse_color = [...rgb, 1];
  const tree = mat.node_tree;
  const bsdf = tree.nodes.get("Principled BSDF");
  bsdf.inputs.get("Base Color").default_value = [...rgb, 1];
  bsdf.inputs.get("Roughness").default_value = roughness;
  if (grain) {
    const coord = tree.nodes.new("ShaderNodeTexCoord");
    const info = tree.nodes.new("ShaderNodeObjectInfo");
    const scale = tree.nodes.new("ShaderNodeVectorMath");
    const noise = tree.nodes.new("ShaderNodeTexNoise");
    const ramp = tree.nodes.new("ShaderNodeValToRGB");
    coord.location = [-1080, 100];
    info.location = [-1080, -200];
    scale.location = [-860, 100];
    noise.location = [-640, 100];
    ramp.location = [-420, 100];
    scale.operation = "MULTIPLY";
    noise.inputs.get("Scale").default_value = 155;
    noise.inputs.get("Detail").default_value = 3;
    const stops = ramp.color_ramp.elements;
    stops[0].position = 0.24;
    stops[1].position = 0.76;
    stops[0].color = [...rgb.map(x => x * 0.36), 1];
    stops[1].color = [...rgb.map(x => x * 1.5), 1];
    tree.links.new(coord.outputs.get("Object"), scale.inputs[0]);
    tree.links.new(info.outputs.get("Color"), scale.inputs[1]);
    tree.links.new(scale.outputs[0], noise.inputs.get("Vector"));
    tree.links.new(noise.outputs.get("Fac"), ramp.inputs[0]);
    tree.links.new(ramp.outputs[0], bsdf.inputs.get("Base Color"));
  }
  return mat;
}
const materials = {};
for (const [name, spec] of Object.entries(plan.materials)) {
  materials[name] = finish(name, spec.rgb, spec.grain, spec.roughness);
}
function link(name, data) {
  const ob = D.objects.new(name, data);
  scene.collection.objects.link(ob);
  return ob;
}
for (let i = 0; i < plan.count; i++) {
  const part = JSON.parse(fs.read(i + ".json"));
  const mesh = D.meshes.new(part.id);
  const ob = link(part.id, mesh);
  const sizes = new Int32Array(part.indices.length / 3);
  sizes.fill(3);
  await bulk.mesh_upload({
    object: part.id, positions: new Float32Array(part.positions),
    face_vertices: new Int32Array(part.indices), face_sizes: sizes,
  });
  ob["workshop_id"] = part.id;
  // Object color provides the per-board texture scale without transforming CAD meshes.
  ob.color = [0, 1, 2].map(axis => axis === part.longest ? 0.023 : 1).concat([1]);
  mesh.materials.append(materials[plan.assignments[part.id]]);
}
bpy.ops.mesh.primitive_plane_add({size: 50 * plan.scale, location: plan.floor});
C.object.name = "Backdrop";
C.object.data.materials.append(finish("ground", [0.35, 0.38, 0.39], false, 0.46));

function aim(ob, position, target) {
  ob.location = position;
  ob.rotation_euler = Vector(target).sub(ob.location).to_track_quat("-Z", "Y").to_euler();
}
for (const [name, spec] of Object.entries(plan.lights)) {
  const light = D.lights.new(name, "AREA");
  light.energy = spec.watts;
  light.size = spec.size;
  light.color = spec.rgb;
  aim(link(name, light), spec.position, spec.target);
}
for (const [name, spec] of Object.entries(plan.cameras)) {
  const data = D.cameras.new(name);
  data.type = "ORTHO";
  data.ortho_scale = spec.width;
  data.clip_start = plan.scale * 0.001;
  data.clip_end = plan.scale * 60;
  const ob = link(name, data);
  aim(ob, spec.position, spec.target);
  if (name === "Hero") scene.camera = ob;
}
if (params.animation) {
  scene.frame_start = 1;
  scene.frame_end = 144;
  scene.render.fps = 24;

  // Rigid child meshes stay in the original CAD coordinate system at rest.
  function control(name, parts, pivot, channel, axis, keys) {
    const rig = link(name, null);
    rig.empty_display_size = 0.075;
    rig.location = pivot;
    for (const part of parts) {
      part.parent = rig;
      part.location = pivot.map(x => -x);
    }
    rig.animation_data_create();
    const act = D.actions.new(name);
    rig.animation_data.action = act;
    const curve = act.fcurve_ensure_for_datablock(rig, channel, {index: axis});
    const points = curve.keyframe_points;
    points.add(keys.length);
    points.foreach_set("co", keys.flat());
    // Horizontal Bezier handles at exact thirds give a smooth stop at every pose.
    for (let i = 0; i < keys.length; i++) {
      const [f, value] = keys[i];
      const key = points[i];
      key.interpolation = "BEZIER";
      key.handle_left_type = "FREE";
      key.handle_right_type = "FREE";
      key.handle_left = [f - (i ? (f - keys[i-1][0]) / 3 : 1), value];
      key.handle_right = [f + (i+1 < keys.length ? (keys[i+1][0] - f) / 3 : 1), value];
    }
    curve.update();
  }
  C.view_layer.update();
  for (const item of plan.controls) {
    const members = item.parts.map(id => D.objects.get(id));
    control(item.name, members, item.pivot, item.channel, item.axis, item.keys);
  }
  scene.frame_set(1);
}
C.view_layer.update();
return {objects: scene.objects.length, camera: scene.camera.name};
