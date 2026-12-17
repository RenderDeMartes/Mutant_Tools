"""What riggers add by hand: small rigs, each with one kind of setup, exported and compared with Maya.

    mayapy USD/tests/maya_custom.py
"""
import os
import random
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import headless_build                                           # noqa: E402
headless_build.start_maya()

from maya import cmds                                           # noqa: E402

import skinned                                                  # noqa: E402
from Mutant_Tools.USD.exporter import check, export_mesh, export_usd, reference         # noqa: E402
from Mutant_Tools.USD.mutant_usd import nodes, rig_stage        # noqa: E402
from Mutant_Tools.USD.mutant_usd.host import MutantRig          # noqa: E402

FOLDER = tempfile.mkdtemp()
rng = random.Random(11)


def control(name='Main_Ctrl', joint='Main_Bnd', parent=None):
    """A control, the joint it moves, and a group between them for what a setup adds"""
    ctrl = cmds.circle(n=name, ch=False)[0]
    if parent:
        cmds.parent(ctrl, parent, r=True)
        cmds.setAttr(ctrl + '.ty', 5)
    auto = cmds.group(em=True, n=name.rpartition('_')[0] + '_Auto', p=ctrl)
    cmds.select(cl=True)
    bone = cmds.joint(n=joint)
    cmds.parentConstraint(auto, bone)
    cmds.scaleConstraint(auto, bone)
    cmds.addAttr(ctrl, ln='amount', min=0, max=10, k=True)
    return ctrl, auto, bone


def node(kind, **values):
    made = cmds.createNode(kind)
    for attr, value in values.items():
        cmds.setAttr('{}.{}'.format(made, attr), value)
    return made


def wire(*pairs):
    for source, goal in pairs:
        cmds.connectAttr(source, goal, f=True)


# setups that have to move like in Maya ------------------------------------------------------
def fk_chain():
    ctrl, auto, _ = control()
    second, offset, _ = control('Tip_Ctrl', 'Tip_Bnd', ctrl)
    half = node('multiplyDivide', input2X=0.5, input2Y=0.5, input2Z=0.5)
    wire((ctrl + '.rotate', half + '.input1'), (half + '.output', offset + '.rotate'))


def driven_keys():
    ctrl, auto, _ = control()
    for tangent in ('spline', 'linear', 'flat', 'auto', 'step', 'stepnext', 'clamped', 'plateau'):
        driver, goal = rng.choice(('rotateX', 'translateY', 'amount')), rng.choice(('translateX', 'rotateZ', 'scaleY'))
        for at in (-20, -3, 4, 15) if driver != 'amount' else (0, 3, 7, 10):
            cmds.setDrivenKeyframe('{}.{}'.format(auto, goal), cd='{}.{}'.format(ctrl, driver), dv=at, v=rng.uniform(0.5, 9),
                                   itt='spline' if 'step' in tangent else tangent, ott=tangent)


def weighted_keys_that_go_on():
    ctrl, auto, _ = control()
    for at in (-0.3, 0.1, 0.4):
        cmds.setDrivenKeyframe(auto + '.tx', cd=ctrl + '.translateZ', dv=at, v=rng.uniform(-5, 5))
    curve = cmds.ls(type='animCurveUL')[0]
    cmds.keyTangent(curve, e=True, wt=True)
    cmds.keyTangent(curve, e=True, wl=False, lock=False)
    for i in range(3):
        cmds.keyTangent(curve, e=True, index=(i, i), ia=rng.uniform(-50, 50), oa=rng.uniform(-50, 50),
                        iw=rng.uniform(0.05, 0.4), ow=rng.uniform(0.05, 0.4))
    cmds.setAttr(curve + '.preInfinity', 1)
    cmds.setAttr(curve + '.postInfinity', 1)


def one_key():
    ctrl, auto, _ = control()
    cmds.setDrivenKeyframe(auto + '.tx', cd=ctrl + '.amount', dv=2, v=3)


