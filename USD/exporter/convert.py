"""Turn the setups that only Maya runs into plain Maya nodes that the exporter knows.

Run it on a copy of the rig, in its bind pose, before the export. It changes the scene:

    from Mutant_Tools.USD.exporter import convert
    convert.say(convert.run())

Each setup has a function of its own, and run() does them in the order they need:

    pose_interpolators  poseInterpolator (corrective shapes): the angles to its poses, summed by blendWeighted nodes.
                        Exact for the linear kind. One that is not linear in those angles stays, and the report says so.
    free_shear          a shear wired into a composeMatrix, which the solver reads only once: unplugged, when that
                        changes nothing the rig exports.
    delta_mush          deltaMush after a skinCluster: new weights for the skin, the nearest to it that a skin can be.
    mesh_pins           uvPin on a skinned mesh: hidden NURBS patches skinned like the mesh under the pin, read by a
                        uvPin. One patch carries the place, another one the turn.
    wire_twist          the twist that the locators of a wire give to what it bends: a turn after each follicle on it.

What is not exact is fitted over random poses of the rig's own controls. The report says how far each part is from
what Maya did before, measured in poses the fit did not see. Then the export checks the converted rig, as always.
Nothing here is a plugin or a custom node: the copy stays plain Maya.
"""
import math
import random

import numpy as np
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

from . import export_graph, export_mesh

GROUP = 'USD_Convert_Grp'       # what is made for the patches
POSES = 80
TEST = 5                        # every fifth pose is kept out of the fits, to measure them
MOVED = 0.5                     # the part of the channels that a pose moves
MOST = 8                        # influences of a point in the new weights: what Unreal takes
CANDIDATES = 18                 # influences each point may choose from
TWIST = 45.0                    # degrees the locators of a wire turn to, at most
EXACT = 1e-4
X_AXIS = (1.0, 0.0, 0.0)


# poses -------------------------------------------------------------------------------------------------------------
class Poser(object):
    """Random poses of the rig's own controls. The first one is the bind pose, as the scene is now."""

    def __init__(self, count=POSES, seed=7, controls=None):
        self.channels, self.reach = [], {}
        size = rig_size()
        for control in controls or export_graph.all_controls():
            # a control moves about as far as it is big: a small one on a strap does not go across the body
            box = cmds.exactWorldBoundingBox(cmds.listRelatives(control, shapes=True, type='nurbsCurve', fullPath=True))
            self.reach[control] = min(0.1 * size, max(0.005 * size, 0.5 * max(box[3] - box[0], box[4] - box[1], box[5] - box[2])))
            for attr in cmds.listAttr(control, keyable=True, unlocked=True, scalar=True) or []:
                plug = '{}.{}'.format(control, attr)
                if attr != 'visibility' and '.' not in attr and cmds.getAttr(plug, settable=True):
                    self.channels.append(plug)
        self.rest = {plug: cmds.getAttr(plug) for plug in self.channels}
        self.now = dict(self.rest)
        rng = random.Random(seed)
        self.poses = [{}]
        for n in range(count - 1):
            strength = (1.0, 0.6, 0.3)[n % 3]
            pose = {}
            for plug in self.channels:
                if rng.random() < MOVED:
                    value = self.value(rng, plug, strength, self.reach[plug.split('.')[0]])
                    if value is not None:
                        pose[plug] = value
            self.poses.append(pose)

    def value(self, rng, plug, strength, reach):
        node, attr = plug.split('.', 1)
        kind, rest = cmds.getAttr(plug, type=True), self.rest[plug]
        if kind == 'bool':
            return float(rng.randrange(2))
        if kind == 'enum':
            return float(rng.choice(enum_values(node, attr)))
        if kind not in ('doubleAngle', 'doubleLinear', 'double', 'float', 'long', 'short', 'byte'):
            return None
        low, high = limit(node, attr, 'min'), limit(node, attr, 'max')
        if kind == 'doubleAngle':
            value = rest + rng.uniform(-45.0, 45.0) * strength * math.radians(1.0) / ui_angle()
        elif kind == 'doubleLinear':
            value = rest + rng.uniform(-1.0, 1.0) * reach * strength
        elif attr.lower().startswith('scale') or attr.lower().endswith('scale'):
            value = rest * rng.uniform(0.85, 1.2) if rest else rest + rng.uniform(-0.1, 0.1)
        elif low is not None and high is not None:
            part = (0.4 if high - low > 20.0 else 1.0) * strength       # curls go from -100 to 100
            value = rng.uniform(rest + (low - rest) * part, rest + (high - rest) * part)
        else:
            value = rest + rng.uniform(-1.0, 1.0) * strength
        if kind in ('long', 'short', 'byte'):
            value = float(round(value))
        value = value if low is None else max(value, low)
        return value if high is None else min(value, high)

    def apply(self, pose):
        for plug in self.channels:
            value = pose.get(plug, self.rest[plug])
            if value != self.now[plug]:
                cmds.setAttr(plug, value)
                self.now[plug] = value

    def reset(self):
        self.apply({})

    def first(self, count):
        """The same channels, with only the first poses."""
        fewer = Poser.__new__(Poser)
        fewer.__dict__.update(self.__dict__)
        fewer.poses = self.poses[:count]
        return fewer

    def train(self):
        """True for the poses a fit learns from, False for the ones that measure it."""
        return np.arange(len(self.poses)) % TEST != TEST - 1


class Sampling(object):
    """Maya evaluates everything it is asked for, pose after pose, in the plain graph."""

    def __enter__(self):
        self.mode = cmds.evaluationManager(q=True, mode=True)[0]
        cmds.evaluationManager(mode='off')

    def __exit__(self, *_):
        cmds.evaluationManager(mode=self.mode)


def rig_size():
    places = [cmds.xform(j, q=True, ws=True, t=True) for j in export_graph.bind_joints()]
    if not places:
        return 100.0
    return max(1.0, max(max(p[i] for p in places) - min(p[i] for p in places) for i in range(3)))


def ui_angle():
    """One unit of an angle that reaches a plain number, in radians: angles leave in the unit of the UI."""
    return om.MAngle(1.0, om.MAngle.uiUnit()).asRadians()


def limit(node, attr, end):
    try:
        if cmds.attributeQuery(attr, node=node, **{end + 'Exists': True}):
            return cmds.attributeQuery(attr, node=node, **{end: True})[0]
    except (RuntimeError, TypeError):
        pass
    return None


