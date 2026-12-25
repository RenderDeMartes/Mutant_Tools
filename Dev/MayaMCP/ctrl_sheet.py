"""Pictures of every control of a rig, to check by eye what each one does.

rig_sweep finds dead controls and leaks with numbers. It does not see a pivot beside its joint, an axis that points
nowhere or a cuff that folds the wrong way. This draws every control in the pose where it tears the mesh most, from the
side it works on: its curve, its pivot, its axes, the mesh red where it is stretched and blue where it is squashed.
A rig with 600 controls is a dozen pages.

    mayapy ctrl_sheet.py grab C:/rig.ma C:/temp/now 6        every control, every channel, both ways, with 6 workers
    python ctrl_sheet.py pages C:/temp/now                   one picture per control, its worst pose
    python ctrl_sheet.py pages C:/temp/now all "L_Knee*"     every pose of some controls
    python ctrl_sheet.py table C:/temp/now                   the numbers, and what moves nothing
    python ctrl_sheet.py compare C:/temp/before C:/temp/now  what got worse, and what got better

Each worker of a grab is a Maya with the whole scene in memory. A few controls in an open Maya:

    from Mutant_Tools.Dev.MayaMCP import ctrl_sheet
    ctrl_sheet.grab('C:/temp/hand', ['L_Hand_*_Ctrl'])

The scene is only posed, never saved, and every value goes back. The grab needs a Maya with numpy (2026 has it), the
other commands run outside Maya with numpy and Pillow. How far a control turns and which IK/FK state it needs go by its
name: DEGREES and STATES, Mutant's names.
"""
import fnmatch
import glob
import json
import math
import os
import re
import subprocess
import sys

import numpy as np

# the first pattern that fits counts
DEGREES = (('*_Knee_Fk_Ctrl', 80), ('*_Elbow_Fk_Ctrl', 80), ('*_Shoulder_Fk_Ctrl', 60), ('*_Hip_Fk_Ctrl', 60),
           ('*_Hand_*', 45), ('Spine_*', 20), ('*_Clavicle_*', 20), ('*Mouth*', 20), ('*Brow*', 20), ('*Eye*', 20),
           ('*', 35))
STATES = (('*_Hand_*_Ik_Ctrl', {'*.{}IkFk'.format(f): 1 for f in ('Thumb', 'Index', 'Middle', 'Ring', 'Pinky')}),
          ('*_Fk_Ctrl', {'*.Switch_IK_FK': 1}), ('*_Ik_*', {'*.Switch_IK_FK': 0}), ('*_SubIk_*', {'*.Switch_IK_FK': 0}))
NUMBERS = ('double', 'float', 'long', 'doubleAngle', 'doubleLinear')
SCALE = 1.35            # what a scale is tested with
# an attribute goes to a limit that is this near, else a quarter of it (a factor like 1: times SCALE)
ATTRIBUTE = 40.
TILE, COLS, ROWS = 210, 9, 6


def _first(table, name, default=None):
    for pattern, value in table:
        if fnmatch.fnmatchcase(name, pattern):
            return value
    return default


# ------------------------------------------------------------------------------------------------- grabbing, in Maya

def _dag(node):
    import maya.api.OpenMaya as om
    return om.MSelectionList().add(node).getDagPath(0)


def _meshes(root=None):
    """[(transform, MFnMesh)] of everything that shows"""
    from maya import cmds
    import maya.api.OpenMaya as om
    if root:
        shapes = cmds.listRelatives(root, ad=True, type='mesh', ni=True, f=True)
    else:
        shapes = cmds.ls(type='mesh', ni=True, l=True)
    return [(cmds.listRelatives(s, p=True)[0], om.MFnMesh(_dag(s))) for s in shapes or [] if _dag(s).isVisible()]


def _read(meshes):
    import maya.api.OpenMaya as om
    return np.concatenate([np.array(f.getPoints(om.MSpace.kWorld))[:, :3] for _, f in meshes]).astype(np.float32)


