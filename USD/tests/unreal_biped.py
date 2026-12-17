"""The biped inside Unreal: import it, pose the Control Rig like an animator would (control values and
channels only) and compare the bones with the matrices recorded in Maya.

    UnrealEditor-Cmd.exe unreal/MutantPlay/MutantPlay.uproject -run=pythonscript -script=tests/unreal_biped.py
        -unattended -nullrhi

Add -keep to test what an earlier run imported and saved, or -character to test only the meshes and the breath. Writes tests/unreal_biped.log (the commandlet hides most of what Python prints).
"""
import os
import sys
import tempfile
import time
import traceback
from math import degrees

import unreal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests')]

import mutant_usd_unreal as importer                            # noqa: E402
import hat                                                      # noqa: E402
import recorded                                                 # noqa: E402
from mutant_usd import rig_stage, xmath                         # noqa: E402
from mutant_usd.host import MutantRig                           # noqa: E402

FOLDER = '/Game/BipedTest'                                       # erased and imported again on every run
REACH = 5.0
LOG = open(recorded.saved('unreal_biped.log'), 'w')


def say(*words):
    LOG.write(' '.join(str(w) for w in words) + '\n')
    LOG.flush()


def skin_of(folder):
    """(points, height) of the skeletal mesh in a folder."""
    assets = map(unreal.load_asset, unreal.EditorAssetLibrary.list_assets(folder, recursive=True))
    mesh, = [a for a in assets if isinstance(a, unreal.SkeletalMesh)]
    bounds = mesh.get_imported_bounds()
    points = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem).get_num_verts(mesh, 0)
    return points, (bounds.origin.z + bounds.box_extent.z) / 1.5        # Unreal leaves room around an imported mesh


def control(name):
    return unreal.RigElementKey(unreal.RigElementType.CONTROL, name)


def order_of(number):
    return getattr(unreal.EulerRotationOrder, importer.ORDERS[int(number)])


def set_pose(rig, hierarchy, channels, pose):
    """Every control at its default, then the pose."""
    values = {}
    for attrs in rig.channels.values():
        for info in attrs.values():
            values[tuple(info['plug'])] = info['default']
    values.update({tuple(plug): value for plug, value in pose})
    for name in rig.controls:
        own = [values.get((name, a), 1.0 if a[0] == 's' else 0.0) for a in importer.TRS]
        order = int(values.get((name, 'RotateOrder'), rig.solver.input_value(name, 'rotateOrder')))
        key = control(name)
        q = xmath.matrix_quat(xmath.euler_matrix(own[3], own[4], own[5], order))
        value = unreal.EulerTransform()
        value.location, value.scale = own[0:3], own[6:9]
        value.rotation = unreal.Quat(*q).rotator()
        settings = hierarchy.get_control_settings(key)
        if settings.preferred_rotation_order != order_of(order):        # a setting of the control in Unreal
            settings.import_text('(PreferredRotationOrder={})'.format(importer.ORDERS[order]))
            hierarchy.set_control_settings(key, settings, force=True)
        hierarchy.set_control_value(key, unreal.RigHierarchy.make_control_value_from_euler_transform(value),
                                    unreal.RigControlValueType.CURRENT)
        hierarchy.set_control_preferred_euler_angles(
            key, unreal.Vector(-degrees(own[3]), -degrees(own[4]), degrees(own[5])), order_of(order))
    library = unreal.RigHierarchy
    for channel in channels:
        key, value = control(channel.channel), values[tuple(str(channel.input).rsplit('.', 1))] / channel.scale
        kind = hierarchy.get_control_settings(key).control_type
        if kind == unreal.RigControlType.BOOL:
            made = library.make_control_value_from_bool(value > 0.5)
        elif kind == unreal.RigControlType.INTEGER:
            made = library.make_control_value_from_int(int(round(value)))
        else:
            made = library.make_control_value_from_float(value)
        hierarchy.set_control_value(key, made, unreal.RigControlValueType.CURRENT)