def enum_values(node, attr):
    values, at = [], 0
    for item in (cmds.attributeQuery(attr, node=node, listEnum=True) or [''])[0].split(':'):
        if '=' in item:
            at = int(item.rpartition('=')[2])
        values.append(at)
        at += 1
    return values or [0]


def matrix(plug):
    return np.array(cmds.getAttr(plug)).reshape(4, 4)


def of_type(kind):
    """Nodes of a type that may come from a plugin that is not loaded: then there are none."""
    return cmds.ls(type=kind) if kind in cmds.allNodeTypes() else []


def name_of(node):
    return node.split('|')[-1].split(':')[-1]


# skinned meshes as numbers -----------------------------------------------------------------------------------------
class Skin(object):
    """A mesh and the skinCluster nearest to it: a point is the sum of weight * input point * matrix of influence,
    with matrix = geomMatrix * bindPreMatrix * world matrix of the influence, in the space of the mesh."""

    def __init__(self, shape):
        skins = cmds.ls(cmds.listHistory(shape, pdo=True) or [], type='skinCluster')
        if not skins:
            raise ValueError('no skinCluster')
        self.shape, self.node = shape, skins[0]
        if cmds.getAttr(self.node + '.skinningMethod') != 0:
            raise ValueError('{} is not linear skinning'.format(self.node))
        self.path = om.MSelectionList().add(shape).getDagPath(0)
        obj = om.MSelectionList().add(self.node).getDependNode(0)
        self.fn = oma.MFnSkinCluster(obj)
        objects = self.fn.influenceObjects()
        self.influences = [p.partialPathName() for p in objects]
        self.indices = [self.fn.indexForInfluenceObject(p) for p in objects]
        self.bind = np.array([matrix('{}.bindPreMatrix[{}]'.format(self.node, i)) for i in self.indices])
        self.geom = matrix(self.node + '.geomMatrix')
        index = self.fn.indexForOutputShape(self.path.node())
        self.input = om.MFnDependencyNode(obj).findPlug('input', False).elementByLogicalIndex(index).child(0)
        self.mesh = om.MFnMesh(self.path)
        self.world = np.array(list(self.path.inclusiveMatrix())).reshape(4, 4)
        counts, indices = self.mesh.getVertices()
        self.counts, self.faces = list(counts), list(indices)

    def inputs(self):
        return np.array(om.MFnMesh(self.input.asMObject()).getPoints())[:, :3]

    def matrices(self):
        worlds = np.array([matrix('{}.matrix[{}]'.format(self.node, i)) for i in self.indices])
        return np.einsum('ij,njk,nkl->nil', self.geom, self.bind, worlds)

    def points(self):
        return np.array(self.mesh.getPoints(om.MSpace.kObject))[:, :3]

    def weights(self):
        every = om.MFnSingleIndexedComponent()
        component = every.create(om.MFn.kMeshVertComponent)
        every.setCompleteData(self.mesh.numVertices)
        values = self.fn.getWeights(self.path, component)[0]
        return np.array(values).reshape(self.mesh.numVertices, len(self.influences))

    def set_weights(self, weights):
        every = om.MFnSingleIndexedComponent()
        component = every.create(om.MFn.kMeshVertComponent)
        every.setCompleteData(self.mesh.numVertices)
        self.fn.setWeights(self.path, component, om.MIntArray(range(len(self.influences))),
                           om.MDoubleArray(np.asarray(weights, float).ravel().tolist()), False)

    def edges(self):
        pairs, at = set(), 0
        for count in self.counts:
            face = self.faces[at:at + count]
            at += count
            for i in range(count):
                a, b = face[i], face[(i + 1) % count]
                pairs.add((min(a, b), max(a, b)))
        return np.array(sorted(pairs)).T


def skinned(inputs, matrices, weights):
    """[poses, points, 3] from inputs [poses, points, 3], matrices [poses, influences, 4, 4] and weights [points, influences]"""
    whole = np.concatenate([inputs, np.ones(inputs.shape[:2] + (1,))], 2)
    out = np.zeros(inputs.shape)
    for j in np.nonzero(np.abs(weights).max(0) > 0)[0]:
        rows = np.nonzero(weights[:, j])[0]
        out[:, rows] += (whole[:, rows] @ matrices[:, j])[..., :3] * weights[rows, j][None, :, None]
    return out


def record(poser, skins=(), plugs=()):
    """In every pose: the input points, matrices and points of each skin, and the matrix at each plug."""
    found = {s.shape: {'inputs': [], 'matrices': [], 'points': []} for s in skins}
    matrices = {plug: [] for plug in plugs}
    with Sampling():
        for pose in poser.poses:
            poser.apply(pose)
            for skin in skins:
                for part, read in (('inputs', skin.inputs), ('matrices', skin.matrices), ('points', skin.points)):
                    found[skin.shape][part].append(read())
            for plug in plugs:
                matrices[plug].append(matrix(plug))
        poser.reset()
    result = {shape: {part: np.array(values) for part, values in parts.items()} for shape, parts in found.items()}
    result.update({plug: np.array(values) for plug, values in matrices.items()})
    return result


def errors(got, want, poser):
    """mean, 95th percentile and most, in poses the fits did not see"""
    far = np.linalg.norm(np.asarray(got) - np.asarray(want), axis=-1)[~poser.train()]
    return {'mean': float(far.mean()), 'p95': float(np.percentile(far, 95)), 'max': float(far.max())}


def turned(a, b):
    """Degrees between rotations, [poses, 3, 3] each, axes in rows."""
    a, b = (m / np.linalg.norm(m, axis=-1, keepdims=True) for m in (a, b))
    return np.degrees(np.arccos(np.clip((np.einsum('pij,pij->p', a, b) - 1.0) / 2.0, -1.0, 1.0)))


# pose interpolators ------------------------------------------------------------------------------------------------
def pose_interpolators(samples=120, seed=3):
    """Every poseInterpolator whose outputs are a sum of the angles between its driver and its poses."""
    report = []
    for node in of_type('poseInterpolator'):
        try:
            report.append(_pose_interpolator(node, samples, seed))
        except ValueError as problem:
            report.append({'setup': 'pose interpolator', 'node': node, 'done': False, 'note': str(problem)})
            continue
        parent = cmds.listRelatives(node, parent=True, fullPath=True)
        alone = parent and len(cmds.listRelatives(parent[0], children=True) or []) == 1
        cmds.delete(parent[0] if alone else node)
    return report


