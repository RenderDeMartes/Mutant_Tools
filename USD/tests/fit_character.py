"""Fit the guides of a game template to the character Mutant Tools ships (Utils/Wrap/BaseMesh), ready to build.

The eyelids and the mouth are built from edges of a head, so a face needs a character in the scene. The positions of the
guides on this one and the edges of its eyes and lips come from Mutant Tools. Guides it has no position for (cheeks,
brows, push joints) are carried along with the ones around them.

After the build skin() binds it to the game skeleton, with the weights Mutant Tools has for it. Those were painted for an
older face: what a joint of that one had goes to the joints that do its work now, the closest ones most.
"""
import json
import os
import re

MESH = 'Body_Geo'
MOST = 8                        # joints that move one point: what game engines read by default
# who does the work of a joint of the older face; {} is the side
NOW = (
    (r'Jaw_Skl', ('Mouth_Jaw_Skl',)), (r'Lips_Up', ('*_Mouth_Up_Lip*_Skl',)), (r'Lips_Dw', ('*_Mouth_Dw_Lip*_Skl',)),
    (r'._Eyelids_(Up|Dw)(Start|End)_Skl', ('{}_Orbicularis_*_Skl',)),                   # the corners of the eye
    (r'._Eyelids_Up', ('{}_Eyelids_Up_*_Skl',)), (r'._Eyelids_Dw', ('{}_Eyelids_Dw_*_Skl',)),
    (r'._Cheecks_Bone', ('{}_CheekBone_*_Skl',)), (r'._Cheecks', ('{}_CheekBone_*_Skl', '{}_Cheek_A_Skl')),
    (r'._NoseNostril', ('{}_Nostril_*_Skl',)), (r'Nose_Top', ('Mid_BrowNose_*_Skl',)),
    (r'Nose_Origin', ('Nose_Base_Skl',)), (r'Nose_Tip', ('Nose_Main_Skl',)),
    (r'Teeth_Upr', ('UpperTeeth_Skl',)), (r'Teeth_Lwr', ('LowerTeeth_Skl',)), (r'Tongue', ('Tongue_*_Skl',)))
# joints the older face had none for: (joints, whose points they share, how much, how far in cm)
NEW = (('{}_Orbicularis_*_Skl', r'Head_Skl|._Brow|._Cheek|Nose_Base', 0.6, 1.6),
       ('Mid_Brow_A_Skl', r'Head_Skl|._Brow', 0.8, 2.0))
# the same place under another name in the older face blocks, which is how the positions were saved
KNOWN_AS = {
    'Eyelids_Guide': 'Eye_Pivot', 'VisAttrs_Guide': 'Vis_Guide',
    'Mouth_Jaw_Guide_Guide': 'Jaw_Guide', 'Mouth_LipUp_Guide_Guide': 'JawUpperLip_Guide',
    'Mouth_LipDown_Guide_Guide': 'JawLowerLip_Guide', 'L_Mouth_Orient_Guide_Guide': 'L_Lips_Orient_Guide_Guide',
    'Mouth_SlideCenter_Guide_Guide': 'Lips_SlideCenter_Guide_Guide',
    'Nose_Base_Guide': 'Nose_Origin_Guide', 'Nose_Bridge_Guide': 'Nose_Bridge_Guide', 'Nose_Main_Guide': 'Nose_Tip_Guide',
    'L_Nostril_A_Guide': 'L_NoseNostrilEnd_Guide', 'UpperTeeth_Guide': 'Teeth_Upr_Guide',
    'LowerTeeth_Guide': 'Teeth_Lwr_Guide', 'Tongue_A_Guide': 'Tongue_01_Guide', 'Tongue_B_Guide': 'Tongue_02_Guide',
    'Tongue_C_Guide': 'Tongue_03_Guide', 'Tongue_D_Guide': 'Tongue_05_Guide'}


def solve(rows, right):
    """Gauss with pivoting; right has several columns."""
    n = len(rows)
    rows = [list(a) + list(b) for a, b in zip(rows, right)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(rows[r][i]))
        rows[i], rows[pivot] = rows[pivot], rows[i]
        for r in range(n):
            if r != i and rows[r][i]:
                k = rows[r][i] / rows[i][i]
                rows[r] = [a - k * b for a, b in zip(rows[r], rows[i])]
    return [[v / rows[i][i] for v in rows[i][n:]] for i in range(n)]


def warp(pairs):
    """A function that takes every first point of the pairs to its second one, and what is between them smoothly."""
    points = [p for p, _ in pairs]

    def basis(p):
        return [sum((a - b) ** 2 for a, b in zip(p, q)) ** 0.5 for q in points] + [1.0] + list(p)
    size = len(points) + 4
    rows = [basis(p) for p in points]
    rows += [[basis(p)[k] for p in points] + [0.0] * 4 for k in range(len(points), size)]
    weights = solve(rows, [list(q) for _, q in pairs] + [[0.0] * 3] * 4)
    return lambda p: [sum(b * w[k] for b, w in zip(basis(p), weights)) for k in range(3)]