def _shape_of(meshes):
    """triangles, edges and owner of the points, all meshes as one"""
    tris, edges, owner, base = [], [], [], 0
    for k, (_, fn) in enumerate(meshes):
        tris.append(np.array(fn.getTriangles()[1], int).reshape(-1, 3) + base)
        edges.append(np.array([fn.getEdgeVertices(e) for e in range(fn.numEdges)], int).reshape(-1, 2) + base)
        owner.append(np.full(fn.numVertices, k))
        base += fn.numVertices
    return dict(tris=np.concatenate(tris), edges=np.concatenate(edges), owner=np.concatenate(owner),
                names=np.array([n for n, _ in meshes]))


def _open(plug):
    from maya import cmds
    return cmds.getAttr(plug, se=True) and (cmds.getAttr(plug, k=True) or cmds.getAttr(plug, cb=True))


def _set(values):
    """sets the plugs, returns what they had"""
    from maya import cmds
    old = {p: cmds.getAttr(p) for p in values}
    for p, v in values.items():
        cmds.setAttr(p, v)
    return old


def _curves(ctrl, steps=24):
    from maya import cmds
    import maya.api.OpenMaya as om
    out = []
    for shape in cmds.listRelatives(ctrl, s=True, type='nurbsCurve', f=True) or []:
        fn = om.MFnNurbsCurve(_dag(shape))
        a, b = fn.knotDomain
        out.append([list(fn.getPointAtParam(a + (b - a) * i / steps, om.MSpace.kWorld))[:3] for i in range(steps + 1)])
    return out


def _step(ctrl, meshes, rest):
    """how far a translate is worth testing: a third of the size of what the control moves"""
    from maya import cmds
    height = float(np.ptp(rest[:, 1]))
    for x in 'XYZ':
        plug = '{}.translate{}'.format(ctrl, x)
        if _open(plug):
            old = _set({plug: cmds.getAttr(plug) + height * .01})
            how = np.linalg.norm(_read(meshes) - rest, axis=1)
            _set(old)
            if how.max() > 1e-4:
                how[how < .05 * how.max()] = 0.         # thousands of far points that tremble a little add up
                away = ((rest - cmds.xform(ctrl, q=True, ws=True, rp=True)) ** 2).sum(1)
                return min(max(.3 * float((how * away).sum() / how.sum()) ** .5, height * .002), height * .05)
    return height * .01


def _poses(ctrl, degrees, step):
    """[(name, {plug: value})]: every open channel, both ways, scale, and the attributes of the control"""
    from maya import cmds
    out = []
    for kind, by in (('rotate', degrees), ('translate', step)):
        for x in 'XYZ':
            plug = '{}.{}{}'.format(ctrl, kind, x)
            if _open(plug):
                now = cmds.getAttr(plug)
                out += [(kind[0] + x.lower() + sign, {plug: now + s * by}) for sign, s in (('+', 1), ('-', -1))]
    scales = [p for p in ('{}.scale{}'.format(ctrl, x) for x in 'XYZ') if _open(p)]
    if scales:
        out.append(('scale', {p: cmds.getAttr(p) * SCALE for p in scales}))
    # a control that is locked on purpose shows the attributes of a shape
    for node in [ctrl] + ([] if out else cmds.listRelatives(ctrl, s=True, path=True) or []):
        for attr in cmds.listAttr(node, ud=True, k=True, s=True) or []:
            plug = '{}.{}'.format(node, attr)
            if _open(plug) and cmds.getAttr(plug, type=True) in NUMBERS:
                now = cmds.getAttr(plug)
                out += [('{} {:.3g}'.format(attr, v), {plug: v}) for v in _ends(node, attr, now) if abs(v - now) > 1e-6]
    return out


def _ends(node, attr, now):
    from maya import cmds
    ask, out = lambda what: cmds.attributeQuery(attr, n=node, **{what: True}), []
    for has, limit, further in (('mxe', 'max', now * SCALE or ATTRIBUTE / 4.),
                                ('mne', 'min', now / SCALE or -ATTRIBUTE / 4.)):
        end = ask(limit)[0] if ask(has) else None
        out.append(further if end is None or abs(end - now) > ATTRIBUTE else end)
    return out


