"""Steal looks: take the shapes of a good head (a Meta Mutant, a sculpt, any rig with the same points) and add them to
another face rig, fired by the controls that rig already has.

    sample()   in the scene with the good face: pose it, keep how far every point moves
    solve()    in the scene with the rig: pose the control that should give the look, see what the joints already do and
               keep only the rest, taken back through the skin. Joints plus shape = the look, to the point
    build()    a blendShape in front of the skin, driven by those controls with stock nodes (works in every Maya)

A look fires from a *drive*:

    push('L_Nostril_Ctrl.ty', 1.1)                    full when that channel reaches 1.1
    fan('L_Mouth_Ctrl.tx', 'L_Mouth_Ctrl.ty', {...})  several looks around one control, by direction
    both('L_Smile', 'L_Sneer')                        only when both are on: takes back what they do twice
    aim([['L_Hip', 'L_Knee']], 'Pelvis', d, keys)     by where a limb points, IK or FK: for shapes that fix a bend

build() only needs Maya, so the file can travel with a rig next to its data.
"""
import json
import math

try:
    import numpy as np
except ImportError:         # build() and remove() work without it
    np = None

SMALL = 5e-4                # world units: moves under this are not kept
UTILITY = ('vectorProduct', 'condition', 'clamp', 'multiplyDivide', 'multMatrix', 'plusMinusAverage', 'animCurveUU')


# ------------------------------------------------------------------------------------------------- drives (no Maya)

def push(plug, full):
    """0 at rest, 1 when the channel reaches 'full' (negative works), stays at 1 after that"""
    return dict(plugs=[plug], planes=[[1. / full]])


def both(*names):
    """the product of other looks: for what two looks do twice when they are on together"""
    return dict(both=list(names))


def aim(pairs, space, direction, keys):
    """by where a limb points, so IK and FK give the same.

    pairs: [[joint, child], ...], each one read as a direction in the space of a joint that carries the body.
    direction: 3 numbers per pair, in the world with the rig at rest. The reading is the sum of the dot products.
    keys: [[reading, amount], ...]. cloth_push.fit_push finds direction and keys from examples.
    """
    return dict(aim=[list(p) for p in pairs], space=space, direction=[float(x) for x in direction],
                keys=[[float(a), float(b)] for a, b in keys])


def fan(plug_x, plug_y, poles, reach=90.):
    """drives for several looks around one control that moves in two directions.

    poles: {look: (x, y) where it is full}. A look fades to nothing at the direction of the next one, or 'reach'
    degrees away when the next one is further. Halfway to a pole is half the look.
    """
    names = sorted(poles, key=lambda n: math.atan2(poles[n][1], poles[n][0]))
    angle = [math.degrees(math.atan2(poles[n][1], poles[n][0])) for n in names]
    out = {}
    for i, n in enumerate(names):
        x, y = poles[n]
        planes = []
        for step in (-1, 1):
            gap = (angle[(i + step) % len(names)] - angle[i]) * step % 360 if len(names) > 1 else 360.
            zero = math.radians(angle[i] + step * min(gap or 360., reach))
            zx, zy = math.cos(zero), math.sin(zero)
            size = x * zy - y * zx              # cross(p, zero) / cross(pole, zero)
            planes.append([zy / size, -zx / size])
        out[n] = dict(plugs=[plug_x, plug_y], planes=planes)
    return out


def weight(drive, values, drives=None):
    """how much of a look fires; values: {plug: value}, plugs that are not there count as 0"""
    if 'both' in drive:
        w = 1.
        for n in drive['both']:
            w *= weight(drives[n], values, drives)
        return w
    v = [values.get(p, 0.) for p in drive['plugs']]
    return min(max(min(sum(a * b for a, b in zip(p, v)) for p in drive['planes']), 0.), 1.)


# -------------------------------------------------------------------------------------------- shapes (no Maya, numpy)

def side_mask(points, width):
    """1 on the left (+x), 0 on the right, smooth over 'width' units on each side of the middle"""
    t = np.clip(np.asarray(points, float)[:, 0] / width * .5 + .5, 0, 1)
    return t * t * (3 - 2 * t)