def _pose_interpolator(node, samples, seed):
    drivers = []
    for d in cmds.getAttr(node + '.driver', mi=True) or []:
        plug = '{}.driver[{}].driverMatrix'.format(node, d)
        source = cmds.listConnections(plug, s=True, d=False, p=True)
        if not source:
            raise ValueError('driver {} has no input'.format(d))
        axis = np.eye(3)[int(cmds.getAttr('{}.driver[{}].driverTwistAxis'.format(node, d)))]
        drivers.append({'index': d, 'plug': plug, 'source': source[0], 'axis': axis, 'rest': matrix(plug)})
    if not drivers:
        raise ValueError('no driver')
    poses = cmds.getAttr(node + '.pose', mi=True) or []
    outputs = {}
    for i in poses:
        ends = cmds.listConnections('{}.output[{}]'.format(node, i), s=False, d=True, p=True) or []
        if ends:
            outputs[i] = ends
    if not outputs:
        raise ValueError('nothing reads it')
    directions = []                 # (driver, axis of the pose in the space of its parent)
    for driver in drivers:
        for i in poses:
            if cmds.getAttr('{}.pose[{}].poseType'.format(node, i)) == 2:          # twist only: no direction
                continue
            x, y, z, w = np.ravel(cmds.getAttr('{}.pose[{}].poseRotation[{}]'.format(node, i, driver['index'])))
            turn = np.array(list(om.MQuaternion(x, y, z, w).asMatrix())).reshape(4, 4)[:3, :3]
            axis = driver['axis'] @ turn
            if not any(d is driver and np.allclose(a, axis, atol=1e-6) for d, a in directions):
                directions.append((driver, axis))

    def features(turns):
        line = [1.0]
        for driver, axis in directions:
            pointing = driver['axis'] @ turns[drivers.index(driver)]
            pointing = pointing / np.linalg.norm(pointing)
            line.append(math.atan2(np.linalg.norm(np.cross(pointing, axis)), float(pointing @ axis)))
        return line

    def now():
        return [cmds.getAttr('{}.output[{}]'.format(node, i)) for i in sorted(outputs)]

    rest = [now(), features([matrix(d['source'])[:3, :3] for d in drivers])]
    # a matrix set on the driver does not reach the solve: a transform wired into it does
    rng, rows, values = np.random.default_rng(seed), [], []
    stand_ins = [cmds.createNode('transform', name='convertSample#', skipSelect=True) for _ in drivers]
    for driver, stand_in in zip(drivers, stand_ins):
        cmds.setAttr(stand_in + '.translate', *driver['rest'][3, :3])
        cmds.connectAttr(stand_in + '.matrix', driver['plug'], force=True)
    try:
        for k in range(samples):
            for driver, stand_in in zip(drivers, stand_ins):
                if k == 0:
                    angles = (0.0, 0.0, 0.0)
                elif k % 4 == 1:            # a turn around the twist axis alone
                    angles = tuple(driver['axis'] * rng.uniform(-170.0, 170.0))
                else:
                    angles = tuple(rng.uniform(-110.0, 110.0, 3))
                cmds.setAttr(stand_in + '.rotate', *[math.radians(a) / ui_angle() for a in angles])
            rows.append(features([matrix(s + '.matrix')[:3, :3] for s in stand_ins]))
            values.append(now())
    finally:
        for driver in drivers:
            cmds.connectAttr(driver['source'], driver['plug'], force=True)
        cmds.delete(stand_ins)
    rows, values = np.array(rows), np.array(values)
    if np.ptp(values, axis=0).max() < EXACT:
        raise ValueError('its outputs do not move when its driver turns')
    test = np.arange(samples) % TEST == TEST - 1
    coefficients = np.linalg.lstsq(rows[~test], values[~test], rcond=None)[0]
    off = float(np.abs(rows[test] @ coefficients - values[test]).max())
    if off > EXACT:
        raise ValueError('its outputs are not a sum of the angles to its poses: {:.3g} off'.format(off))
    off = max(off, float(np.abs(np.array(rest[1]) @ coefficients - rest[0]).max()))
    if off > EXACT:
        raise ValueError('it reads more of its driver than the direction: {:.3g} off in the bind pose'.format(off))

    base, unit = name_of(node).replace('Shape', ''), ui_angle()
    angles = []
    for n, driver in enumerate(drivers):
        pointing = cmds.createNode('vectorProduct', name='{}_Driver{}_Axis'.format(base, n), skipSelect=True)
        cmds.setAttr(pointing + '.operation', 3)
        cmds.setAttr(pointing + '.input1', *driver['axis'])
        cmds.setAttr(pointing + '.normalizeOutput', True)
        cmds.connectAttr(driver['source'], pointing + '.matrix')
        driver['node'] = pointing
    for n, (driver, axis) in enumerate(directions):
        angle = cmds.createNode('angleBetween', name='{}_Pose{}_Angle'.format(base, n), skipSelect=True)
        cmds.setAttr(angle + '.vector2', *axis)
        cmds.connectAttr(driver['node'] + '.output', angle + '.vector1')
        angles.append(angle + '.angle')
    worst = 0.0
    for k, (i, ends) in enumerate(sorted(outputs.items())):
        total = cmds.createNode('blendWeighted', name='{}_Pose{}_Weight'.format(base, i), skipSelect=True)
        cmds.setAttr(total + '.input[0]', 1.0)
        cmds.setAttr(total + '.weight[0]', coefficients[0][k])
        for n, angle in enumerate(angles):
            cmds.connectAttr(angle, '{}.input[{}]'.format(total, n + 1))
            cmds.setAttr('{}.weight[{}]'.format(total, n + 1), coefficients[n + 1][k] * unit)   # the angle comes in that unit
        for end in ends:
            before = cmds.getAttr(end)
            cmds.connectAttr(total + '.output', end, force=True)
            worst = max(worst, abs(cmds.getAttr(end) - before))
    return {'setup': 'pose interpolator', 'node': node, 'done': True, 'error': {'max': max(off, worst)},
            'note': '{} outputs from {} angles'.format(len(outputs), len(angles))}


# shear -------------------------------------------------------------------------------------------------------------
SHEAR = ('inputShear', 'inputShearX', 'inputShearY', 'inputShearZ')