def mirrored(p):
    return [-p[0], p[1], p[2]]


def bent(start, middle, end, way, amount=0.03):
    """Where the knee or the elbow goes: out of the straight line by this much of the limb, to the front or the back.

    The middle of the mesh is nearly on that line, and IK needs to know which way to bend."""
    along = [b - a for a, b in zip(start, end)]
    size = sum(v * v for v in along) ** 0.5
    along = [v / size for v in along]
    t = sum((b - a) * v for a, b, v in zip(start, middle, along))
    side = [-way * along[2] * v for v in along]
    side[2] += way
    out = amount * size / sum(v * v for v in side) ** 0.5
    return [a + v * t + s * out for a, v, s in zip(start, along, side)]


def fit():
    """Bring the character and move every guide of the scene to it. Returns the mesh."""
    from maya import cmds
    import maya.api.OpenMaya as om
    from Mutant_Tools.Utils.Wrap import wrap_utils
    cmds.loadPlugin('AbcImport', quiet=True)
    wrap = wrap_utils.Wrap3D()
    before = set(cmds.ls(type='transform'))
    wrap.import_wrap_body()
    mesh, = [n for n in cmds.ls(type='transform') if n not in before and cmds.listRelatives(n, s=True, type='mesh')]
    mesh = cmds.rename(mesh, MESH)
    skeletor = wrap_utils.cSkeletor

    def at(node):
        return cmds.xform(node, q=True, ws=True, t=True)

    # where Mutant Tools says each guide goes
    goal, probe = {}, cmds.spaceLocator()[0]
    for guide in {*skeletor.data, *KNOWN_AS}:
        known = KNOWN_AS.get(guide, guide)
        if cmds.objExists(guide) and known in skeletor.data:
            skeletor.data[probe] = skeletor.data[known]
            skeletor.place_one(mesh, probe)
            goal[guide] = at(probe)
    skeletor.data.pop(probe)
    cmds.delete(probe)
    pairs = {}
    for guide, place in goal.items():
        for start, end in ((at(guide), place), (mirrored(at(guide)), mirrored(place))):
            pairs[tuple(round(v, 2) for v in start)] = (start, end)
    move = warp(list(pairs.values()))

    # the rest follows: guides, locators of the push joints, and the points of the guides that are surfaces
    shape = om.MFnMesh(om.MSelectionList().add(mesh).getDagPath(0))
    others = [n for n in cmds.ls('*_Guide', '*_loc', type='transform') if n not in goal]
    points = {}
    for guide in others + list(goal):
        for surface in cmds.listRelatives(guide, s=True, f=True, type='nurbsSurface') or []:
            for cv in cmds.ls(surface + '.cv[*][*]', fl=True):
                p = om.MPoint(*move(cmds.pointPosition(cv, w=True)))
                points[cv] = list(shape.getClosestPoint(p, om.MSpace.kWorld)[0])[:3]
    goal.update({guide: move(at(guide)) for guide in others})
    for guide in sorted(goal, key=lambda g: cmds.ls(g, l=True)[0].count('|')):         # parents first
        cmds.xform(guide, ws=True, t=goal[guide])
    wrap.node_array = {g: None for g in goal if g in skeletor.data}
    wrap.create_ref_planes = lambda *_: None            # a drawing for the artist, made with a window
    wrap.fix_all_body_orientations()
    # that leaves knees and elbows half a centimetre out of the line, the knees to the side
    for limb, way, up, target in ((('L_Hip', 'L_Knee', 'L_Ankle'), 1.0, (0, -1, 0), 'Front'),
                                  (('L_Shoulder', 'L_Elbow', 'L_Wrist'), -1.0, (0, 0, -1), 'Up')):
        start, middle, end = limb = [joint + '_Guide' for joint in limb]
        place, rest = bent(at(start), at(middle), at(end), way), cmds.xform(end, q=True, ws=True, m=True)
        cmds.xform(middle, ws=True, t=place)
        cmds.xform(end, ws=True, m=rest)
        wrap.fix_guides_orientation(limb, (1, 0, 0), up, target, True)
    for cv, place in points.items():
        cmds.xform(cv, ws=True, t=place)

    # the edges of the eyes and the lips
    wrap.assign_eyelids_edges(mesh)
    mouths = [c for c in cmds.ls(type='network') if cmds.attributeQuery('SetUpperEdge', n=c, ex=True) and 'Eyelids' not in c]
    if mouths:
        older = cmds.createNode('network', n='Lips_Config')
        for attr in ('SetUpperEdge', 'SetLowerEdge'):
            cmds.addAttr(older, ln=attr, dt='string')
        wrap.assign_lips_edges(mesh)
        for mouth in mouths:
            for attr in ('SetUpperEdge', 'SetLowerEdge'):
                cmds.setAttr('{}.{}'.format(mouth, attr), cmds.getAttr('{}.{}'.format(older, attr)), type='string')
        cmds.delete(older)
    cmds.select(cl=True)
    return mesh