def probes(rig, hierarchy):
    """{joint: [(point near it at rest in the joint of Maya, the same point in the bone of Unreal)]}"""
    found = {}
    for joint in rig.joints:
        inverse, p = xmath.minv(joint['bind']), joint['bind'][12:15]
        rest = hierarchy.get_global_transform(unreal.RigElementKey(unreal.RigElementType.BONE, joint['name']), initial=True)
        found[joint['name']] = []
        for away in ((0.0, 0.0, 0.0), (REACH, 0.0, 0.0), (0.0, REACH, 0.0), (0.0, 0.0, REACH)):
            x, y, z = xmath.add(p, away)
            found[joint['name']].append((xmath.point((x, y, z), inverse),
                                         rest.inverse_transform_location(unreal.Vector(x, z, y))))
    return found


def sheared(m):
    """Scaling a control along one axis shears what hangs from it at an angle. Unreal transforms cannot say that."""
    x, y, z = (xmath.norm(m[i:i + 3]) for i in (0, 4, 8))
    return max(abs(xmath.dot(x, y)), abs(xmath.dot(x, z)), abs(xmath.dot(y, z))) > 1e-4


def errors(near, hierarchy, reference, index):
    """[(distance in cm at human size, skin error in cm, node, sheared)] of bones and controls, worst first.
    The second is how far skin REACH cm away from the bone ends up: it sees rotation, scale and mirroring."""
    result = []
    for (node, _), m in zip(reference['plugs'], reference['values'][index]):
        size = max(1.0, max(xmath.length(m[i:i + 3]) for i in (0, 4, 8)))
        kind = unreal.RigElementType.BONE if node in near else unreal.RigElementType.CONTROL
        mine = hierarchy.get_global_transform(unreal.RigElementKey(kind, node))
        at = mine.translation
        away = xmath.length((at.x - m[12], at.y - m[14], at.z - m[13])) / size
        skin = 0.0
        for theirs, ours in near.get(node, ()):
            x, y, z = xmath.point(theirs, m)
            p = mine.transform_location(ours)
            skin = max(skin, xmath.length((p.x - x, p.y - z, p.z - y)) / size)
        result.append((away, skin, node, sheared(m)))
    return sorted(result, reverse=True)


def morphs_of(mesh):
    """{morph target: [(point of the mesh, how far the target moves it)]} in the space of Maya, as Unreal has them."""
    from pxr import Usd, UsdGeom, UsdSkel
    path = os.path.join(tempfile.mkdtemp(), 'back.usda')
    options = unreal.SkeletalMeshExporterUSDOptions()
    options.mesh_asset_options.set_editor_property('bake_materials', False)
    task = unreal.AssetExportTask()
    for key, value in (('object', mesh), ('filename', path), ('options', options), ('automated', True), ('prompt', False),
                       ('replace_identical', True)):
        task.set_editor_property(key, value)
    if not unreal.Exporter.run_asset_export_task(task):
        raise RuntimeError('the mesh did not export')
    stage, found = Usd.Stage.Open(path), {}
    up = UsdGeom.GetStageUpAxis(stage)

    def maya(p):
        return (p[0], p[2], -p[1]) if up == 'Z' else tuple(p)
    for prim in stage.Traverse():
        targets = UsdSkel.BindingAPI(prim).GetBlendShapeTargetsRel().GetTargets() if prim.IsA(UsdGeom.Mesh) else ()
        points = UsdGeom.Mesh(prim).GetPointsAttr().Get() if targets else ()
        for target in targets:
            shape = UsdSkel.BlendShape.Get(stage, target)
            found[target.name] = [(maya(points[i]), maya(offset)) for i, offset in zip(
                shape.GetPointIndicesAttr().Get(), shape.GetOffsetsAttr().Get())]
    return found


def same_morph(source, shape, morph):
    """The worst distance, in cm, between what moves in a shape of the file and in the morph target made of it."""
    worst = 0.0
    for i, offset in zip(shape['points'], shape['offsets']):
        if xmath.length(offset) > 0.01:                 # Unreal drops what hardly moves
            near = min(morph, key=lambda pair: xmath.length(xmath.sub(pair[0], source['points'][i])))
            worst = max(worst, xmath.length(xmath.sub(near[0], source['points'][i])), xmath.length(xmath.sub(near[1], offset)))
    return worst