def free_shear(poser=None, count=12):
    """Unplug the shear wired into composeMatrix nodes, where that changes nothing the rig exports."""
    wired = sheared()
    if not wired:
        return []
    poses = (poser or Poser(count)).first(count)
    seen = _exported(poses)
    report = []
    for whole, group in [(True, wired)] + [(False, [w]) for w in wired if len(wired) > 1]:
        group = [w for w in group if cmds.isConnected(*w)]
        if not group:
            continue
        rest = {end: cmds.getAttr(end)[0] if cmds.getAttr(end, type=True).endswith('3') else cmds.getAttr(end)
                for _, end in group}
        for source, end in group:
            cmds.disconnectAttr(source, end)
            value = rest[end]
            cmds.setAttr(end, *value) if isinstance(value, tuple) else cmds.setAttr(end, value)
        off = max(float(np.abs(a - b).max()) for a, b in zip(seen, _exported(poses)))
        if off < EXACT:
            report += [{'setup': 'shear', 'node': end, 'done': True, 'note': 'unplugged from ' + source}
                       for source, end in group]
            if whole:
                break
        else:
            for source, end in group:
                cmds.connectAttr(source, end, force=True)
            if len(group) == 1:
                report.append({'setup': 'shear', 'node': group[0][1], 'done': False,
                               'note': 'it changes what is exported, {:.3g} off without it'.format(off)})
    return report


def sheared():
    """(source, plug) of every shear wired into a composeMatrix"""
    wired = []
    for node in cmds.ls(type='composeMatrix'):
        for attr in SHEAR:
            for source in cmds.listConnections('{}.{}'.format(node, attr), s=True, d=False, p=True) or []:
                wired.append((source, '{}.{}'.format(node, attr)))
    return wired


def _exported(poser):
    """Matrices of the bind joints and controls and the weights of the blend shapes, pose after pose."""
    plugs = ['{}.worldMatrix[0]'.format(n) for n in export_graph.bind_joints() + export_graph.all_controls()]
    weights = ['{}.weight[{}]'.format(b, i) for b in cmds.ls(type='blendShape') for i in cmds.getAttr(b + '.weight', mi=True) or []]
    found = []
    with Sampling():
        for pose in poser.poses:
            poser.apply(pose)
            found.append(np.array([cmds.getAttr(p) for p in plugs] + [[cmds.getAttr(w)] * 16 for w in weights]))
        poser.reset()
    return found


# delta mush --------------------------------------------------------------------------------------------------------
def mushed():
    """([(deltaMush, Skin)], report of the ones that cannot be baked)"""
    found, report = [], []
    for node in of_type('deltaMush'):
        source = cmds.listConnections(node + '.input[0].inputGeometry', s=True, d=False) or []
        shapes = cmds.deformer(node, q=True, geometry=True) or []
        problem = None
        if len(shapes) != 1 or cmds.nodeType(shapes[0]) != 'mesh':
            problem = 'it deforms {} meshes'.format(len(shapes))
        elif not source or cmds.nodeType(source[0]) != 'skinCluster':
            problem = 'it does not come right after a skinCluster'
        elif cmds.listConnections(node + '.envelope', s=True, d=False):
            problem = 'its envelope has an input'
        else:
            try:
                skin = Skin(shapes[0])
                problem = None if skin.node == source[0] else 'it does not come right after the skin of its mesh'
            except ValueError as why:
                problem = str(why)
        if problem:
            report.append({'setup': 'delta mush', 'node': node, 'done': False, 'note': problem})
        else:
            found.append((node, skin))
    return found, report


def delta_mush(poser=None, recorded=None, found=None):
    """New weights for each skin that has a deltaMush after it, the nearest that a plain skin comes to both. The
    deltaMush goes."""
    if found is None:
        found, report = mushed()
    else:
        report = []
    if not found:
        return report
    poser = poser or Poser()
    recorded = recorded or record(poser, [skin for _, skin in found])
    for node, skin in found:
        data = recorded[skin.shape]
        before = skin.weights()
        print('convert: fitting the weights of {} ({} points) to {}'.format(skin.shape, len(before), node))
        weights = fit_weights(skin, data, before, poser.train())
        skin.set_weights(weights)
        cmds.delete(node)
        report.append({'setup': 'delta mush', 'node': node, 'done': True, 'mesh': skin.shape,
                       'error': errors(skinned(data['inputs'], data['matrices'], weights), data['points'], poser),
                       'note': 'without it, the old weights: mean {mean:.3f} max {max:.2f}'.format(
                           **errors(skinned(data['inputs'], data['matrices'], before), data['points'], poser))})
    return report


def fit_weights(skin, data, weights, train):
    """For each point, at most MOST influences out of the ones near it in the old weights, with the least distance to
    where it went in the poses that train, and a little pull towards the old weights smoothed."""
    edges = skin.edges()
    near = smooth(weights, edges, 10)
    near /= np.maximum(near.sum(1, keepdims=True), 1e-12)
    wide = smooth(weights, edges, 20)
    inputs, matrices, want = data['inputs'][train], data['matrices'][train], data['points'][train]
    whole = np.concatenate([inputs, np.ones(inputs.shape[:2] + (1,))], 2)
    result = np.zeros_like(weights)
    for i in range(len(weights)):
        chosen = np.argsort(-wide[i])[:CANDIDATES]
        chosen = chosen[wide[i][chosen] > 1e-4]
        if len(chosen) == 0:
            result[i] = weights[i]
            continue
        origin = want[0, i]
        moved = np.einsum('pk,pjkl->pjl', whole[:, i], matrices[:, chosen])[..., :3] - origin
        columns = moved.transpose(0, 2, 1).reshape(-1, len(chosen))
        target = (want[:, i] - origin).reshape(-1)
        found = solve_weights(columns, target, near[i][chosen])
        best = np.argsort(-found)[:MOST]
        best = best[found[best] > 1e-3]
        if len(best) < np.count_nonzero(found > 1e-3):
            found = np.zeros(len(chosen))
            found[best] = solve_weights(columns[:, best], target, near[i][chosen][best])
        result[i, chosen] = found / max(found.sum(), 1e-12)
    return result


def solve_weights(columns, target, prior):
    """Weights that are not negative and sum to one, nearly: least squares with two more terms."""
    whole = 30.0 * math.sqrt(len(target))       # the sum
    pull = 0.02 * math.sqrt(len(target))        # towards the prior
    gram = columns.T @ columns + whole ** 2 + pull ** 2 * np.eye(len(prior))
    return nnls(gram, columns.T @ target + whole ** 2 + pull ** 2 * prior)