def closeness(point, joints, places):
    """A share for each joint that adds up to one."""
    shares = [1.0 / (sum((a - b) ** 2 for a, b in zip(point, places[j])) + 0.01) ** 2 for j in joints]
    return [(j, share / sum(shares)) for j, share in zip(joints, shares)]


def skin(mesh=MESH):
    """Bind the character to the game skeleton. Returns its skinCluster, or None if this is another mesh."""
    from maya import cmds
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma
    from Mutant_Tools.Utils.Wrap import wrap_utils
    folder = os.path.join(os.path.dirname(wrap_utils.__file__), 'BaseMesh', 'WrapBaseMesh', 'GameSkin')
    with open(os.path.join(folder, 'WrapBaseMeshShape.json')) as handle:
        painted, = json.load(handle).values()
    path = om.MSelectionList().add(mesh).getDagPath(0)
    shape = om.MFnMesh(path)
    if shape.numVertices != painted['count']:
        return None
    points = [list(p)[:3] for p in shape.getPoints(om.MSpace.kWorld)]
    places = {j: cmds.xform(j, q=True, ws=True, t=True) for j in cmds.ls('*_Skl', type='joint')}
    heirs = {}
    for old in painted['influences']:
        if old not in places:
            names = next((names for pattern, names in NOW if re.match(pattern, old)), ())
            heirs[old] = [j for j in cmds.ls(*[n.format(old[0]) for n in names]) or () if j in places] or ['Head_Skl']
    weights, face = [], set()
    for index, point in enumerate(points):
        mine = {}
        for old, weight in painted['weights'][str(index)].items():
            for joint, share in closeness(point, heirs[old], places) if old in heirs else ((old, 1.0),):
                mine[joint] = mine.get(joint, 0.0) + weight * share
            if old in heirs and weight > 1e-4:
                face.add(index)
        weights.append(mine)
    for name, owners, most, far in NEW:
        for side in 'LR' if '{' in name else ' ':
            joints = [j for j in cmds.ls(name.format(side)) if j in places]
            for index, point in enumerate(points) if joints else ():
                near = min(sum((a - b) ** 2 for a, b in zip(point, places[j])) ** 0.5 for j in joints)
                if near < far:
                    part = 1.0 - near / far
                    part = part * part * (3.0 - 2.0 * part) * most
                    mine, given = weights[index], 0.0
                    for owner in [j for j in mine if re.match(owners, j)]:
                        given += mine[owner] * part
                        mine[owner] *= 1.0 - part
                    for joint, share in closeness(point, joints, places):
                        mine[joint] = mine.get(joint, 0.0) + given * share
                    face.add(index)
    around = om.MItMeshVertex(path)
    friends = {}
    for index in face:
        around.setIndex(index)
        friends[index] = list(around.getConnectedVertices())
    for _ in range(3):                                  # soften where one joint takes over from the next
        soft = {}
        for index in face:
            mine = {j: w * 0.5 for j, w in weights[index].items()}
            for friend in friends[index]:
                for joint, weight in weights[friend].items():
                    mine[joint] = mine.get(joint, 0.0) + weight * 0.5 / len(friends[index])
            soft[index] = mine
        for index, mine in soft.items():
            weights[index] = mine
    joints = sorted(places)
    column, flat = {j: i for i, j in enumerate(joints)}, om.MDoubleArray(len(points) * len(joints), 0.0)
    for index, mine in enumerate(weights):
        kept = sorted(mine.items(), key=lambda item: -item[1])[:MOST]
        total = sum(weight for _, weight in kept)
        for joint, weight in kept:
            flat[index * len(joints) + column[joint]] = weight / total
    cluster = cmds.skinCluster(joints, mesh, tsb=True, mi=MOST, omi=False, nw=1, n=mesh + '_Skin')[0]
    deformer = oma.MFnSkinCluster(om.MSelectionList().add(cluster).getDependNode(0))
    everything = om.MFnSingleIndexedComponent().create(om.MFn.kMeshVertComponent)
    om.MFnSingleIndexedComponent(everything).setCompleteData(len(points))
    influences = [p.partialPathName() for p in deformer.influenceObjects()]
    deformer.setWeights(path, everything, om.MIntArray([influences.index(j) for j in joints]), flat, False)
    return cluster
