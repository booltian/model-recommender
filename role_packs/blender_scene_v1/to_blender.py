"""Build a reply in Blender, to look at it or to keep working on it. Not used for scoring.

  blender --background --factory-startup --python to_blender.py -- reply.json out.blend     (or out.png)
"""
import colorsys
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402

COLORS = {"red": (.8, .08, .06), "orange": (.9, .35, .05), "yellow": (.9, .75, .1), "green": (.12, .5, .15),
          "blue": (.08, .25, .8), "purple": (.4, .12, .6), "white": (.9, .9, .9), "black": (.03, .03, .03),
          "grey": (.35, .35, .35), "brown": (.3, .15, .06)}
MESH = bpy.ops.mesh
ADD = {"box": lambda: MESH.primitive_cube_add(size=1), "sphere": lambda: MESH.primitive_uv_sphere_add(radius=.5),
       "cylinder": lambda: MESH.primitive_cylinder_add(radius=.5, depth=1, vertices=64),
       "cone": lambda: MESH.primitive_cone_add(radius1=.5, depth=1, vertices=64)}


def build(reply: str) -> dict:
    """Replace everything in the open file by the scene of this reply; returns {name: Blender object}."""
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    made = {}
    for n, (name, thing) in enumerate(check.read(reply).items()):
        ADD[thing.shape]()
        o = bpy.context.object
        o.name, o.location, o.scale = name, thing.at, thing.size
        material = bpy.data.materials.new(name)
        plain = colorsys.hsv_to_rgb(n * .618 % 1, .35, .7)  # no colour asked for: tell neighbours apart
        material.diffuse_color = (*COLORS.get(thing.color, plain), 1)
        o.data.materials.append(material)
        made[name] = o
    bpy.context.view_layer.update()
    return made


def render(path: str, width: int = 640, height: int = 480) -> None:
    """A quick Workbench picture from the front right, with the whole scene in view."""
    scene = bpy.context.scene
    corners = [o.matrix_world @ Vector(c) for o in scene.objects if o.type == "MESH" for c in o.bound_box]
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.rotation_euler = Vector((.45, -1, .55)).to_track_quat("Z", "Y").to_euler()
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_cavity = scene.display.shading.show_shadows = True
    bpy.context.view_layer.update()
    camera.location, _ = camera.camera_fit_coords(bpy.context.evaluated_depsgraph_get(), [v for c in corners for v in c])
    camera.location += camera.rotation_euler.to_matrix() @ Vector((0, 0, .15 * camera.location.length))
    camera.data.clip_end = 10000
    scene.render.filepath = str(Path(path).resolve())
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    source, target = sys.argv[sys.argv.index("--") + 1:]
    build(Path(source).read_text(encoding="utf-8"))
    if target.endswith(".png"):
        render(target)
    else:
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(target).resolve()))