def look(failed, folder, mesh, sources, path):
    """Materials of the file in the slots of the mesh, and somebody's own material that has to survive an import."""
    wanted = {m['name'] for source in sources for m in source['materials']}
    made = {str(slot.material_slot_name): slot.material_interface.get_name() for slot in mesh.materials}
    say('  materials', made)
    if not all(made.get(name) == 'MI_' + name for name in wanted):
        failed.append('materials: ' + ', '.join(sorted(wanted)))
    for slot in mesh.materials:
        if not unreal.EditorAssetLibrary.does_asset_exist(slot.material_interface.get_path_name()):
            failed.append('{} was not saved'.format(slot.material_interface.get_name()))
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    mine = tools.create_asset('M_Mine', FOLDER + '/Own', unreal.Material, unreal.MaterialFactoryNew())
    changed = list(mesh.materials)
    changed[0].material_interface = mine
    mesh.set_editor_property('materials', changed)
    where = mesh.get_path_name()
    importer.import_rig(path, folder)
    mesh = unreal.load_asset(where)                     # another object now
    after = {str(slot.material_slot_name): slot.material_interface.get_name() for slot in mesh.materials}
    if after != dict(made, **{str(changed[0].material_slot_name): 'M_Mine'}):
        failed.append('materials after importing again: {}'.format(after))
    return mesh


