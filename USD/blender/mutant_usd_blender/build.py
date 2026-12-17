"""Build the armature, control shapes, channels and meshes of a rig."""
import glob
import os
import re
from math import radians

import bpy
import numpy
from mathutils import Matrix, Vector

from mutant_usd import rig_stage
from mutant_usd.host import MutantRig

from . import live
from .names import ORDERS, SPACE, TRS, TURN

LOCKS = {'location': 'lock_location', 'rotation_euler': 'lock_rotation', 'scale': 'lock_scale'}
# a bone points down its Y axis, a Maya joint down its X (or away from it, on mirrored limbs)
ALONG_X = {1: Matrix(((0, 1, 0, 0), (-1, 0, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))),
           -1: Matrix(((0, -1, 0, 0), (1, 0, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)))}


def matrix(values):
    """16 floats, row vectors -> mathutils Matrix (column vectors)."""
    return Matrix((values[0:4], values[4:8], values[8:12], values[12:16])).transposed()


def rest_of(m):
    """Nearest matrix a bone can rest at: no scale, no mirroring."""
    location, rotation, _ = m.decompose()
    return Matrix.Translation(location) @ rotation.to_matrix().to_4x4()


def import_rig(path, name=None):
    """Read a rig file and return its armature object, ready to animate."""
    from pxr import Usd
    stage = Usd.Stage.Open(str(path))
    content = rig_stage.load(stage)
    rig = MutantRig(content)
    name = name or rig.name
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    try:
        _fill(obj, rig, content, stage)
    except Exception:
        if obj.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.data.armatures.remove(data)         # and the object with it: half a rig is of no use
        raise
    return obj


def _fill(obj, rig, content, stage):
    obj.matrix_world = Matrix.Rotation(radians(90.0), 4, 'X') @ Matrix.Scale(0.01, 4)
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    live.keep(obj, content)
    obj['mutant_live'] = True
    _keep_in_shots(obj, 'mutant_live')
    _bones(obj, rig)
    _channels(obj, rig)
    _controls(obj, rig)
    _meshes(obj, rig, stage)
    bpy.context.view_layer.update()
    live.attach(obj, rig)
    live.sync(obj, force=True)


def _bones(obj, rig):
    data = obj.data
    bind = {j['name']: matrix(j['bind']) for j in rig.joints}
    children = {}
    for joint in rig.joints:
        children.setdefault(joint['parent'], []).append(joint['name'])
    controls = data.collections.new('Controls')
    guides = data.collections.new('Guides')
    deform = data.collections.new('Bind Joints')
    spaces = data.collections.new('Spaces')
    bpy.ops.object.mode_set(mode='EDIT')

    def add(name, m, length, collection, use_deform):
        bone = data.edit_bones.new(name)
        bone.tail = (0.0, length, 0.0)
        bone.matrix = m
        bone.length = length
        bone.use_deform = use_deform
        collection.assign(bone)
        return bone
    for joint in rig.joints:
        name = joint['name']
        here = bind[name].translation
        near = [bind[k].translation - here for k in children.get(name, ())]
        if not near and joint['parent']:
            near = [(here - bind[joint['parent']].translation) * 0.5]
        ahead = max(near, key=lambda v: v.length) if near else Vector((0.0, 0.0, 0.0))
        rest = rest_of(bind[name])
        way = -1 if ahead.dot(rest.col[0].to_3d()) < 0.0 else 1
        length = max(ahead.length, 1.0)
        space = add(SPACE + name, rest @ ALONG_X[way], length, spaces, False)
        add(name, rest @ ALONG_X[way], length, deform, True).parent = space
    for control, info in rig.controls.items():
        rest = rest_of(matrix(info['rest']))
        space = add(SPACE + control, rest, 1.0, spaces, False)
        turn = add(TURN + control, rest, 1.0, spaces, False)
        turn.parent = space
        bone = add(control, rest, 1.0, guides if info.get('guide') else controls, False)
        bone.parent = turn
        bone.hide_select = bool(info.get('guide'))
    bpy.ops.object.mode_set(mode='POSE')
    spaces.is_visible = False
    deform.is_visible = False


