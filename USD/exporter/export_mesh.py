"""Read the character: the meshes that move with a rig, with their weights, materials and blend shapes.

Points are read in world space with the rig in its bind pose, so the transform of a mesh does not matter. Every
application deforms them the same way: each joint carries its points along from where it was bound. A mesh without a
skin that hangs from the rig is carried whole, by one joint. What a mesh does beyond that is refused when the result
would be wrong, and warned about when only some detail is lost.
"""
import re

from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

from . import blocks
from .export_graph import all_controls, driver_of, push, short

FAR = 0.05                      # cm a joint may be from where the mesh was bound to it
LINEAR, DUAL_QUATERNION, BLENDED = range(3)
POST = 2                        # skinCluster.normalizeWeights: while deforming, the painted weights stay as they are


def read(joints, meshes=None):
    """The meshes (names, or every visible one that moves with these joints) in the format of rig_stage.meshes.

    One that is not skinned has the node it hangs from as its `carrier`, and read_rig() says if that one is of the rig.
    Every blend shape has the (node, attribute) that drives it as its `source`, and the same goes for it."""
    joints = {short(j) for j in joints}
    wanted = None if meshes is None else {cmds.ls(shape_of(m), l=True)[0] for m in meshes}
    skins, hidden, result = {}, [], []
    for skin in cmds.ls(type='skinCluster'):
        for shape in cmds.skinCluster(skin, q=True, g=True) or []:
            if cmds.nodeType(shape) == 'mesh' and not cmds.getAttr(shape + '.intermediateObject'):
                skins.setdefault(cmds.ls(shape, l=True)[0], []).append(skin)
    for shape in sorted(wanted or ()):
        if shape not in skins and not moving_parent(om.MSelectionList().add(shape).getDagPath(0)):
            raise RuntimeError('{} has no skinCluster, and it does not hang from anything that moves'.format(shape))
    skins.update((shape, []) for shape in (hanging(skins) if wanted is None else wanted) if shape not in skins)
    for shape, found in sorted(skins.items()):
        if wanted is not None and shape not in wanted:
            continue
        if wanted is None:
            if found and not joints.intersection(
                    short(j) for skin in found for j in cmds.skinCluster(skin, q=True, inf=True) or []):
                continue                                # another character
            if not cmds.ls(shape, v=True):
                hidden.append(name_of(shape))
                continue
        if len(found) > 1:
            raise RuntimeError('{} has {} skinClusters, only one can be exported: {}'.format(
                name_of(shape), len(found), ', '.join(found)))
        mesh = read_mesh(shape, found[0] if found else None)
        name, taken = mesh['name'], {m['name'] for m in result}
        while mesh['name'] in taken:                    # the same name under another group
            mesh['name'] = '{}_{}'.format(name, int(mesh['name'][len(name) + 1:] or 1) + 1)
        result.append(mesh)
    if hidden:
        cmds.warning('hidden meshes are not exported: ' + ', '.join(hidden))
    return result


def hanging(skinned):
    """Visible meshes without a skin under something that moves, that nobody made as a helper or as a control."""
    helpers, controls = blocks.makers(custom=False), {short(c) for c in all_controls()}
    inside, result = cmds.ls('Mutant_Build', l=True), []
    for shape in cmds.ls(type='mesh', ni=True, ap=True, l=True, v=True):
        parent = parent_of(shape)
        if shape in skinned or name_of(shape) in helpers or short(parent) in controls or any(
                parent.startswith(top + '|') for top in inside) or name_of(shape).endswith('_FootBox'):
            continue
        if moving_parent(om.MSelectionList().add(shape).getDagPath(0)):
            result.append(shape)
    return result


def shape_of(mesh):
    shapes = [mesh] if cmds.nodeType(mesh) == 'mesh' else cmds.listRelatives(mesh, s=True, ni=True, f=True, type='mesh')
    if not shapes:
        raise RuntimeError('{} is not a mesh'.format(mesh))
    return shapes[0]


def parent_of(node):
    return cmds.ls(node, l=True)[0].rpartition('|')[0]          # of this copy, when there are instances


def name_of(shape):
    return parent_of(shape).rpartition('|')[2]