def ranges():
    ctrl, auto, _ = control()
    for kind, plug in (('setRange', 'valueX'), ('remapValue', 'inputValue')):
        made = cmds.createNode(kind)
        wire((ctrl + '.amount', made + '.' + plug))
        if kind == 'setRange':
            cmds.setAttr(made + '.min', 1, 2, 3)
            cmds.setAttr(made + '.max', 4, -2, 9)
            cmds.setAttr(made + '.oldMin', 2, 0, 8)
            cmds.setAttr(made + '.oldMax', 7, 0, 3)
            wire((ctrl + '.amount', made + '.valueY'), (ctrl + '.amount', made + '.valueZ'), (made + '.outValue', auto + '.t'))
        else:
            cmds.setAttr(made + '.inputMax', 10)
            for i, (at, color) in enumerate(((0.1, (0, 1, 2)), (0.6, (3, 0.5, 1)), (0.9, (1, 1.5, 0.7)))):
                cmds.setAttr('{}.color[{}].color_Position'.format(made, i), at)
                cmds.setAttr('{}.color[{}].color_Color'.format(made, i), *color)
                cmds.setAttr('{}.color[{}].color_Interp'.format(made, i), i % 3)
            cmds.setAttr(made + '.outputMin', 0.5)
            wire((made + '.outColor', auto + '.s'))


def maths():
    ctrl, auto, _ = control()
    total = cmds.createNode('plusMinusAverage')
    wire((ctrl + '.rotateY', cmds.createNode('sin', n='wave') + '.input'), ('wave.output', total + '.input1D[7]'))
    for operation in range(7):
        made = node('floatMath', operation=operation, floatB=1.7)
        wire((ctrl + '.scaleX', made + '.floatA'), (made + '.outFloat', '{}.input1D[{}]'.format(total, operation)))
    product, plus = node('multDoubleLinear', input2=0.5), node('addDoubleLinear', input2=2)
    wire((total + '.output1D', product + '.input1'), (product + '.output', plus + '.input1'), (plus + '.output', auto + '.tx'))


def matrices():
    ctrl, auto, _ = control()
    built, apart = cmds.createNode('fourByFourMatrix'), cmds.createNode('decomposeMatrix')
    wire((ctrl + '.ty', built + '.in30'), (ctrl + '.sz', built + '.in11'), (built + '.output', apart + '.inputMatrix'),
         (apart + '.outputTranslate', auto + '.t'), (apart + '.outputScale', auto + '.s'))
    for only_turn, axis in ((0, 'X'), (1, 'Y')):
        moved = node('pointMatrixMult', vectorMultiply=only_turn, inPointX=2, inPointZ=-1)
        wire((ctrl + '.worldMatrix[0]', moved + '.inMatrix'), (moved + '.output' + axis, auto + '.r' + axis.lower()))


def partial_aim():
    ctrl, auto, _ = control()
    goal, _, _ = control('Goal_Ctrl', 'Goal_Bnd')
    cmds.setAttr(goal + '.t', 10, 4, 3)
    aim = node('aimMatrix', primaryMode=1, secondaryMode=1)
    part, apart = node('multiplyDivide', input2X=0.1), cmds.createNode('decomposeMatrix')
    wire((goal + '.worldMatrix[0]', aim + '.primaryTargetMatrix'), (ctrl + '.amount', part + '.input1X'),
         (part + '.outputX', aim + '.envelope'), (aim + '.outputMatrix', apart + '.inputMatrix'),
         (apart + '.outputRotate', auto + '.r'))


def mixed_constraints():
    """Targets that share the weight, in the two ways Maya blends them"""
    ctrl, _, _ = control()
    cmds.addAttr(ctrl, ln='other', min=0, max=3, dv=0.4, k=True)
    cmds.setAttr(ctrl + '.amount', 1.3)
    kinds = [(k, n, b) for k in ('orientConstraint', 'parentConstraint') for n in (2, 3, 4) for b in (1, 2)]
    for kind, count, blend in kinds + [(k, n, 0) for k in ('pointConstraint', 'scaleConstraint', 'aimConstraint') for n in (2, 3)]:
        name, targets = '{}{}{}'.format(kind[0], count, blend), []
        for i in range(count):
            parent = cmds.group(em=True, w=True) if not i else cmds.group(em=True, p=ctrl)
            cmds.setAttr(parent + '.r', *[rng.uniform(-170, 170) for _ in 'xyz'])
            cmds.setAttr(parent + '.s', *[rng.uniform(0.6, 1.6) for _ in 'xyz'])
            cmds.select(parent)
            target = cmds.joint() if i % 2 else cmds.group(em=True, p=parent)
            cmds.setAttr(target + '.t', *[rng.uniform(-3, 3) for _ in 'xyz'])
            cmds.setAttr(target + '.r', *[rng.uniform(-170, 170) for _ in 'xyz'])
            cmds.setAttr(target + '.rotateOrder', rng.randrange(6))
            if i % 2:
                cmds.setAttr(target + '.jointOrient', *[rng.uniform(-170, 170) for _ in 'xyz'])
            targets.append(target)
        space = cmds.group(em=True)
        cmds.setAttr(space + '.r', *[rng.uniform(-170, 170) for _ in 'xyz'])
        cmds.select(space)
        cmds.setAttr(cmds.joint() + '.s', 1.3, 0.8, 1.1)             # stretches, and the next one compensates
        bone = cmds.joint(n=name + '_Bnd')
        cmds.setAttr(bone + '.rotateOrder', rng.randrange(6))
        made = getattr(cmds, kind)(targets, bone, mo=count == 3)[0]
        if blend:
            cmds.setAttr(made + '.interpType', blend)
        weights = getattr(cmds, kind)(made, q=True, wal=True)
        wire((ctrl + '.amount', '{}.{}'.format(made, weights[0])), (ctrl + '.other', '{}.{}'.format(made, weights[-1])))