def nnls(gram, rhs, rounds=200):
    """x >= 0 with the least |A x - b|, from A'A and A'b (Lawson and Hanson)."""
    n = len(rhs)
    free, x = np.zeros(n, bool), np.zeros(n)
    for _ in range(rounds):
        gradient = rhs - gram @ x
        if free.all() or gradient[~free].max() <= 1e-10:
            break
        free[np.argmax(np.where(free, -np.inf, gradient))] = True
        for _ in range(n + 1):
            z = np.zeros(n)
            z[free] = np.linalg.solve(gram[np.ix_(free, free)], rhs[free])
            if (z[free] > 0).all():
                x = z
                break
            out = free & (z <= 0)
            step = np.min(x[out] / (x[out] - z[out]))
            x = x + step * (z - x)
            free &= x > 1e-14
            x[~free] = 0.0
    return x


def smooth(weights, edges, times, step=0.5):
    a, b = edges
    count = np.bincount(np.concatenate([a, b]), minlength=len(weights))[:, None]
    for _ in range(times):
        total = np.zeros_like(weights)
        np.add.at(total, a, weights[b])
        np.add.at(total, b, weights[a])
        weights = np.where(count > 0, (1.0 - step) * weights + step * total / np.maximum(count, 1), weights)
    return weights


# pins on meshes ----------------------------------------------------------------------------------------------------
def pinned():
    """([{node, skin, coordinates, plugs}], report of the uvPins on meshes that cannot be rebuilt)"""
    found, report = [], []
    for node in cmds.ls(type='uvPin'):
        shapes = cmds.listConnections(node + '.deformedGeometry', s=True, d=False, sh=True) or []
        if not shapes or cmds.nodeType(shapes[0]) != 'mesh':
            continue
        used = [i for i in cmds.getAttr(node + '.coordinate', mi=True) or []
                if cmds.listConnections('{}.outputMatrix[{}]'.format(node, i), s=False, d=True)]
        if not used:
            continue
        try:
            skin = Skin(shapes[0])
        except ValueError as why:
            report.append({'setup': 'mesh pin', 'node': node, 'done': False, 'note': str(why)})
            continue
        found.append({'node': node, 'skin': skin, 'coordinates': used,
                      'plugs': ['{}.outputMatrix[{}]'.format(node, i) for i in used]})
    return found, report


def mesh_pins(poser=None, recorded=None, found=None):
    """Each uvPin that reads a skinned mesh becomes two hidden patches skinned like the points under it: a triangle
    for the place and the four points that turn most like the pin for the turn."""
    if found is None:
        found, report = pinned()
    else:
        report = []
    if not found:
        return report
    poser = poser or Poser()
    recorded = recorded or record(poser, list({p['skin'].shape: p['skin'] for p in found}.values()),
                                  [plug for p in found for plug in p['plugs']])
    group = cmds.ls(GROUP) or [cmds.createNode('transform', name=GROUP, skipSelect=True)]
    cmds.setAttr(group[0] + '.inheritsTransform', False)
    for pin in found:
        skin, data, done = pin['skin'], recorded[pin['skin'].shape], 0
        weights = skin.weights()
        rest = skinned(data['inputs'][:1], data['matrices'][:1], weights)[0]
        world = np.concatenate([rest, np.ones((len(rest), 1))], 1) @ skin.world
        around = _faces_around(skin)
        for coordinate, plug in zip(pin['coordinates'], pin['plugs']):
            truth = recorded[plug]
            try:
                made = _pin(pin['node'], coordinate, plug, truth, skin, data, weights, world[:, :3], around, group[0], poser)
            except ValueError as why:
                report.append({'setup': 'mesh pin', 'node': plug, 'done': False, 'note': str(why)})
                continue
            report.append(made)
            done += 1
        if done == len(pin['coordinates']):
            cmds.delete(pin['node'])
    return report


def _faces_around(skin):
    around, at = {}, 0
    for f, count in enumerate(skin.counts):
        face = skin.faces[at:at + count]
        at += count
        for v in face:
            around.setdefault(v, []).append(face)
    return around


def _pin(node, coordinate, plug, truth, skin, data, weights, world, around, group, poser):
    place, turn = truth[:, 3, :3], truth[:, :3, :3]
    distance = np.linalg.norm(world - place[0], axis=1)
    near = list(np.argsort(distance)[:36])
    triangle, middle = _triangle(world, near, around, place[0])
    corners = sorted(set(near) | set(triangle))
    moved = skinned(data['inputs'][:, corners], data['matrices'], weights[corners])
    moved = np.concatenate([moved, np.ones(moved.shape[:2] + (1,))], 2) @ skin.world
    moved = moved[..., :3]
    at = [corners.index(v) for v in triangle]
    where = np.einsum('j,pjk->pk', middle, moved[:, at])
    quad, off = _quad(moved[:, [corners.index(v) for v in near]], world[near], turn, poser.train())
    quad = [near[i] for i in quad]

    base = '{}_{}'.format(name_of(node), coordinate)
    u, v = middle[2], (middle[1] / (middle[0] + middle[1]) if middle[0] + middle[1] > 1e-9 else 0.0)
    point = _patch(base + '_Place_Nurb', skin, weights, triangle + triangle[2:], group)
    spin = _patch(base + '_Turn_Nurb', skin, weights, quad, group)
    placed = _pick(base + '_Place', _uv_pin(base + '_Place_UvPin', point, u, v), 'Translate')
    turning = _pick(base + '_Turn', _uv_pin(base + '_Turn_UvPin', spin, 0.5, 0.5), 'Rotate')
    rest = om.MMatrix(cmds.getAttr(plug))
    keep = om.MTransformationMatrix(rest)
    gap = [a - b for a, b in zip(list(rest)[12:15], cmds.getAttr(placed)[12:15])]     # a point outside its triangle
    keep.setTranslation(om.MVector(*gap), om.MSpace.kWorld)
    total = cmds.createNode('multMatrix', name=base + '_Pin_Mult', skipSelect=True)
    cmds.setAttr(total + '.matrixIn[0]', list(keep.asMatrix() * om.MMatrix(cmds.getAttr(turning)).inverse()), type='matrix')
    cmds.connectAttr(turning, total + '.matrixIn[1]')
    cmds.connectAttr(placed, total + '.matrixIn[2]')
    first = max(abs(a - b) for a, b in zip(cmds.getAttr(total + '.matrixSum'), rest))
    if first > EXACT:
        raise ValueError('the rebuilt pin is {:.3g} off at rest'.format(first))
    for end in cmds.listConnections(plug, s=False, d=True, p=True) or []:
        cmds.connectAttr(total + '.matrixSum', end, force=True)
    return {'setup': 'mesh pin', 'node': plug, 'done': True, 'now': total + '.matrixSum',
            'error': errors(where + gap, place, poser), 'turn': {'mean': float(off.mean()), 'max': float(off.max())}}


