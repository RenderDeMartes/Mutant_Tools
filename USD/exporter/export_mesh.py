"""Read the character: the meshes skinned to the joints of a rig, with their weights.

Points are read in world space with the rig in its bind pose, so the transform of a mesh does not matter. Every
application deforms them the same way: each joint carries its points along from where it was bound. What a mesh does
beyond that is refused when the result would be wrong, and warned about when only some detail is lost.
"""
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

from .export_graph import short

FAR = 0.05                      # cm a joint may be from where the mesh was bound to it
LINEAR, DUAL_QUATERNION, BLENDED = range(3)
POST = 2                        # skinCluster.normalizeWeights: while deforming, the painted weights stay as they are


def read(joints, meshes=None):
    """The meshes (names, or every visible one skinned to these joints) in the format of rig_stage.meshes."""
    joints = {short(j) for j in joints}
    wanted = None if meshes is None else {cmds.ls(shape_of(m), l=True)[0] for m in meshes}
    skins, hidden, result = {}, [], []
    for skin in cmds.ls(type='skinCluster'):
        for shape in cmds.skinCluster(skin, q=True, g=True) or []:
            if cmds.nodeType(shape) == 'mesh':
                skins.setdefault(cmds.ls(shape, l=True)[0], []).append(skin)
    for shape in sorted(wanted or ()):
        if shape not in skins:
            raise RuntimeError('{} has no skinCluster'.format(shape))
    for shape, found in sorted(skins.items()):
        if wanted is not None and shape not in wanted:
            continue
        if wanted is None:
            if not joints.intersection(short(j) for skin in found for j in cmds.skinCluster(skin, q=True, inf=True) or []):
                continue                                # another character
            if not cmds.ls(shape, v=True):
                hidden.append(name_of(shape))
                continue
        if len(found) > 1:
            raise RuntimeError('{} has {} skinClusters, only one can be exported: {}'.format(
                name_of(shape), len(found), ', '.join(found)))
        mesh = read_mesh(shape, found[0])
        name, taken = mesh['name'], {m['name'] for m in result}
        while mesh['name'] in taken:                    # the same name under another group
            mesh['name'] = '{}_{}'.format(name, int(mesh['name'][len(name) + 1:] or 1) + 1)
        result.append(mesh)
    if hidden:
        cmds.warning('hidden meshes are not exported: ' + ', '.join(hidden))
    return result


def shape_of(mesh):
    shapes = [mesh] if cmds.nodeType(mesh) == 'mesh' else cmds.listRelatives(mesh, s=True, ni=True, f=True, type='mesh')
    if not shapes:
        raise RuntimeError('{} is not a mesh'.format(mesh))
    return shapes[0]


def parent_of(node):
    return cmds.listRelatives(node, p=True, f=True)[0]


def name_of(shape):
    return parent_of(shape).rpartition('|')[2]


def read_mesh(shape, skin):
    """{name, points, counts, indices, normals, uvs, joints, size, influences, weights, dual}"""
    path = om.MSelectionList().add(shape).getDagPath(0)
    fn, name = om.MFnMesh(path), name_of(shape)
    if any(len(found) for found in fn.getHoles()):
        raise RuntimeError('{} has faces with holes, which USD cannot store: triangulate them'.format(name))
    points = [tuple(p)[:3] for p in fn.getPoints(om.MSpace.kWorld)]
    joints, rows = weights_of(path, skin, name)
    check(path, skin, name, joints, points, rows)
    counts, indices = [list(v) for v in fn.getVertices()]
    normals, uvs = normals_of(fn, indices), uvs_of(fn, counts)
    if path.inclusiveMatrix().det4x4() < 0.0:           # seen from the other side: turn the faces around
        turned, start = [], 0
        for count in counts:
            turned += range(start + count - 1, start - 1, -1)
            start += count
        indices, normals, uvs = [[values[i] for i in turned] if values else values for values in (indices, normals, uvs)]
    size = max(len(row) for row in rows)
    filled = [row + [(0, 0.0)] * (size - len(row)) for row in rows]
    return {'name': name, 'points': points, 'counts': counts, 'indices': indices,
            'normals': per_vertex(normals, indices, len(points)), 'uvs': (uvs, 'faceVarying') if uvs else None,
            'joints': [j for j, _ in joints], 'size': size,
            'influences': [j for row in filled for j, _ in row], 'weights': [w for row in filled for _, w in row],
            'dual': cmds.getAttr(skin + '.skinningMethod') == DUAL_QUATERNION}