def limits():
    """On the control, on what it drives, and turned on by another setting"""
    ctrl, auto, _ = control()
    cmds.addAttr(ctrl, ln='stop', at='double', min=0, max=1, k=True)
    cmds.transformLimits(ctrl, tx=(-0.02, 0.01), etx=(True, True), rz=(-5, 3), erz=(True, False), sy=(0.9, 1.1), esy=(True, True))
    cmds.transformLimits(auto, rx=(-4, 6), erx=(True, True), ty=(0, 2), ety=(False, True))
    for name, value in (('min', 5), ('max', 2)):        # the wrong way around: Maya takes the highest
        cmds.setAttr('{}.{}TransZLimitEnable'.format(auto, name), True)
        cmds.setAttr('{}.{}TransZLimit'.format(auto, name), value)
    double = node('multiplyDivide', input2X=3, input2Y=3, input2Z=3)
    wire((ctrl + '.amount', double + '.input1X'), (double + '.outputX', auto + '.maxTransYLimit'),
         (ctrl + '.translateY', double + '.input1Y'), (double + '.outputY', auto + '.ty'), (ctrl + '.rotateX', auto + '.rx'),
         (ctrl + '.stop', auto + '.minRotXLimitEnable'), (ctrl + '.translateZ', auto + '.tz'))


def stretched_ik():
    """Single joints that follow a handle, with scales above the joint, the handle or both; and a mirrored one"""
    ctrl, auto, _ = control()
    cmds.addAttr(ctrl, ln='wide', at='double', dv=1.3, min=0.5, max=2, k=True)
    for name, above, below, compensate in (('A', (1, 1, 1), (1.2, 0.8, 1), False), ('B', (0.7, 1.4, 1), (1, 1, 1), True),
                                           ('C', (1.3, 1, 0.9), (1, 1.5, 0.7), False), ('D', (-1, 1, 1), (-1, 1.2, 1), False)):
        high = cmds.group(em=True, n=name + '_Above', p=auto)
        cmds.setAttr(high + '.s', *above)
        wire((ctrl + '.wide', high + '.sy'))
        cmds.setAttr(high + '.r', 20, -35, 50)
        turned = cmds.group(em=True, n=name + '_Turned', p=high)
        cmds.setAttr(turned + '.r', -40, 15, 30)
        cmds.select(turned)
        for part, place in (('Start', (1, 2, 3)), ('', (4, 1, -2)), ('End', (3, 1, 2))):
            bone = cmds.joint(n=name + part + '_Bnd', p=place, r=True)
            cmds.setAttr(bone + '.jo', 10, 20, -30)
            cmds.setAttr(bone + '.ssc', compensate)
        cmds.setAttr(name + '_Bnd.sx', 1.4)
        handle = cmds.ikHandle(sj=name + '_Bnd', ee=name + 'End_Bnd', sol='ikSCsolver', n=name + '_Ik')[0]
        low = cmds.group(em=True, n=name + '_Below', p=ctrl)
        cmds.setAttr(low + '.s', *below)
        cmds.setAttr(low + '.r', 15, 25, -10)
        cmds.parent(handle, low)
        cmds.setAttr(handle + '.s', 1, 1.6, 0.8)


