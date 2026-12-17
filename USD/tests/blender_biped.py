"""The biped inside Blender: move controls and properties only, let the add-on's handlers do the rest,
and compare where the bones end up with the matrices recorded in Maya.

    blender -b --factory-startup --python-exit-code 1 --python tests/blender_biped.py [-- image_folder]
"""
import os
import shutil
import sys
import tempfile
import time

import bpy
import numpy
from mathutils import Euler, Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'blender'), os.path.join(ROOT, 'tests')]

import mutant_usd_blender as addon                              # noqa: E402
import hat                                                      # noqa: E402
import recorded                                                 # noqa: E402
from mutant_usd_blender import build, live                      # noqa: E402
from mutant_usd_blender.names import ORDERS, TRS                # noqa: E402
from mutant_usd import rig_stage                                # noqa: E402
from mutant_usd.host import MutantRig                           # noqa: E402

IMAGES = sys.argv[sys.argv.index('--') + 1] if '--' in sys.argv else None


def set_plug(obj, places, plug, value):
    """Set a Maya plug through the Blender property an artist would touch."""
    kind, name, key, index = places[plug]
    owner = obj.pose.bones[name] if name else obj
    if kind == 'transform':
        getattr(owner, key)[index] = value
    elif kind == 'order':
        owner.rotation_mode = ORDERS[int(value)]
    else:
        owner[key] = int(value) if isinstance(owner[key], int) else value
        owner.update_tag() if not name else obj.update_tag()


def find_places(obj):
    """{Maya plug: where it lives in Blender}"""
    rig, links, places = live.link_of(obj).rig, obj['mutant_links'].to_dict(), {}
    for control, channels in rig.channels.items():
        for channel, info in channels.items():
            plug = tuple(info['plug'])
            if channel in TRS:
                path, index = TRS[channel]
                if plug[0] == control:
                    places[plug] = ('transform', control, path, index)
            elif channel == 'RotateOrder':
                places[plug] = ('order', control, None, None)
            elif channel in links.get(control, {}):
                places[plug] = ('property',) + tuple(links[control][channel][:2]) + (None,)
    return places


