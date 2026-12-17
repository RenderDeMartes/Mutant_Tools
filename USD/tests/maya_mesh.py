"""Dress the biped in Maya, export it, and check the file against what Maya deforms.

    mayapy tests/maya_mesh.py <biped template.ma or built rig.ma> [--keep]

--keep writes character.usd and character_points.json.gz next to the recorded poses, which the Blender and Unreal tests compare with.
"""
import functools
import gzip
import json
import os
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))

import headless_build                                           # noqa: E402
headless_build.start_maya()

from maya import cmds                                           # noqa: E402
import maya.api.OpenMaya as om                                  # noqa: E402
import maya.api.OpenMayaAnim as oma                             # noqa: E402

import recorded                                                 # noqa: E402
import skinned                                                  # noqa: E402
from Mutant_Tools.USD.exporter import export_mesh, export_usd, reference        # noqa: E402
from Mutant_Tools.USD.mutant_usd import rig_stage, xmath        # noqa: E402
from Mutant_Tools.USD.mutant_usd.host import MutantRig          # noqa: E402

export = functools.partial(export_usd.export, checked=False)    # here only the meshes matter
POSES = 11                                                      # of biped_poses.json
STEP = {'Body': 8}                                              # keep one point out of so many


def dag(node):
    return om.MSelectionList().add(node).getDagPath(0)


def bind(mesh, joints, rows, **options):
    """skinCluster with these weights: one {joint: weight} per point"""
    skin = cmds.skinCluster(joints, mesh, tsb=True, **options)[0]
    fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
    order = [cmds.ls(p.fullPathName())[0] for p in fn.influenceObjects()]
    component = om.MFnSingleIndexedComponent()
    points = component.create(om.MFn.kMeshVertComponent)
    component.setCompleteData(len(rows))
    flat = om.MDoubleArray([row.get(joint, 0.0) for row in rows for joint in order])
    fn.setWeights(dag(mesh), points, om.MIntArray(range(len(order))), flat, False)
    return skin


def place(node, t=(0, 0, 0), r=(0, 0, 0), s=(1, 1, 1)):
    cmds.xform(node, t=t, ro=r, s=s)


def near(node, joints):
    """Weights by distance, for shapes made here."""
    where = {j: dag(j).inclusiveMatrix() for j in joints}
    rows = []
    for p in om.MFnMesh(dag(node)).getPoints(om.MSpace.kWorld):
        pull = {j: 1.0 / (0.1 + p.distanceTo(om.MPoint(m[12], m[13], m[14]))) for j, m in where.items()}
        rows.append({j: w / sum(pull.values()) for j, w in pull.items()})
    return rows