def knees_that_bend_sideways():
    """Two bone chains with a middle joint that is a little, or a lot, out of the plane of the chain"""
    ctrl, auto, _ = control()
    for name, orient in (('A', (0.3, 0.2, 70)), ('B', (-8, 5, 70)), ('C', (0.01, 0.2, -12)), ('D', (2, -1, 115))):
        cmds.select(auto)
        bones = [cmds.joint(n=name + part + '_Bnd', p=place, r=True) for part, place in (
            ('Start', (0, 0, 0)), ('Middle', (4, 0, 0)), ('End', (3, 0, 0)))]
        cmds.setAttr(bones[1] + '.jo', *orient)
        handle = cmds.ikHandle(sj=bones[0], ee=bones[2], sol='ikRPsolver', n=name + '_Ik')[0]
        mover = cmds.circle(n=name + '_Ctrl', ch=False)[0]
        cmds.parent(mover, ctrl, r=True)
        cmds.xform(mover, ws=True, t=[v * 0.8 for v in cmds.xform(handle, q=True, ws=True, t=True)])
        cmds.parent(handle, mover)


def twisted_spline():
    """Up vectors far from each other and from a right angle to the chain, in a stretched space"""
    ctrl, auto, _ = control()
    space = cmds.group(em=True, n='Space', p=auto)
    cmds.setAttr(space + '.s', 1.3, 0.7, 0.9)
    cmds.setAttr(space + '.r', 20, 10, 40)
    cmds.select(space)
    bones = [cmds.joint(n='Twist_{}_Bnd'.format(i), p=(min(i, 1), 0, 0), r=True) for i in range(7)]
    curve = cmds.curve(d=1, p=[(0, 0, 0), (9, 0, 0)], n='Line_Crv')
    cmds.parent(curve, space, r=True)
    handle = cmds.ikHandle(sj=bones[0], ee=bones[-1], sol='ikSplineSolver', c=curve, ccv=False, pcv=False)[0]
    cmds.setAttr(handle + '.dTwistControlEnable', True)
    for attr, value in (('dWorldUpType', 4), ('dForwardAxis', 0), ('dWorldUpAxis', 3)):
        cmds.setAttr('{}.{}'.format(handle, attr), value)
    for name, attr, turn in (('Start', '', (50, 10, 35)), ('End', 'End', (-70, -20, -40))):
        up = cmds.group(em=True, n=name + '_Up', p=ctrl)
        cmds.setAttr(up + '.r', *turn)
        cmds.setAttr(up + '.s', 1, 2, 0.6)
        cmds.setAttr('{}.dWorldUpVector{}'.format(handle, attr), 0, 0, 1)
        wire((up + '.worldMatrix[0]', '{}.dWorldUpMatrix{}'.format(handle, attr)))


def aim_along_its_up():
    ctrl, auto, _ = control()
    for name, vectors in (('A', dict(aim=(0, 1, 0), u=(0, 1, 0))), ('B', dict(aim=(1, 0, 0), u=(0, 1, 0), wut='vector', wu=(0, 1, 0))),
                          ('C', dict(aim=(0, 0, 1), u=(6e-6, 0, 1))),       # Maya takes these for the same direction
                          ('D', dict(aim=(0, -1, 0), u=(0, 1, 0))), ('E', dict(aim=(2, -3, 1), u=(2, -3, 1))),
                          ('F', dict(aim=(0, 0, 1), u=(2e-5, 0, 1))), ('G', dict(aim=(0, 0, 1), u=(5e-6, 2e-5, 1)))):
        cmds.select(cl=True)
        bone = cmds.joint(n=name + '_Bnd')
        goal = cmds.group(em=True, p=ctrl)
        cmds.setAttr(goal + '.t', 0, 5, 0)
        cmds.aimConstraint(goal, bone, **vectors)
    for size in (0.02, 30):                                             # its limit goes with the scale of the parent
        small = cmds.group(em=True, n='Small{}_Grp'.format(int(size)), p=auto)
        cmds.setAttr(small + '.s', size, size * 1.04, size)
        cmds.select(small)
        bone = cmds.joint(n='Small{}_Bnd'.format(int(size)))
        goal = cmds.group(em=True, p=ctrl)
        cmds.setAttr(goal + '.t', 5, 0.3, 0.2)
        cmds.aimConstraint(goal, bone, aim=(1, 0, 0), u=(0, 1, 0), wut='object', wuo=goal)