def bone_errors(obj, reference, index):
    """Worst distance, at human size, between evaluated bones and Maya."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    errors = []
    for (node, _), theirs in zip(reference['plugs'], reference['values'][index]):
        want = build.matrix(theirs)
        size = max(1.0, max(column.to_3d().length for column in want.col[:3]))      # blown up by global scale
        bone = evaluated.pose.bones[node]
        errors.append(((bone.matrix.translation - want.translation).length / size, node))
        if bone.bone.use_deform:                        # the limb axis too: Maya X is the bone's Y
            mine, axis = bone.matrix.col[1].to_3d().normalized(), want.col[0].to_3d().normalized()
            errors.append((min((mine - axis).length, (mine + axis).length), node + ' axis'))
    return max(errors)


def body():
    return bpy.data.objects.get('Body') or bpy.data.objects['Body_Geo']


class Skin(object):
    """The vertices of the body as Blender deforms them, against the joint matrices of Maya doing the same."""

    def __init__(self, obj, reference):
        self.body = body()
        rig = live.link_of(obj).rig
        self.points = numpy.array([tuple(v.co) + (1.0,) for v in self.body.data.vertices])
        self.weights = {}
        for vertex in self.body.data.vertices:
            for group in vertex.groups:
                self.weights.setdefault(self.body.vertex_groups[group.group].name, []).append((vertex.index, group.weight))
        self.inverse = {j['name']: numpy.linalg.inv(numpy.array(j['bind']).reshape(4, 4)) for j in rig.joints}
        self.row = {node: i for i, (node, _) in enumerate(reference['plugs'])}

    def error(self, matrices):
        """(worst, mean) distance in cm at human size"""
        want, total, size = numpy.zeros((len(self.points), 3)), numpy.zeros(len(self.points)), 1.0
        for joint, pairs in self.weights.items():
            m = numpy.array(matrices[self.row[joint]]).reshape(4, 4)
            size = max(size, numpy.linalg.norm(m[:3, :3], axis=1).max())
            index, weight = (numpy.array(column) for column in zip(*pairs))
            moved = self.points[index] @ self.inverse[joint] @ m
            want[index] += moved[:, :3] * weight[:, None]
            total[index] += weight
        want /= total[:, None]
        mesh = self.body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        flat = numpy.empty(len(self.points) * 3, dtype=numpy.float32)
        mesh.vertices.foreach_get('co', flat)
        away = numpy.linalg.norm(flat.reshape(-1, 3) - want, axis=1) / size
        return float(away.max()), float(away.mean())


def render(obj, name, samples=16):
    """Picture of the rig: body in EEVEE plus the visible control curves as geometry."""
    scene = bpy.context.scene
    if not scene.camera:
        camera = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
        scene.collection.objects.link(camera)
        scene.camera = camera
        camera.data.lens = 60
        camera.location = (2.6, -4.6, 1.5)
        camera.rotation_euler = (Vector((0, 0, 0.88)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
        for place, power in (((3, -4, 4), 260), ((-4, -2, 2.5), 90), ((0, 4, 3), 160)):
            light = bpy.data.objects.new('Light', bpy.data.lights.new('Light', 'AREA'))
            light.data.energy, light.data.size = power, 3.0
            light.location = place
            light.rotation_euler = (Vector((0, 0, 1)) - light.location).to_track_quat('-Z', 'Y').to_euler()
            scene.collection.objects.link(light)
        scene.world = bpy.data.worlds.new('World')
        scene.world.color = (0.05, 0.05, 0.06)
        scene.render.resolution_x, scene.render.resolution_y = 900, 1000
        scene.eevee.taa_render_samples = samples
        clay = bpy.data.materials.new('Clay')
        clay.use_nodes = True
        clay.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.35, 0.42, 0.5, 1)
        clay.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value = 0.55
        body().data.materials.append(clay)
    drawn = []
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    for bone in evaluated.pose.bones:
        if not bone.custom_shape or bone.hide:
            continue
        source = bone.custom_shape.data
        curve = bpy.data.curves.new('draw', 'CURVE')
        curve.dimensions, curve.bevel_depth = '3D', 0.0022
        place = evaluated.matrix_world @ bone.matrix
        for edge in source.edges:
            line = curve.splines.new('POLY')
            line.points.add(1)
            for point, vertex in zip(line.points, edge.vertices):
                point.co = (*(place @ source.vertices[vertex].co), 1.0)
        color = tuple(bone.color.custom.normal)
        material = bpy.data.materials.get('line%s' % (color,)) or bpy.data.materials.new('line%s' % (color,))
        material.use_nodes = True
        shader = material.node_tree.nodes['Principled BSDF']
        shader.inputs['Emission Color'].default_value = (*color, 1)
        shader.inputs['Emission Strength'].default_value = 1.5
        shader.inputs['Base Color'].default_value = (0, 0, 0, 1)
        curve.materials.append(material)
        line_object = bpy.data.objects.new('draw', curve)
        scene.collection.objects.link(line_object)
        drawn.append(line_object)
    scene.render.filepath = os.path.join(IMAGES, name + '.png')
    bpy.ops.render.render(write_still=True)
    for line_object in drawn:
        bpy.data.objects.remove(line_object)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon.register()
    work = tempfile.mkdtemp()
    for name in ('biped.usd', 'biped_body.usd'):
        shutil.copy(recorded.example(name), work)
    start = time.time()
    bpy.ops.mutant.import_usd_rig(filepath=os.path.join(work, 'biped_body.usd'))
    obj = bpy.context.object
    for name in ('biped.usd', 'biped_body.usd'):        # the .blend has to do without them
        os.remove(os.path.join(work, name))
    print('import {:.2f} s, {} bones'.format(time.time() - start, len(obj.pose.bones)))
    failed = []
    poses(obj, recorded.load(), failed)
    obj = undo(obj, failed)
    keyframes(obj, failed)
    film(obj, work, failed)
    rotation_modes(obj, failed)
    twins(obj, failed)
    bad_files(work, failed)
    again(obj, hat.write(work), failed)
    reopen(obj, work, failed)
    shot(failed)
    character(work, failed)
    breathing(failed)
    for title, name in (('built the SN way', 'biped_sn'), ('game template, with a face', 'game')):
        print(title)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mutant.import_usd_rig(filepath=recorded.example(name + '.usd'))
        poses(bpy.context.object, recorded.load(name), failed)
    shutil.rmtree(work)
    if failed:
        raise SystemExit('failed: {}'.format(failed))
    print('all good')


def poses(obj, reference, failed):
    """Every pose recorded in Maya, through the properties an artist touches."""
    places, skin = find_places(obj), Skin(obj, reference)
    lost = {tuple(plug) for _, pose in reference['poses'] for plug, _ in pose} - set(places)
    if lost:
        raise SystemExit('no property in Blender for {} Maya channels: {}'.format(len(lost), sorted(lost)[:20]))
    worst = [0.0, 0.0, 0.0]
    for index, (name, pose) in enumerate(reference['poses']):
        bpy.ops.mutant.reset_pose()
        for plug, value in pose:
            set_plug(obj, places, tuple(plug), value)
        start = time.time()
        bpy.context.view_layer.update()                 # what Blender does after any edit
        spent = time.time() - start
        error = bone_errors(obj, reference, index)
        body = skin.error(reference['values'][index])
        worst = [max(pair) for pair in zip(worst, (error[0], *body))]
        print('  {:13s} bones {:.5f} ({}), skin {:.5f} cm, mean {:.5f}  {:.0f} ms'.format(
            name, error[0], error[1], *body, spent * 1000))
        if max(error[0], body[0]) > reference['limits'].get(name, 0.05):
            failed.append(name)
        if IMAGES and name in ('rest', 'full_3', 'arms_fk'):
            render(obj, name)
    print('worst of {} poses: bones {:.5f}, skin {:.5f} cm, mean {:.5f}'.format(len(reference['poses']), *worst))


def wrist(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return evaluated.pose.bones['L_Elbow_Bnd_3_Bnd'].matrix.translation.copy()


def undo(obj, failed):
    """Move, undo, redo, undo, and make the same move again by hand."""
    bpy.ops.mutant.reset_pose()
    bpy.context.view_layer.update()
    name, rest = obj.name, wrist(obj)
    bpy.ops.ed.undo_push(message='rest')
    obj.pose.bones['L_Wrist_Ik_Ctrl'].location[0] = -25.0
    obj['L_Shoulder.Switch_IK_FK'] = 0.0
    obj.update_tag()
    bpy.context.view_layer.update()
    moved = wrist(obj)
    bpy.ops.ed.undo_push(message='moved')
    off = []
    for step, want in ((bpy.ops.ed.undo, rest), (bpy.ops.ed.redo, moved), (bpy.ops.ed.undo, rest)):
        step()
        obj = bpy.data.objects[name]
        bpy.context.view_layer.update()
        off.append((wrist(obj) - want).length)
    obj.pose.bones['L_Wrist_Ik_Ctrl'].location[0] = -25.0
    obj['L_Shoulder.Switch_IK_FK'] = 0.0
    obj.update_tag()
    bpy.context.view_layer.update()
    off.append((wrist(obj) - moved).length)
    print('  undo, redo, undo, same move again: {} cm away'.format(', '.join('{:.5f}'.format(v) for v in off)))
    if (moved - rest).length < 10.0 or max(off) > 0.001:
        failed.append('undo')
    return obj                                          # undo replaces the objects


def film(obj, work, failed):
    """A rendered animation shows each frame's own pose, not the one before."""
    scene = bpy.context.scene
    if not scene.camera:
        scene.camera = bpy.data.objects.new('Film', bpy.data.cameras.new('Film'))
        scene.collection.objects.link(scene.camera)
    scene.camera.location, scene.camera.rotation_euler = (0.0, -5.0, 1.0), (1.5708, 0.0, 0.0)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = 200
    scene.render.image_settings.file_format = 'PNG'
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 20, 19
    scene.render.filepath = os.path.join(work, 'film_')
    bpy.ops.render.render(animation=True)
    for frame in (1, 20):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        scene.render.filepath = os.path.join(work, 'still_{:04d}.png'.format(frame))
        bpy.ops.render.render(write_still=True)

    def pixels(name):
        image = bpy.data.images.load(os.path.join(work, name))
        values = numpy.empty(len(image.pixels), dtype=numpy.float32)
        image.pixels.foreach_get(values)
        bpy.data.images.remove(image)
        return values
    same = max(float(numpy.abs(pixels('film_' + n) - pixels('still_' + n)).max()) for n in ('0001.png', '0020.png'))
    apart = float(numpy.abs(pixels('film_0001.png') - pixels('film_0020.png')).max())
    print('  film: {:.3f} different from stills, its frames {:.3f} from each other'.format(same, apart))
    if same > 0.02 or apart < 0.2:
        failed.append('film')