def _grab_one(ctrl, meshes, rest, rest_file, folder):
    from maya import cmds
    degrees, step = _first(DEGREES, ctrl, 35), _step(ctrl, meshes, rest)
    data, names = {}, []
    for name, values in _poses(ctrl, degrees, step):
        old = _set(values)
        try:
            now = _read(meshes)
        finally:
            _set(old)
        moved = np.nonzero(np.abs(now - rest).max(1) > 1e-4)[0]
        data['i%d' % len(names)], data['p%d' % len(names)] = moved.astype(np.int32), now[moved]
        names.append(name)
    info = dict(ctrl=ctrl, rest=rest_file, degrees=degrees, step=step, poses=names, curves=_curves(ctrl),
                pivot=cmds.xform(ctrl, q=True, ws=True, rp=True), matrix=cmds.xform(ctrl, q=True, ws=True, m=True))
    name = ctrl.replace('|', '.').replace(':', '.') + '.npz'
    np.savez_compressed(os.path.join(folder, name), info=json.dumps(info), **data)


def grab(folder, ctrls=('*_Ctrl',), root=None, part=0, parts=1):
    """poses the controls and writes down where every point goes. part, parts: this worker's share. Returns the count"""
    from maya import cmds
    if part == 0:
        _new(folder)
    names = [c for c in cmds.ls(list(ctrls), type='transform')
             if cmds.listRelatives(c, s=True, type='nurbsCurve', f=True)]
    state_of = {c: next((i for i, (p, _) in enumerate(STATES) if fnmatch.fnmatchcase(c, p)), -1) for c in names}
    mine, meshes = sorted(names, key=lambda c: (state_of[c], c))[part::parts], _meshes(root)
    plugs = {k: {p: v for name, v in values.items() for p in cmds.ls(name) if cmds.getAttr(p, se=True)}
             for k, (_, values) in enumerate(STATES)}
    if part == 0:
        np.savez_compressed(os.path.join(folder, '_rig.npz'), **_shape_of(meshes))
    auto, undo = cmds.autoKeyframe(q=True, st=True), cmds.undoInfo(q=True, st=True)
    cmds.refresh(suspend=True)
    cmds.autoKeyframe(st=False)
    cmds.undoInfo(swf=False)
    try:
        for state in sorted(set(state_of[c] for c in mine)):
            old = _set(plugs.get(state, {}))
            try:
                rest, rest_file = _read(meshes), '_rest_{}_{}.npy'.format(state, part)
                np.save(os.path.join(folder, rest_file), rest)
                for ctrl in [c for c in mine if state_of[c] == state]:
                    _grab_one(ctrl, meshes, rest, rest_file, folder)
            finally:
                _set(old)
    finally:
        cmds.undoInfo(swf=undo)
        cmds.autoKeyframe(st=auto)
        cmds.refresh(suspend=False)
    return len(mine)


def _new(folder):
    if os.path.exists(os.path.join(folder, '_rig.npz')):
        raise RuntimeError('{} holds a grab already, give a new folder'.format(folder))
    if not os.path.isdir(folder):
        os.makedirs(folder)


def _worker(scene, folder, ctrls, root, part, parts):
    import maya.standalone
    maya.standalone.initialize(name='python')
    from maya import cmds
    cmds.evaluationManager(mode='off')
    cmds.file(scene, open=True, force=True, executeScriptNodes=False, prompt=False, ignoreVersion=True)
    print('{} controls'.format(grab(folder, ctrls.split(','), root or None, part, parts)))
    cmds.file(new=True, force=True)
    maya.standalone.uninitialize()
    sys.stdout.flush()
    os._exit(0)             # everything is written, what plugins do when Python ends does not matter