def on_a_surface():
    """The two nodes that stick something to a surface: a curved one, one with edges and a closed one, all of them moving"""
    ctrl, auto, _ = control()
    for name, make in (('A', lambda: cmds.nurbsPlane(u=3, v=2, w=6, lr=0.7, ax=(0, 1, 0))), ('B', lambda: cmds.nurbsPlane(d=1, u=4, v=3, w=8)),
                       ('C', lambda: cmds.cylinder(r=2, hr=3, s=8, nsp=2))):
        surface = cmds.rename(make()[0], name + '_Nurb')
        for cv in cmds.ls(surface + '.cv[*]', fl=True):
            cmds.move(*[rng.uniform(-0.4, 0.4) for _ in 'xyz'], cv, r=True)
        cmds.delete(surface, ch=True)
        cmds.parent(surface, auto)
        cmds.setAttr(surface + '.r', 20, 30, 10)
        cmds.setAttr(surface + '.s', 1.5, 1, 0.7)
        shape = cmds.listRelatives(surface, s=True)[0]
        goal = cmds.circle(n=name + '_Ctrl', ch=False)[0]
        cmds.setAttr(goal + '.t', *[rng.uniform(-3, 3) for _ in 'xyz'])
        for percent in (False, True):
            near, at = cmds.createNode('closestPointOnSurface'), node('pointOnSurfaceInfo', turnOnPercentage=percent)
            wire((shape + '.worldSpace[0]', near + '.inputSurface'), (shape + '.worldSpace[0]', at + '.inputSurface'))
            apart, built, turn = [cmds.createNode(k) for k in ('decomposeMatrix', 'fourByFourMatrix', 'decomposeMatrix')]
            cmds.select(cl=True)
            bone = cmds.joint(n='{}{}_Bnd'.format(name, int(percent)))
            wire((goal + '.worldMatrix[0]', apart + '.inputMatrix'), (apart + '.outputTranslate', near + '.inPosition'))
            if percent:
                part = node('multiplyDivide', input2X=0.1)
                wire((ctrl + '.amount', part + '.input1X'), (part + '.outputX', at + '.parameterU'), (part + '.outputX', at + '.parameterV'))
                rows = ('normalizedTangentU', 'XYZ'), ('normal', 'XYZ'), ('tangentV', 'xyz')
            else:
                wire((near + '.parameterU', at + '.parameterU'), (near + '.parameterV', at + '.parameterV'), (near + '.position', bone + '.s'))
                rows = ('normalizedNormal', 'XYZ'), ('tangentU', 'xyz'), ('normalizedTangentV', 'XYZ')
            for row, (attr, axes) in enumerate(rows + (('position', 'XYZ'),)):
                for column, axis in enumerate(axes):
                    wire(('{}.{}{}'.format(at, attr, axis), '{}.in{}{}'.format(built, row, column)))
            wire((built + '.output', turn + '.inputMatrix'), (turn + '.outputTranslate', bone + '.t'), (turn + '.outputRotate', bone + '.r'))


def moves_by_itself():
    """Time, into a number and into an angle"""
    ctrl, auto, _ = control()
    cmds.currentUnit(time='ntsc')
    wave, size = cmds.createNode('sin'), cmds.createNode('multiplyDivide')
    wire(('time1.outTime', auto + '.rx'), ('time1.outTime', wave + '.input'), (wave + '.output', size + '.input1X'),
         (ctrl + '.amount', size + '.input2X'), (size + '.outputX', auto + '.tx'))


# meshes ------------------------------------------------------------------------------------
def rigid_meshes():
    """Meshes without a skin: in a control, in a joint, in a mirrored group, and held by constraints"""
    ctrl, auto, bone = control()
    second, offset, tip = control('Tip_Ctrl', 'Tip_Bnd', ctrl)

    def cube(name, parent=None, *turn):
        made = cmds.polyCube(n=name, w=2, h=1, d=3, ch=False)[0]
        if parent:
            cmds.parent(made, parent, r=True)
        cmds.setAttr(made + '.t', *[rng.uniform(-3, 3) for _ in 'xyz'])
        cmds.setAttr(made + '.r', *[rng.uniform(-90, 90) for _ in 'xyz'])
        return made
    cube('InControl', second)
    cube('InJoint', tip)
    other = cmds.group(em=True, n='Other_Side', p=auto)
    cmds.setAttr(other + '.s', -1, 1.5, 0.7)
    cube('Mirrored', other)
    cmds.parentConstraint(tip, cube('Held'), mo=True)
    two = cube('Between')
    cmds.parentConstraint(tip, ctrl, two, mo=True)
    cmds.scaleConstraint(tip, two, mo=True)
    sack = cube('Sack', second)
    cmds.setAttr(sack + '.s', 1, 2, 3)
    cmds.setAttr(ctrl + '.amount', 2)
    wire((ctrl + '.amount', cmds.blendShape(changed(sack, 'Full', 3), sack)[0] + '.Full'))
    cube('Still')
    cube('Hidden', ctrl)
    cmds.hide('Hidden')
    animated = cube('Animated')
    cmds.setKeyframe(animated + '.tx')
    return ['Between', 'Held', 'InControl', 'InJoint', 'Mirrored', 'Sack'], ['Animated is not exported', 'animCurveTL']