def keyframes(obj, failed):
    """Animate the IK hand and the IK/FK switch with normal keyframes and play."""
    bpy.ops.mutant.reset_pose()
    scene, hand = bpy.context.scene, obj.pose.bones['L_Wrist_Ik_Ctrl']
    switch = 'L_Shoulder.Switch_IK_FK'
    for frame, x, ik in ((1, 0.0, 0.0), (20, -25.0, 0.0), (30, -25.0, 1.0)):
        hand.location[0] = x
        hand.keyframe_insert('location', index=0, frame=frame)
        obj[switch] = ik
        obj.keyframe_insert('["{}"]'.format(switch), frame=frame)
    where, start = {}, time.time()
    for frame in range(1, 31):
        scene.frame_set(frame)
        where[frame] = wrist(obj)
    print('  playback {:.0f} ms a frame'.format((time.time() - start) / 30 * 1000))
    moved, back = (where[20] - where[1]).length, (where[30] - where[1]).length
    print('  keyframes: the wrist travels {:.1f} cm in IK; with the switch on FK it is {:.2f} cm from rest'.format(moved, back))
    if moved < 10.0 or back > 1.0:
        failed.append('keyframes')


def rotation_modes(obj, failed):
    """A control turned in quaternions, axis and angle or another order moves the arm the same."""
    bone, scene = obj.pose.bones['L_Shoulder_Fk_Ctrl'], bpy.context.scene
    scene.frame_set(30)                                         # the switch is on FK there
    own, turn = bone.rotation_mode, Euler((0.3, -0.5, 0.8), 'XYZ').to_quaternion()
    found = []
    for mode in (own, 'QUATERNION', 'AXIS_ANGLE', 'ZYX', 'YXZ'):
        bone.rotation_mode = mode
        if mode == 'QUATERNION':
            bone.rotation_quaternion = turn
        elif mode == 'AXIS_ANGLE':
            axis, angle = turn.to_axis_angle()
            bone.rotation_axis_angle = (angle, *axis)
        else:
            bone.rotation_euler = turn.to_euler(mode)
        bpy.context.view_layer.update()
        found.append(wrist(obj))
    bone.rotation_mode = own
    bone.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    moved, apart = (found[0] - wrist(obj)).length, max((f - found[0]).length for f in found)
    print('  rotation modes: the arm moves {:.1f} cm, modes agree to {:.5f}'.format(moved, apart))
    if apart > 0.001 or moved < 10.0:
        failed.append('rotation modes')


