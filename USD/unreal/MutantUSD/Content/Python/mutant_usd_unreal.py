"""Build a Control Rig in Unreal from a rig exported from Mutant Tools as USD.

    import mutant_usd_unreal
    mutant_usd_unreal.import_rig('C:/.../examples/biped_body.usd', '/Game/Biped')

Makes, in that folder: the skeletal mesh with its morph targets, its skeleton and
materials, the compiled rig, a shape library with the control curves, and the
Control Rig: one space (null) and one control per Maya control, the same
channels, and a graph with one node, Mutant Solve, that runs the rig. Importing
again updates those same assets, so the sequences that use them keep their
animation, and the mesh keeps the materials somebody gave it here.
"""
import os
import sys
import tempfile
from math import degrees

import unreal

try:
    import mutant_usd                                           # bundled next to this file
except ImportError:                                             # running from the repository
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *['..'] * 4)))
    import mutant_usd                                           # noqa: F401
from mutant_usd import program, rig_stage, xmath
from mutant_usd.host import MutantRig

ORDERS = ('XYZ', 'YZX', 'ZXY', 'XZY', 'YXZ', 'ZYX')             # Maya rotate order -> EulerRotationOrder
AXES = ('X', 'Y', 'Z')
TRS = [k + a for k in ('translate', 'rotate', 'scale') for a in AXES]
INFLUENCES = 8                                                  # on a point, in a project with its default settings
SOLVE = '/Script/MutantUSD.RigUnit_MutantSolve'
BEGIN = '/Script/ControlRig.RigUnit_BeginExecution'


def import_with_dialog():
    import tkinter
    from tkinter import filedialog
    window = tkinter.Tk()
    window.withdraw()
    path = filedialog.askopenfilename(title='Import Mutant Rig', filetypes=[('USD', '*.usd *.usda *.usdc')])
    window.destroy()
    if path:
        import_rig(path)


def import_rig(path, folder=None):
    """Returns the Control Rig asset."""
    from pxr import Usd
    stage = Usd.Stage.Open(path)
    rig = MutantRig(rig_stage.load(stage), fast=False)
    folder = folder or '/Game/' + rig.name
    with unreal.ScopedSlowTask(5, 'Importing ' + rig.name) as task:
        task.make_dialog(True)
        task.enter_progress_frame(1, 'Skeletal mesh')
        mesh, morphs = import_mesh(stage, rig, folder)
        task.enter_progress_frame(1, 'Control shapes')
        shapes = make_shapes(rig, folder)
        task.enter_progress_frame(1, 'Control Rig')
        path = '{}/CR_{}'.format(folder, rig.name)
        blueprint = existing(path, unreal.ControlRigBlueprint)
        if not blueprint:
            blueprint = unreal.ControlRigBlueprintFactory.create_new_control_rig_asset(path)
        blueprint.set_auto_vm_recompile(False)
        libraries = list(blueprint.get_editor_property('shape_libraries'))
        if shapes not in libraries:
            blueprint.set_editor_property('shape_libraries', libraries + [shapes])
        hierarchy = blueprint.get_hierarchy_controller()
        for key in reversed(blueprint.hierarchy.get_all_keys()):        # children first
            hierarchy.remove_element(key)
        if mesh:
            blueprint.set_preview_mesh(mesh)
            hierarchy.import_bones(mesh.skeleton)
            for morph in morphs:
                hierarchy.add_curve(morph, 0.0)
        channels = make_controls(rig, shapes, hierarchy)
        task.enter_progress_frame(1, 'Compiled rig')
        asset = make_asset(rig, folder, channels, morphs)
        task.enter_progress_frame(1, 'Graph')
        make_graph(blueprint, asset)
        blueprint.set_auto_vm_recompile(True)
        blueprint.recompile_vm()
        for made in [shapes, asset, blueprint] + ([mesh, mesh.skeleton, mesh.physics_asset] if mesh else []):
            if made:
                unreal.EditorAssetLibrary.save_loaded_asset(made, only_if_is_dirty=False)
        if mesh:
            for part in ('Materials', 'Textures'):
                if unreal.EditorAssetLibrary.does_directory_exist('{}/SK_{}/{}'.format(folder, rig.name, part)):
                    unreal.EditorAssetLibrary.save_directory('{}/SK_{}/{}'.format(folder, rig.name, part))
    return blueprint


