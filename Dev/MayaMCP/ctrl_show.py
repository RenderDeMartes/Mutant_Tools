"""Find control curves that the character hides, and bring them out of the mesh.

A control that sits inside the mesh cannot be seen or picked. This looks at every curve from cameras all around the
character, grows the buried ones around their own middle, and lifts what is still hidden out on a stick: the shape
stands outside, a line runs from it to the pivot. Nothing is drawn on top (`flat()` turns that off everywhere).
Only curves change: pivots, colours, connections and visibility switches stay, and a Mutant rebuild keeps them.

Runs INSIDE Maya (live session through the bridge, or mayapy), on the rest pose. `bring_out()` takes a few minutes on
a rig with hundreds of controls.

    from Mutant_Tools.Dev.MayaMCP import ctrl_show as cs
    cs.report()                                  # [(share, control), ...] of the ones under 35 %
    cs.bring_out()                               # grow up to 1.5 times, then lift out what is still hidden
    cs.flat()                                    # no curve is drawn on top any more
    wall = cs.Wall()
    cs.free_way('L_Knee_Ctrl', wall)             # shortest ways out: [(units, cameras, direction, room), ...]
    cs.lift('L_Knee_Ctrl', (1, 0, .2), 24, size=.7)          # by hand: direction in the world, units from the pivot
    cs.lift('Spine_Tweak_Ctrl', (0, 0, 1), 30, ball=1.8)     # a small ball in place of the old curve
"""
import math

import maya.api.OpenMaya as om
from maya import cmds

VIEWS = ((0, 0, 1), (0, 0, -1), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (1, .4, 1), (-1, .4, 1), (1, .4, -1),
         (-1, .4, -1), (0, .7, 1), (0, -.6, 1), (.6, 0, 1), (-.6, 0, 1))
CAMERAS = [(math.cos(p) * math.sin(y), math.sin(p), math.cos(p) * math.cos(y))
           for p in (-.09, .35, .87) for y in (i * math.pi / 4. for i in range(8))]


def shown(node):
    """True when nothing hides the node, all the way up to the world"""
    while node:
        if not cmds.getAttr(node + '.visibility') or not cmds.getAttr(node + '.lodVisibility'):
            return False
        if cmds.getAttr(node + '.overrideEnabled') and not cmds.getAttr(node + '.overrideVisibility'):
            return False
        node = (cmds.listRelatives(node, p=True, f=True) or [None])[0]
    return True


def _skinned():
    """meshes a skinCluster moves and that show, the ones an animator sees"""
    out = []
    for shape in cmds.ls(type='mesh', ni=True, l=True) or []:
        if any(cmds.nodeType(n) == 'skinCluster' for n in cmds.listHistory(shape, pdo=True) or []) and shown(shape):
            out.append(shape)
    return out


class Wall(object):
    """all meshes as one, to shoot rays at"""

    def __init__(self, meshes=None):
        points, counts, ids = om.MPointArray(), om.MIntArray(), om.MIntArray()
        for m in meshes or _skinned():
            sel = om.MSelectionList()
            sel.add(m)
            fn = om.MFnMesh(sel.getDagPath(0))
            base = len(points)
            for p in fn.getPoints(om.MSpace.kWorld):
                points.append(p)
            c, v = fn.getVertices()
            for n in c:
                counts.append(n)
            for i in v:
                ids.append(i + base)
        self.data = om.MFnMeshData().create()
        self.fn = om.MFnMesh()
        self.fn.create(points, counts, ids, parent=self.data)
        self.fn.setObject(self.data)
        self.grid = self.fn.autoUniformGridParams()
        xs = [[p[i] for p in points] for i in range(3)]
        self.far = 2. * max(max(x) - min(x) for x in xs)

    def hides(self, point, way):
        """True when something stands between the point and a camera far away in the direction `way`"""
        start = om.MFloatPoint(*[p + w * self.far * 1e-4 for p, w in zip(point, way)])
        hit = self.fn.anyIntersection(start, om.MFloatVector(*way), om.MSpace.kObject, self.far, False,
                                      accelParams=self.grid)
        return bool(hit) and hit[2] >= 0

    def exits(self, point, way, far=None):
        """distances at which a ray goes through a surface"""
        hit = self.fn.allIntersections(om.MFloatPoint(*point), om.MFloatVector(*way), om.MSpace.kObject,
                                       far or self.far, False, accelParams=self.grid)
        return sorted(hit[1]) if hit else []


