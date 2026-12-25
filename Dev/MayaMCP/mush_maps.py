"""Delta mush with painted weights that comes back with a rebuild.

A delta mush smooths what the skin tears or pinches and puts the detail of the rest pose back on. Full strength on a
whole mesh it also melts what should stay: folds, straps, lids, fingers, anything that lies close on something else. So
paint it, and keep the maps next to the rig:

    from Mutant_Tools.Dev.MayaMCP import mush_maps
    mush_maps.save('C:/rig/mush.json', ['shirt_geo', 'skirt_geo'])     maps and settings of the scene to a file
    mush_maps.build_file('C:/rig/mush.json')                           puts them on, call it from a Code block

build() leaves a delta mush that is already there alone, so maps painted by hand live through a rebuild of the rig (the
meshes stay, and with them their deformers). spec['refill'] = True puts the maps of the file back.

    maps = mush_maps.paint('shirt_geo', poses)                         paints it where the poses get better with it

distanceWeight is 1 here, not Maya's 0: with 0 a point between a long and a short edge slides along the mesh, the shape
looks right but the texture swims.

poses is a list of {'Ctrl.attr': value}. A point gets weight where the mesh is less stretched and bent with the mush
than without, over all poses, so a fold that was fine stays as it was modelled. Only paint() needs numpy.
"""
import json

SETTINGS = dict(smoothingIterations=10, smoothingStep=.5, pinBorderVertices=1, inwardConstraint=0.,
                outwardConstraint=0., distanceWeight=1., displacement=1.)
SUFFIX = '_Mush'


def find(mesh):
    """the delta mush of a mesh, or None"""
    from maya import cmds
    shapes = cmds.listRelatives(mesh, s=True, f=True, ni=True) or []
    found = [n for s in shapes for n in cmds.listHistory(s, pdo=True) or [] if cmds.nodeType(n) == 'deltaMush']
    return found[0] if found else None


def weights(node, count):
    from maya import cmds
    have = cmds.getAttr(node + '.weightList[0].weights', mi=True) or []
    out = [1.] * count
    for i in have:
        if i < count:
            out[i] = cmds.getAttr('{}.weightList[0].weights[{}]'.format(node, i))
    return out


def set_weights(node, values):
    from maya import cmds
    cmds.setAttr('{}.weightList[0].weights[0:{}]'.format(node, len(values) - 1), *values, size=len(values))


def save(path, meshes=None):
    """maps and settings of these meshes (every mesh with a delta mush if none are given)"""
    from maya import cmds
    if meshes is None:
        meshes = sorted({cmds.listRelatives(g, p=True)[0] for n in cmds.ls(type='deltaMush')
                         for g in cmds.deltaMush(n, q=True, g=True) or []})
    spec = dict(meshes={})
    for m in meshes:
        node = find(m)
        if not node:
            continue
        one = {k: cmds.getAttr(node + '.' + k) for k in SETTINGS}
        one['weights'] = [round(w, 3) for w in weights(node, cmds.polyEvaluate(m, v=True))]
        spec['meshes'][m] = one
    with open(path, 'w') as handle:
        json.dump(spec, handle)
    return sorted(spec['meshes'])


def build(spec):
    """spec: dict(meshes={mesh: dict(weights=[...], and any of SETTINGS)}, scale: a plug with the scale of the rig)"""
    from maya import cmds
    keep, made = cmds.ls(sl=True), []
    for mesh, one in spec['meshes'].items():
        if not cmds.objExists(mesh):
            cmds.warning('{} is not in the scene, no delta mush'.format(mesh))
            continue
        node, fresh = find(mesh), False
        if not node:
            node, fresh = cmds.deltaMush(mesh, n=mesh + SUFFIX)[0], True
        if fresh or spec.get('refill'):
            for k, v in SETTINGS.items():
                cmds.setAttr('{}.{}'.format(node, k), one.get(k, v))
            count, have = cmds.polyEvaluate(mesh, v=True), len(one['weights'])
            if have != count:
                cmds.warning('{} has {} points, its map {}: left at full strength'.format(mesh, count, have))
            else:
                set_weights(node, one['weights'])
        # the detail is a distance: without the scale of the rig a big rig loses it
        scale = spec.get('scale')
        if scale and cmds.objExists(scale):
            for x in 'XYZ':
                if not cmds.listConnections('{}.scale{}'.format(node, x), s=True, d=False):
                    cmds.connectAttr(scale + x, '{}.scale{}'.format(node, x))
        made.append(node)
    cmds.select(keep) if keep else cmds.select(cl=True)
    return made