def _controls(obj, rig):
    """Draw each control with its Maya curves."""
    shapes = bpy.data.collections.new(obj.name + ' Shapes')
    bpy.context.scene.collection.children.link(shapes)
    bpy.context.view_layer.layer_collection.children[shapes.name].exclude = True
    for name, info in rig.controls.items():
        points, edges = [], []
        for curve in info['curves']:
            start, count = len(points), len(curve['points'])
            points += curve['points']
            edges += [(start + i, start + i + 1) for i in range(count - 1)]
            if curve['closed']:
                edges.append((start + count - 1, start))
        mesh = bpy.data.meshes.new('WGT_' + name)
        mesh.from_pydata(points, edges, [])
        widget = bpy.data.objects.new('WGT_' + name, mesh)
        shapes.objects.link(widget)
        bone = obj.pose.bones[name]
        bone.custom_shape = widget
        bone.use_custom_shape_bone_size = False
        bone.custom_shape_wire_width = 2.0
        bone.color.palette = 'CUSTOM'
        bone.color.custom.normal = info['color']
        bone.color.custom.select = (1.0, 1.0, 1.0)
        bone.color.custom.active = (0.6, 1.0, 0.6)


def holder_name(node):
    """Arm settings live on a network node in Maya; here on the object, under a readable name."""
    return re.sub(r'(_Jnt_Switch|_Attrs)?(_Loc)?(_Data)?$', '', node.split('|')[-1])


def _channels(obj, rig):
    """Lock what Maya locks, add every other channel as a custom property.

    A property that belongs to one control goes on its bone. One that is shown on
    several (IK/FK switch, bendy settings) is stored once, on the object."""
    links = {}                  # {bone: {channel: [bone holding it or '', property name, section]}}
    taken = {}                  # property name on the object -> plug
    for control, channels in rig.channels.items():
        if control not in rig.controls:
            continue
        bone = obj.pose.bones[control]
        bone.rotation_mode = ORDERS[int(rig.solver.input_value(control, 'rotateOrder'))]
        for channel, (path, index) in TRS.items():
            own = channels.get(channel)
            own = own if own and own['plug'][0] == control else None
            getattr(bone, LOCKS[path])[index] = own is None
            if own:
                getattr(bone, path)[index] = own['default']
        shown = {}
        for channel, info in channels.items():
            node, plug = info['plug']
            if channel in TRS or channel in ('RotateOrder', 'visibility'):
                continue
            if node == control:
                owner, key = bone, channel
            else:
                owner, key = obj, '{}.{}'.format(holder_name(node), plug)
                if taken.setdefault(key, (node, plug)) != (node, plug):
                    raise ValueError('two different settings would both be called ' + key)
            if key not in owner:
                _property(owner, key, info)
            shown[channel] = ['' if owner is obj else control, key, info.get('section', '')]
        if shown:
            links[control] = shown
    obj['mutant_links'] = links


def _property(owner, key, info):
    whole = info['kind'] in ('enum', 'int', 'bool')
    number = int if whole else float
    owner[key] = number(info['default'])
    options = {'default': owner[key]}
    if 'min' in info:
        options['min'] = options['soft_min'] = number(info['min'])
    if 'max' in info:
        options['max'] = options['soft_max'] = number(info['max'])
    if info['kind'] == 'enum':
        options['items'] = [(str(i), label, '', 0, i) for i, label in enumerate(info['labels'])]
    if info['kind'] == 'angle':
        options['subtype'] = 'ANGLE'
    owner.id_properties_ui(key).update(**options)
    _keep_in_shots(owner, key)


def _keep_in_shots(owner, key):
    """Without this, a shot that links the rig (library override) forgets the value when it is saved."""
    owner.property_overridable_library_set('["{}"]'.format(key), True)


def _per_corner(source, what):
    """One value per corner of each face, or None."""
    values, interpolation = source[what] or (None, None)
    if interpolation in ('vertex', 'varying'):
        return [values[i] for i in source['indices']]
    return values if interpolation == 'faceVarying' else None