def _triangle(points, near, around, target):
    """The vertices of the triangle of the mesh nearest to a point, and where the point is in it."""
    best = None
    for face in {tuple(f) for v in near for f in around.get(v, [])}:
        count = len(face)
        corners = [(0, i, i + 1) for i in range(1, count - 1)] + ([(0, 1, 3), (1, 2, 3)] if count == 4 else [])
        for corner in corners:
            v = points[[face[i] for i in corner]]
            sides = np.c_[v[1] - v[0], v[2] - v[0]]
            s = np.linalg.lstsq(sides, target - v[0], rcond=None)[0]
            off = np.linalg.norm(v[0] + sides @ s - target)
            outside = max(0.0, -s.min(), s.sum() - 1.0)
            score = off + 20.0 * outside
            if best is None or score < best[0] - 1e-9:
                best = (score, [face[i] for i in corner], np.array([1.0 - s.sum(), s[0], s[1]]))
    if best is None:
        raise ValueError('no face of the mesh near it')
    middle = np.clip(best[2], 0.0, None)
    return best[1], middle / middle.sum()


def _frames(quads):
    """Axes of the middle of patches, [poses, 4, 3] in the order of their points (--, -+, +-, ++): normal, along u"""
    along = quads[:, 2] + quads[:, 3] - quads[:, 0] - quads[:, 1]
    across = quads[:, 1] + quads[:, 3] - quads[:, 0] - quads[:, 2]
    normal = np.cross(along, across)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    along = along / np.maximum(np.linalg.norm(along, axis=1, keepdims=True), 1e-12)
    return np.stack([normal, along, np.cross(normal, along)], 1)


def _quad(moved, rest, turn, train, tries=800, seed=5):
    """The four points (of moved, [poses, points, 3]) whose patch turns most like the pin."""
    rng = np.random.default_rng(seed)
    turn = turn / np.linalg.norm(turn, axis=-1, keepdims=True)

    def off(corners):
        frames = _frames(moved[:, corners])
        held = np.einsum('ij,pjk->pik', turn[0] @ frames[0].T, frames)
        return turned(held, turn)

    def score(corners):
        found = off(corners)
        return float(np.sqrt((found[train] ** 2).mean())) if np.isfinite(found).all() else 1e9

    spread = np.median(np.linalg.norm(rest - rest.mean(0), axis=1)) ** 2
    tried = []
    for _ in range(tries):
        corners = list(rng.choice(len(rest), 4, replace=False))
        q = rest[corners]
        if np.linalg.norm(np.cross(q[2] + q[3] - q[0] - q[1], q[1] + q[3] - q[0] - q[2])) < 0.05 * spread:
            continue
        tried.append((score(corners), corners))
    if not tried:
        raise ValueError('the mesh is too thin around it')
    best = min(tried, key=lambda t: t[0])
    for value, corners in sorted(tried, key=lambda t: t[0])[:4]:        # change one corner at a time
        for _ in range(2):
            for k in range(4):
                for other in range(len(rest)):
                    if other in corners:
                        continue
                    changed = corners[:k] + [other] + corners[k + 1:]
                    now = score(changed)
                    if now < value:
                        value, corners = now, changed
        best = min(best, (value, corners), key=lambda t: t[0])
    return best[1], off(best[1])[~train]