def build_file(path, **more):
    with open(path) as handle:
        return build(dict(json.load(handle), **more))


def remove(meshes):
    from maya import cmds
    for m in meshes:
        node = find(m)
        if node:
            cmds.delete(node)


# ---------------------------------------------------------------------------------------------------------- painting

def _points(mesh):
    import numpy as np
    import maya.api.OpenMaya as om
    fn = om.MFnMesh(om.MSelectionList().add(mesh).getDagPath(0))
    return np.array(fn.getPoints(om.MSpace.kWorld))[:, :3]


def _edges(mesh):
    import numpy as np
    import maya.api.OpenMaya as om
    fn = om.MFnMesh(om.MSelectionList().add(mesh).getDagPath(0))
    return np.array([fn.getEdgeVertices(i) for i in range(fn.numEdges)])


def distortion(points, rest, edges):
    """per point: how much its edges are stretched, and how much the surface around it is bent, against rest"""
    import numpy as np
    n = len(rest)
    a, b = edges[:, 0], edges[:, 1]
    count = np.maximum(np.bincount(edges.ravel(), minlength=n), 1)

    def spread(x):
        return (np.bincount(a, x, n) + np.bincount(b, x, n)) / count

    length = lambda p: np.linalg.norm(p[a] - p[b], axis=1)
    l0 = np.maximum(length(rest), 1e-6)
    stretch = np.abs(np.log(np.maximum(length(points) / l0, 1e-3)))

    def bump(p):            # how far a point stands off the middle of its neighbours
        mid = np.stack([(np.bincount(a, p[b, k], n) + np.bincount(b, p[a, k], n)) / count for k in range(3)], 1)
        return np.linalg.norm(p - mid, axis=1)

    size = np.maximum(spread(l0), 1e-6)
    return spread(stretch ** 2) + ((bump(points) - bump(rest)) / size) ** 2


def paint(mesh, poses, mask=None, soften=6, **settings):
    """a map from poses: weight where the delta mush makes the mesh less distorted. Returns the weights

    mask: 0-1 per point, 0 where it must never work (straps, lids, what lies on something else).
    The delta mush is made if there is none. Leaves the rig as it was.
    """
    import numpy as np
    from maya import cmds
    node = find(mesh) or cmds.deltaMush(mesh, n=mesh + SUFFIX)[0]
    for k, v in dict(SETTINGS, **settings).items():
        cmds.setAttr('{}.{}'.format(node, k), v)
    count = cmds.polyEvaluate(mesh, v=True)
    set_weights(node, [1.] * count)
    edges, rest = _edges(mesh), _points(mesh)
    off, on = np.zeros(count), np.zeros(count)
    for pose in poses:
        old = {p: cmds.getAttr(p) for p in pose}
        try:
            for p, v in pose.items():
                cmds.setAttr(p, v)
            cmds.setAttr(node + '.envelope', 0)
            off += distortion(_points(mesh), rest, edges)
            cmds.setAttr(node + '.envelope', 1)
            on += distortion(_points(mesh), rest, edges)
        finally:
            for p, v in old.items():
                cmds.setAttr(p, v)
    gain = np.clip((off - on) / np.maximum(off, on.mean() * .1 + 1e-9), -1, 1)
    w = np.clip(gain * 2.5, 0, 1) * (np.ones(count) if mask is None else np.asarray(mask, float))
    near = np.bincount(edges.ravel(), minlength=count)
    for _ in range(soften):     # soft edges, never out of the mask
        w = .5 * w + .5 * (np.bincount(edges[:, 0], w[edges[:, 1]], count)
                           + np.bincount(edges[:, 1], w[edges[:, 0]], count)) / np.maximum(near, 1)
    if mask is not None:
        w = np.minimum(w, np.asarray(mask, float))
    w = [round(float(x), 3) for x in w]
    set_weights(node, w)
    return w
