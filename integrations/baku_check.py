"""Independent stock Blender readback before any HIP render. Fixed lab inputs."""

import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def motion(scene, parts):
    """Evaluate the saved actions in stock Blender against independent rigid transforms."""
    check((scene.frame_start, scene.frame_end, scene.render.fps, scene.render.fps_base)
          == (1, 144, 24, 1), "Animation timing")
    controls = {"Drawer 01", "Drawer 02", "Door left", "Door right"}
    check({o.name for o in scene.objects if o.type == "EMPTY"} == controls, "Controls")
    for name in controls:
        rig = scene.objects[name]
        check(rig.animation_data and rig.animation_data.action, "Missing action " + name)
    targets = {}
    for part in parts:
        name = part["id"]
        obj = scene.objects[name]
        parent = None
        if name.startswith("bay-01-drawer-"):
            parent = "Drawer " + name.split("-")[3]
        elif name.startswith("bay-04-door-"):
            parent = "Door " + name.split("-")[-1]
        check((obj.parent.name if obj.parent else None) == parent, "Parent of " + name)
        if parent:
            targets[name] = parent
    check(len(targets) == 14, "Moving parts")
    worst = 0
    for frame in range(1, 145):
        scene.frame_set(frame)

        def ease(start, end):
            t = min(1, max(0, (frame - start) / (end - start)))
            return t * t * (3 - 2 * t)

        slides = {
            "Drawer 02": 350 * ease(7, 31) - 170 * ease(35, 55) - 180 * ease(118, 138),
            "Drawer 01": 430 * (ease(29, 55) - ease(104, 130)),
        }
        doors = {
            "Door left": (2791.65, -88 * (ease(46, 70) - ease(96, 123))),
            "Door right": (3539.30, 88 * (ease(54, 78) - ease(88, 115))),
        }
        for part in parts:
            obj = scene.objects[part["id"]]
            group = targets.get(obj.name)
            if not group:
                check(obj.matrix_world.is_identity, "Static part moved " + obj.name)
                continue
            hinge, degrees = doors.get(group, (0, 0))
            c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
            for corner in obj.bound_box:
                x, y, z = (v * 1000 for v in corner)
                expected = (hinge + c * (x - hinge) - s * (y - 25.4),
                            25.4 + s * (x - hinge) + c * (y - 25.4) - slides.get(group, 0), z)
                actual = obj.matrix_world @ Vector(corner)
                error = math.dist(expected, [v * 1000 for v in actual])
                check(error <= 0.01, f"Motion mismatch {obj.name} frame {frame}: {error} mm")
                worst = max(worst, error)
    scene.frame_set(1)
    return dict(frames=144, fps=24, controls=sorted(controls), moving_parts=len(targets),
                max_corner_error_mm=worst)


def inspect(animation):
    root = Path.cwd()
    parts = json.loads((root / "live.json").read_bytes())["objects"]
    raw = (root / "plan.json").read_bytes()
    plan = json.loads(raw)
    check(len(parts) == plan["count"] and bool(plan["controls"]) == animation, "Wrong plan")
    bpy.ops.wm.open_mainfile(
        filepath=str(root / "source.blend"), load_ui=False, use_scripts=False
    )
    scene = bpy.context.scene
    check(not bpy.data.libraries and not bpy.data.texts, "Unexpected external library or script")
    check(len(scene.objects) == len(parts) + (10 if animation else 6), "Unexpected scene objects")
    check(scene.camera.name == "Hero", "Changed active camera")
    check(scene.unit_settings.system == "METRIC" and scene.unit_settings.scale_length == 1,
          "Incorrect unit scale")
    check(scene.render.engine == "CYCLES" and scene.cycles.seed == 18, "Incorrect Cycles setup")
    check(not scene.cycles.use_adaptive_sampling, "Adaptive sampling")
    check(scene.render.resolution_percentage == 100, "Resolution override")
    check(scene.view_settings.view_transform == "AgX", "Changed color management")
    check(scene.objects["Backdrop"].type == "MESH", "Missing backdrop")
    check((scene.objects["Backdrop"].location - Vector(plan["floor"])).length < 1e-5,
          "Incorrect floor height")
    for name, spec in (plan["cameras"] | plan["lights"]).items():
        ob = scene.objects[name]
        check((ob.location - Vector(spec["position"])).length < 1e-5, name)
        forward = ob.matrix_world.to_quaternion() @ Vector((0, 0, -1))
        check(forward.dot((Vector(spec["target"]) - ob.location).normalized()) > 0.99999, name)
    for name, spec in plan["lights"].items():
        ob = scene.objects[name]
        check(ob.type == "LIGHT" and ob.data.type == "AREA"
              and math.isclose(ob.data.energy, spec["watts"], rel_tol=1e-5)
              and math.isclose(ob.data.size, spec["size"], rel_tol=1e-5)
              and math.dist(ob.data.color, spec["rgb"]) < 1e-5, name)
    for name, spec in plan["cameras"].items():
        ob = scene.objects[name]
        check(ob.type == "CAMERA" and ob.data.type == "ORTHO"
              and math.isclose(ob.data.ortho_scale, spec["width"], rel_tol=1e-5), name)
    for name, spec in plan["materials"].items():
        nodes = bpy.data.materials[name].node_tree.nodes
        bsdf = nodes["Principled BSDF"]
        check(math.dist(bsdf.inputs["Base Color"].default_value[:3], spec["rgb"]) < 1e-5
              and abs(bsdf.inputs["Roughness"].default_value - spec["roughness"]) < 1e-5, name)
        if spec["grain"]:
            check(bsdf.inputs["Base Color"].is_linked
                  and any(n.type == "TEX_NOISE" for n in nodes), "Missing wood grain")
    error = 0.0
    faces = vertices = 0
    for part in parts:
        name = part["id"]
        obj = scene.objects[name]
        check(obj.type == "MESH" and obj.get("workshop_id") == name, name)
        check(len(obj.data.materials) == 1 and obj.active_material.name == plan["assignments"][name],
              "Material mismatch on " + name)
        check(obj.matrix_world.is_identity and not obj.modifiers, name)
        mesh = obj.data
        for vertex, xyz in zip(mesh.vertices, part["points"], strict=True):
            error = max(error, *(abs(v * 1000 - x) for v, x in zip(vertex.co, xyz, strict=True)))
        for face, indices in zip(mesh.polygons, part["faces"], strict=True):
            check(list(face.vertices) == indices, "Triangle mismatch on " + name)
        faces += len(mesh.polygons)
        vertices += len(mesh.vertices)
    check(error <= 0.01, "Vertex mismatch")
    result = {
        "plan_sha256": hashlib.sha256(raw).hexdigest(), "materials": len(plan["materials"]),
        "version": bpy.app.version_string, "parts": len(parts), "vertices": vertices,
        "triangles": faces, "max_vertex_error_mm": error,
        "samples": scene.cycles.samples,
        "size": [scene.render.resolution_x, scene.render.resolution_y],
    }
    if animation:
        result["motion"] = motion(scene, parts)
    return result


print("HANDOFF " + json.dumps(inspect(sys.argv[-1] == "--animation"), allow_nan=False), flush=True)