def bad_files(work, failed):
    """What is not a rig is refused with a message, and leaves nothing behind."""
    before = len(bpy.data.objects)
    from pxr import Usd
    plain, broken = os.path.join(work, 'plain.usda'), os.path.join(work, 'broken.usd')
    Usd.Stage.CreateInMemory().Export(plain)
    with open(broken, 'w') as handle:
        handle.write('not usd')
    for path in (plain, broken, os.path.join(work, 'missing.usd')):
        try:
            bpy.ops.mutant.import_usd_rig(filepath=path)
            failed.append('accepted ' + path)
        except RuntimeError as error:                           # how an operator's report arrives in Python
            if 'Could not import the rig' not in str(error):
                failed.append('refused with: {}'.format(error))
    if len(bpy.data.objects) != before:
        failed.append('leftovers of a bad file')
    print('  bad files: refused')


def again(obj, path, failed):
    """A second import, of a character with two meshes and with the first rig still in pose mode."""
    mine = wrist(obj)
    if bpy.ops.mutant.import_usd_rig(filepath=path) != {'FINISHED'}:
        failed.append('second import')
    other = bpy.context.object
    other.pose.bones['COG_Ctrl'].location[1] = -10.0
    bpy.context.view_layer.update()
    print('  second import: {}, the first rig moved {:.5f}'.format(other.name, (wrist(obj) - mine).length))
    if other == obj or (wrist(obj) - mine).length > 1e-5:
        failed.append('second import')
    box = bpy.data.objects['Hat'].evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    apart = max((v.co - Vector(p) - Vector((0.0, -10.0, 0.0))).length for v, p in zip(box.vertices, hat.corners()))
    uvs = [tuple(uv.vector) for uv in box.uv_layers['st'].uv]
    print('  second mesh: on the head to {:.5f} cm, {} uvs'.format(apart, len(uvs)))
    if apart > 0.01 or uvs != [(0, 0), (1, 0), (1, 1), (0, 1)] * 6:
        failed.append('second mesh')
    bpy.context.view_layer.objects.active = obj
    bpy.data.armatures.remove(other.data)