def split_sides(points, whole, left, right, width):
    """left and right moves that add up to the move of both together.

    Faces answer two sides at once a bit differently from left plus right: the difference is shared, smooth over the
    middle, so one side alone stays what it was and both together are exact.
    """
    rest = whole - left - right
    m = side_mask(points, width)[:, None]
    return left + rest * m, right + rest * (1 - m)


def corrective(rest, posed, move, linear):
    """rest space deltas that turn the posed points into rest + move; linear: a 3x3 per point (row vectors)"""
    need = np.asarray(rest, float) + move - posed
    return np.einsum('ni,nij->nj', need, np.linalg.inv(linear))


def pack(deltas, small=SMALL):
    """only the points that move, rounded: small enough for a json next to the rig"""
    i = np.nonzero(np.linalg.norm(deltas, axis=1) > small)[0]
    return dict(points=[int(x) for x in i], deltas=[[round(float(v), 6) for v in d] for d in deltas[i]])


def unpack(shape, count):
    out = np.zeros((count, 3))
    if shape['points']:
        out[shape['points']] = shape['deltas']
    return out


# ------------------------------------------------------------------------------------------------------ read in Maya

def _dag(node):
    import maya.api.OpenMaya as om
    path = om.MSelectionList().add(node).getDagPath(0)
    return path.extendToShape() if path.apiType() == om.MFn.kTransform else path


def points(mesh):
    """world space points as an array"""
    import maya.api.OpenMaya as om
    return np.array(om.MFnMesh(_dag(mesh)).getPoints(om.MSpace.kWorld), float)[:, :3]


class posed(object):
    """with posed({'ctrl.ty': 1}): ... sets the channels and always puts them back"""

    def __init__(self, values):
        self.values = values

    def __enter__(self):
        from maya import cmds
        self.old = {p: cmds.getAttr(p) for p in self.values}
        for p, v in self.values.items():
            cmds.setAttr(p, float(v))

    def __exit__(self, *_):
        from maya import cmds
        for p, v in self.old.items():
            cmds.setAttr(p, v)


def sample(poses, meshes):
    """{mesh: {'rest': points, pose: moves}}; poses: {name: {plug: value}}. numpy.savez(path, **flat(...)) keeps it"""
    out = {m: {'rest': points(m)} for m in meshes}
    for name, values in poses.items():
        with posed(values):
            for m in meshes:
                out[m][name] = points(m) - out[m]['rest']
    return out


def flat(samples):
    return {'{}|{}'.format(m, k): v.astype('float32') for m, d in samples.items() for k, v in d.items()}


def closest_pose(mesh, plugs, move, start=None, limit=30., step=.05, rounds=10):
    """the channel values that bring the joints closest to a look: a good place for the look to be full"""
    rest = points(mesh)

    def moved(x):
        with posed(dict(zip(plugs, x))):
            return (points(mesh) - rest).ravel()

    x = np.zeros(len(plugs)) if start is None else np.array(start, float)
    now = moved(x)
    for _ in range(rounds):
        slope = np.stack([(moved(x + step * e) - now) / step for e in np.eye(len(plugs))], 1)
        dx = np.linalg.lstsq(slope, np.asarray(move, float).ravel() - now, rcond=None)[0]
        x = np.clip(x + dx, -limit, limit)
        now = moved(x)
        if abs(dx).max() < 1e-3:
            break
    return dict(zip(plugs, (float(v) for v in x)))