def character(failed):
    """Meshes exported with the rig: the weights, blend shapes and materials Unreal keeps, and the bones and curves it
    moves, against the points Maya gives."""
    from pxr import Usd
    folder, path = FOLDER + '/Character', recorded.saved('character.usd')
    importer.import_rig(path, folder)
    stage, theirs = Usd.Stage.Open(path), recorded.character()
    rig = MutantRig(rig_stage.load(stage), fast=False)
    assets = map(unreal.load_asset, unreal.EditorAssetLibrary.list_assets(folder, recursive=True))
    mesh, sources = next(a for a in assets if isinstance(a, unreal.SkeletalMesh)), rig_stage.meshes(stage)
    mesh = look(failed, folder, mesh, sources, path)
    blueprint = unreal.load_asset(folder + '/CR_Biped')
    skin = unreal.SkinWeightModifier()
    skin.set_skeletal_mesh(mesh)
    curves = {str(s.output): str(s.curve) for s in unreal.load_asset(folder + '/Rig_Biped').shapes}
    say('  curves', curves)
    if sorted(curves) != sorted(s['node'] + '.weight' for source in sources for s in source['shapes']):
        failed.append('curves')
    made = morphs_of(mesh)
    for source in sources:
        for shape in source['shapes']:
            name = curves[shape['node'] + '.weight']
            away = same_morph(source, shape, made[name])
            say('  {} of {}: {:.5f} cm away'.format(name, source['name'], away))
            if away > 0.001 or not mesh.skeleton.get_curve_meta_data_morph_target(name):
                failed.append('morph target ' + name)
    channels = list(unreal.load_asset(folder + '/Rig_Biped').channels)
    instance = blueprint.create_control_rig()
    hierarchy = instance.get_hierarchy()

    def bones(initial):
        return {j['name']: hierarchy.get_global_transform(
            unreal.RigElementKey(unreal.RigElementType.BONE, j['name']), initial=initial) for j in rig.joints}
    rest, meshes, first = bones(True), {}, 0
    for source in sources:
        name, size, off = source['name'], source['size'], 0.0
        points = meshes[name] = []
        for n in range(0, len(source['points']), theirs['step'].get(name, 1)):
            kept = {str(bone): weight for bone, weight in skin.get_vertex_weights(first + n).items()}
            wanted = {source['joints'][j]: w for j, w in zip(
                source['influences'][n * size:(n + 1) * size][:importer.INFLUENCES], source['weights'][n * size:(n + 1) * size])}
            total = sum(wanted.values())
            off = max([off] + [abs(kept.get(bone, 0.0) - wanted.get(bone, 0.0) / total) for bone in {*kept, *wanted}])
            x, y, z = source['points'][n]
            moved = [(shape['node'] + '.weight', offset) for shape in source['shapes']
                     for i, offset in zip(shape['points'], shape['offsets']) if i == n]
            points.append(((x, y, z), moved, kept))
        first += len(source['points'])
        say('  {:7s} {} points, weights {:.5f} away'.format(name, len(source['points']), off))
        if off > 0.001:
            failed.append('weights of ' + name)
    if first != skin.get_num_vertices():
        failed.append('points of the character')
    worst, shaped = {name: (0.0, '') for name in meshes}, 0.0
    for index, (pose_name, pose) in enumerate(theirs['poses']):
        set_pose(rig, hierarchy, channels, pose)
        instance.execute_event('Forwards Solve')
        rig.reset()
        for plug, value in pose:
            rig.solver.set(*plug, value)
        rig.evaluate()
        weights = {output: hierarchy.get_curve_value(unreal.RigElementKey(unreal.RigElementType.CURVE, curve))
                   for output, curve in curves.items()}
        off = max(abs(weight - rig.shape(output.rsplit('.', 1)[0])) for output, weight in weights.items())
        if off > 1e-5:
            failed.append('curves in {}: {}'.format(pose_name, off))
        shaped = max([shaped] + [abs(w) for w in weights.values()])
        now, exact = bones(False), {j['name']: rig.joint(j['name']) for j in rig.joints}
        bent = {bone for bone, m in exact.items() if sheared(m)}
        size = max([1.0] + [xmath.length(m[i:i + 3]) for m in exact.values() for i in (0, 4, 8)])
        for name, points in meshes.items():
            flat = theirs['points'][name][index]
            for n, (p, moved, kept) in enumerate(points):
                if not bent.isdisjoint(kept):
                    continue
                for output, offset in moved:
                    p = [a + b * weights[output] for a, b in zip(p, offset)]
                at = [0.0, 0.0, 0.0]
                for bone, weight in kept.items():
                    local = rest[bone].inverse_transform_location(unreal.Vector(p[0], p[2], p[1]))
                    p_now = now[bone].transform_location(local)
                    at = [a + b * weight for a, b in zip(at, (p_now.x, p_now.z, p_now.y))]
                worst[name] = max(worst[name], (xmath.length(xmath.sub(at, flat[n * 3:n * 3 + 3])) / size, pose_name))
    for name, (away, pose_name) in worst.items():
        say('  {:7s} {:.5f} cm from Maya in {} poses ({})'.format(name, away, len(theirs['poses']), pose_name))
        if name in ('Body', 'Chin', 'Crown', 'Hat') and away > 0.02:    # the others ask for more than Unreal does, see the warnings
            failed.append('skin of ' + name)
    say('  strongest weight of a blend shape', shaped)
    if shaped < 0.5:
        failed.append('no pose moves the blend shapes')


def breathing(failed):
    """A spine that moves by itself: the controls at other times of the shot, against the solver. This file has no meshes,
    so there are no bones."""
    path, folder = recorded.example('minotaur.usd'), FOLDER + '/Minotaur'
    blueprint, rig = importer.import_rig(path, folder), MutantRig.open(path, fast=False)
    channels = list(unreal.load_asset('{}/Rig_{}'.format(folder, rig.name)).channels)
    plug = next(tuple(info['plug']) for attrs in rig.channels.values() for name, info in attrs.items() if name == 'BreathAuto')
    instance = blueprint.create_control_rig()
    hierarchy, rest = instance.get_hierarchy(), None
    set_pose(rig, hierarchy, channels, [(plug, 1.0)])
    rig.solver.set(*plug, 1.0)
    for seconds in (0.0, 0.4, 1.1, 7.3):
        instance.set_absolute_time(seconds)
        instance.execute_event('Forwards Solve')
        rig.set_time(seconds)
        rig.evaluate()
        exact = {name: rig.control(name)[12:15] for name in rig.controls}
        rest, worst = rest or exact, 0.0
        for name, (x, y, z) in exact.items():
            at = hierarchy.get_global_transform(control(name)).translation
            worst = max(worst, xmath.length((at.x - x, at.y - z, at.z - y)))
        moved = max(xmath.length(xmath.sub(exact[name], rest[name])) for name in exact)
        say('  after {} s: moved {:.3f} cm, controls {:.5f} cm away'.format(seconds, moved, worst))
        if worst > 0.01 or (seconds and moved < 0.01):
            failed.append('breath at {} s'.format(seconds))