def changed(mesh, name, size=1.0):
    """A copy with some of its points somewhere else, to use as a target"""
    copy = cmds.duplicate(mesh, n=name)[0]
    for vertex in cmds.ls(copy + '.vtx[*]', fl=True):
        if rng.random() < 0.4:
            cmds.move(*[rng.uniform(-size, size) for _ in 'xyz'], vertex, r=True, os=True)
    cmds.parent(copy, w=True) if cmds.listRelatives(copy, p=True) else None
    cmds.hide(copy)
    return copy


def blend_shapes():
    """Every way to drive a target that a face has, under a skin, on a mesh that was moved and mirrored"""
    ctrl, auto, bone = control()
    second, offset, tip = control('Tip_Ctrl', 'Tip_Bnd', ctrl)
    cmds.addAttr(ctrl, ln='open', dv=0.25, min=-1, max=1, k=True)
    face = cmds.polySphere(n='Face', sx=10, sy=8, r=3, ch=False)[0]
    cmds.setAttr(face + '.t', 1, 2, 0.5)
    cmds.setAttr(face + '.r', 20, 30, 10)
    cmds.setAttr(face + '.s', -1, 1.2, 0.8)
    names = ['direct', 'keyed', 'turned', 'full', 'both', 'lowest', 'smooth', 'painted', 'still', 'odd']
    targets = {name: changed(face, name) for name in names + ['half', 'under']}
    shapes = cmds.blendShape([targets[n] for n in names], face, n='Face_BS')[0]
    at = {name: i for i, name in enumerate(names)}
    cmds.blendShape(shapes, e=True, ib=True, t=(face, at['full'], targets['half'], 0.4))
    cmds.blendShape(shapes, e=True, ib=True, t=(face, at['full'], targets['under'], -0.5))
    wire((ctrl + '.open', shapes + '.direct'))
    for driver, value in ((0, 0), (4, 0.3), (10, 1)):
        cmds.setDrivenKeyframe(shapes + '.keyed', cd=ctrl + '.amount', dv=driver, v=value)
    wire((second + '.rotateX', shapes + '.turned'), (ctrl + '.open', shapes + '.full'))
    for method, name in enumerate(('both', 'lowest', 'smooth')):
        mix = node('combinationShape', combinationMethod=method)
        wire((ctrl + '.open', mix + '.inputWeight[0]'), (shapes + '.keyed', mix + '.inputWeight[1]'), (mix + '.outputWeight', shapes + '.' + name))
    wire((second + '.amount', shapes + '.painted'))
    for i in range(20):
        cmds.setAttr('{}.inputTarget[0].inputTargetGroup[{}].targetWeights[{}]'.format(shapes, at['painted'], i), i / 20.0)
    cmds.setAttr(shapes + '.still', 0.6)                        # nobody moves it: it stays as it is
    cmds.expression(s=shapes + '.odd = 0.3')
    cmds.setAttr(shapes + '.envelope', 0.8)
    cmds.delete(list(targets.values()))                         # they live in the node
    cmds.skinCluster(bone, tip, face, tsb=True)
    brow = cmds.polyPlane(n='Brow', sx=4, sy=3, w=4, h=3, ch=False)[0]
    follower = cmds.blendShape(changed(brow, 'direct'), changed(brow, 'tilted'), brow)[0]
    wire((shapes + '.direct', follower + '.direct'), (second + '.amount', follower + '.tilted'))
    cmds.skinCluster(tip, brow, tsb=True)
    late = cmds.blendShape(changed(brow, 'late'), brow, after=True)[0]
    cmds.setAttr(late + '.envelope', 0)
    return ['Brow', 'Face'], ['still has no input', 'the shape odd is not exported', 'only Maya knows expression', 'what these do stays']


