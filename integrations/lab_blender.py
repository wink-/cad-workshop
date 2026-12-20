"""Run only in a disposable stock Blender process. No application add-ons."""

import json
import runpy
import sys
from pathlib import Path

import bpy
from mathutils import Vector

LOCAL = sys.argv[-1].startswith("stock-")
INPUT = Path.cwd() if LOCAL else Path("/input")
WORK = Path.cwd() if LOCAL else Path("/work")
CONFIG = json.loads((INPUT / "job.json").read_bytes())
SCENE = str(INPUT / "source.blend")
SAVED = str(WORK / "saved.blend")


def finish(name):
    mat = bpy.data.materials.get(name)
    if mat:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    colors = {
        "lagoon": (0.023, 0.24, 0.27),
        "oak": (0.57, 0.32, 0.14),
        "walnut": (0.33, 0.145, 0.049),
        "cedar": (0.55, 0.246, 0.09),
        "osb": (0.42, 0.28, 0.13),
        "birch": (0.64, 0.48, 0.27),
        "maple": (0.70, 0.54, 0.31),
        "spf": (0.66, 0.47, 0.25),
        "ply": (0.62, 0.46, 0.26),
        "ground": (0.35, 0.397, 0.43),
        "concrete": (0.34, 0.35, 0.36),
        "glazing": (0.026, 0.114, 0.16),
        "door-set": (0.07, 0.21, 0.20),
        "timber": (0.47, 0.21, 0.08),
        "metal": (0.085, 0.14, 0.18),
        "steel": (0.12, 0.18, 0.22),
        "roof": (0.061, 0.127, 0.17),
    }
    color = next(
        (c for k, c in colors.items() if k in name.lower()), (0.74, 0.63, 0.48)
    )
    mat.diffuse_color = (*color, 1)
    tree = mat.node_tree
    bsdf = tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = 0.78 if "osb" in name.lower() else (0.3 if name == "lagoon" else 0.49)
    if any(k in name.lower() for k in ("cedar", "oak", "walnut", "birch", "maple", "spf", "osb", "ply")):
        tex = tree.nodes.new("ShaderNodeTexCoord")
        stretch = tree.nodes.new("ShaderNodeVectorMath")
        stretch.operation = "MULTIPLY"
        stretch.inputs[1].default_value = (18, 18, 18) if "osb" in name.lower() else (1.5, 26, 4)
        noise = tree.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 4.5 if "osb" in name.lower() else 3
        if "osb" in name.lower():
            noise.inputs["Detail"].default_value = 8
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        for el, factor in zip(ramp.color_ramp.elements, [0.45, 1.42]):
            el.color = (*[c * factor for c in color], 1)
        for left, right in [
            (tex.outputs["Generated"], stretch.inputs[0]),
            (stretch.outputs[0], noise.inputs[0]),
            (noise.outputs["Fac"], ramp.inputs[0]),
            (ramp.outputs[0], bsdf.inputs["Base Color"]),
        ]:
            tree.links.new(left, right)
    return mat