def read_mesh(shape, skin):
    """{name, points, counts, indices, normals, uvs, joints, size, influences, weights, dual, materials, faces, shapes}"""
    path = om.MSelectionList().add(shape).getDagPath(0)
    fn, name = om.MFnMesh(path), name_of(shape)
    if any(len(found) for found in fn.getHoles()):
        raise RuntimeError('{} has faces with holes, which USD cannot store: triangulate them'.format(name))
    points = [tuple(p)[:3] for p in fn.getPoints(om.MSpace.kWorld)]
    others = sorted({d for d in cmds.findDeformers(path.fullPathName()) or [] if d != skin and cmds.nodeType(d) != 'tweak'})
    shapes = []
    for deformer in cmds.ls(others, type='blendShape'):
        found, whole = blend_shapes(fn, deformer, skin, path, name)
        shapes += found
        if whole:
            others.remove(deformer)
    if others:
        cmds.warning('{}: {}, what these do stays as it is now: {}'.format(
            name, 'only the skin is exported' if skin else 'it is exported as it is', ', '.join(others)))
    for target in shapes:                               # the points without what is already there
        push(points, target, -target['now'])
    if skin:
        joints, rows = weights_of(path, skin, name)
        check(path, skin, name, joints, points, rows)
    else:
        joints, rows = [(moving_parent(path), None)], [[(0, 1.0)]] * len(points)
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
    turn_normals(points, counts, indices, shapes)
    materials, faces = materials_of(fn, path)
    result = {'name': name, 'points': points, 'counts': counts, 'indices': indices,
              'normals': per_vertex(normals, indices, len(points)), 'uvs': (uvs, 'faceVarying') if uvs else None,
              'joints': [j for j, _ in joints], 'size': size,
              'influences': [j for row in filled for j, _ in row], 'weights': [w for row in filled for _, w in row],
              'dual': bool(skin) and cmds.getAttr(skin + '.skinningMethod') == DUAL_QUATERNION,
              'materials': materials, 'faces': faces, 'shapes': shapes}
    if not skin:
        result['carrier'] = joints[0][0]
    return result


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


# blend shapes --------------------------------------------------------------------------
FULL = 6000                     # the item of a target at a weight of one, 5000 is zero: what is between is an in-between


def blend_shapes(fn, node, skin, path, name):
    """([{name, source, keys, now, points, offsets}], False when all that the node does now stays in the mesh)

    source is the (node, attribute) that drives the weight. A target with in-betweens becomes one shape for each, and
    keys are the (weight of the target, weight of the shape) they go through. now is the weight at this moment. offsets
    are in world space, like the mesh, one for each of points."""
    order = cmds.listHistory(path.fullPathName(), pdo=True) or []
    alias = cmds.aliasAttr(node, q=True) or []
    alias = {int(re.search(r'\d+', plug).group()): target for target, plug in zip(alias[::2], alias[1::2])}
    envelope, problems, result = cmds.getAttr(node + '.envelope'), [], []
    shapes = [cmds.ls(g, l=True)[0] for g in cmds.blendShape(node, q=True, g=True) or []]
    geometry = (cmds.blendShape(node, q=True, gi=True) or [0])[shapes.index(path.fullPathName())]
    if skin in order and order.index(node) < order.index(skin):
        problems.append('it works after the skin')
    if cmds.listConnections(node + '.envelope', s=True, d=False):
        problems.append('its envelope has an input')
    if problems:
        return [], False
    turn = path.inclusiveMatrix()
    for index in cmds.getAttr(node + '.weight', mi=True) or []:
        plug, target = '{}.weight[{}]'.format(node, index), alias.get(index, 'Target{}'.format(index))
        group = '{}.inputTarget[{}].inputTargetGroup[{}]'.format(node, geometry, index)
        source, now = driver_of(plug), cmds.getAttr(plug)
        if not source:                                  # nobody moves it
            if now:
                problems.append('{} has no input'.format(target))
            continue
        if cmds.getAttr(group + '.postDeformersMode'):
            problems.append('{} works after the skin'.format(target))
            continue
        items = sorted(cmds.getAttr(group + '.inputTargetItem', mi=True) or [])
        painted = [{i: cmds.getAttr('{}[{}]'.format(p, i)) for i in cmds.getAttr(p, mi=True) or []}
                   for p in ('{}.inputTarget[{}].baseWeights'.format(node, geometry), group + '.targetWeights')]
        at = [(item - 5000) / 1000.0 for item in items]
        for item, here in zip(items, at):
            moves = {}
            for i, delta in offsets_of('{}.inputTargetItem[{}]'.format(group, item), fn.numVertices):
                moved = om.MVector(delta[0], delta[1], delta[2]) * turn * (
                    envelope * painted[0].get(i, 1.0) * painted[1].get(i, 1.0))
                if moved.length() > 1e-6:
                    moves[i] = tuple(moved)
            if not moves:
                continue
            keys = None
            if items != [FULL]:
                keys = [(a, 1.0 if a == here else 0.0) for a in sorted(set(at + [0.0]))]
            at_number = re.sub(r'\W', '_', '{:g}'.format(here * 100.0))
            result.append({'name': target if item == FULL else '{}_{}'.format(target, at_number), 'source': source, 'keys': keys,
                           'now': through(keys, now) if keys else now, 'points': list(moves), 'offsets': list(moves.values())})
    if problems:
        cmds.warning('{}: some of {} is not exported, what it does stays as it is now: {}'.format(name, node, ', '.join(problems)))
    return result, True