def materials():
    """Colors of three kinds of material, on faces, with an image"""
    ctrl, auto, _ = control()
    image = os.path.join(FOLDER, 'skin.png')
    with open(image, 'wb') as handle:
        handle.write(b'')
    ball = cmds.polySphere(n='Ball', sx=6, sy=4, ch=False)[0]
    cmds.parent(ball, ctrl)
    for number, (kind, values) in enumerate((('lambert', dict(color=(1, 0.5, 0), diffuse=1, transparency=(0.25, 0.25, 0.25))),
                                             ('standardSurface', dict(baseColor=(0.1, 0.2, 0.3), metalness=1, specularRoughness=0.4)),
                                             ('blinn', {}))):
        made, group = cmds.shadingNode(kind, asShader=True, n='Paint{}'.format(number)), cmds.sets(r=True, nss=True, em=True)
        wire((made + '.outColor', group + '.surfaceShader'))
        for attr, value in values.items():
            cmds.setAttr('{}.{}'.format(made, attr), *(value if isinstance(value, tuple) else (value,)))
        cmds.sets('{}.f[{}:{}]'.format(ball, number * 6, number * 6 + 5 if number < 2 else 23), e=True, fe=group)
    wire((cmds.shadingNode('file', asTexture=True, n='Image') + '.outColor', 'Paint2.color'))
    cmds.setAttr('Image.fileTextureName', image, type='string')
    cube = cmds.polyCube(n='Cube', ch=False)[0]
    cmds.parent(cube, ctrl)
    cmds.sets(cube, e=True, fe=cmds.listConnections('Paint1', type='shadingEngine')[0])
    return ['Ball', 'Cube'], []


def meshes_like_maya(setup):
    """The points of every mesh in many poses, and what is said of what does not go"""
    names, words = setup()
    path, said = os.path.join(FOLDER, setup.__name__ + '.usd'), []
    real, export_mesh.cmds.warning = export_mesh.cmds.warning, said.append
    try:
        export_usd.export(path, setup.__name__)
    finally:
        export_mesh.cmds.warning = real
    assert all(any(w in s for s in said) for w in words), said
    export_usd.load_pxr()
    from pxr import Usd
    stage = Usd.Stage.Open(path)
    meshes, rig = rig_stage.meshes(stage), MutantRig(rig_stage.load(stage))
    assert sorted(m['name'] for m in meshes) == names, [m['name'] for m in meshes]
    meshes.sort(key=lambda m: m['name'])
    poses = check.poses(rig.channels, 10.0)
    shapes = [cmds.listRelatives(n, s=True, ni=True, f=True)[0] for n in names]
    _, values = reference.record(poses, [(s, 'worldSpace') for s in shapes])
    for pose, row in zip(poses, values):
        rig.reset()
        for plug, value in pose.items():
            rig.solver.set(plug[0], plug[1], value)
        rig.evaluate()
        for mesh, flat in zip(meshes, row):
            far = max(abs(a - b) for a, b in zip(flat, (v for p in skinned.points_of(mesh, rig) for v in p)))
            assert far < 1e-3, '{} is {} cm away'.format(mesh['name'], far)
    return meshes