def grab_scene(scene, folder, workers=4, ctrls='*_Ctrl', root=''):
    """the whole rig, from a shell with mayapy. ctrls: patterns with commas between them"""
    _new(folder)
    logs = [open(os.path.join(folder, '_log_{}.txt'.format(k)), 'w') for k in range(workers)]
    call = [sys.executable, os.path.abspath(__file__), 'worker', scene, folder, ctrls, root]
    jobs = [subprocess.Popen(call + [str(k), str(workers)], stdout=log, stderr=subprocess.STDOUT)
            for k, log in enumerate(logs)]
    bad = [k for k, job in enumerate(jobs) if job.wait() != 0]
    for log in logs:
        log.close()
    if bad:
        raise RuntimeError('worker {} failed, read its _log file in {}'.format(bad, folder))
    print('{} controls in {}'.format(len(_grabbed(folder)), folder))


# ------------------------------------------------------------------------------------------------- reading a grab

class Rig(object):
    def __init__(self, folder):
        self.folder, self._rests = folder, {}
        z = np.load(os.path.join(folder, '_rig.npz'))
        self.tris, self.edges, self.owner, self.names = z['tris'], z['edges'], z['owner'], [str(n) for n in z['names']]

    def rest(self, name):
        if name not in self._rests:
            self._rests[name] = np.load(os.path.join(self.folder, name)).astype(float)
        return self._rests[name]

    def load(self, ctrl):
        """(info, rest points, [(pose, moved points, all points)])"""
        z = np.load(os.path.join(self.folder, ctrl + '.npz'))
        info = json.loads(str(z['info']))
        rest, out = self.rest(info['rest']), []
        for k, name in enumerate(info['poses']):
            now = rest.copy()
            now[z['i%d' % k]] = z['p%d' % k]
            out.append((name, z['i%d' % k], now))
        return info, rest, out


def _grabbed(folder, pattern='*'):
    """controls of a grab, left and right next to each other"""
    names = [os.path.basename(f)[:-4] for f in glob.glob(os.path.join(folder, '*.npz'))]
    return sorted((n for n in names if n[0] != '_' and fnmatch.fnmatchcase(n, pattern)),
                  key=lambda n: (re.sub('^[LR]_', '', n), n))


def _strain(rig, rest, now, moved):
    """edges that moved, their length before and after"""
    mark = np.zeros(len(rest), bool)
    mark[moved] = True
    edges = rig.edges[mark[rig.edges].any(1)]
    size = lambda p: np.linalg.norm(p[edges[:, 0]] - p[edges[:, 1]], axis=1)
    return edges, size(rest), size(now)


def measure(rig, info, rest, now, moved):
    """grow: the most an edge gets longer (what tears), stretch and squash: ratio of the worst edges, far: the longest
    way a point goes, gap: from the pivot to the nearest point it moves, in sizes of what it moves"""
    if not len(moved):
        return None
    edges, a, b = _strain(rig, rest, now, moved)
    ok = a > .05 * np.median(a)         # an edge without length has no ratio
    ratio, how = (b / np.maximum(a, 1e-9))[ok], np.linalg.norm(now[moved] - rest[moved], axis=1)
    carried = rest[moved[how > .2 * how.max()]]
    size = max(float(np.ptp(carried, axis=0).max()), 1e-6)
    gap = float(np.linalg.norm(carried - info['pivot'], axis=1).min())
    return dict(grow=float((b - a).max()), stretch=float(np.percentile(ratio, 99.8)),
                squash=float(np.percentile(ratio, .2)), at=int(edges[int(np.argmax(b - a)), 0]),
                far=float(how.max()), gap=gap / size, points=len(moved), step=info['step'])


_RIGS = {}


def _rig(folder):
    if folder not in _RIGS:
        _RIGS[folder] = Rig(folder)
    return _RIGS[folder]


def _numbers(job):
    folder, ctrl = job
    rig = _rig(folder)
    info, rest, poses = rig.load(ctrl)
    return ctrl, {name: measure(rig, info, rest, now, moved) for name, moved, now in poses}


def _run(function, jobs):
    from multiprocessing import Pool
    with Pool(max(1, (os.cpu_count() or 2) - 2)) as pool:
        return pool.map(function, jobs, chunksize=2)


def numbers(folder, pattern='*'):
    """{control: {pose: measure(), None when nothing moves}}"""
    return dict(_run(_numbers, [(folder, c) for c in _grabbed(folder, pattern)]))