def twins(obj, failed):
    """A copy of the character in the same scene has a life of its own."""
    scene = bpy.context.scene
    scene.frame_set(1)
    other = obj.copy()
    scene.collection.objects.link(other)
    other.animation_data_clear()
    bpy.context.view_layer.update()
    mine, theirs = wrist(obj), wrist(other)
    other.pose.bones['L_Wrist_Ik_Ctrl'].location[0] = -25.0
    other['L_Shoulder.Switch_IK_FK'] = 0.0
    other.update_tag()
    bpy.context.view_layer.update()
    still, moved = (wrist(obj) - mine).length, (wrist(other) - theirs).length
    print('  twins: the copy moves {:.1f} cm, the first one {:.5f}'.format(moved, still))
    if still > 0.001 or moved < 10.0:
        failed.append('twins')
    bpy.data.objects.remove(other)


def shot(failed):
    """The character linked into another file with a library override, which is how films use it."""
    with tempfile.TemporaryDirectory() as work:
        asset, scene_file = os.path.join(work, 'asset.blend'), os.path.join(work, 'shot.blend')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        hero = bpy.data.collections.new('Hero')
        bpy.context.scene.collection.children.link(hero)
        bpy.context.view_layer.active_layer_collection = bpy.context.view_layer.layer_collection.children['Hero']
        bpy.ops.mutant.import_usd_rig(filepath=recorded.saved('character.usd'))
        bpy.ops.object.mode_set(mode='OBJECT')
        bpy.ops.wm.save_as_mainfile(filepath=asset)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(asset, link=True) as (_, wanted):
            wanted.collections = ['Hero']
        scene = bpy.context.scene
        bpy.data.collections['Hero'].override_hierarchy_create(scene, bpy.context.view_layer, do_fully_editable=True)

        def rig():
            return next(o for o in scene.objects if o.type == 'ARMATURE')

        faces = []

        def reach(x):
            obj = rig()
            obj.pose.bones['L_Wrist_Ik_Ctrl'].location[0] = x
            obj.pose.bones['Head_Ctrl'].location[0] = x / -5.0
            bpy.context.view_layer.update()
            faces.append(chin(obj))
            return wrist(obj)
        bpy.context.view_layer.update()
        rig()['L_Shoulder.Switch_IK_FK'] = 0.0
        rig().update_tag()
        near, far = reach(0.0), reach(-25.0)
        bpy.ops.wm.save_as_mainfile(filepath=scene_file)
        bpy.ops.wm.open_mainfile(filepath=scene_file)
        scene = bpy.context.scene
        kept, back = (reach(-25.0) - far).length, (reach(0.0) - near).length
        moved = (far - near).length
        print('  linked in a shot: the wrist moves {:.1f} cm, after reopening {:.5f} and {:.5f} away'.format(moved, kept, back))
        if moved < 10.0 or kept > 0.001 or back > 0.001:
            failed.append('linked in a shot')
        near, far, kept, back = faces
        moved, off = numpy.abs(far - near).max(), max(numpy.abs(far - kept).max(), numpy.abs(near - back).max())
        print('  and its blend shapes {:.2f} cm, after reopening {:.5f} away'.format(moved, off))
        if moved < 6.0 or off > 0.001:
            failed.append('blend shapes in a shot')
        bpy.ops.wm.read_factory_settings(use_empty=True)        # let go of the files