class Skin(object):
    """the linear part of a classic skinCluster, for the pose the scene is in"""

    def __init__(self, mesh, skin=None):
        import maya.api.OpenMaya as om
        import maya.api.OpenMayaAnim as oma
        from maya import cmds
        self.mesh = mesh
        self.skin = skin or (cmds.ls(cmds.listHistory(mesh, pdo=True) or [], type='skinCluster') or [None])[0]
        if not self.skin:
            raise ValueError('no skinCluster on ' + mesh)
        if cmds.getAttr(self.skin + '.skinningMethod'):
            raise ValueError(self.skin + ' is not classic linear')
        fn = oma.MFnSkinCluster(om.MSelectionList().add(self.skin).getDependNode(0))
        weights, count = fn.getWeights(_dag(mesh), om.MObject())
        self.weights = np.array(weights).reshape(-1, count)
        self.index = [fn.indexForInfluenceObject(p) for p in fn.influenceObjects()]

    def linear(self):
        """a 3x3 per point: how the skin turns a small move at rest into a move in the world"""
        from maya import cmds
        get = lambda a, i: np.array(cmds.getAttr('{}.{}[{}]'.format(self.skin, a, i))).reshape(4, 4)
        m = np.array([(get('bindPreMatrix', i).dot(get('matrix', i)))[:3, :3] for i in self.index])
        geo = np.array(cmds.getAttr(self.skin + '.geomMatrix')).reshape(4, 4)[:3, :3]
        world = np.array(cmds.xform(self.mesh, q=True, ws=True, m=True)).reshape(4, 4)[:3, :3]
        return np.linalg.inv(world).dot(geo) @ np.tensordot(self.weights, m, 1) @ np.linalg.inv(geo).dot(world)


def jaw_share(mesh, plug, value, ctrl=None):
    """how much of the jaw each point follows (upper lip 0, corner about .5, chin 1); value: a small open, 10 degrees"""
    from maya import cmds
    ctrl = ctrl or plug.split('.')[0]
    where = lambda: np.array(cmds.xform(ctrl, q=True, ws=True, m=True)).reshape(4, 4)
    rest, before = points(mesh), where()
    with posed({plug: value}):
        turn = np.linalg.inv(before).dot(where())
        move = points(mesh) - rest
    full = np.c_[rest, np.ones(len(rest))].dot(turn)[:, :3] - rest
    return np.clip((move * full).sum(1) / np.maximum((full ** 2).sum(1), 1e-9), 0, 1)


def solve(mesh, looks, mask=None, small=SMALL):
    """the shapes for build().

    looks: ordered {name: dict(move=wanted world move of every point, pose={plug: value}, drive=...)}.
    The pose is where the look is full. Put both() looks after the ones they use: what those already do is taken off.
    mask: 0-1 per point, 0 leaves that place to the joints. Use it where something that only follows the joints lies on
    the skin (a beard on the chin: 1 - jaw_share) and along a seam with another mesh.
    """
    skin = Skin(mesh)
    rest = points(mesh)
    from maya import cmds
    local = np.linalg.inv(np.array(cmds.xform(mesh, q=True, ws=True, m=True)).reshape(4, 4)[:3, :3])
    drives = {n: l['drive'] for n, l in looks.items()}
    done, out = {}, {}
    for name, look in looks.items():
        with posed(look['pose']):
            need = corrective(rest, points(mesh), look['move'], skin.linear())
        full = weight(look['drive'], look['pose'], drives)
        if full < .99:
            raise ValueError('{} only fires {:.2f} at its own pose'.format(name, full))
        for other, delta in done.items():
            need = need - delta * weight(drives[other], look['pose'], drives)
        done[name] = need
        if mask is not None:
            need = need * np.asarray(mask, float)[:, None]
        need = np.where(np.linalg.norm(need, axis=1)[:, None] > small, need, 0)
        out[name] = dict(pack(need.dot(local), 0.), drive=look['drive'])
    return out


def check(mesh, looks, mask=None):
    """{name: how far the finished rig is from the look at its pose, where the mask is full}; run it after build()"""
    rest = points(mesh)
    here = np.ones(len(rest), bool) if mask is None else np.asarray(mask) > .999
    out = {}
    for name, look in looks.items():
        with posed(look['pose']):
            out[name] = float(np.linalg.norm(points(mesh) - rest - look['move'], axis=1)[here].max())
    return out


# ----------------------------------------------------------------------------------------------------- build in Maya