def _worst(poses):
    """the pose that tears most, a scale only when there is nothing else"""
    live = [(m['grow'], name) for name, m in poses.items() if m]
    turned = [p for p in live if 'scale' not in p[1].lower()]
    return max(turned or live)[1] if live else None


def table(folder, pattern='*'):
    found = numbers(folder, pattern)
    rig = _rig(folder)
    rows = [(c, _worst(p), p) for c, p in found.items()]
    print('{:<36}{:<12}{:>7}{:>9}{:>8}  {}'.format('control', 'worst pose', 'grows', 'stretch', 'squash', 'where'))
    for ctrl, name, poses in sorted((r for r in rows if r[1]), key=lambda r: -r[2][r[1]]['grow']):
        m = poses[name]
        mesh = rig.owner[m['at']]
        print('{:<36}{:<12}{:>7.2f}{:>9.2f}{:>8.2f}  {}.vtx[{}]'.format(
            ctrl, name, m['grow'], m['stretch'], m['squash'], rig.names[mesh],
            m['at'] - int(np.argmax(rig.owner == mesh))))
    print('\nmoves nothing: {}'.format(', '.join(c for c, name, _ in rows if not name) or '-'))
    print('\nchannels that do nothing (normal for an amount of something that needs another pose first):')
    dead = {}
    for ctrl, name, poses in rows:
        for pose, m in poses.items():
            if name and not m:
                dead.setdefault(pose, []).append(ctrl)
    for pose, ctrls in sorted(dead.items()):
        more = ' and {} more'.format(len(ctrls) - 4) if len(ctrls) > 4 else ''
        print('    {:<20}{}{}'.format(pose, ', '.join(ctrls[:4]), more))
    print('\npivot far from what it moves:')
    for ctrl, name, poses in rows:
        gap = min([m['gap'] for m in poses.values() if m] or [0])
        if gap > .5:
            print('    {}: {:.1f} times its size away'.format(ctrl, gap))
    return found


def compare(before, now, pattern='*', count=25):
    """the poses that tear more than before, and the ones that tear less"""
    a, b = numbers(before, pattern), numbers(now, pattern)

    def change(old, new, pose):
        """a control that carries more than before was moved further, count it as if it had been the same"""
        same = old['step'] / new['step'] if old and new and re.match('t[xyz][+-]$', pose) else 1.
        return (new['grow'] * same if new else 0.) - (old['grow'] if old else 0.)
    rows = [(change(a[c][p], b[c][p], p), c, p) for c in b if c in a for p in b[c] if p in a[c]]
    for title, some in (('worse', sorted(rows, reverse=True)[:count]), ('better', sorted(rows)[:count])):
        print(title)
        for by, ctrl, pose in some:
            if abs(by) > 1e-3:
                print('    {:<36}{:<12}{:+.2f}'.format(ctrl, pose, by))
    print('only before: {}\nonly now: {}'.format(sorted(set(a) - set(b)) or '-', sorted(set(b) - set(a)) or '-'))
    return rows


# ------------------------------------------------------------------------------------------------- drawing

def _unit(v):
    v = np.asarray(v, float)
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


LIGHTS = ((_unit((-.45, .55, .8)), .55), (_unit((.7, .1, .5)), .25))
COLOURS = np.array([(.80, .66, .58), (.55, .62, .75), (.72, .70, .52), (.60, .72, .62), (.75, .58, .62),
                    (.62, .58, .74), (.70, .62, .50), (.52, .70, .72), (.78, .74, .68), (.64, .64, .64)])


def _normals(points, tris):
    a, b, c = (points[tris[:, k]] for k in range(3))
    face, out = np.cross(b - a, c - a), np.empty_like(points)
    for k in range(3):
        out[:, k] = np.bincount(tris.ravel(), np.repeat(face[:, k], 3), len(points))
    return _unit(out)


def _spread(ids, start, stop):
    """every id once for each whole number from its start up to its stop: (ids, numbers)"""
    n = np.maximum(stop - start, 0)
    first = np.r_[0, np.cumsum(n)[:-1]]
    return np.repeat(ids, n), np.arange(n.sum()) + np.repeat(start - first, n)