def chin(obj):
    """Every point of the Chin of this rig, the mesh with blend shapes"""
    body = next(o for o in bpy.context.scene.objects if o.parent == obj and o.name.startswith('Chin'))
    evaluated = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    flat = numpy.empty(len(evaluated.data.vertices) * 3, dtype=numpy.float32)
    evaluated.data.vertices.foreach_get('co', flat)
    return flat


def face(obj, work, failed):
    """Blend shapes in a film and in a second copy of the character, and the materials"""
    scene, turn, head = bpy.context.scene, obj.pose.bones['COG_Ctrl'], obj.pose.bones['Head_Ctrl']
    for frame, value in ((1, 0.0), (20, -0.5)):
        turn.rotation_euler[2] = value
        turn.keyframe_insert('rotation_euler', index=2, frame=frame)
    film(obj, work, failed)
    obj.animation_data_clear()
    bpy.ops.mutant.reset_pose()
    bpy.context.view_layer.update()
    bpy.ops.object.mode_set(mode='OBJECT')
    for other in scene.objects:
        other.select_set(other == obj or other.parent == obj)
    bpy.ops.object.duplicate()
    copy = next(o for o in scene.objects if o.type == 'ARMATURE' and o != obj)
    bpy.context.view_layer.update()
    mine, theirs = chin(obj), chin(copy)
    copy.pose.bones['Head_Ctrl'].location[0] = 4.0
    bpy.context.view_layer.update()
    still, moved = numpy.abs(chin(obj) - mine).max(), numpy.abs(chin(copy) - theirs).max()
    print('  blend shapes of a copy: {:.2f} cm, of the first one {:.5f}'.format(moved, still))
    if still > 1e-4 or moved < 5.0:                     # 4 cm of the head and what the shape adds
        failed.append('blend shapes of a copy')
    mesh = bpy.data.objects['Chin'].data
    names = [mesh.materials[p.material_index].name for p in mesh.polygons]
    color = [round(v, 3) for v in mesh.materials['Skin_Mat'].node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value]
    print('  materials: {} on {} and {} faces, {}'.format(sorted(set(names)), names.count('Skin_Mat'), names.count('Beard_Mat'), color))
    if names != ['Skin_Mat'] * 60 + ['Beard_Mat'] * (len(names) - 60) or color != [0.8, 0.5, 0.4, 1.0]:
        failed.append('materials')