# skin ----------------------------------------------------------------------------------
def weights_of(path, skin, name):
    """([(joint, its bindPreMatrix)], [[(index into joints, weight), biggest first] per point]), without empty joints."""
    fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
    component = om.MFnSingleIndexedComponent()
    every = component.create(om.MFn.kMeshVertComponent)
    component.setCompleteData(om.MFnMesh(path).numVertices)
    flat, width = fn.getWeights(path, every)
    rows = [[(i, w) for i, w in enumerate(flat[start:start + width]) if w > 0.0] for start in range(0, len(flat), width)]
    used = sorted({i for row in rows for i, _ in row})
    if not used:
        raise RuntimeError('{} has no weights'.format(name))
    place, joints = {old: new for new, old in enumerate(used)}, []
    influences, binds = fn.influenceObjects(), fn.findPlug('bindPreMatrix', False)
    for i in used:
        plug = binds.elementByLogicalIndex(fn.indexForInfluenceObject(influences[i]))
        if plug.isDestination:
            raise RuntimeError('{}: {} has an input, so the mesh does not just follow its joints'.format(name, plug.name()))
        joints.append((short(influences[i].fullPathName()), om.MFnMatrixData(plug.asMObject()).matrix()))
    totals = [sum(w for _, w in row) for row in rows]
    loose = sum(1 for total in totals if not total)
    if loose:
        cmds.warning('{}: {} points have no weight and will stay behind'.format(name, loose))
    if cmds.getAttr(skin + '.normalizeWeights') != POST and any(t and abs(t - 1.0) > 1e-3 for t in totals):
        cmds.warning('{}: weights that do not add up to 1 were normalized, Maya shows them as they are'.format(name))
    return joints, [sorted(((place[i], w / total) for i, w in row), key=lambda pair: (-pair[1], pair[0]))
                    for row, total in zip(rows, totals)]


def check(path, skin, name, joints, points, rows):
    """Stop when the mesh would move differently elsewhere, warn about what is left behind."""
    now = path.inclusiveMatrix()
    bound = om.MFnMatrixData(om.MSelectionList().add(skin + '.geomMatrix').getPlug(0).asMObject()).matrix()
    if not now.isEquivalent(bound, 1e-3):
        raise RuntimeError('{} was moved after it was bound: put it back, or bind it again where it is'.format(name))
    moving = moving_parent(path)
    if moving:
        raise RuntimeError('{} moves with {} and with its joints as well: take it out of there, or turn off its '
                           'Inherits Transform'.format(name, moving))
    corners = {}
    for point, row in zip(points, rows):                # the box around the points of each joint
        for joint, _ in row:
            low, high = corners.setdefault(joint, (list(point), list(point)))
            for axis in range(3):
                low[axis], high[axis] = min(low[axis], point[axis]), max(high[axis], point[axis])
    worst = (0.0, '')
    for index, (joint, bind) in enumerate(joints):
        away = bind * om.MSelectionList().add(joint).getDagPath(0).inclusiveMatrix()
        for corner in range(8):
            p = om.MPoint(*[corners[index][corner >> axis & 1][axis] for axis in range(3)])
            worst = max(worst, ((p * away).distanceTo(p), joint))
    if worst[0] > FAR:
        raise RuntimeError('{} is not in its bind pose: {} carries it {:.2f} cm away. Put the rig in the pose the mesh '
                           'was bound in'.format(name, worst[1], worst[0]))
    others = sorted({d for d in cmds.findDeformers(path.fullPathName()) or []
                     if d != skin and cmds.nodeType(d) != 'tweak'})
    if others:
        cmds.warning('{}: only the skin is exported, what these do stays as it is now: {}'.format(name, ', '.join(others)))
    if cmds.getAttr(skin + '.skinningMethod') == BLENDED:
        cmds.warning('{}: weight blended skinning is exported as linear'.format(name))
    if cmds.getAttr(skin + '.envelope') != 1.0 or cmds.listConnections(skin + '.envelope', s=True, d=False):
        cmds.warning('{}: the envelope of {} is not exported, it counts as 1'.format(name, skin))


def moving_parent(path):
    """First transform above a mesh that something moves, or None."""
    node = parent_of(path.fullPathName())
    while node:
        inputs = cmds.listConnections(node, s=True, d=False, c=True, scn=True) or []
        for plug in inputs[::2]:
            if plug.rpartition('.')[2].startswith(('translate', 'rotate', 'scale', 'shear', 'offsetParentMatrix')):
                return short(node)
        if cmds.nodeType(node) == 'joint' or cmds.listRelatives(node, s=True, type='nurbsCurve'):      # or a control
            return short(node)
        if not cmds.getAttr(node + '.inheritsTransform'):
            return None
        node = (cmds.listRelatives(node, p=True, f=True) or [None])[0]
    return None


# surface -------------------------------------------------------------------------------
def normals_of(fn, indices):
    """One normal per corner of a face."""
    normals = fn.getNormals(om.MSpace.kWorld)
    _, ids = fn.getNormalIds()
    return [tuple(normals[i]) for i in ids]


def per_vertex(normals, indices, count):
    """(values, interpolation): one per point when no edge is hard."""
    values = [None] * count
    for normal, i in zip(normals, indices):
        if values[i] is None:
            values[i] = normal
        elif max(abs(a - b) for a, b in zip(values[i], normal)) > 1e-4:
            return normals, 'faceVarying'
    return [v or (0.0, 1.0, 0.0) for v in values], 'vertex'         # a point without faces has none


def uvs_of(fn, counts):
    """One UV per corner of a face from the current set, or None."""
    us, vs = fn.getUVs()
    if not len(us):
        return None
    result, start = [], 0
    have, ids = fn.getAssignedUVs()
    for count, mapped in zip(counts, have):
        result += [(us[i], vs[i]) for i in ids[start:start + mapped]] or [(0.0, 0.0)] * count
        start += mapped
    return result