def _meshes(obj, rig, stage):
    """Meshes skinned to the skeleton of the rig, in the same stage."""
    if rig.shapes:
        obj[live.SHAPES] = [0.0] * len(rig.shapes)
        _keep_in_shots(obj, live.SHAPES)
    made = {}
    for source in rig_stage.meshes(stage):
        faces, start = [], 0
        for count in source['counts']:
            faces.append(tuple(source['indices'][start:start + count]))
            start += count
        mesh = bpy.data.meshes.new(source['name'])
        mesh.from_pydata([Vector(p) for p in source['points']], [], faces)
        mesh.shade_smooth()
        normals, uvs = _per_corner(source, 'normals'), _per_corner(source, 'uvs')
        if normals:                                     # hard edges, and whatever was edited by hand
            mesh.normals_split_custom_set([tuple(n) for n in normals])
        if uvs:
            mesh.uv_layers.new(name='st').uv.foreach_set('vector', [v for uv in uvs for v in uv])
        body = bpy.data.objects.new(source['name'], mesh)
        bpy.context.collection.objects.link(body)
        body.parent = obj
        groups = [body.vertex_groups.new(name=j) for j in source['joints']]
        for n, (joint, weight) in enumerate(zip(source['influences'], source['weights'])):
            if weight > 0.0:
                groups[joint].add((n // source['size'],), weight, 'REPLACE')
        skin = body.modifiers.new('Skin', 'ARMATURE')
        skin.object, skin.use_deform_preserve_volume = obj, source['dual']
        _shape_keys(obj, rig, body, source)
        for look in source['materials']:
            if look['name'] not in made:
                made[look['name']] = _material(look)
            mesh.materials.append(made[look['name']])
        if source['faces']:
            mesh.polygons.foreach_set('material_index', source['faces'])


def _shape_keys(obj, rig, body, source):
    """Blend shapes, each with a driver that reads its weight from the object of the rig."""
    if not source['shapes']:
        return
    rest = numpy.array(source['points'], dtype=numpy.float32).reshape(-1, 3)
    body.shape_key_add(name='Basis', from_mix=False)
    for shape in source['shapes']:
        key = body.shape_key_add(name=shape['name'], from_mix=False)
        points = rest.copy()
        points[numpy.array(shape['points'], dtype=int)] += numpy.array(shape['offsets'], dtype=numpy.float32).reshape(-1, 3)
        key.data.foreach_set('co', points.ravel())
        key.slider_min, key.slider_max = -10.0, 10.0        # Maya has no limits here
        if shape['node'] not in rig.shapes:
            continue
        driver = key.driver_add('value').driver
        driver.type = 'SUM'                                 # not an expression: those ask for permission to run
        weight = driver.variables.new()
        weight.targets[0].id = obj
        weight.targets[0].data_path = '["{}"][{}]'.format(live.SHAPES, rig.shapes.index(shape['node']))


def _material(look):
    material = bpy.data.materials.new(look['name'])
    material.use_nodes = True
    tree, color = material.node_tree, (*look['color'], 1.0)
    surface = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    for name, value in (('Base Color', color), ('Metallic', look['metallic']), ('Roughness', look['roughness']), ('Alpha', look['opacity'])):
        surface.inputs[name].default_value = value
    material.diffuse_color, material.metallic, material.roughness = (*look['color'], look['opacity']), look['metallic'], look['roughness']
    image = _image(look['texture']) if look['texture'] else None
    if image:
        picture = tree.nodes.new('ShaderNodeTexImage')
        picture.image, picture.location = image, (surface.location.x - 300, surface.location.y)
        tree.links.new(picture.outputs['Color'], surface.inputs['Base Color'])
    return material


def _image(path):
    """An image, or one with many tiles: skin.<UDIM>.png. None, and a message, when it is not in this computer."""
    tiles = sorted(glob.glob(glob.escape(path).replace('<UDIM>', '[0-9]' * 4)))
    if not tiles:
        print('Mutant USD: there is no image at ' + path)
        return None
    if '<UDIM>' not in path:
        return bpy.data.images.load(path, check_existing=True)
    image = bpy.data.images.load(tiles[0], check_existing=False)
    start = path.index('<UDIM>')
    image.source, image.filepath = 'TILED', path
    for tile in tiles:
        number = int(tile[start:start + 4])
        if number not in {t.number for t in image.tiles}:
            image.tiles.new(number)
    return image