def character(work, failed):
    """Meshes exported with the rig, against the points Maya gives."""
    from pxr import Usd
    path = recorded.saved('character.usd')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mutant.import_usd_rig(filepath=path)
    obj, theirs = bpy.context.object, recorded.character()
    places, worst = find_places(obj), {name: (0.0, '') for name in theirs['points']}
    for index, (pose_name, pose) in enumerate(theirs['poses']):
        bpy.ops.mutant.reset_pose()
        for plug, value in pose:
            set_plug(obj, places, tuple(plug), value)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        size = max(1.0, max(column.to_3d().length for bone in obj.evaluated_get(depsgraph).pose.bones
                            if bone.bone.use_deform for column in bone.matrix.col[:3]))
        for name, rows in theirs['points'].items():
            mesh = bpy.data.objects[name].evaluated_get(depsgraph).data
            flat = numpy.empty(len(mesh.vertices) * 3, dtype=numpy.float32)
            mesh.vertices.foreach_get('co', flat)
            away = flat.reshape(-1, 3)[::theirs['step'].get(name, 1)] - numpy.array(rows[index]).reshape(-1, 3)
            worst[name] = max(worst[name], (float(numpy.linalg.norm(away, axis=1).max()) / size, pose_name))
            if pose_name == 'spine' and numpy.abs(away).max() > 0.02:           # nothing is stretched in this one
                failed.append('character {} in {}'.format(name, pose_name))
    bpy.ops.mutant.reset_pose()
    bpy.context.view_layer.update()
    for source in rig_stage.meshes(Usd.Stage.Open(path)):
        name, limit = source['name'], 2.0 if source['dual'] else 0.02       # they treat stretched joints their own way
        mesh = bpy.data.objects[name].data
        normals, kind = source['normals']
        if kind == 'vertex':
            normals = [normals[i] for i in source['indices']]
        turned = max((mine.vector - Vector(n)).length for mine, n in zip(mesh.corner_normals, normals))
        print('  {:7s} {:.5f} cm from Maya in {} poses ({}), normals {:.4f} away{}'.format(
            name, worst[name][0], len(theirs['poses']), worst[name][1], turned, ', dual quaternions' if source['dual'] else ''))
        if worst[name][0] > limit or turned > 0.01:
            failed.append('character ' + name)
    face(obj, work, failed)


def breathing(failed):
    """A spine that moves by itself: the bones at other frames, against the solver."""
    path = recorded.example('minotaur.usd')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mutant.import_usd_rig(filepath=path)
    scene, obj, rig, rest = bpy.context.scene, bpy.context.object, MutantRig.open(path), None
    plug = next(tuple(info['plug']) for attrs in rig.channels.values() for name, info in attrs.items() if name == 'BreathAuto')
    set_plug(obj, find_places(obj), plug, 1.0)
    rig.solver.set(*plug, 1.0)
    for frame in (0, 10, 27, 175):
        scene.frame_set(frame)
        rig.set_time(frame / scene.render.fps)
        rig.evaluate()
        bones = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones
        exact = {j['name']: Vector(rig.joint(j['name'])[12:15]) for j in rig.joints}
        rest = rest or exact
        worst = max((bones[name].head - at).length for name, at in exact.items())
        moved = max((at - rest[name]).length for name, at in exact.items())
        print('  breath at frame {}: moved {:.3f} cm, bones {:.5f} cm away'.format(frame, moved, worst))
        if worst > 0.01 or (frame and moved < 0.01):
            failed.append('breath at frame {}'.format(frame))


def reopen(obj, work, failed):
    """Save, open again, and the rig still works."""
    scene = bpy.context.scene
    scene.frame_set(20)
    before, name = wrist(obj), obj.name
    path = os.path.join(work, 'rig.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    obj = bpy.data.objects[name]
    bpy.context.scene.frame_set(1)
    bpy.context.scene.frame_set(20)
    off = (wrist(obj) - before).length
    print('  reopened .blend: {:.5f} cm away from before, {:.1f} MB'.format(off, os.path.getsize(path) / 1e6))
    if off > 0.001:
        failed.append('reopen')


main()
