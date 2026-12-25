"""Whole-rig checks that need no eyes. Run them after every rebuild.

    travel   moves, turns or scales a control that should carry everything and finds the meshes that
             stay behind, lag or move twice (a double transform)
    strays   the same on joints: names the culprit once travel has found a bad mesh
    spaces   walks every choice of a space switch: no jump when it changes, and it follows what the
             choice says and nothing else
    sweep    moves every control a little and writes down which meshes answer: controls that move
             nothing, weights that leak into another mesh, one side doing less than the other

Runs INSIDE Maya and needs numpy. Every value goes back at the end.

    from Mutant_Tools.Dev.MayaMCP import rig_sweep as rs
    meshes = rs.meshes_under('geo')
    rs.travel('Global_Ctrl', meshes)                                  # {} is perfect
    rs.travel('Global_Ctrl', meshes, {'Global_Ctrl.size': 2})         # same for global scale
    rs.strays('Global_Ctrl', cmds.ls('*_Skl'), {'Global_Ctrl.size': 2})
    found = rs.sweep(meshes)
    rs.dead(found); rs.uneven(found)

check_travel and check_controls do the same in one call and return plain data (that is what the bridge uses).
"""
import contextlib

import maya.api.OpenMaya as om
import maya.cmds as mc
import numpy as np


def _dag(node):
    s = om.MSelectionList()
    s.add(node)
    return s.getDagPath(0)


def meshes_under(root=None, hidden=True):
    """[(transform name, MFnMesh)] of the final meshes under `root` (whole scene when None)"""
    found = []
    shapes = mc.listRelatives(root, ad=True, type='mesh', f=True) if root else mc.ls(type='mesh', l=True)
    for shape in shapes or []:
        if mc.getAttr(shape + '.intermediateObject'):
            continue
        path = _dag(shape)
        if not hidden and not path.isVisible():
            continue
        found.append((mc.listRelatives(shape, p=True)[0], om.MFnMesh(path)))
    return found


def read(meshes):
    return [np.array(f.getPoints(om.MSpace.kWorld))[:, :3] for _, f in meshes]


def matrix(node):
    return np.array(mc.xform(node, q=True, ws=True, m=True)).reshape(4, 4)


def _sizes(m):
    return np.linalg.norm(m[:3, :3], axis=1)


def _turn(a, b):
    """degrees between two matrices"""
    a, b = a[:3, :3] / _sizes(a)[:, None], b[:3, :3] / _sizes(b)[:, None]
    return float(np.degrees(np.arccos(np.clip((np.trace(a @ b.T) - 1) / 2, -1, 1))))


def is_free(plug):
    """True when a person can key it. A constrained channel still says settable, so ask both ways"""
    return bool(mc.getAttr(plug, settable=True)) and not mc.connectionInfo(plug, isDestination=True)


@contextlib.contextmanager
def posed(values):
    """with posed({'ctrl.attr': value}): ..."""
    before = {p: mc.getAttr(p) for p in values}
    try:
        for p, v in values.items():
            mc.setAttr(p, v)
        yield
    finally:
        for p, v in before.items():
            mc.setAttr(p, v)


MOVE = {'tx': 11., 'ty': 23., 'tz': -17., 'ry': 35.}


def _carried(ctrl, values, pose, look):
    """look() before and after `values`, plus the matrix that takes one to the other"""
    if values is None:
        values = {'{}.{}'.format(ctrl, ch): mc.getAttr(ctrl + '.' + ch) + v
                  for ch, v in MOVE.items() if is_free(ctrl + '.' + ch)}
    with posed(pose or {}):
        rest, m0 = look(), matrix(ctrl)
        with posed(values):
            now, m1 = look(), matrix(ctrl)
    return rest, now, np.linalg.inv(m0) @ m1


def travel(ctrl, meshes, values=None, pose=None, tol=.01):
    """{mesh: (worst distance, points off, points)} of what `ctrl` does not carry as one piece.
    values: what to set, a move and a turn of `ctrl` when None; pose: set before, stays on"""
    rest, now, m = _carried(ctrl, values, pose, lambda: read(meshes))
    out = {}
    for (name, _), a, b in zip(meshes, now, rest):
        d = np.linalg.norm(a - (b @ m[:3, :3] + m[3, :3]), axis=1)
        if d.max() > tol:
            out[name] = (round(float(d.max()), 3), int((d > tol).sum()), len(d))
    return out


def strays(ctrl, joints, values=None, pose=None, tol=.01):
    """{joint: (distance, degrees, scale ratio)} of the joints `ctrl` does not carry as one piece.
    A ratio of 2 with size 2 is a scale that arrives twice, .5 one that never arrives"""
    rest, now, m = _carried(ctrl, values, pose, lambda: [matrix(j) for j in joints])
    out = {}
    for j, a, b in zip(joints, now, rest):
        b = b @ m
        far, sa, sb = np.linalg.norm(a[3, :3] - b[3, :3]), _sizes(a), _sizes(b)
        ratio = sa / sb
        if far > tol or _turn(a, b) > .1 or np.abs(ratio - 1).max() > .01:
            out[j] = (round(float(far), 3), round(_turn(a, b), 2), [round(float(v), 3) for v in ratio])
    return out


