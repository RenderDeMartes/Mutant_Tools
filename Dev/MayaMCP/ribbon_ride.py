"""A ribbon that rides the skin of a mesh.

A ribbon follows its controls and nothing else, so between two of them it cuts through whatever bulges there: a strap
over a chest sinks in as soon as the spine bends. ride() gives the ribbon the skin weights of the mesh right under it
and leaves the controls on top of that:

    ribbon = skin of the mesh + (control joint - the same joint without the animator)

The second half is written as a negative weight on a joint that follows the body like the control does but not the
control itself. The weights of a CV still add up to 1 and a control at rest adds nothing. Only the hidden ribbon gets
negative weights, never a mesh.

A ribbon has few CVs and they lie off a curved surface, too coarse to copy a skin. So the skin goes on a copy with
extra knots: same shape, same parameters, more CVs. The follicles are plugged into that copy, the first ribbon stays.

    data = ride('Strap_ribbon_surface', 'Shirt', {'Strap_Ctrl_01_Jnt': 'Strap_01_Ctrl_Offset_Grp', ...})

A rebuild makes the ribbon again before the mesh has its skin back. Save the data once and load it from a Code block:

    save(data, path)        in the finished rig, again whenever the weights of the mesh change a lot
    load(path)              in the build

Open ribbons only (a strap, not a belt), with the rig in its rest pose.
"""
import json

from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma


# ---------------------------------------------------------------- reading

def _path(node):
    dag = om.MSelectionList().add(node).getDagPath(0)
    if dag.apiType() == om.MFn.kTransform:
        dag.extendToShape()
    return dag


def has_skin(node):
    return [n for n in cmds.listHistory(node, pdo=True) or [] if cmds.nodeType(n) == 'skinCluster']


def _skin(node):
    found = has_skin(node)
    if not found:
        raise RuntimeError('{} has no skinCluster'.format(node))
    return oma.MFnSkinCluster(om.MSelectionList().add(found[0]).getDependNode(0)), found[0]


def _names(fn):
    return [p.partialPathName() for p in fn.influenceObjects()]


def _all_cvs(surf):
    comp = om.MFnDoubleIndexedComponent()
    obj = comp.create(om.MFn.kSurfaceCVComponent)
    comp.addElements([(u, v) for u in range(surf.numCVsInU) for v in range(surf.numCVsInV)])
    return obj


def weights_under(mesh, points):
    """skin weights of the mesh at the closest place to each point: one {joint: weight} per point"""
    dag = _path(mesh)
    fn, _ = _skin(mesh)
    names = _names(fn)
    comp = om.MFnSingleIndexedComponent()
    obj = comp.create(om.MFn.kMeshVertComponent)
    comp.setCompleteData(om.MFnMesh(dag).numVertices)
    table, count = fn.getWeights(dag, obj)
    near = om.MMeshIntersector()
    near.create(dag.node(), dag.inclusiveMatrix())
    face, out = om.MItMeshPolygon(dag), []
    for p in points:
        hit = near.getClosestPoint(p)
        face.setIndex(hit.face)
        corners = face.getTriangle(hit.triangle)[1]
        u, v = hit.barycentricCoords
        row = {}
        for vtx, share in zip(corners, (u, v, 1. - u - v)):
            for k in range(count):
                w = table[vtx * count + k] * share
                if w:
                    row[names[k]] = row.get(names[k], 0.) + w
        out.append(row)
    return out


def _basis(knots, degree, count, t):
    """value of every B-spline basis function at t. Knots as Maya writes them, without the first and the last one"""
    k = [knots[0]] + list(knots) + [knots[-1]]
    last = max(i for i in range(len(k) - 1) if k[i] < k[i + 1])
    row = [1. if k[i] <= t < k[i + 1] or (i == last and t >= k[i + 1]) else 0. for i in range(len(k) - 1)]
    for d in range(1, degree + 1):
        row = [(row[i] * (t - k[i]) / (k[i + d] - k[i]) if k[i + d] > k[i] else 0.) +
               (row[i + 1] * (k[i + d + 1] - t) / (k[i + d + 1] - k[i + 1]) if k[i + d + 1] > k[i + 1] else 0.)
               for i in range(len(row) - 1)]
    return row[:count]


def _middles(knots, degree, count):
    """the parameter each CV pulls on most"""
    return [sum(knots[i:i + degree]) / degree for i in range(count)]


# ---------------------------------------------------------------- making

def _dense(surface, knots):
    """copy of the ribbon with extra knots along it, plugged into the follicles in its place"""
    name = surface + '_Dense'
    if cmds.objExists(name):
        return name
    old = _path(surface).partialPathName()
    dense = cmds.duplicate(surface, n=name, rr=True)[0]
    extra = [s for s in cmds.listRelatives(dense, s=True, f=True) if cmds.getAttr(s + '.intermediateObject')]
    if extra:
        cmds.delete(extra)
    cmds.insertKnotSurface(dense, d=1, p=knots, nk=1, add=True, ib=False, ch=False, rpo=True)
    cmds.setAttr(dense + '.v', 0)
    new = _path(dense).partialPathName()
    pairs = cmds.listConnections(old, s=False, d=True, p=True, c=True, type='follicle') or []
    for src, dst in zip(pairs[::2], pairs[1::2]):
        cmds.connectAttr(new + '.' + src.split('.', 1)[1], dst, f=True)
    return dense