def through(keys, value):
    """Straight from key to key, and on in the same direction outside of them"""
    for (a, low), (b, high) in zip(keys, keys[1:]):
        if value <= b:
            break
    return low + (high - low) * (value - a) / (b - a)


def offsets_of(item, count):
    """(point, offset) of every point a target moves, in the space of the mesh."""
    values, points = cmds.getAttr(item + '.inputPointsTarget') or [], []
    for part in cmds.getAttr(item + '.inputComponentsTarget') or []:
        ends = [int(v) for v in re.findall(r'\d+', part.rpartition('[')[2])]
        points += range(ends[0], ends[-1] + 1) if ends else range(count)
    return zip(points, values)


def turn_normals(points, counts, indices, shapes):
    """How much each shape turns the normals of its points: `turns`. It may reach points that the shape does not move."""
    if not shapes:
        return
    data = om.MFnMeshData().create()
    mesh = om.MFnMesh()
    mesh.create([om.MPoint(*p) for p in points], counts, indices, parent=data)
    before = [om.MVector(n) for n in mesh.getVertexNormals(False)]
    for target in shapes:
        moved, offsets = list(points), dict(zip(target['points'], target['offsets']))
        push(moved, target, 1.0)
        mesh.setPoints([om.MPoint(*p) for p in moved])
        mesh.updateSurface()
        turns = [om.MVector(n) - b for n, b in zip(mesh.getVertexNormals(False), before)]
        target['points'] = [i for i, turn in enumerate(turns) if i in offsets or turn.length() > 1e-4]
        target['offsets'] = [offsets.get(i, (0.0, 0.0, 0.0)) for i in target['points']]
        target['turns'] = [tuple(turns[i]) for i in target['points']]


# materials -----------------------------------------------------------------------------
# what each kind of material calls the same thing
COLOR = ('baseColor', 'diffuseColor', 'color', 'outColor')
STRENGTH = ('base', 'baseWeight', 'diffuse')
METAL = ('metalness', 'baseMetalness', 'metallic')
ROUGH = ('specularRoughness', 'roughness')
OPAQUE = ('opacity', 'geometryOpacity')


def materials_of(fn, path):
    """([{name, color, opacity, metallic, roughness, texture}], index of the one of every face)"""
    groups, faces = fn.getConnectedShaders(path.instanceNumber())
    made, place = [], {}
    for number, group in enumerate(groups):
        material = (cmds.listConnections(om.MFnDependencyNode(group).name() + '.surfaceShader', s=True, d=False) or [None])[0]
        if material:
            place[number] = len(made)
            made.append(read_material(material))
    if not made:
        return [], None
    if any(i not in place for i in faces):              # faces without a material
        made.append({'name': 'No_Material', 'color': (0.5, 0.5, 0.5), 'opacity': 1.0, 'metallic': 0.0, 'roughness': 0.5, 'texture': ''})
    return made, [place.get(i, len(made) - 1) for i in faces]


def read_material(material):
    """The color, as a number or as the image plugged into it, and the few other things every application has"""
    def first(names, default):
        plug = next(('{}.{}'.format(material, n) for n in names if cmds.attributeQuery(n, n=material, ex=True)), None)
        value = cmds.getAttr(plug) if plug else default
        return plug, value[0] if isinstance(value, list) else value

    plug, color = first(COLOR, (0.5, 0.5, 0.5))
    strength = first(STRENGTH, 1.0)[1]
    opacity = first(OPAQUE, None)[1]
    if opacity is None:
        clear = first(('transparency',), (0.0, 0.0, 0.0))[1]
        opacity = 1.0 - sum(clear) / 3.0
    elif isinstance(opacity, (list, tuple)):
        opacity = sum(opacity) / 3.0
    behind = cmds.listConnections(plug, s=True, d=False) if plug else None
    images = sorted(set(cmds.ls(cmds.listHistory(behind) or [], type='file'))) if behind else []
    texture = ''
    if len(images) == 1:                                # with more of them, which one is the color is a guess
        tiled = cmds.getAttr(images[0] + '.uvTilingMode')
        texture = cmds.getAttr(images[0] + ('.computedFileTextureNamePattern' if tiled else '.fileTextureName')) or ''
        color, strength = (1.0, 1.0, 1.0), 1.0
    return {'name': short(material).replace(':', '_'), 'color': tuple(c * strength for c in color), 'opacity': opacity,
            'metallic': first(METAL, 0.0)[1], 'roughness': first(ROUGH, 0.5)[1], 'texture': texture}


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
