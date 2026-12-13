"""Run in FreeCAD or Blender's own interpreter. Consume one explicit local snapshot."""

import json
import sys
from pathlib import Path


def load(path):
    path = Path(path)
    if path.is_symlink() or path.name != "live.json" or not path.is_file():
        raise ValueError("Choose the local out/live.json published by cad live")
    data = json.loads(path.read_text(encoding="utf8"))
    if data["schema"] != 1 or data["units"] != "mm" or not data["objects"]:
        raise ValueError("Unsupported handoff")
    return data


def freecad(data):
    import FreeCAD as app
    import Part

    shapes = []
    for entry in data["objects"]:
        shape = Part.Shape()
        shape.importBrepFromString(entry["brep"], False)
        if not shape.isValid() or len(shape.Solids) != 1:
            raise ValueError("Invalid native solid")
        shapes.append((entry, shape))
    doc = app.newDocument("WorkshopReview")
    doc.Label = "CAD Workshop · " + data["revision"]
    levels = {key: [] for key in data.get("levels", {})}
    for entry, shape in shapes:
        obj = doc.addObject("Part::Feature", "Component")
        obj.Label = entry["id"]
        obj.Shape = shape
        if levels:
            levels[entry["level"]].append(obj)
            for key in ("level", "role", "material"):
                prop = "Workshop" + key.title()
                obj.addProperty("App::PropertyString", prop, "Workshop")
                setattr(obj, prop, str(entry[key]))
    if levels:
        # Shapes already use world coordinates. Do not translate them again.
        for level, objects in levels.items():
            group = doc.addObject("App::DocumentObjectGroup", "Storey")
            group.Label = level
            group.addProperty("App::PropertyLength", "FloorDatum", "Workshop")
            group.FloorDatum = data["levels"][level]
            group.Group = objects
    doc.recompute()
    if app.GuiUp:
        import FreeCADGui

        FreeCADGui.activeDocument().activeView().viewAxonometric()
        FreeCADGui.activeDocument().activeView().fitAll()
    return doc


def blender(data):
    import bpy

    # A new scene keeps the previous review and all user-edited objects intact.
    scene = bpy.data.scenes.new("CAD Workshop · " + data["revision"])
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    levels = {}
    for level, z in data.get("levels", {}).items():
        collection = bpy.data.collections.new(level)
        collection["workshop_datum_mm"] = z
        scene.collection.children.link(collection)
        levels[level] = collection
    for entry in data["objects"]:
        mesh = bpy.data.meshes.new(entry["id"])
        verts = [[x / 1000 for x in pt] for pt in entry["points"]]
        mesh.from_pydata(verts, [], entry["faces"])
        mesh.update()
        obj = bpy.data.objects.new(entry["id"], mesh)
        obj["workshop_id"] = entry["id"]
        if levels:
            for key in ("level", "role", "material"):
                obj["workshop_" + key] = entry[key]
            levels[entry["level"]].objects.link(obj)
        else:
            scene.collection.objects.link(obj)
    if bpy.context.window:
        bpy.context.window.scene = scene
    return scene


def show(path):
    data = load(path)
    if "bpy" in sys.modules:
        return blender(data)
    return freecad(data)


def watch(path):
    """Show now, then on each atomic publication. Return a stop function."""
    path = Path(path)
    stamp = None

    def refresh():
        nonlocal stamp
        st = path.stat()
        new = (st.st_mtime_ns, st.st_size, st.st_ino)
        if stamp != new:
            show(path)
            stamp = new
        return 1.0

    refresh()
    if "bpy" in sys.modules:
        import bpy

        timers = bpy.app.timers
        timers.register(refresh, first_interval=1.0)

        def stop():
            if timers.is_registered(refresh):
                timers.unregister(refresh)

        return stop

    from PySide import QtCore

    timer = QtCore.QTimer()

    def tick():
        try:
            refresh()
        except Exception as exc:  # noqa: BLE001 - stop the GUI timer on native import failure
            timer.stop()
            print("Workshop watcher stopped", exc)

    timer.timeout.connect(tick)
    timer.start(1000)
    return timer.stop