def transform(m):
    matrix = unreal.Matrix(*[unreal.Plane(*m[r * 4:r * 4 + 4]) for r in range(4)])
    return matrix.transform()


# skeletal mesh ---------------------------------------------------------------------
def import_mesh(stage, rig, folder):
    """(skeletal mesh, {morph target: node with its weight}). Unreal wants one root bone and no mirrored or scaled rest
    pose, so it gets a skeleton made for it."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdSkel, Vt
    sources = rig_stage.meshes(stage)
    if not sources:
        unreal.log_warning('The file has no meshes: the Control Rig will have no bones')
        return None, {}
    name = 'SK_' + rig.name
    path = os.path.join(tempfile.mkdtemp(), name + '.usda')         # Unreal keeps the path, for its Reimport
    out = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageUpAxis(out, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(out, 0.01)
    root = UsdSkel.Root.Define(out, '/' + name)
    out.SetDefaultPrim(root.GetPrim())
    skeleton = UsdSkel.Skeleton.Define(out, '/{}/Skeleton'.format(name))
    tokens, world = {'': 'root'}, {'': xmath.IDENTITY}
    order, rests = ['root'], [xmath.IDENTITY]
    for joint in rig.joints:
        parent = joint['parent'] or ''
        tokens[joint['name']] = tokens[parent] + '/' + joint['name']
        world[joint['name']] = rest = xmath.constraint_rotation(joint['bind'])[:12] + tuple(joint['bind'][12:15]) + (1.0,)
        order.append(tokens[joint['name']])
        rests.append(xmath.mmul(rest, xmath.minv(world[parent])))
    binds = [world['']] + [world[j['name']] for j in rig.joints]
    skeleton.CreateJointsAttr(order)
    skeleton.CreateBindTransformsAttr([Gf.Matrix4d(*m) for m in binds])
    skeleton.CreateRestTransformsAttr([Gf.Matrix4d(*m) for m in rests])
    UsdSkel.BindingAPI.Apply(root.GetPrim())
    place = {joint: number for number, joint in enumerate(['root'] + [j['name'] for j in rig.joints])}
    for look in (look for source in sources for look in source['materials']):
        if look['texture'] and '<UDIM>' not in look['texture'] and not os.path.exists(look['texture']):
            unreal.log_warning('{}: there is no image at {}'.format(look['name'], look['texture']))
            look['texture'] = ''
    looks, morphs = rig_stage.write_materials(out, sources, root.GetPath()), {}
    for source in sources:
        mesh = UsdGeom.Mesh.Define(out, '/{}/{}'.format(name, source['name']))
        mesh.CreatePointsAttr(source['points'])
        mesh.CreateFaceVertexCountsAttr(source['counts'])
        mesh.CreateFaceVertexIndicesAttr(source['indices'])
        mesh.CreateSubdivisionSchemeAttr('none')
        if source['normals']:
            mesh.CreateNormalsAttr(source['normals'][0])
            mesh.SetNormalsInterpolation(source['normals'][1])
        if source['uvs']:
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
                'st', Sdf.ValueTypeNames.TexCoord2fArray, source['uvs'][1]).Set(source['uvs'][0])
        skin = UsdSkel.BindingAPI.Apply(mesh.GetPrim())
        skin.CreateSkeletonRel().SetTargets([skeleton.GetPath()])
        skin.CreateGeomBindTransformAttr(Gf.Matrix4d(1.0))
        size, numbers = source['size'], [place[joint] for joint in source['joints']]
        influences, weights = [numbers[i] for i in source['influences']], list(source['weights'])
        for start in range(0, len(weights), size):
            if not any(weights[start:start + size]):        # a point without weights stays where it is: the root does too
                influences[start], weights[start] = place['root'], 1.0
        skin.CreateJointIndicesPrimvar(False, size).Set(Vt.IntArray(influences))
        skin.CreateJointWeightsPrimvar(False, size).Set(Vt.FloatArray(weights))
        if size > INFLUENCES:
            unreal.log_warning('{} has up to {} joints on a point. Unreal uses the {} biggest, unless Unlimited Bone '
                               'Influences is on in the project'.format(source['name'], size, INFLUENCES))
        if source['dual']:
            unreal.log_warning('{} was made for dual quaternion skinning, Unreal will skin it linearly'.format(source['name']))
        if source['shapes']:
            names = {s['node']: morph_name(s['name'], source['name'], morphs) for s in source['shapes']}
            morphs.update((name, node) for node, name in names.items())
            rig_stage.write_shapes(skin, source['shapes'], names)
        if source['materials']:
            rig_stage.bind_materials(mesh, source, looks)
    out.GetRootLayer().Save()
    assigned = own_materials(folder, name)

    options = unreal.UsdStageImportOptions()
    for key, value in (('import_actors', False), ('import_geometry', True), ('import_skeletal_animations', False),
                       ('import_level_sequences', False), ('import_materials', bool(looks)),
                       ('prim_path_folder_structure', False)):
        options.set_editor_property(key, value)
    task = unreal.AssetImportTask()
    for key, value in (('filename', path), ('destination_path', folder), ('automated', True), ('save', False),
                       ('replace_existing', True), ('options', options)):
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    for made in task.get_objects():
        if isinstance(made, unreal.SkeletalMesh):
            slots, used = list(made.materials), []
            for slot in slots:                              # they come as 0, 1, 2 with MI_<material>, or with none
                label = slot.material_interface.get_name()[3:] if slot.material_interface else ''
                label = label if label in looks else 'No_Material'
                used.append(label)
                label += '_{}'.format(used.count(label)) if used.count(label) > 1 else ''
                slot.material_slot_name = label
                slot.material_interface = assigned.get(label, slot.material_interface)
            made.set_editor_property('materials', slots)
            kept = {str(morph) for morph in unreal.MutantRigLibrary.add_morph_curves(made)}
            lost = sorted(set(morphs) - kept)
            if lost:
                unreal.log_warning('Unreal left out these blend shapes: ' + ', '.join(lost))
            return made, {morph: node for morph, node in morphs.items() if morph in kept}
    raise RuntimeError('Unreal did not make a skeletal mesh out of ' + path)


def morph_name(shape, mesh, taken):
    """Morph targets and curves share their names with the whole character, and capitals do not count."""
    taken = {name.lower() for name in taken}
    for name in [shape, '{}_{}'.format(mesh, shape)] + ['{}_{}_{}'.format(mesh, shape, n) for n in range(2, 100)]:
        if name.lower() not in taken:
            return name


def own_materials(folder, name):
    """{slot: material} of the mesh that an earlier import left there, the ones that did not come with it."""
    path = '{0}/{1}/SkeletalMeshes/{1}'.format(folder, name)
    mesh = unreal.load_asset(path) if unreal.EditorAssetLibrary.does_asset_exist(path) else None
    if not isinstance(mesh, unreal.SkeletalMesh):
        return {}
    imported = ('{}/{}/Materials/'.format(folder, name), '/Engine/', '/USD')
    return {str(slot.material_slot_name): slot.material_interface for slot in mesh.materials
            if slot.material_interface and not slot.material_interface.get_path_name().startswith(imported)}


# controls --------------------------------------------------------------------------
def existing(path, cls):
    """The asset an earlier import left there, to be updated, or None."""
    if not unreal.EditorAssetLibrary.does_asset_exist(path):
        return None
    asset = unreal.load_asset(path)
    if not isinstance(asset, cls):
        raise RuntimeError('{} exists and is not a {}'.format(path, cls.__name__))
    return asset


def own_asset(name, folder, cls):
    return existing(folder + '/' + name, cls) or unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, cls, None)


def make_shapes(rig, folder):
    library = own_asset('Shapes_' + rig.name, folder, unreal.ControlRigShapeLibrary)
    unreal.MutantRigLibrary.start_shape_library(
        library, unreal.load_asset('/ControlRig/Controls/DefaultGizmoLibraryNormalized'))
    for name, info in rig.controls.items():
        points, edges = [], []
        for curve in info['curves']:
            start, count = len(points), len(curve['points'])
            points += [unreal.Vector(*p) for p in curve['points']]
            for i in range(count - 1 + bool(curve['closed'])):
                edges += [start + i, start + (i + 1) % count]
        if points:
            size = max(max(abs(v) for v in (p.x, p.y, p.z)) for p in points)
            unreal.MutantRigLibrary.add_line_shape(library, name, points, edges, min(max(size * 0.008, 0.03), 0.15))
    return library


def make_controls(rig, library, controller):
    """Returns [(channel element name, Maya plug, scale)]"""
    nobody = unreal.RigElementKey()
    made, channels = {}, []
    for name, info in rig.controls.items():
        attrs = rig.channels.get(name, {})
        own = [a for a in TRS if a in attrs and attrs[a]['plug'][0] == name]
        order = int(rig.solver.input_value(name, 'rotateOrder'))
        # the space keeps the axes of Maya, so translate and scale read the same as in there
        m = rig.space(name)
        swapped = tuple(m[r * 4 + c] for r in range(4) for c in (0, 2, 1, 3))
        space = controller.add_null('SPACE_' + name, nobody, transform(swapped))
        settings = unreal.RigControlSettings()
        settings.animation_type = (unreal.RigControlAnimationType.VISUAL_CUE if info.get('guide') else
                                   unreal.RigControlAnimationType.ANIMATION_CONTROL)
        settings.control_type = unreal.RigControlType.EULER_TRANSFORM
        settings.display_name = name
        settings.shape_name = '{}.{}'.format(library.get_name(), name) if info['curves'] else 'Default'
        settings.shape_color = unreal.LinearColor(*info['color'])
        settings.shape_visible = rig.shown(name)
        # read-only from Python, but not as text
        settings.import_text('(PreferredRotationOrder={},bUsePreferredRotationOrder=True,FilteredChannels=({}))'.format(
            ORDERS[order], ','.join(map(channel_filter, own)) if len(own) < 9 else ''))
        rest = {a: attrs[a]['default'] if a in own else (1.0 if a[0] == 's' else 0.0) for a in TRS}
        value = unreal.EulerTransform()
        value.location = [rest['translate' + a] for a in AXES]
        value.scale = [rest['scale' + a] for a in AXES]
        made[name] = controller.add_control(name, space, settings,
                                            unreal.RigHierarchy.make_control_value_from_euler_transform(value))
        if made[name].name != name:
            raise RuntimeError('Unreal renamed {} to {}'.format(name, made[name].name))
    shown = {}                                      # {plug: {control showing it: (name, details)}}
    for name, attrs in rig.channels.items():
        for attr, info in attrs.items():
            if name in made and attr not in TRS and attr not in ('RotateOrder', 'visibility'):
                shown.setdefault(tuple(info['plug']), {})[name] = attr, info
    for (node, plug), places in shown.items():
        # one channel on several controls, like a Maya proxy. It belongs to the one named like the node that holds it
        main = max(places, key=lambda name: len(os.path.commonprefix([name, node])))
        key, scale = make_channel(controller, made[main], *places[main])
        for name in places:
            if name != main:
                controller.add_channel_host(key, made[name])
        channels.append((str(key.name), node + '.' + plug, scale))
    return channels


def channel_filter(attr):
    """translateX -> TranslationX, the name Control Rig gives the channel."""
    if attr.startswith('rotate'):
        return {'X': 'Roll', 'Y': 'Pitch', 'Z': 'Yaw'}[attr[-1]]
    return {'t': 'Translation', 's': 'Scale'}[attr[0]] + attr[-1]


def make_channel(controller, control, attr, info):
    kind, library, scale = info['kind'], unreal.RigHierarchy, 1.0
    low, high, default = info.get('min'), info.get('max'), info['default']
    settings = unreal.RigControlSettings()
    settings.animation_type = unreal.RigControlAnimationType.ANIMATION_CHANNEL
    settings.display_name = attr
    if kind == 'bool' or (kind == 'enum' and len(info['labels']) == 2):
        settings.control_type, convert = unreal.RigControlType.BOOL, lambda v: library.make_control_value_from_bool(bool(v))
        low = high = None
    elif kind in ('enum', 'int'):
        settings.control_type, convert = unreal.RigControlType.INTEGER, lambda v: library.make_control_value_from_int(int(v))
    else:
        if kind == 'angle':
            scale = 1.0 / degrees(1.0)
        settings.control_type = unreal.RigControlType.FLOAT
        convert = lambda v: library.make_control_value_from_float(v / scale)        # noqa: E731
    if low is not None or high is not None:
        settings.limit_enabled = [unreal.RigControlLimitEnabled(low is not None, high is not None)]
        settings.minimum_value = convert(low if low is not None else -1e6)
        settings.maximum_value = convert(high if high is not None else 1e6)
    key = controller.add_animation_channel(attr, control, settings)
    hierarchy = controller.get_hierarchy()
    for kind_of_value in (unreal.RigControlValueType.INITIAL, unreal.RigControlValueType.CURRENT):
        hierarchy.set_control_value(key, convert(default), kind_of_value)
    return key, scale


def make_asset(rig, folder, channels, morphs):
    asset = own_asset('Rig_' + rig.name, folder, unreal.MutantRigAsset)
    path = os.path.join(tempfile.mkdtemp(), rig.name + '.mrig')
    with open(path, 'wb') as handle:
        handle.write(program.compile_rig(rig.solver))
    if not asset.load_program(path):
        raise RuntimeError('This build of the plugin does not read the compiled rig')
    joints = []
    for joint in rig.joints:
        item = unreal.MutantRigJoint()
        inverse = xmath.minv(joint['bind'])
        item.bone = joint['name']
        item.bind_inverse = unreal.Matrix(*[unreal.Plane(*inverse[r * 4:r * 4 + 4]) for r in range(4)])
        joints.append(item)
    asset.joints = joints
    items = []
    for name, plug, scale in channels:
        item = unreal.MutantRigChannel()
        item.channel, item.input, item.scale = name, plug, scale
        items.append(item)
    asset.channels = items
    shapes = []
    for morph, node in morphs.items():
        item = unreal.MutantRigShape()
        item.curve, item.output = morph, node + '.weight'
        shapes.append(item)
    asset.shapes = shapes
    if rig.clock:
        asset.frames_per_second = rig.graph[rig.clock]['values']['framesPerSecond']
    return asset


def make_graph(blueprint, asset):
    controller = blueprint.get_controller_by_name('RigVMModel') or blueprint.get_controller()
    for node in list(controller.get_graph().get_nodes()):
        controller.remove_node(node)
    begin = controller.add_unit_node_from_struct_path(BEGIN, 'Execute', unreal.Vector2D(0.0, 0.0), 'Begin')
    solve = controller.add_unit_node_from_struct_path(SOLVE, 'Execute', unreal.Vector2D(350.0, 0.0), 'Solve')
    controller.set_pin_default_value(solve.get_name() + '.Rig', asset.get_path_name())
    if not controller.add_link(begin.get_name() + '.ExecutePin', solve.get_name() + '.ExecutePin'):
        raise RuntimeError('could not connect the Mutant Solve node')