def look_of_materials():
    ball, cube = meshes_like_maya(materials)
    assert [ball['materials'][i]['name'] for i in ball['faces']] == [
        'Paint{}'.format(min(i // 6, 2)) for i in range(len(ball['counts']))], ball['faces']
    first, second, third = sorted(ball['materials'], key=lambda m: m['name'])
    near = [(first['color'], (1, 0.5, 0)), ([first['opacity']], [0.75]), (second['color'], (0.1, 0.2, 0.3)),
            ([second['metallic'], second['roughness'], second['opacity']], [1, 0.4, 1]), (third['color'], (1, 1, 1))]
    assert all(abs(a - b) < 1e-5 for here, there in near for a, b in zip(here, there)), ball['materials']
    assert os.path.normcase(os.path.abspath(third['texture'])) == os.path.normcase(os.path.join(FOLDER, 'skin.png')), third
    assert cube['materials'] == [second] and set(cube['faces']) == {0}, cube['materials']


# setups that have to be refused ---------------------------------------------------------------
def an_expression():
    _, auto, _ = control()
    cmds.expression(s=auto + '.rx = time * 3')


def keys_that_repeat():
    ctrl, auto, _ = control()
    for at in (0, 1, 3):
        cmds.setDrivenKeyframe(auto + '.tx', cd=ctrl + '.ty', dv=at, v=at * at)
    cmds.setAttr(cmds.ls(type='animCurveUL')[0] + '.postInfinity', 3)


def animated():
    ctrl, _, _ = control()
    for frame in (1, 10):
        cmds.setKeyframe(ctrl + '.tx', t=frame, v=frame)


def like_maya(setup):
    setup()
    path = os.path.join(FOLDER, 'rig.usd')
    rig = export_usd.export(path, setup.__name__)
    fast = MutantRig.open(path)
    slow = MutantRig.open(path, fast=False)
    for pose in check.poses(fast.channels, 10.0, clock=fast.clock):
        for one in (fast, slow):
            one.reset()
            for plug, value in pose.items():
                one.solver.set(plug[0], plug[1], value)
            one.evaluate()
        far = max(abs(a - b) for j in fast.joints for a, b in zip(fast.joint(j['name']), slow.joint(j['name'])))
        assert far < 1e-9, 'C++ and Python differ by {}'.format(far)
    assert rig['report']['ties'] == [], rig['report']


def refused(setup, *words):
    setup()
    path = os.path.join(FOLDER, setup.__name__ + '.usd')
    try:
        export_usd.export(path)
    except RuntimeError as error:
        assert all(w in str(error) for w in words), error
        assert not os.path.exists(path)
        return
    raise AssertionError('it was exported')


def notices_what_is_left_out():
    """Names say what is a joint and what is a control: the rest is reported"""
    ctrl, _, _ = control()
    note = cmds.group(em=True, n='Some_Block')                  # as if a block had made these
    cmds.addAttr(note, ln='notes', dt='string')
    cmds.setAttr(note + '.notes', "['Main_Ctrl', 'Main_Auto', 'Main_Bnd']", type='string')
    control('tail_CTL', 'tail_jnt', ctrl)
    hat = cmds.polyCube(n='Hat_Geo', ch=False)[0]
    cmds.parentConstraint(ctrl, hat)
    cmds.expression(s=hat + '.sx = 1 + Main_Ctrl.tx')
    tail = cmds.polyCube(n='Tail_Geo', ch=False)[0]
    control('fin_CTL', 'Fin_Bnd', ctrl)
    cmds.skinCluster('tail_jnt', tail, tsb=True)
    left = export_usd.export(os.path.join(FOLDER, 'left.usd'))['report']['left out']
    assert left == {'joints': ['tail_jnt'], 'meshes': ['Hat_Geo', 'Tail_Geo'], 'controls': ['fin_CTL']}, left


def writes_nothing_that_moves_wrong():
    """A solver with a mistake in it, to see that the check finds it"""
    fk_chain()
    right = nodes._MD[1]
    nodes._MD[1] = (lambda a, b: a * b * 1.01, 'multiply')
    path = os.path.join(FOLDER, 'wrong.usd')
    try:
        export_usd.export(path)
    except export_usd.NotLikeMaya as error:
        assert 'Tip_Bnd' in str(error) and not os.path.exists(path), error
    else:
        raise AssertionError('it was exported')
    finally:
        nodes._MD[1] = right


def leaves_the_scene_alone():
    fk_chain()
    cmds.setAttr('Main_Ctrl.amount', 3)
    cmds.file(modified=False)
    before = {p: cmds.getAttr(p) for p in cmds.ls('*.translate', '*.rotate', '*.scale', '*.amount')}
    export_usd.export(os.path.join(FOLDER, 'again.usd'))
    assert before == {p: cmds.getAttr(p) for p in before} and not cmds.file(q=True, modified=True)
    assert not cmds.ls(type='animCurve')


def main():
    tests = [(s.__name__, lambda s=s: like_maya(s)) for s in (
        fk_chain, driven_keys, weighted_keys_that_go_on, one_key, ranges, maths, matrices, partial_aim, mixed_constraints, limits,
        stretched_ik, knees_that_bend_sideways, twisted_spline, aim_along_its_up, on_a_surface, moves_by_itself)]
    tests += [(s.__name__, lambda s=s, w=w: refused(s, *w)) for s, w in (
        (an_expression, ['expression']), (keys_that_repeat, ['repeats']), (animated, ['animCurveTL']))]
    tests += [(s.__name__, lambda s=s: meshes_like_maya(s)) for s in (rigid_meshes, blend_shapes)]
    tests += [(t.__name__, t) for t in (look_of_materials, notices_what_is_left_out, writes_nothing_that_moves_wrong, leaves_the_scene_alone)]
    failed = 0
    for name, test in tests:
        cmds.file(new=True, f=True)
        try:
            test()
            print('ok     ' + name)
        except Exception:
            failed += 1
            print('FAILED ' + name)
            traceback.print_exc(file=sys.stdout)
    print('{} of {} failed'.format(failed, len(tests)) if failed else 'all good')
    headless_build.leave(1 if failed else 0)


main()