def spaces(ctrl, attr, movers, tol=1e-3):
    """movers: {'name': {'ctrl.attr': value, ...}} poses that move one space each.

    Returns {choice: {'jump': distance when switching at rest, 'follows': {mover: (distance, degrees)}}}.
    'follows' only lists the movers the control answers to"""
    plug = ctrl + '.' + attr
    names = mc.attributeQuery(attr, n=ctrl, le=True)[0].split(':')
    was, rest = mc.getAttr(plug), matrix(ctrl)
    out = {}

    def gap(a, b):
        return float(np.linalg.norm(a[3, :3] - b[3, :3])), _turn(a, b)

    try:
        for i, name in enumerate(names):
            mc.setAttr(plug, i)
            base, follows = matrix(ctrl), {}
            for label, pose in movers.items():
                with posed(pose):
                    d, a = gap(matrix(ctrl), base)
                if d > tol or a > .05:
                    follows[label] = (round(d, 2), round(a, 1))
            out[name] = {'jump': round(gap(base, rest)[0], 4), 'follows': follows}
    finally:
        mc.setAttr(plug, was)
    return out


def controls(pattern='*_Ctrl'):
    """transforms with a curve or surface shape"""
    return [c for c in mc.ls(pattern, type='transform')
            if mc.listRelatives(c, s=True, type=('nurbsCurve', 'nurbsSurface'))]


def sweep(meshes, ctrls=None, turn=14., move=2., grow=1.2, tol=1e-3, pose=None):
    """{ctrl: {'r' | 't' | 's': {mesh: (points moved, biggest distance, points)}}}. Scale is only tried
    on controls that have nothing else. About a quarter of a second per control on a full character"""
    found = {}
    mc.refresh(suspend=True)
    try:
        with posed(pose or {}):
            base = read(meshes)
            for c in ctrls or controls():
                r = {}
                for kind, chans in (('r', ('rx', 'ry', 'rz')), ('t', ('tx', 'ty', 'tz')), ('s', ('sx', 'sy', 'sz'))):
                    if kind == 's' and r:
                        continue
                    plugs = [c + '.' + x for x in chans if is_free(c + '.' + x)]
                    if not plugs:
                        continue
                    step = {'r': lambda v: v + turn, 't': lambda v: v + move, 's': lambda v: v * grow}[kind]
                    with posed({p: step(mc.getAttr(p)) for p in plugs}):
                        now = read(meshes)
                    r[kind] = {}
                    for (name, _), a, b in zip(meshes, now, base):
                        d = np.linalg.norm(a - b, axis=1)
                        if d.max() > tol:
                            r[kind][name] = (int((d > tol).sum()), round(float(d.max()), 3), len(d))
                found[c] = r
    finally:
        mc.refresh(suspend=False)
    return found


def answers(found, ctrl):
    """{mesh: most points moved} of one control"""
    out = {}
    for hits in found[ctrl].values():
        for name, (n, _, _) in hits.items():
            out[name] = max(out.get(name, 0), n)
    return out


def dead(found):
    """controls with free channels that move no mesh. IK controls belong here while the limb is in FK"""
    return [c for c, r in found.items() if r and not any(r.values())]


def uneven(found, sides=('L_', 'R_'), ratio=1.6, slack=12):
    """{left control: {mesh: (left points, right points)}} where one side moves a lot more than the other"""
    out = {}
    for c in found:
        other = sides[1] + c[len(sides[0]):]
        if not c.startswith(sides[0]) or other not in found:
            continue
        a, b = answers(found, c), answers(found, other)
        far = {m: (a.get(m, 0), b.get(m, 0)) for m in set(a) | set(b)
               if min(a.get(m, 0), b.get(m, 0)) * ratio + slack < max(a.get(m, 0), b.get(m, 0))}
        if far:
            out[c] = far
    return out


# ---------------------------------------------------------------- in one call

def check_travel(ctrl, values=None, pose=None, root=None, joints='*_Skl', tol=.01):
    """{'meshes': travel(), 'joints': strays()} of the meshes under `root` and the joints called `joints`.
    Both empty when `ctrl` carries everything as one piece"""
    if not mc.objExists(ctrl):
        raise ValueError('no control called {}'.format(ctrl))
    names = mc.ls(joints, type='joint') if joints else []
    return {'meshes': travel(ctrl, meshes_under(root), values, pose, tol),
            'joints': strays(ctrl, names, values, pose, tol)}


def check_controls(root=None, ctrls=None, pose=None):
    """{'controls': how many, 'dead': [...], 'uneven': {...}} of every control, or only `ctrls`"""
    meshes = meshes_under(root, hidden=False)
    if not meshes:
        raise ValueError('no visible mesh under {}'.format(root or 'the scene'))
    found = sweep(meshes, ctrls, pose=pose)
    return {'controls': len(found), 'dead': dead(found), 'uneven': uneven(found)}