def main():
    start, failed, asked = time.time(), [], unreal.SystemLibrary.get_command_line()
    if '-character' in asked:
        character(failed)
        breathing(failed)
        say('failed: {}'.format(failed) if failed else 'all good')
        return
    if '-keep' not in asked:
        if unreal.EditorAssetLibrary.does_directory_exist(FOLDER):
            unreal.EditorAssetLibrary.delete_directory(FOLDER)
        importer.import_rig(hat.write(tempfile.mkdtemp()), FOLDER)                          # body and hat
        say('import {:.1f} s'.format(time.time() - start))
        dressed = skin_of(FOLDER)
        start = time.time()
        importer.import_rig(recorded.example('biped_body.usd'), FOLDER)       # updates what is there
        say('again  {:.1f} s'.format(time.time() - start))
        plain = skin_of(FOLDER)
        say('with a hat: {} points, {:.1f} cm tall; without: {}, {:.1f}'.format(*dressed, *plain))
        if dressed[0] - plain[0] not in (8, 24) or abs(dressed[1] - hat.CENTER[1] - hat.HALF) > 1.0 or plain[1] > dressed[1] - 3.0:
            raise RuntimeError('the second mesh is not where it should be')
    poses(FOLDER, 'biped', failed)
    for title, name in (('built the SN way', 'biped_sn'), ('game template, with a face', 'game')):
        say(title)
        importer.import_rig(recorded.example(name + '.usd'), FOLDER + '/' + name)
        poses(FOLDER + '/' + name, name, failed)
    say('character skinned in Maya')
    character(failed)
    say('something that moves by itself')
    breathing(failed)
    say('failed: {}'.format(failed) if failed else 'all good')


def poses(folder, name, failed):
    """Every pose recorded in Maya, on the Control Rig imported in a folder."""
    rig = MutantRig.open(recorded.example(name + '.usd'), fast=False)
    blueprint = unreal.load_asset('{}/CR_{}'.format(folder, rig.name))
    asset = unreal.load_asset('{}/Rig_{}'.format(folder, rig.name))
    instance = blueprint.create_control_rig()
    hierarchy = instance.get_hierarchy()
    say(len(hierarchy.get_bones()), 'bones', len(hierarchy.get_controls()), 'controls', len(asset.channels), 'channels')
    reference, near = recorded.load(name), probes(rig, hierarchy)
    worst = [0.0, 0.0, 0.0, 0.0]
    for index, (name, pose) in enumerate(reference['poses']):
        set_pose(rig, hierarchy, list(asset.channels), pose)
        instance.execute_event('Forwards Solve')
        start = time.time()
        for _ in range(10):
            instance.execute_event('Forwards Solve')
        spent = (time.time() - start) * 100.0
        found = errors(near, hierarchy, reference, index)
        bone = next(e for e in found if e[2] in near)
        hand = next(e for e in found if e[2] not in near)
        skin = max((e for e in found if not e[3]), key=lambda e: e[1])
        bent = max([e[1] for e in found if e[3]] or [0.0])
        worst = [max(pair) for pair in zip(worst, (bone[0], skin[1], hand[0], bent))]
        say('  {:13s} bones {:.5f} cm ({}), skin {:.5f} cm ({}), controls {:.5f} cm ({}), sheared skin {:.2f} cm  {:.1f} ms'
            .format(name, bone[0], bone[2], skin[1], skin[2], hand[0], hand[2], bent, spent))
        if max(bone[0], hand[0], skin[1]) > reference['limits'].get(name, 0.05):
            failed.append(name)
    say('worst of {} poses: bones {:.5f}, skin {:.5f}, controls {:.5f} cm; where Unreal cannot follow (shear) {:.2f} cm'
        .format(len(reference['poses']), *worst))


try:
    main()
except Exception:
    say(traceback.format_exc())
    raise