def prepare():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bridge = runpy.run_path(str(Path(__file__).with_name("live.py")))
    objects = bridge["load"](INPUT / "live.json")
    scene = bridge["blender"](objects)
    bpy.context.window.scene = scene
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    points = []
    for obj in scene.objects:
        obj.data.materials.append(finish(CONFIG["materials"][obj["workshop_id"]]))
        points.extend(v.co.copy() for v in obj.data.vertices)
    low, high = [Vector(tuple(fn(axis) for axis in zip(*points))) for fn in (min, max)]
    center = (low + high) * 0.5
    size = max(high - low)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = CONFIG["samples"]
    scene.cycles.seed = 18
    scene.cycles.use_denoising = bool(CONFIG.get("denoise", False))
    if scene.cycles.use_denoising:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.max_bounces = 4
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 4
    scene.render.resolution_x, scene.render.resolution_y = CONFIG["size"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.color = (0.35, 0.40, 0.46)
    floor = bpy.data.meshes.new("Floor")
    floor.from_pydata(
        [
            center + Vector((x * size, y * size, low.z - center.z - 0.00001 * size))
            for x, y in [(-25, -25), (25, -25), (25, 25), (-25, 25)]
        ],
        [],
        [(0, 1, 2, 3)],
    )
    floor.materials.append(finish("ground"))
    scene.collection.objects.link(bpy.data.objects.new("Backdrop", floor))

    def place(data, offset):
        ob = bpy.data.objects.new(data.name, data)
        scene.collection.objects.link(ob)
        ob.location = center + Vector(offset) * size
        ob.rotation_euler = (center - ob.location).to_track_quat("-Z", "Y").to_euler()
        return ob

    y_sign = 1.0 if CONFIG.get("camera_side") == "+y" else -1.0
    for label, offset, power, color in [
        ("Key", (-1.7, 1.8 * y_sign, 3.1), 160, (1, 0.89, 0.73)),
        ("Fill", (2.2, 0.3 * y_sign, 2.6), 85, (0.71, 0.85, 1)),
        ("Rim", (0.2, -2.1 * y_sign, 2.3), 120, (1, 0.95, 0.85)),
    ]:
        light = bpy.data.lights.new(label, "AREA")
        light.energy = power * size * size
        light.size = size * 1.65
        light.color = color
        place(light, offset)
    for label, offset in [("Detail", (-2.3, 3.3 * y_sign, 3.35)), ("Hero", (2.1, 4.2 * y_sign, 2.65))]:
        cam = bpy.data.cameras.new(label)
        cam.type = "ORTHO"
        cam.clip_start = size * 0.001
        cam.clip_end = size * 60
        ob = place(cam, offset)
        bpy.context.view_layer.update()
        inv = ob.matrix_world.inverted()
        coords = [inv @ v for v in points]
        xs, ys, _ = zip(*coords)
        cam.ortho_scale = 1.20 * max(
            max(xs) - min(xs),
            (max(ys) - min(ys)) * scene.render.resolution_x / scene.render.resolution_y,
        )
        ob.location += ob.rotation_euler.to_matrix() @ Vector(
            ((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2, 0)
        )
        scene.camera = ob
    bpy.ops.wm.save_as_mainfile(filepath=str(WORK / "source.blend"))


def inspect():
    scene = bpy.context.scene
    objects = {}
    for ob in scene.objects:
        if ob.type != "MESH" or ob.name == "Backdrop":
            continue
        p = list(zip(*[ob.matrix_world @ v.co for v in ob.data.vertices]))
        objects[ob.name] = {
            "vertices": len(ob.data.vertices),
            "faces": len(ob.data.polygons),
            "material": ob.active_material.name,
            "bounds": [1000 * fn(a) for fn in (min, max) for a in p],
        }
    return {
        "objects": objects,
        "camera": scene.camera.name,
        "units": scene.unit_settings.system,
    }


def command(msg):
    op = msg["op"]
    if op in ("open", "reopen", "restore"):
        bpy.ops.wm.open_mainfile(
            filepath=SCENE if op == "open" else SAVED,
            load_ui=False,
            use_scripts=False,
        )
        return True
    scene = bpy.context.scene
    if op == "current":
        return scene.camera.name
    if op == "inspect":
        return inspect()
    if op == "save":
        bpy.ops.wm.save_as_mainfile(filepath=SAVED)
        return True
    if op == "invalid_camera":
        try:
            command({"op": "camera", "name": "__missing_camera__"})
        except KeyError:
            return True
        return False
    if op == "camera":
        scene.camera = bpy.data.objects[msg["name"]]
        return scene.camera.name
    if op == "render":
        if LOCAL and "denoise" in CONFIG:
            scene.cycles.use_denoising = CONFIG["denoise"]
        if "frame" in msg and LOCAL:
            scene.frame_set(msg["frame"])
            scene.render.use_persistent_data = True
        device = CONFIG["device"]
        selected = []
        scene.cycles.device = "CPU"
        if device != "CPU":
            pref = bpy.context.preferences.addons["cycles"].preferences
            pref.compute_device_type = device
            pref.refresh_devices()
            for dev in pref.devices:
                dev.use = dev.type == device
                if dev.use:
                    selected.append(dev.name)
            if len(selected) != 1:
                raise ValueError("Expected one matching GPU")
            scene.cycles.device = "GPU"
        scene.render.filepath = msg["path"]
        if "FINISHED" not in bpy.ops.render.render(write_still=True, scene=scene.name):
            raise ValueError("Render failed")
        result = {"device": device, "samples": scene.cycles.samples, "selected": selected}
        if LOCAL and "denoise" in CONFIG:
            result["denoise"] = scene.cycles.use_denoising
        if "frame" in msg and LOCAL:
            result["frame"] = scene.frame_current
        return result
    raise ValueError("Unknown operation")


def send(value):
    print("LAB-REPLY " + json.dumps(value, allow_nan=False), flush=True)


def discover():
    scene = bpy.context.scene
    engines = []
    for engine in (
        "CYCLES",
        "BLENDER_EEVEE",
        "BLENDER_EEVEE_NEXT",
        "BLENDER_WORKBENCH",
    ):
        try:
            scene.render.engine = engine
        except (TypeError, ValueError):
            continue
        engines.append(engine)
    devices = {}
    if "CYCLES" in engines:
        pref = bpy.context.preferences.addons["cycles"].preferences
        pref.refresh_devices()
        for entry in pref.devices:
            devices.setdefault(entry.type, []).append(entry.name)
    send(dict(version=bpy.app.version_string, engines=engines, devices=devices))


def vulkan():
    import gpu

    scene = bpy.context.scene
    scene.render.engine = CONFIG["engine"]
    scene.render.resolution_x = 256
    scene.render.resolution_y = 160
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(WORK / "preview.png")
    if "FINISHED" not in bpy.ops.render.render(write_still=True):
        raise ValueError("EEVEE render failed")
    send(
        dict(
            backend=gpu.platform.backend_type_get(),
            model=gpu.platform.renderer_get(),
            vendor=gpu.platform.device_type_get(),
        )
    )


if sys.argv[-1] == "stock-devices":
    discover()
elif sys.argv[-1] == "stock-vulkan":
    vulkan()
elif sys.argv[-1] in ("prepare", "stock-prepare"):
    prepare()
else:
    send(bpy.app.version_string)
    for line in sys.stdin:
        send(command(json.loads(line)))