def _patch(name, skin, weights, points, group):
    """A hidden 2 x 2 patch on points of the mesh, skinned and shaped like them."""
    surface = cmds.nurbsPlane(name=name, degree=1, patchesU=1, patchesV=1, constructionHistory=False)[0]
    surface = cmds.parent(surface, group, relative=True)[0]
    cmds.xform(surface, worldSpace=True, matrix=skin.world.ravel().tolist())
    cmds.setAttr(surface + '.visibility', False)
    start = skin.inputs()
    for n, v in enumerate(points):
        cmds.xform('{}.cv[{}][{}]'.format(surface, n // 2, n % 2), objectSpace=True, translation=start[v].tolist())
    _shapes_onto(surface, skin, points)
    used = [j for j in range(len(skin.influences)) if weights[points, j].max() > 1e-6]
    made = cmds.skinCluster([skin.influences[j] for j in used], surface, toSelectedBones=True, name=name + '_Skin',
                            normalizeWeights=1, maximumInfluences=max(1, len(used)), obeyMaxInfluences=False)[0]
    order = cmds.skinCluster(made, q=True, influence=True)
    cmds.setAttr(made + '.geomMatrix', skin.geom.ravel().tolist(), type='matrix')
    for k, influence in enumerate(order):
        j = skin.influences.index(influence)
        cmds.setAttr('{}.bindPreMatrix[{}]'.format(made, k), skin.bind[j].ravel().tolist(), type='matrix')
        for n, v in enumerate(points):
            cmds.setAttr('{}.weightList[{}].weights[{}]'.format(made, n, k), weights[v, j] / weights[v, used].sum())
    return surface


def _shapes_onto(surface, skin, points):
    """The blend shapes before the skin of the mesh, on the patch: their weights come from the same plugs."""
    fn = om.MFnMesh(skin.path)
    turn = np.linalg.inv(skin.world[:3, :3])
    for node in cmds.ls(cmds.listHistory(skin.shape, pdo=True) or [], type='blendShape'):
        shapes, _ = export_mesh.blend_shapes(fn, node, skin.node, skin.path, skin.shape)
        targets, sources = [], []
        for shape in shapes:
            offsets = dict(zip(shape['points'], shape['offsets']))
            if not any(v in offsets for v in points):
                continue
            if shape['keys']:
                cmds.warning('{}: {} has in-betweens, the patch leaves it out'.format(surface, shape['name']))
                continue
            target = cmds.duplicate(surface, name='{}_{}'.format(surface, shape['name']))[0]
            for n, v in enumerate(points):
                move = np.array(offsets.get(v, (0.0, 0.0, 0.0))) @ turn
                cmds.move(*move, '{}.cv[{}][{}]'.format(target, n // 2, n % 2), relative=True, objectSpace=True)
            targets.append(target)
            sources.append('{}.{}'.format(*shape['source']))
        if targets:
            made = cmds.blendShape(targets + [surface], name='{}_{}'.format(surface, name_of(node)), origin='local')[0]
            for n, source in enumerate(sources):
                cmds.connectAttr(source, '{}.weight[{}]'.format(made, n))
            cmds.delete(targets)


def _uv_pin(name, surface, u, v):
    pin = cmds.createNode('uvPin', name=name, skipSelect=True)
    shape = cmds.listRelatives(surface, shapes=True, noIntermediate=True)[0]
    cmds.connectAttr(shape + '.worldSpace[0]', pin + '.deformedGeometry')
    cmds.setAttr(pin + '.normalizedIsoParms', True)
    cmds.setAttr(pin + '.normalAxis', 0)
    cmds.setAttr(pin + '.tangentAxis', 2)
    cmds.setAttr(pin + '.coordinate[0]', u, v)
    return pin + '.outputMatrix[0]'


def _pick(name, plug, what):
    node = cmds.createNode('pickMatrix', name=name, skipSelect=True)
    cmds.connectAttr(plug, node + '.inputMatrix')
    for part in ('Translate', 'Rotate', 'Scale', 'Shear'):
        cmds.setAttr('{}.use{}'.format(node, part), part == what)
    return node + '.outputMatrix'


# twist of wires ----------------------------------------------------------------------------------------------------
def wire_twist(poser=None, seed=3):
    """The exporter leaves out the twist that the locators of a wire give. Where follicles ride on what the wire bends,
    each gets a turn after it, from the same plugs that turned the locators, and what followed it follows the turn."""
    found, report = twisted()
    for wire, sources in found:
        follicles = []
        for shape in cmds.deformer(wire, q=True, geometry=True) or []:
            for follicle in cmds.listConnections(shape, s=False, d=True, type='follicle', shapes=True) or []:
                follicles.append(cmds.listRelatives(follicle, parent=True)[0])
        follicles = list(dict.fromkeys(follicles))
        if not follicles:
            report.append({'setup': 'wire twist', 'node': wire, 'done': False,
                           'note': 'no follicle rides on what it bends, so the turn has nowhere to go'})
            continue
        poser = poser or Poser()
        print('convert: the twist of {}, {} locators, {} follicles'.format(wire, len(sources), len(follicles)))
        report += _wire_twist(wire, sources, follicles, poser, seed)
    return report


def twisted():
    """([(wire, {twist plug: the plug that turns it})], report of twists that stay)"""
    found, report = [], []
    for wire in cmds.ls(type='wire'):
        sources = {}
        for i in cmds.getAttr(wire + '.wireLocatorTwist', mi=True) or []:
            plug = '{}.wireLocatorTwist[{}]'.format(wire, i)
            source = cmds.listConnections(plug, s=True, d=False, p=True)
            if source:
                sources[plug] = source[0]
            elif abs(cmds.getAttr(plug)) > 1e-9:
                report.append({'setup': 'wire twist', 'node': plug, 'done': False, 'note': 'it is turned, and nothing moves it'})
        if sources:
            found.append((wire, sources))
    return found, report


def _wire_twist(wire, sources, follicles, poser, seed):
    plugs = list(sources)
    for plug in plugs:
        cmds.disconnectAttr(sources[plug], plug)
    rng, unit = random.Random(seed), ui_angle()
    angles, twisted, straight = [], [], []
    with Sampling():
        for n, pose in enumerate(poser.poses):
            poser.apply(pose)
            strength = (1.0, 0.5, 0.25)[n % 3]
            if n == 0:
                values = [0.0] * len(plugs)
            elif n % 7 == 1:
                values = [rng.uniform(-TWIST, TWIST)] * len(plugs)
            else:
                values = [rng.uniform(-TWIST, TWIST) * strength for _ in plugs]
            values = [math.radians(v) / unit for v in values]
            for plug, value in zip(plugs, values):
                cmds.setAttr(plug, value)
            twisted.append([matrix(f + '.worldMatrix[0]') for f in follicles])
            for plug in plugs:
                cmds.setAttr(plug, 0.0)
            straight.append([matrix(f + '.worldMatrix[0]') for f in follicles])
            angles.append([v * unit for v in values])
        poser.reset()
    angles, train = np.array(angles), poser.train()
    change = np.array(twisted) @ np.linalg.inv(np.array(straight))         # what the twist adds after each follicle
    report = []
    for f, follicle in enumerate(follicles):
        fitted = _fit_turn(change[:, f], angles, train)
        moved = _turn_after(follicle, sources, plugs, fitted, unit)
        report.append({'setup': 'wire twist', 'node': follicle, 'done': True, 'error': fitted['error'],
                       'turn': fitted['turn'], 'note': ('what follows it: ' + ', '.join(moved)) if moved
                       else 'nothing followed this follicle'})
    return report


def _euler(turn):
    """xyz angles of rotations [poses, 3, 3], axes in rows"""
    y = np.arcsin(np.clip(-turn[:, 0, 2], -1.0, 1.0))
    return np.stack([np.arctan2(turn[:, 1, 2], turn[:, 2, 2]), y, np.arctan2(turn[:, 0, 1], turn[:, 0, 0])], 1)


def _rotation(angles):
    x, y, z = angles.T
    one = np.ones_like(x)
    turns = []
    for a, axes in ((x, (1, 2)), (y, (2, 0)), (z, (0, 1))):
        m = np.zeros((len(a), 3, 3))
        i, j = axes
        k = 3 - i - j
        m[:, k, k] = one
        m[:, i, i], m[:, i, j], m[:, j, i], m[:, j, j] = np.cos(a), np.sin(a), -np.sin(a), np.cos(a)
        turns.append(m)
    return turns[0] @ turns[1] @ turns[2]


def _fit_turn(change, angles, train):
    """rotate = angles @ turn, and translate = pivot (1 - R) + angles @ move: a transform with a rotate pivot"""
    rotations, steps = change[:, :3, :3], change[:, 3, :3]
    turn = np.linalg.lstsq(angles[train], _euler(rotations)[train], rcond=None)[0]
    turn[np.abs(turn) < 4e-3] = 0.0
    made = _rotation(angles @ turn)
    count, active = len(angles), np.nonzero(np.abs(turn).max(1) > 0)[0]
    terms = np.zeros((count, 3, 3 + 3 * len(active)))
    terms[:, :, :3] = (np.eye(3)[None] - made).transpose(0, 2, 1)
    for q, i in enumerate(active):
        for a in range(3):
            terms[:, a, 3 + 3 * q + a] = angles[:, i]
    lean = 0.02 * np.eye(terms.shape[2])
    found = np.linalg.lstsq(np.vstack([terms[train].reshape(-1, terms.shape[2]), lean]),
                            np.concatenate([steps[train].reshape(-1), np.zeros(terms.shape[2])]), rcond=None)[0]
    move = np.zeros((angles.shape[1], 3))
    move[active] = found[3:].reshape(-1, 3)
    test = ~train
    far = np.linalg.norm(terms @ found - steps, axis=1)[test]
    off = turned(made, rotations)[test]
    return {'turn_by': turn, 'pivot': found[:3], 'move': move,
            'error': {'mean': float(far.mean()), 'p95': float(np.percentile(far, 95)), 'max': float(far.max()),
                      'without': float(np.linalg.norm(steps[test], axis=1).mean())},
            'turn': {'mean': float(off.mean()), 'max': float(off.max())}}


def _turn_after(follicle, sources, plugs, fitted, unit):
    base = name_of(follicle)
    twist = cmds.createNode('transform', name=base + '_Twist', parent=follicle, skipSelect=True)
    after = cmds.createNode('transform', name=base + '_Twisted', parent=twist, skipSelect=True)
    cmds.setAttr(twist + '.rotatePivot', *fitted['pivot'])
    for a in range(3):
        # the plugs bring angles in the unit of the UI, and rotate takes them in it: only the move needs radians
        for attr, table, scale in (('rotate', fitted['turn_by'], 1.0), ('translate', fitted['move'], unit)):
            terms = [(sources[plug], table[i][a] * scale) for i, plug in enumerate(plugs) if abs(table[i][a]) > 1e-5]
            if not terms:
                continue
            total = cmds.createNode('blendWeighted', name='{}_Twist_{}{}'.format(base, attr[0].upper(), 'XYZ'[a]),
                                    skipSelect=True)
            for k, (source, weight) in enumerate(terms):
                cmds.connectAttr(source, '{}.input[{}]'.format(total, k))
                cmds.setAttr('{}.weight[{}]'.format(total, k), weight)
            cmds.connectAttr(total + '.output', '{}.{}{}'.format(twist, attr, 'XYZ'[a]))
    moved = []
    own = set(cmds.listRelatives(follicle, shapes=True, fullPath=True) or [])
    for child in cmds.listRelatives(follicle, children=True, type='transform', fullPath=True) or []:
        if name_of(child) != name_of(twist):
            moved.append(name_of(cmds.parent(child, after)[0]))
    pairs = cmds.listConnections(follicle, s=False, d=True, p=True, c=True) or []
    for source, end in zip(pairs[::2], pairs[1::2]):
        node, attr = end.split('.', 1)[0], source.split('.', 1)[1]
        if cmds.ls(node, long=True)[0] in own or node in (twist, after):
            continue
        constraint = 'onstraint' in cmds.nodeType(node) and '.target[' in end
        if constraint or attr.startswith(('worldMatrix', 'worldInverseMatrix')):
            cmds.connectAttr('{}.{}'.format(after, attr), end, force=True)
            moved.append(name_of(node))
    for plug in plugs:
        cmds.setAttr(plug, 0.0)
    return sorted(set(moved))


# all of them -------------------------------------------------------------------------------------------------------
def run(count=POSES, seed=7):
    """Convert every setup of the open scene that the exporter cannot take, as far as it goes. [{setup, node, done,
    error, note}]: error in the units of the scene, measured in poses the fits did not see."""
    report = pose_interpolators()
    mushes, left = mushed()
    pins, unpinned = pinned()
    report += left + unpinned
    if not (sheared() or mushes or pins or twisted()[0]):
        return report
    poser = Poser(count, seed)
    report += free_shear(poser)
    skins = list({skin.shape: skin for skin in [s for _, s in mushes] + [p['skin'] for p in pins]}.values())
    if skins:
        print('convert: recording {} poses of {} meshes and {} pins'.format(len(poser.poses), len(skins),
                                                                            sum(len(p['plugs']) for p in pins)))
        recorded = record(poser, skins, [plug for p in pins for plug in p['plugs']])
        report += delta_mush(poser, recorded, mushes)
        report += mesh_pins(poser, recorded, pins)
        report += _measure(poser, recorded, mushes, report)
    report += wire_twist(poser)
    cmds.select(clear=True)
    return report


def _measure(poser, recorded, mushes, report):
    """How far the converted rig is from what Maya did before: the meshes and the pins, in poses no fit saw."""
    made = {r['node']: r['now'] for r in report if r['setup'] == 'mesh pin' and r['done']}
    meshes = [skin for _, skin in mushes]
    now = record(poser, meshes, list(made.values()))
    found = []
    for skin in meshes:
        found.append({'setup': 'measured', 'node': skin.shape, 'done': True,
                      'error': errors(now[skin.shape]['points'], recorded[skin.shape]['points'], poser)})
    for plug, new in made.items():
        test = ~poser.train()
        found.append({'setup': 'measured', 'node': plug, 'done': True,
                      'error': errors(now[new][:, 3, :3], recorded[plug][:, 3, :3], poser),
                      'turn': {'mean': float(turned(now[new][test, :3, :3], recorded[plug][test, :3, :3]).mean()),
                               'max': float(turned(now[new][test, :3, :3], recorded[plug][test, :3, :3]).max())}})
    return found


def say(report):
    """The report, one line for each part."""
    if not report:
        print('convert: nothing to convert, the exporter takes this rig as it is')
        return
    for item in report:
        line = '{:<17} {:<12} {}'.format(item['setup'], 'converted' if item['done'] else 'LEFT AS IT IS', item['node'])
        error = item.get('error')
        if error:
            line += ' | ' + ' '.join('{} {:.4g}'.format(k, v) for k, v in error.items())
        if item.get('turn'):
            line += ' | degrees mean {mean:.2f} max {max:.2f}'.format(**item['turn'])
        if item.get('note'):
            line += ' | ' + item['note']
        print(line)