def _raster(xy, depth, tris, size):
    """nearest surface under every pixel: (pixel, triangle, share of its 2nd corner, share of its 3rd)"""
    inside = lambda v: np.clip(v, 0, size).astype(int)
    corner = xy[tris]
    x, y = corner[:, :, 0], corner[:, :, 1]
    here = np.nonzero((x.max(1) > 0) & (x.min(1) < size) & (y.max(1) > 0) & (y.min(1) < size))[0]
    # the rows a triangle covers, then on each row the columns between two of its edges
    tri, row = _spread(here, inside(np.ceil(y[here].min(1) - .5)), inside(np.floor(y[here].max(1) - .5) + 1))
    mid, left, right = row + .5, np.full(len(tri), np.inf), np.full(len(tri), -np.inf)
    for i, j in ((0, 1), (1, 2), (2, 0)):
        ya, yb = y[tri, i], y[tri, j]
        cut = (np.minimum(ya, yb) <= mid) & (mid <= np.maximum(ya, yb)) & (ya != yb)
        at = x[tri, i] + (mid - ya) * (x[tri, j] - x[tri, i]) / np.where(ya != yb, yb - ya, 1.)
        left, right = np.where(cut, np.minimum(left, at), left), np.where(cut, np.maximum(right, at), right)
    good = right >= left
    line, col = _spread(np.arange(len(tri)), inside(np.where(good, np.ceil(left - .5), 0)),
                        inside(np.where(good, np.floor(right - .5) + 1, 0)))
    tri, row = tri[line], row[line]
    a, b, c = (xy[tris[tri, k]] for k in range(3))
    u, v, p = b - a, c - a, np.c_[col + .5, row + .5] - a
    area = u[:, 0] * v[:, 1] - v[:, 0] * u[:, 1]
    area = np.where(np.abs(area) < 1e-12, 1e-12, area)
    second = np.clip((p[:, 0] * v[:, 1] - v[:, 0] * p[:, 1]) / area, 0, 1)
    third = np.clip((u[:, 0] * p[:, 1] - p[:, 0] * u[:, 1]) / area, 0, 1)
    far = depth[tris[tri, 0]] * (1 - second - third) + depth[tris[tri, 1]] * second + depth[tris[tri, 2]] * third
    pixel, nearest = row * size + col, np.full(size * size, np.inf)
    np.minimum.at(nearest, pixel, far)
    top = far <= nearest[pixel] + 1e-7
    return pixel[top], tri[top], second[top], third[top]


def _camera(away):
    """right, up and back of a camera that stands in that direction"""
    back = _unit(away)
    up = np.array([0., 1., 0.]) if abs(back[1]) < .97 else np.array([0., 0., -np.sign(back[1])])
    right = _unit(np.cross(up, back))
    return right, np.cross(back, right), back


def _draw(rig, points, colour, zone, still, centre, radius, away, size, smooth=2):
    """still: points of meshes the control does not move, they never hide the zone.
    Returns the picture, world to picture, and how much of it shows the zone"""
    from PIL import Image
    side = size * smooth
    right, up, back = _camera(away)
    local, zoom = points - centre, side / 2. / radius
    xy, depth = np.c_[local @ right * zoom + side / 2., side / 2. - local @ up * zoom], -(local @ back)
    near = depth[rig.tris].min(1)
    keep = (near > -1.9 * radius) & ~(still[rig.tris[:, 0]] & (near < np.percentile(depth[zone], 4) - .1 * radius))
    pixel, tri, second, third = _raster(xy, depth, rig.tris[keep], side)
    corner, share = rig.tris[keep][tri], np.c_[1 - second - third, second, third][:, :, None]
    normal = _unit((_normals(points, rig.tris)[corner] * share).sum(1)) @ np.stack([right, up, back], 1)
    inner = normal[:, 2] < 0
    normal[inner] *= -1
    light = .3 + sum(np.clip(normal @ way, 0, 1) * power for way, power in LIGHTS)
    shine = .1 * np.clip(normal @ _unit(LIGHTS[0][0] + np.array([0, 0, 1.])), 0, 1) ** 24
    tone = (colour[corner] * share).sum(1) * light[:, None] + shine[:, None]
    tone[inner] *= (.75, .45, .45)      # the inside of a mesh is reddish
    picture = np.full((side * side, 3), (.23, .23, .25))
    picture[pixel] = np.clip(tone, 0, 1)
    mark = np.zeros(len(points), bool)
    mark[zone] = True
    seen = float((mark[corner].any(1) & ~inner).mean()) if len(pixel) else 0.
    image = Image.fromarray((picture.reshape(side, side, 3) * 255).astype(np.uint8)).resize((size, size), Image.LANCZOS)

    def place(p):
        q = np.asarray(p, float) - centre
        return float(q @ right * zoom / smooth + size / 2.), float(size / 2. - q @ up * zoom / smooth)
    return image, place, seen