def original(mesh):
    """the shape in front of all deformers"""
    from maya import cmds
    shapes = [s for s in cmds.listRelatives(mesh, s=True, f=True) or [] if cmds.getAttr(s + '.intermediateObject')]
    used = [s for s in shapes if cmds.listConnections(s, s=False, d=True)]
    return (used or shapes or cmds.listRelatives(mesh, s=True, f=True))[0]


def free_normals(mesh, angle=1.):
    """locked normals do not follow a shape, so its folds stay flat in the viewport: unlock them at the start of the
    history, keep an edge hard where the locked normals had it hard. Returns (average, worst) change in degrees"""
    import maya.api.OpenMaya as om
    from maya import cmds
    fn = om.MFnMesh(_dag(mesh))
    corners = [(f, v) for f in range(fn.numPolygons) for v in fn.getPolygonVertices(f)]
    normals = lambda m: [om.MVector(m.getFaceVertexNormal(f, v)).normal() for f, v in corners]
    if not any(fn.isNormalLocked(i) for i in range(fn.numNormals)):
        return 0., 0.
    before = normals(fn)
    at = dict(zip(corners, before))
    hard = []
    it = om.MItMeshEdge(_dag(mesh))
    while not it.isDone():
        faces = it.getConnectedFaces()
        if len(faces) == 2 and max(math.degrees(at[(faces[0], it.vertexId(k))].angle(at[(faces[1], it.vertexId(k))]))
                                   for k in (0, 1)) > angle:
            hard.append(it.index())
        it.next()
    start = original(mesh)
    hidden = cmds.getAttr(start + '.intermediateObject')
    keep = cmds.ls(sl=True)
    cmds.setAttr(start + '.intermediateObject', 0)
    try:
        cmds.polyNormalPerVertex(start, ufn=True)
        cmds.polySoftEdge(start, a=180, ch=False)
        if hard:
            cmds.polySoftEdge(['{}.e[{}]'.format(start, e) for e in hard], a=0, ch=False)
    finally:
        cmds.setAttr(start + '.intermediateObject', hidden)
        cmds.select(keep) if keep else cmds.select(cl=True)
    turned = [math.degrees(a.angle(b)) for a, b in zip(before, normals(om.MFnMesh(_dag(mesh))))]
    return sum(turned) / len(turned), max(turned)


def _targets(node):
    from maya import cmds
    names = cmds.listAttr(node + '.w', m=True) or []
    return dict(zip(names, cmds.getAttr(node + '.w', mi=True) or []))


def _ranges(index):
    out = []
    for i in index:
        if out and out[-1][1] == i - 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return ['vtx[{}]'.format(a) if a == b else 'vtx[{}:{}]'.format(a, b) for a, b in out]


def _add(node, mesh, index, name):
    """one more empty target, made the usual way so the Shape Editor shows it"""
    from maya import cmds
    copy = cmds.createNode('transform', n=name, ss=True)
    # one shape only, with two Maya drops the name
    shape = cmds.createNode('mesh', n=name + 'Shape', p=copy, ss=True)
    source = original(mesh) + '.outMesh'
    cmds.connectAttr(source, shape + '.inMesh')
    cmds.polyEvaluate(shape, v=True)
    cmds.disconnectAttr(source, shape + '.inMesh')
    cmds.blendShape(node, e=True, t=(mesh, index, copy, 1.))
    cmds.delete(copy)
    if _targets(node).get(name) != index:
        cmds.aliasAttr(name, '{}.w[{}]'.format(node, index))


def _item(node, index):
    return '{}.inputTarget[0].inputTargetGroup[{}].inputTargetItem[6000]'.format(node, index)


def _empty(node, index):
    from maya import cmds
    return not cmds.getAttr(_item(node, index) + '.inputComponentsTarget')


def _fill(node, index, shape):
    from maya import cmds
    item = _item(node, index)
    parts = _ranges(shape['points'])
    cmds.setAttr(item + '.inputPointsTarget', len(shape['deltas']), *[tuple(d) + (1.,) for d in shape['deltas']],
                 type='pointArray')
    cmds.setAttr(item + '.inputComponentsTarget', len(parts), *parts, type='componentList')