def curves(ctrl):
    return cmds.listRelatives(ctrl, s=True, type='nurbsCurve', f=True) or []


def _fn(shape):
    sel = om.MSelectionList()
    sel.add(shape)
    return om.MFnNurbsCurve(sel.getDagPath(0))


def _pivot(ctrl):
    return om.MVector(cmds.xform(ctrl, q=True, ws=True, rp=True))


def _is_stick(shape, pivot):
    fn = _fn(shape)
    return fn.numCVs == 2 and (om.MVector(fn.cvPosition(0, om.MSpace.kWorld)) - pivot).length() < 1e-2


def samples(ctrl, count=24, stick=False):
    """world points spread along the curves of a control, without the line to its pivot"""
    out, pivot = [], _pivot(ctrl)
    shapes = [s for s in curves(ctrl) if stick or not _is_stick(s, pivot)]
    for shape in shapes:
        fn = _fn(shape)
        a, b = fn.knotDomain
        n = max(4, count // len(shapes))
        for i in range(n):
            p = fn.getPointAtParam(a + (b - a) * (i + .5) / n, om.MSpace.kWorld)
            out.append((p.x, p.y, p.z))
    return out


def _unit(v):
    n = sum(x * x for x in v) ** .5
    return tuple(x / n for x in v)


def _middle(points):
    return om.MVector(*[(max(p[i] for p in points) + min(p[i] for p in points)) / 2. for i in range(3)])


def share(points, wall, views=VIEWS):
    """best share of the points that one camera sees"""
    best = 0.
    for way in views:
        way = _unit(way)
        best = max(best, sum(not wall.hides(p, way) for p in points) / float(len(points)))
        if best == 1.:
            break
    return best


def cameras(points, wall, least=.85):
    """how many of the 24 cameras all around see (nearly) all points"""
    need = math.ceil(least * len(points))
    return sum(sum(not wall.hides(p, c) for p in points) >= need for c in CAMERAS)


def _names(ctrls):
    names = cmds.ls(ctrls or '*_Ctrl', type='transform') or []
    return [c for c in names if curves(c)]


def report(ctrls=None, meshes=None, under=.35, wall=None):
    """[(share, control)] of the controls that show less than `under` of their curve from any side"""
    wall = wall or Wall(meshes)
    rows = [(round(share(samples(c), wall), 2), c) for c in _names(ctrls)]
    return sorted(r for r in rows if r[0] < under)


def flat(ctrls=None):
    """no curve is drawn on top any more, returns the controls that were"""
    out = []
    for ctrl in _names(ctrls):
        for s in curves(ctrl):
            if cmds.getAttr(s + '.alwaysDrawOnTop'):
                cmds.setAttr(s + '.alwaysDrawOnTop', 0)
                out.append(ctrl)
    return sorted(set(out))


def _directions(n=5):
    """points spread over a sphere"""
    count, out = 10 * n * n + 2, []
    for i in range(count):
        y = 1. - 2. * (i + .5) / count
        r, a = (1. - y * y) ** .5, i * math.pi * (3. - 5. ** .5)
        out.append((r * math.sin(a), y, r * math.cos(a)))
    return out


def _twin(ctrl, sides):
    a, b = sides
    other = b + ctrl[len(a):] if ctrl.startswith(a) else a + ctrl[len(b):] if ctrl.startswith(b) else None
    return other if other and cmds.objExists(other) else None


def free_way(ctrl, wall, size=1., ball=None, least=8, room=1., keep=None, must=(), others=None, sides=('L_', 'R_'),
             axis=0):
    """Shortest ways to carry the curve out of the mesh: [(units from the pivot, cameras, direction, room), ...].

    least   how many of the 24 cameras around the character have to see the whole curve
    room    distance to the curves of the other controls, in sizes of this one
    keep    function(direction) -> False for the ones to leave out, for instance `lambda w: w[2] > .5` (front)
    must    directions of cameras that have to see it, for instance `[(0, 0, 1)]`
    others  {name: points} of the curves to stay away from, all shown controls when None
    A control with a twin on the other side gets ways that are free on both (mirrored along `axis`)."""
    pivot, twin = _pivot(ctrl), _twin(ctrl, sides) if sides else None
    pts = [om.MVector(p) for p in samples(ctrl, 16)]
    tip = [p for p in pts if (p - pivot).length() > .5 * max((q - pivot).length() for q in pts)] or pts
    mid = _middle(tip)
    rad = ball or max((p - mid).length() for p in tip) * size
    form = [(p - mid) * size for p in tip] if not ball else \
        [om.MVector(rad * x, rad * y, rad * z) for x, y, z in _directions(1)]
    if others is None:
        others = {c: samples(c, 12, True) for c in _names(None) if any(shown(s) for s in curves(c))}
    near = [om.MVector(p) for c, ps in others.items() if c not in (ctrl, twin) for p in ps]
    out = []

    def flip(v):
        return om.MVector(*[-x if i == axis else x for i, x in enumerate(v)])

    for way in _directions():
        if keep and not keep(way):
            continue
        w = om.MVector(way)
        for d in [rad * 1.2] + [h + rad * 1.15 for h in wall.exits(pivot, way, wall.far / 2.)]:
            at = pivot + w * d
            gap = min((p - at).length() for p in near) / rad if near else 99.
            if gap < room:
                continue
            seen = cameras([at + f for f in form], wall)
            if any(share([at + f for f in form], wall, [m]) < .85 for m in must):
                continue
            if twin and seen >= least:
                seen = min(seen, cameras([flip(at + f) for f in form], wall))
            if seen >= least:
                out.append((round(d, 2), seen, tuple(round(x, 3) for x in way), round(gap, 2)))
                break
    return sorted(out, key=lambda r: r[0] * (1. - .012 * r[1]))


def _ball(rad, n=16):
    """three circles in one line"""
    out = []
    for i in range(n + 1):
        a = 2. * math.pi * i / n
        out.append((rad * math.sin(a), 0., rad * math.cos(a)))
    for i in range(1, n + 1):
        a = 2. * math.pi * i / n
        out.append((0., rad * math.sin(a), rad * math.cos(a)))
    for i in range(1, n // 4 + 1):
        a = 2. * math.pi * i / n
        out.append((rad * math.sin(a), 0., rad * math.cos(a)))
    for i in range(1, n + 1):
        a = 2. * math.pi * i / n
        out.append((rad * math.cos(a), rad * math.sin(a), 0.))
    return out


def _add(ctrl, points, name):
    """a straight-line curve shape through world points, with the look and the visibility switch of the others"""
    like = (curves(ctrl) or [None])[0]
    inv = om.MMatrix(cmds.getAttr(ctrl + '.worldInverseMatrix[0]'))
    tmp = cmds.curve(d=1, p=[tuple(om.MPoint(p) * inv)[:3] for p in points])
    shape = cmds.listRelatives(tmp, s=True, f=True)[0]
    shape = cmds.parent(shape, ctrl, r=True, s=True)[0]
    cmds.delete(tmp)
    shape = cmds.rename(shape, name)
    if like:
        for a in ('overrideEnabled', 'overrideRGBColors', 'overrideColor', 'lineWidth'):
            cmds.setAttr(shape + '.' + a, cmds.getAttr(like + '.' + a))
        cmds.setAttr(shape + '.overrideColorRGB', *cmds.getAttr(like + '.overrideColorRGB')[0])
        plug = cmds.listConnections(like + '.visibility', p=True, s=True, d=False)
        if plug:
            cmds.connectAttr(plug[0], shape + '.visibility', f=True)
    return shape


def _normal(points):
    """direction a flat curve looks at"""
    mid, n = _middle(points), om.MVector()
    for a, b in zip(points, points[1:] + points[:1]):
        n += (a - mid) ^ (b - mid)
    return n.normal() if n.length() > 1e-9 else None


def lift(ctrl, way, far, size=1., face=None, ball=None, stick=True):
    """Stands the curve of a control outside the mesh, with a line to its pivot.

    way    direction in the world, or 'own' for the way it already points at (a handle gets a longer line)
    far    units from the pivot to the middle of the shape
    size   times as big
    face   direction in the world that a flat curve has to look at
    ball   radius of a ball that takes the place of the old curve"""
    pivot = _pivot(ctrl)
    for s in curves(ctrl):
        if _is_stick(s, pivot) and len(curves(ctrl)) > 1:
            cmds.delete(s)
    cvs = cmds.ls([s + '.cv[*]' for s in curves(ctrl)], fl=True)
    pts = [om.MVector(cmds.xform(c, q=True, ws=True, t=True)) for c in cvs]
    wide = max((p - pivot).length() for p in pts)
    move = [i for i, p in enumerate(pts) if (p - pivot).length() > .02 * wide]
    held = len(move) < len(pts)
    mid = _middle([pts[i] for i in move])
    w = (mid - pivot).normal() if isinstance(way, str) else om.MVector(way).normal()
    at = pivot + w * far
    if ball:
        old = curves(ctrl)
        name = old[0].split('|')[-1]
        new = _add(ctrl, [at + om.MVector(p) for p in _ball(ball)], name + 'New')
        cmds.delete(old)
        cmds.rename(new, name)
        held = False
    else:
        turn = om.MQuaternion((mid - pivot).normal(), w) if held else om.MQuaternion()
        n = _normal([pts[i] for i in move]) if face else None
        if n:
            f = om.MVector(face).normal()
            turn = om.MQuaternion(n if n * f > 0 else n * -1., f)
        for i in move:
            cmds.xform(cvs[i], ws=True, t=list(at + ((pts[i] - mid) * size).rotateBy(turn)))
    if stick and not held:
        ends = [om.MVector(p) for p in samples(ctrl, 96)]
        _add(ctrl, [pivot, min(ends, key=lambda p: (p - pivot).length())], ctrl.split('|')[-1] + 'StickShape')
    return at


def _grow(ctrl, by):
    """scales the curve points around the middle of the curves"""
    cvs = cmds.ls([s + '.cv[*]' for s in curves(ctrl)], fl=True)
    pts = [cmds.xform(c, q=True, ws=True, t=True) for c in cvs]
    mid = _middle(pts)
    for c, p in zip(cvs, pts):
        cmds.xform(c, ws=True, t=[m + (x - m) * by for x, m in zip(p, mid)])


def bring_out(ctrls=None, meshes=None, under=.35, want=.5, most=1.5, sides=('L_', 'R_'), wall=None):
    """Grows every control under `under` until `want` of it is seen, at most `most` times. The other side gets the
    same size. The ones that stay under `under` are lifted out on a stick, the shortest free way.
    Returns {control: (before, times, after, units on the stick)}"""
    wall = wall or Wall(meshes)
    todo = {c: s for s, c in report(ctrls, under=under, wall=wall)}
    times, out = {}, {}
    for ctrl in todo:
        pts = samples(ctrl)
        mid = _middle(pts)
        by, steps, best = 1., 12, (0., 1.)
        for k in range(1, steps + 1):
            f = 1. + (most - 1.) * k / steps
            seen = share([[m + (x - m) * f for x, m in zip(p, mid)] for p in pts], wall)
            best = max(best, (seen, f), key=lambda r: r[0])
            if seen >= want:
                by = f
                break
        else:
            by = best[1] if best[0] >= under else 1.
        times[ctrl] = by
    for ctrl in list(times):
        other = _twin(ctrl, sides)
        if other:
            times[ctrl] = times[other] = max(times[ctrl], times.get(other, 1.))
    for ctrl, by in times.items():
        if by > 1.:
            _grow(ctrl, by)
    done = set()
    for ctrl in sorted(times):
        other = _twin(ctrl, sides)
        now = min(share(samples(c), wall) for c in (ctrl, other) if c)
        far = None
        if now < under and ctrl not in done:
            for least, room in ((8, 1.), (5, .6), (3, .3)):
                ways = free_way(ctrl, wall, least=least, room=room, sides=sides)
                if ways:
                    far, way = ways[0][0], ways[0][2]
                    lift(ctrl, way, far)
                    if other:
                        lift(other, (-way[0], way[1], way[2]), far)
                        now = round(share(samples(other), wall), 2)
                        out[other] = (todo.get(other), round(times[ctrl], 2), now, far)
                    break
            done.update((ctrl, other))
        out.setdefault(ctrl, (todo.get(ctrl), round(times[ctrl], 2), round(share(samples(ctrl), wall), 2), far))
    flat(list(out))
    return out