def _strain_colour(rig, rest, now, moved):
    """colour of the mesh, red where its edges got longer and blue where they got shorter"""
    edges, a, b = _strain(rig, rest, now, moved)
    ends, twice = edges.T.ravel(), np.r_[a, a]
    was, now_ = np.bincount(ends, twice, len(rest)), np.bincount(ends, np.r_[b, b], len(rest))
    ratio = np.where(was > 1e-9, now_ / np.maximum(was, 1e-9), 1.)
    colour = COLOURS[rig.owner % len(COLOURS)]
    longer, shorter = np.clip((ratio - 1.35) / .9, 0, 1), np.clip((.65 - ratio) / .4, 0, 1)
    for amount, tone in ((longer, (1., .12, .08)), (shorter, (.12, .25, 1.))):
        colour = colour * (1 - amount[:, None]) + np.array(tone) * amount[:, None]
    return colour, ratio


def _views(info, pose, rest, normals, zone, how):
    """directions worth looking from: along the axis of a turn, across a move, else at the skin"""
    pivot, axes = np.array(info['pivot']), np.array(info['matrix']).reshape(4, 4)[:3, :3]
    centre = rest[zone].mean(0)
    skin = (normals[zone] * how[:, None]).sum(0) / how.sum()
    if np.linalg.norm(skin) > .25:
        front = _unit(_unit(skin) + (0, .12, .35))
    else:
        front = _unit((.55 if centre[0] >= 0 else -.55, .25, 1.))
    if not re.match('[rt][xyz][+-]$', pose):
        return [front]
    axis = _unit(axes['xyz'.index(pose[1])])
    if pose[0] == 'r':
        arm = centre - pivot
        if np.linalg.norm(arm) < 1e-6 or abs(axis @ _unit(arm)) < .8:
            return [axis, -axis] if axis @ front > 0 else [-axis, axis]
        flat = front - axis * (front @ axis)            # a twist: from the side of the limb
        return [flat if np.linalg.norm(flat) > .2 else front]
    if abs(axis @ front) > .75:
        across = np.cross(axis, (0, 1, 0) if abs(axis[1]) < .8 else (0, 0, 1))
        return [across, -across]
    return [front]