def remove(name):
    """the nodes that drive the shapes; the blendShape stays"""
    from maya import cmds
    old = [n for n in cmds.ls(name + '_*', type=UTILITY) or [] if cmds.attributeQuery('stealLooks', n=n, ex=True)]
    if old:
        cmds.delete(old)


def build(spec):
    """spec: dict(name, mesh, node: the blendShape, shapes: from solve(), amounts: {look: value}, holder, master).

    holder: node that gets one 0-1 amount per look (sides share it: L_Smile and R_Smile read Smile).
    master: 'Ctrl.Attr', one 0-1 value for all of them (optional).
    Run it again after every rebuild of the rig: the shapes stay on the mesh, also when somebody sculpted on them, and
    only the drivers are made again. spec['refill'] = True puts the shapes of the data back.
    """
    from maya import cmds
    name, mesh, shapes = spec['name'], spec['mesh'], spec['shapes']
    node = spec.get('node') or name + '_BSP'
    keep = cmds.ls(sl=True)
    remove(name)
    if not cmds.objExists(node):
        node = cmds.blendShape(mesh, foc=True, n=node)[0]
    have = _targets(node)
    for n in shapes:
        if n not in have:
            index = max(list(have.values()) or [-1]) + 1
            _add(node, mesh, index, n)
            have[n] = index
    for n, shape in shapes.items():
        if spec.get('refill') or _empty(node, have[n]):
            _fill(node, have[n], shape)

    def make(kind, label, **attrs):
        n = cmds.createNode(kind, n='{}_{}'.format(name, label), ss=True)
        cmds.addAttr(n, ln='stealLooks', dt='string')
        for k, v in attrs.items():
            cmds.setAttr(n + '.' + k, *v) if isinstance(v, tuple) else cmds.setAttr(n + '.' + k, v)
        return n

    def slider(holder, attr, value=1.):
        if not cmds.attributeQuery(attr, n=holder, ex=True):
            cmds.addAttr(holder, ln=attr, at='double', min=0, max=1, dv=value, k=True)
            cmds.setAttr(holder + '.' + attr, value)
        return holder + '.' + attr

    def planes_of(n, drive):
        planes = drive['planes']
        vp = make('vectorProduct', n + '_VP', operation=3)
        for p, a in zip(drive['plugs'], 'XYZ'):
            cmds.connectAttr(p, vp + '.input1' + a)
        col = [(list(p) + [0, 0, 0])[:3] for p in planes] + [[0, 0, 0]] * (3 - len(planes))
        cmds.setAttr(vp + '.matrix', col[0][0], col[1][0], col[2][0], 0, col[0][1], col[1][1], col[2][1], 0,
                     col[0][2], col[1][2], col[2][2], 0, 0, 0, 0, 1, type='matrix')
        plug = vp + '.outputX'
        for a in 'YZ'[:len(planes) - 1]:            # the smallest of the planes
            low = make('condition', '{}_Min{}_CN'.format(n, a), operation=4)
            for end in ('firstTerm', 'colorIfTrueR'):
                cmds.connectAttr(plug, low + '.' + end)
            for end in ('secondTerm', 'colorIfFalseR'):
                cmds.connectAttr(vp + '.output' + a, low + '.' + end)
            plug = low + '.outColorR'
        clamp = make('clamp', n + '_CL', maxR=1)
        cmds.connectAttr(plug, clamp + '.inputR')
        return clamp + '.outputR'

    seen = {}

    def once(key, maker):
        if key not in seen:
            seen[key] = maker()
        return seen[key]

    def place(joint, space):
        """position of a joint in the space of another one"""
        mm = make('multMatrix', joint + '_MM')
        cmds.connectAttr(joint + '.worldMatrix[0]', mm + '.matrixIn[0]')
        cmds.connectAttr(space + '.worldInverseMatrix[0]', mm + '.matrixIn[1]')
        vp = make('vectorProduct', joint + '_Place_VP', operation=4)
        cmds.connectAttr(mm + '.matrixSum', vp + '.matrix')
        return vp + '.output'

    def toward(a, b, space):
        """the direction from one joint to another in that space"""
        pma = make('plusMinusAverage', a + '_PMA', operation=2)
        cmds.connectAttr(once((b, space), lambda: place(b, space)), pma + '.input3D[0]')
        cmds.connectAttr(once((a, space), lambda: place(a, space)), pma + '.input3D[1]')
        vp = make('vectorProduct', a + '_Aim_VP', operation=0, normalizeOutput=1)
        cmds.connectAttr(pma + '.output3D', vp + '.input1')
        return vp + '.output'

    def pointing(n, drive):
        space = drive['space']
        m = cmds.getAttr(space + '.worldMatrix[0]')
        rows = []
        for r in (m[0:3], m[4:7], m[8:11]):
            size = math.sqrt(sum(x * x for x in r)) or 1.
            rows.append([x / size for x in r])
        total = make('plusMinusAverage', n + '_Read_PMA')
        for i, (a, b) in enumerate(drive['aim']):
            d = drive['direction'][i * 3:i * 3 + 3]
            dot = make('vectorProduct', '{}_Dot{}_VP'.format(n, i), operation=1,
                       input2=tuple(sum(x * y for x, y in zip(d, r)) for r in rows))
            cmds.connectAttr(once((a, b, space), lambda: toward(a, b, space)), dot + '.input1')
            cmds.connectAttr(dot + '.outputX', '{}.input1D[{}]'.format(total, i))
        curve = make('animCurveUU', n + '_Keys')
        for x, y in drive['keys']:
            cmds.setKeyframe(curve, float=x, value=y, inTangentType='linear', outTangentType='linear')
        cmds.connectAttr(total + '.output1D', curve + '.input')
        return curve + '.output'

    holder = spec['holder']
    if not cmds.objExists(holder):
        holder = cmds.createNode('transform', n=holder, ss=True)
        for a in ('t', 'r', 's'):
            for x in 'xyz':
                cmds.setAttr('{}.{}{}'.format(holder, a, x), l=True, k=False, cb=False)
        cmds.setAttr(holder + '.v', k=False, cb=False)
        if spec.get('parent') and cmds.objExists(spec['parent']):
            holder = cmds.parent(holder, spec['parent'])[0]
    master = spec.get('master')
    if master:
        slider(*master.split('.'))
    gains, plugs = {}, {}
    amounts = spec.get('amounts') or {}
    for n, shape in shapes.items():
        drive = shape['drive']
        if 'both' in drive:
            plug = plugs[drive['both'][0]]
            for i, other in enumerate(drive['both'][1:]):
                md = make('multiplyDivide', '{}_Both{}_MD'.format(n, i or ''))
                cmds.connectAttr(plug, md + '.input1X')
                cmds.connectAttr(plugs[other], md + '.input2X')
                plug = md + '.outputX'
        else:
            plug = pointing(n, drive) if 'aim' in drive else planes_of(n, drive)
            group = n[2:] if n[:2] in ('L_', 'R_') else n
            if group not in gains:
                amount = slider(holder, group, amounts.get(group, 1.))
                if master:
                    md = make('multiplyDivide', group + '_Amount_MD')
                    cmds.connectAttr(amount, md + '.input1X')
                    cmds.connectAttr(master, md + '.input2X')
                    amount = md + '.outputX'
                gains[group] = amount
            md = make('multiplyDivide', n + '_MD')
            cmds.connectAttr(plug, md + '.input1X')
            cmds.connectAttr(gains[group], md + '.input2X')
            plug = md + '.outputX'
        plugs[n] = plug
        cmds.connectAttr(plug, '{}.w[{}]'.format(node, have[n]), f=True)
    cmds.select(keep) if keep else cmds.select(cl=True)
    return node


def build_file(path):
    with open(path) as handle:
        return build(json.load(handle))