def dress():
    """The mannequin and five shapes, each with something that can go wrong."""
    export_usd.load_pxr()
    from pxr import Usd
    source, = rig_stage.meshes(Usd.Stage.Open(recorded.example('biped_body.usd')))
    body = cmds.createNode('transform', n='Body')               # the scene of Mutant Tools has another Body
    place(body, (3, 10, -4), (20, 30, 40), (1.0, 2.0, 0.5))     # the skin of a mesh that is not at the origin
    back = dag(body).inclusiveMatrixInverse()
    om.MFnMesh().create([om.MPoint(*p) * back for p in source['points']], source['counts'], source['indices'],
                        parent=om.MSelectionList().add(body).getDependNode(0))
    size, rows = source['size'], []
    for i in range(0, len(source['weights']), size):
        row = {}
        for j, w in zip(source['influences'][i:i + size], source['weights'][i:i + size]):
            if w:
                row[source['joints'][j]] = row.get(source['joints'][j], 0.0) + w
        rows.append(row)
    bind(body, sorted({j for row in rows for j in row}), rows)

    cmds.select('Head_Bnd')
    tail = cmds.joint(n='Tail_Jnt', p=(0, 184, -8))             # a joint the rig does not know, hard edges, UVs, mirrored
    hat = cmds.polyCube(n='Hat', w=12, h=12, d=12, sx=2, sy=2, sz=2, ch=False)[0]
    place(hat, (1, 178, 0), (0, 25, 0), (-1, 1, 1))
    bind(hat, ['Head_Bnd', tail], near(hat, ['Head_Bnd', tail]))

    sleeve = cmds.polyCylinder(n='Sleeve', r=6, h=24, sx=12, sy=8, ch=False)[0]
    arm = cmds.ls('L_Shoulder_Bnd_*_Bnd', 'L_Elbow_Bnd_*_Bnd')
    middle = cmds.xform('L_Elbow_Bnd_0_Bnd' if cmds.objExists('L_Elbow_Bnd_0_Bnd') else arm[len(arm) // 2], q=True, ws=True, t=True)
    place(sleeve, middle, (0, 0, 90))
    skin = bind(sleeve, arm, near(sleeve, arm), sm=1)           # dual quaternions
    cmds.setAttr(skin + '.dqsSupportNonRigid', True)            # or Maya loses the sleeve when the arm stretches

    belt = cmds.polyTorus(n='Belt', r=14, sr=2, sx=16, sy=6, ch=False)[0]
    waist = cmds.ls('Spine_*_Bnd', 'L_Hip_Bnd_*_Bnd', 'R_Hip_Bnd_*_Bnd', type='joint')[:10]
    place(belt, cmds.xform('Spine_Root_Bnd' if cmds.objExists('Spine_Root_Bnd') else waist[0], q=True, ws=True, t=True))
    bind(belt, waist, near(belt, waist))                        # ten joints on every point

    chin = cmds.polySphere(n='Chin', r=5, sx=12, sy=10, ch=False)[0]    # blend shapes, one with an in-between, and two materials
    place(chin, (0, 170, 14), (10, 0, 20), (1, 0.7, 1.2))
    made = []
    for name, way in (('out', (0, 0, 4)), ('wide', (3, 0, 0)), ('drop', (0, -6, 0))):
        made.append(cmds.duplicate(chin, n=name)[0])
        for vertex in cmds.ls(name + '.vtx[*]', fl=True)[:60]:
            cmds.move(*way, vertex, r=True, os=True)
    shapes = cmds.blendShape(made[0], made[1], chin, n='Chin_BS')[0]
    cmds.blendShape(shapes, e=True, ib=True, t=(chin, 1, made[2], 0.5))
    cmds.delete(made)
    for target, driver, turn in (('out', 'COG_Ctrl.rotateZ', -30), ('wide', 'Head_Ctrl.translateX', 4)):
        for at in (0, 1):
            cmds.setDrivenKeyframe('{}.{}'.format(shapes, target), cd=driver, dv=turn * at, v=at)
    cmds.skinCluster(['Head_Bnd'], chin, tsb=True)
    for name, color, faces in (('Skin_Mat', (0.8, 0.5, 0.4), '0:59'), ('Beard_Mat', (0.1, 0.05, 0.02), '60:119')):
        material, group = cmds.shadingNode('lambert', asShader=True, n=name), cmds.sets(r=True, nss=True, em=True)
        cmds.connectAttr(material + '.outColor', group + '.surfaceShader')
        cmds.setAttr(material + '.color', *color)
        cmds.setAttr(material + '.diffuse', 1)
        cmds.sets('{}.f[{}]'.format(chin, faces), e=True, fe=group)

    crown = cmds.polyCylinder(n='Crown', r=9, h=4, sx=10, ch=False)[0]          # no skin: held by a control
    place(crown, (0, 190, 0), (0, 0, 10), (1, 1, -1))
    cmds.parentConstraint('Head_Ctrl', crown, mo=True)

    old = cmds.polySphere(n='Old', ch=False)[0]
    cmds.skinCluster(['Head_Bnd'], old, tsb=True)
    cmds.hide(old)
    cmds.select(cl=True)
    cmds.skinCluster([cmds.joint(n='Other_Jnt')], cmds.polySphere(n='Stranger', ch=False)[0], tsb=True)
    cmds.select(cl=True)


def blown_up(rig):
    """Some poses scale the whole rig: distances are told at human size."""
    return max([1.0] + [xmath.length(rig.joint(j['name'])[i:i + 3]) for j in rig.joints for i in (0, 4, 8)])


def facing(mesh):
    """Share of face corners whose normal looks the way their face does."""
    good, start, (normals, kind) = 0, 0, mesh['normals']
    for count in mesh['counts']:
        corners = mesh['indices'][start:start + count]
        a, b, c = [mesh['points'][i] for i in corners[:3]]
        out = xmath.cross(xmath.sub(b, a), xmath.sub(c, a))
        for k, i in enumerate(corners):
            good += xmath.dot(out, normals[i if kind == 'vertex' else start + k]) > 0.0
        start += count
    return good / len(mesh['indices'])


def matches_maya(path, failed):
    """Pose the rig in Maya and in the solver. Returns {mesh: [its points per pose]}"""
    from pxr import Usd
    stage = Usd.Stage.Open(path)
    meshes, rig = rig_stage.meshes(stage), MutantRig(rig_stage.load(stage))
    names = [m['name'] for m in meshes]
    print('meshes', names)
    if names != ['Belt', 'Body', 'Chin', 'Crown', 'Hat', 'Sleeve'] or [m['name'] for m in meshes if m['dual']] != ['Sleeve'] or [
            len(m['shapes']) for m in meshes] != [0, 0, 3, 0, 0, 0]:
        failed.append('meshes')
    with open(recorded.saved('biped_poses.json')) as handle:
        poses = [[name, pose] for name, pose in json.load(handle)['poses'][:POSES]]
    shapes = [cmds.listRelatives('|' + name, s=True, ni=True, f=True)[0] for name in names]
    _, values = reference.record([{tuple(plug): v for plug, v in pose} for _, pose in poses], [(s, 'worldSpace') for s in shapes])
    for at, mesh in enumerate(meshes):
        worst = (0.0, '')
        for (name, pose), row in zip(poses, values):
            rig.reset()
            for (node, attr), value in pose:
                rig.solver.set(node, attr, value)
            rig.evaluate()
            size, flat = blown_up(rig), row[at]
            worst = max(worst, (max(max(abs(a - b) for a, b in zip(p, flat[i * 3:i * 3 + 3]))
                                    for i, p in enumerate(skinned.points_of(mesh, rig))) / size, name))
        print('  {:7s} {} points, {} joints, up to {} on a point, normals {}, uvs {}, facing out {:.3f}: '
              '{:.5f} cm from Maya ({})'
              .format(mesh['name'], len(mesh['points']), len(set(mesh['influences'])), mesh['size'], mesh['normals'][1],
                      mesh['uvs'] and len(mesh['uvs'][0]), facing(mesh), *worst), flush=True)
        if facing(mesh) < 0.97 or (worst[0] > 0.02 and not mesh['dual']):
            failed.append(mesh['name'])
    return poses, {name: [row[i] for row in values] for i, name in enumerate(names)}


def refusals(folder, failed):
    """What would look wrong elsewhere stops the export and says which mesh it is."""
    path = os.path.join(folder, 'no.usd')

    def refused(why, words, **options):
        try:
            export(path, **options)
            failed.append('accepted ' + why)
        except RuntimeError as error:
            print('  refused {}: {}'.format(why, error))
            if words not in str(error):
                failed.append('wrong reason for ' + why)
    cmds.setAttr('L_Shoulder_Jnt_Switch_Loc_Data.Switch_IK_FK', 1)
    turn = cmds.getAttr('L_Shoulder_Fk_Ctrl.rz')
    cmds.setAttr('L_Shoulder_Fk_Ctrl.rz', turn + 20)
    refused('a posed rig', 'bind pose')
    cmds.setAttr('L_Shoulder_Fk_Ctrl.rz', turn)
    cmds.setAttr('Hat.tx', l=False)
    cmds.setAttr('Hat.tx', 6)
    refused('a mesh moved after its bind', 'Hat was moved')
    cmds.setAttr('Hat.tx', 1)
    group = cmds.group('Belt', n='Belt_Grp')
    cmds.parentConstraint('COG_Ctrl', group, mo=True)
    refused('a mesh that moves twice', 'Belt moves with')
    cmds.delete(cmds.listRelatives(group, type='parentConstraint'))
    frame = cmds.polyCreateFacet(n='Frame', p=[(0, 0, 0), (9, 0, 0), (9, 9, 0), (0, 9, 0), (), (3, 3, 0), (3, 6, 0), (6, 6, 0), (6, 3, 0)], ch=False)[0]
    cmds.skinCluster(['Head_Bnd'], frame, tsb=True)
    refused('a face with a hole', 'Frame has faces with holes')
    cmds.delete(frame)
    ball = cmds.polySphere(n='Ball', ch=False)[0]
    for joint in ('Head_Bnd', 'COG_Bnd'):
        cmds.skinCluster([joint], ball, tsb=True, multi=True)
    refused('two skins on a mesh', 'Ball has 2 skinClusters')
    cmds.delete(ball)
    refused('a mesh that nothing moves', 'no skinCluster', meshes=[cmds.polyCube(n='Bare')[0]])
    cmds.group(cmds.polyCube(n='Twin', ch=False)[0], n='Twins')
    cmds.polyCube(n='Twin', ch=False)
    cmds.skinCluster(['Head_Bnd'], '|Twin', tsb=True)
    cmds.skinCluster(['Head_Bnd'], '|Twins|Twin', tsb=True)
    names = [m['name'] for m in export(path, meshes=['|Twin', '|Twins|Twin'])['meshes']]
    print('  two meshes with one name:', names)
    if names != ['Twin', 'Twin_2']:
        failed.append('two meshes with one name')
    if export(path, meshes=[])['meshes'] or len(export(path, meshes=['Hat'])['meshes']) != 1:
        failed.append('choosing meshes')


def warnings(folder, failed):
    """What only loses a detail is exported, and said."""
    path, said = os.path.join(folder, 'said.usd'), []
    before = export(path)['meshes']
    cmds.currentUnit(linear='m')
    if export(path)['meshes'] != before:
        failed.append('a scene in metres')
    cmds.currentUnit(linear='cm')
    real, export_mesh.cmds.warning = export_mesh.cmds.warning, said.append
    cmds.deltaMush('Hat')
    cmds.setAttr(cmds.ls(cmds.findDeformers('Sleeve'), type='skinCluster')[0] + '.skinningMethod', 2)
    skin = cmds.ls(cmds.findDeformers('Belt'), type='skinCluster')[0]
    cmds.setAttr(skin + '.envelope', 0.5)
    cmds.setAttr(skin + '.normalizeWeights', 0)
    for index in cmds.getAttr(skin + '.weightList[0].weights', mi=True):
        cmds.setAttr('{}.weightList[0].weights[{}]'.format(skin, index), 0.0)
    cmds.setAttr('{}.weightList[1].weights[0]'.format(skin), 3.0)
    belt = export(path)['meshes'][0]
    export_mesh.cmds.warning = real
    for words in ('hidden meshes are not exported: Old', 'Hat: only the skin is exported', 'Sleeve: weight blended',
                  'Belt: the envelope', 'Belt: 1 points have no weight', 'Belt: weights that do not add up'):
        print('  warned:', next((s for s in said if words in s), None))
        if not any(words in s for s in said):
            failed.append('no warning: ' + words)
    size = belt['size']
    if sum(belt['weights'][:size]) != 0.0 or abs(sum(belt['weights'][size:size * 2]) - 1.0) > 1e-6:
        failed.append('weights that do not add up')


def main():
    scene, keep = sys.argv[1], '--keep' in sys.argv
    cmds.file(scene, o=True, f=True)
    if not cmds.ls('*_Bnd', type='joint'):
        headless_build.build()
    dress()
    failed, folder = [], tempfile.mkdtemp()
    path = recorded.saved('character.usd') if keep else os.path.join(folder, 'character.usd')
    export(path)
    poses, points = matches_maya(path, failed)
    if keep:
        thin = {name: [[round(v, 4) for i in range(0, len(row), 3 * STEP.get(name, 1)) for v in row[i:i + 3]] for row in rows]
                for name, rows in points.items()}
        with gzip.GzipFile(path.replace('.usd', '_points.json.gz'), 'wb', mtime=0) as handle:
            handle.write(json.dumps({'step': STEP, 'poses': poses, 'points': thin}).encode())
    refusals(folder, failed)
    warnings(folder, failed)
    print('failed: {}'.format(failed) if failed else 'all good')
    return len(failed)


if __name__ == '__main__':
    code = 1
    try:
        code = main()
    except Exception:
        traceback.print_exc()
    headless_build.leave(code)