def _tile(job):
    """one picture"""
    from PIL import Image, ImageDraw
    folder, ctrl, pose, size = job
    rig = _rig(folder)
    info, rest, poses = rig.load(ctrl)
    moved, now = next(((i, p) for name, i, p in poses if name == pose), ([], None))
    if not len(moved):
        image = Image.new('RGB', (size, size), (50, 30, 30))
        ImageDraw.Draw(image).text((4, 4), '{}\n{}\nmoves nothing'.format(ctrl, pose or ''),
                                   fill=(255, 200, 200), font=_font())
        return image
    how = np.linalg.norm(now[moved] - rest[moved], axis=1)
    colour, ratio = _strain_colour(rig, rest, now, moved)
    bent = moved[np.abs(np.log(np.clip(ratio[moved], 1e-3, 1e3))) > .05]
    most = how > .05 * how.max()
    zone, weight = (bent, np.ones(len(bent))) if len(bent) > 8 else (moved[most], how[most])
    frame = np.r_[rest[zone], now[zone], [info['pivot']]]
    centre = (frame.min(0) + frame.max(0)) / 2.
    radius = max(np.linalg.norm(frame - centre, axis=1).max() * 1.12, 1e-3 * np.ptp(rest[:, 1]))
    still = ~np.isin(rig.owner, np.unique(rig.owner[moved]))
    views = _views(info, pose, rest, _normals(rest, rig.tris), zone, weight)
    view = views[0]
    if len(views) > 1:          # tried on stamps: the other side only when it shows clearly more, so + and - look alike
        seen = [_draw(rig, now, colour, zone, still, centre, radius, v, 48, 1)[2] for v in views]
        view = views[0] if seen[0] * 1.25 >= seen[1] else views[1]
    image, place, _ = _draw(rig, now, colour, zone, still, centre, radius, view, size)
    draw = ImageDraw.Draw(image)
    for curve in info['curves']:
        draw.line([place(p) for p in curve], fill=(250, 220, 60))
    pivot, axes = np.array(info['pivot']), np.array(info['matrix']).reshape(4, 4)
    for k, tone in enumerate(((255, 60, 60), (70, 230, 70), (80, 130, 255))):
        draw.line([place(pivot), place(pivot + _unit(axes[k, :3]) * radius * .38)], fill=tone,
                  width=2 if pose[1:2] == 'xyz'[k] else 1)
    x, y = place(pivot)
    draw.ellipse([x - 3, y - 3, x + 3, y + 3], outline=(255, 255, 255), fill=(255, 0, 255))
    m = measure(rig, info, rest, now, moved)
    by = ''
    if re.match('[rt][xyz][+-]$', pose):
        by = ' %g' % info['degrees'] if pose[0] == 'r' else ' %.2g' % info['step']
    draw.rectangle([0, 0, size, 14], fill=(0, 0, 0))
    draw.text((3, 1), ctrl, fill=(255, 235, 120), font=_font())
    draw.text((3, 17), pose + by, fill=(255, 255, 255), font=_font())
    draw.text((3, size - 14), 'stretch {:.1f}  squash {:.2f}'.format(m['stretch'], m['squash']),
              fill=(220, 220, 220), font=_font())
    return image


def _font(size=11):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size)
    except TypeError:           # Pillow before 10.1 has one size
        return ImageFont.load_default()


def pages(folder, which='worst', pattern='*', size=TILE):
    """which: 'worst' is one picture per control, 'all' every pose, or the name of a pose ('scale', 'rx+').
    Returns the files"""
    from PIL import Image
    if which == 'worst':
        found = numbers(folder, pattern)
        jobs = [(folder, c, _worst(found[c]), size) for c in _grabbed(folder, pattern)]
    else:
        jobs = [(folder, c, p, size) for c in _grabbed(folder, pattern) for p in _rig(folder).load(c)[0]['poses']
                if which in ('all', p)]
    tiles, files, each = _run(_tile, jobs), [], COLS * ROWS
    title = re.sub(r'\W', '_', which.replace('+', '_up').replace('-', '_down'))
    for k in range(0, len(tiles), each):
        page = Image.new('RGB', (COLS * size, ROWS * size), (15, 15, 15))
        for i, tile in enumerate(tiles[k:k + each]):
            page.paste(tile, (i % COLS * size, i // COLS * size))
        files.append(os.path.join(folder, 'page_{}_{:02d}.png'.format(title, k // each)))
        page.save(files[-1])
    print('{} pictures on {} pages: {}'.format(len(tiles), len(files), folder))
    return files


if __name__ == '__main__':
    command, args = sys.argv[1], sys.argv[2:]
    if command == 'grab':
        grab_scene(args[0], args[1], int(args[2]) if len(args) > 2 else 4, *args[3:])
    elif command == 'worker':
        _worker(args[0], args[1], args[2], args[3], int(args[4]), int(args[5]))
    else:
        {'pages': pages, 'table': table, 'compare': compare}[command](*args)