def _body_joint(ctrl_jnt):
    return ctrl_jnt + '_Body'


def ride(surface, mesh, bodies, group=None, extra=3):
    """surface: the ribbon, mesh: the skinned mesh under it, bodies: {control joint of the ribbon: node that follows
    the body the same way without the animator}, extra: new knots per span. Returns what load() needs"""
    dag = _path(surface)
    fn, _ = _skin(surface)
    names, surf = _names(fn), om.MFnNurbsSurface(dag)
    if om.MFnNurbsSurface.kPeriodic in (surf.formInU, surf.formInV):
        raise RuntimeError('{} is closed, only open ribbons can ride'.format(surface))
    old, count = fn.getWeights(dag, _all_cvs(surf))
    ends = sorted(set(surf.knotsInU()))
    knots = [a + (b - a) * k / (extra + 1.) for a, b in zip(ends, ends[1:]) for k in range(1, extra + 1)]
    dense = om.MFnNurbsSurface(_path(_dense(surface, knots)))
    nu, nv = surf.numCVsInU, surf.numCVsInV
    places = [(u, v) for u in _middles(dense.knotsInU(), dense.degreeInU, dense.numCVsInU)
              for v in _middles(dense.knotsInV(), dense.degreeInV, dense.numCVsInV)]
    rows = weights_under(mesh, [surf.getPointAtParam(u, v, om.MSpace.kWorld) for u, v in places])
    for (u, v), row in zip(places, rows):
        bu = _basis(surf.knotsInU(), surf.degreeInU, nu, u)
        bv = _basis(surf.knotsInV(), surf.degreeInV, nv, v)
        own = {c: sum(a * b * old[(i * nv + j) * count + names.index(c)]
                      for i, a in enumerate(bu) if a for j, b in enumerate(bv) if b) for c in bodies}
        total = sum(own.values())
        for c, w in own.items():
            if w > 1e-6:
                row[c] = row.get(c, 0.) + w / total
                row[_body_joint(c)] = -w / total
    data = dict(surface=surface, bodies=bodies, knots=knots, cvs=[_whole(row) for row in rows])
    apply(data, group)
    return data


def _whole(row):
    """rounded, and adding up to 1"""
    row = {j: round(w, 7) for j, w in row.items() if abs(w) > 1e-5}
    most = max(row, key=lambda j: row[j])
    row[most] = round(row[most] + 1. - sum(row.values()), 7)
    return row


def apply(data, group=None):
    """makes the dense ribbon and writes its weights, with the rig at rest"""
    for ctrl_jnt, body in data['bodies'].items():
        jnt = _body_joint(ctrl_jnt)
        if not cmds.objExists(jnt):
            group = group or cmds.group(em=True, n=data['surface'] + '_Ride_Grp')
            jnt = cmds.createNode('joint', n=jnt, p=group)
            cmds.setAttr(jnt + '.v', 0)
            cmds.matchTransform(jnt, ctrl_jnt, pos=True, rot=True)
            cmds.parentConstraint(body, jnt, mo=True)
            cmds.scaleConstraint(body, jnt, mo=True)
    dense = _dense(data['surface'], data['knots'])
    joints = sorted({j for row in data['cvs'] for j in row})
    if not has_skin(dense):
        cmds.skinCluster(joints, dense, tsb=True, nw=0, n=dense + '_Skin')
    fn, node = _skin(dense)
    cmds.setAttr(node + '.normalizeWeights', 0)
    cmds.setAttr(node + '.maintainMaxInfluences', 0)
    for jnt in sorted(set(joints) - set(_names(fn))):
        cmds.skinCluster(node, e=True, ai=jnt, lw=True, wt=0)
    names = _names(fn)
    at = {j: k for k, j in enumerate(names)}
    dag = _path(dense)
    surf = om.MFnNurbsSurface(dag)
    if surf.numCVsInU * surf.numCVsInV != len(data['cvs']):
        raise RuntimeError('{} has other CVs than the data'.format(dense))
    new = [0.] * (len(data['cvs']) * len(names))
    for i, row in enumerate(data['cvs']):
        for j, w in row.items():
            new[i * len(names) + at[j]] = w
    fn.setWeights(dag, _all_cvs(surf), om.MIntArray(range(len(names))), om.MDoubleArray(new), False)
    return node


def save(data, path):
    with open(path, 'w') as f:
        json.dump(data, f, sort_keys=True)


def load(path, group=None):
    with open(path) as f:
        return apply(json.load(f), group)
