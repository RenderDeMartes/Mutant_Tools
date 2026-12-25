"""Does the skin crack or fold, and does what lies under it come through?

Faults that the number of moved points does not show and that anybody sees at once. This poses the rig, looks at the mesh
from all sides, reports what can be seen and was not there at rest, and puts everything back.

    from Mutant_Tools.Dev.MayaMCP import skin_check, eye_pivot
    poses = skin_check.ways('L_Eye_Ctrl')                           every free channel of a control, both ways
    poses['blink'] = {'L_Eye_Ctrl.Blink': 1}                        and your own
    eye = eye_pivot.find('head_geo', near='L_Eye_Ctrl')
    skin_check.check('head_geo', poses, inside=eye['points'])       inside: meshes, or points if it is a piece of one

{} is perfect. Else {pose: dict} with

    cracks    faces that show their back: a strip that turned over, or a gap to look into
    folds     edges where the skin lies back on itself
    through   points and faces of the skin that are now inside what lies under it, at places that can be seen
    deep      how deep the worst of them is
    where     all of them, to select

What hides itself is left out: the pit of a bent elbow, the back wall of an eye socket. What shows through an open mouth
counts. On open cloth a big bend can show the inside from a new side, look before you repair such a crack.
Start from the rest pose. About a second for each pose on a mesh of a few thousand points.
Runs inside Maya and needs numpy.
"""
import maya.api.OpenMaya as om
import maya.cmds as mc
import numpy as np

try:
    from .ctrl_sheet import _camera, _raster
    from .rig_sweep import is_free, posed
except ImportError:         # loaded as a plain module
    from ctrl_sheet import _camera, _raster
    from rig_sweep import is_free, posed

SHARP = 130.        # degrees between two faces that lie back on each other. A knee with two loops stays under it
VIEWS = 26          # cameras all around, four times as many for the rest pose
PIXELS = 4          # a face shows when one camera sees this much of it


def ways(ctrls, move=None, turn=15., grow=1.25):
    """{name: {plug: value}}: each free channel of the controls both ways, then bigger and smaller.
    move: a quarter of the size of the control when None"""
    out = {}
    for c in [ctrls] if isinstance(ctrls, str) else ctrls:
        step = move
        if step is None:
            box = np.array(mc.exactWorldBoundingBox(mc.listRelatives(c, s=True, f=True) or c)).reshape(2, 3)
            step = round(float((box[1] - box[0]).max()) / 4, 3) or 1.
        for kind, by in (('t', step), ('r', turn)):
            for plug in ('{}.{}{}'.format(c, kind, x) for x in 'xyz'):
                if is_free(plug):
                    for v in (by, -by):
                        out['{} {:+g}'.format(plug, v)] = {plug: mc.getAttr(plug) + v}
        plugs = [c + '.s' + x for x in 'xyz' if is_free(c + '.s' + x)]
        for v in (grow, 1 / grow) if plugs else ():
            out['{}.s x{:g}'.format(c, round(v, 3))] = {p: mc.getAttr(p) * v for p in plugs}
    return out


# ------------------------------------------------------------------------------------------------- faces

def _length(v):
    return np.linalg.norm(v, axis=-1)


class Faces(object):
    """faces of any number of sides"""
    def __init__(self, faces):
        self.lists = faces
        self.count = np.array([len(f) for f in faces])
        self.start = np.r_[0, np.cumsum(self.count)[:-1]].astype(int)
        self.corner = np.concatenate(faces).astype(int)
        after = np.arange(len(self.corner)) + 1
        after[self.start + self.count - 1] = self.start
        self.after = self.corner[after]
        self.tris = np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])
        self.owner = np.repeat(np.arange(len(faces)), self.count - 2)
        sides = {}
        for i, f in enumerate(faces):
            for a, b in zip(f, f[1:] + f[:1]):
                sides.setdefault((min(a, b), max(a, b)), []).append(i)
        shared = [(e, f) for e, f in sides.items() if len(f) == 2]
        self.edges = np.array([e for e, _ in shared]).reshape(-1, 2)
        self.beside = np.array([f for _, f in shared]).reshape(-1, 2)

    def mean(self, points):
        return np.add.reduceat(points[self.corner], self.start, axis=0) / self.count[:, None]

    def areas(self, points):
        """normals as long as the faces are big"""
        first = np.repeat(points[self.corner[self.start]], self.count, axis=0)
        return np.add.reduceat(np.cross(points[self.corner] - first, points[self.after] - first), self.start, axis=0) / 2

    def bends(self, areas):
        """degrees between the two faces of every edge"""
        a, b = areas[self.beside[:, 0]], areas[self.beside[:, 1]]
        return np.degrees(np.arccos(np.clip((a * b).sum(1) / np.maximum(_length(a) * _length(b), 1e-12), -1, 1)))


class Mesh(object):
    def __init__(self, name):
        self.name = name
        self.path = om.MSelectionList().add(name).getDagPath(0).extendToShape()
        counts, ids = om.MFnMesh(self.path).getVertices()
        self.faces = Faces([f.tolist() for f in np.split(np.array(ids), np.cumsum(np.array(counts))[:-1])])

    def points(self):
        return np.array(om.MFnMesh(self.path).getPoints(om.MSpace.kWorld))[:, :3]


class Inner(object):
    """what lies under the skin: a mesh, or the points of a piece of one"""
    def __init__(self, mesh, ids=None):
        many = mesh.faces.corner.max() + 1
        self.mesh, self.ids = mesh, np.arange(many) if ids is None else np.sort(ids)
        new = np.full(many, -1)
        new[self.ids] = np.arange(len(self.ids))
        self.faces = Faces([new[f].tolist() for f in mesh.faces.lists if (new[f] >= 0).all()])

    def depth(self, points, samples):
        """how deep each sample is in it, 0 outside, and the place on its surface above the sample. points: of the mesh"""
        points, deep, above = points[self.ids], np.zeros(len(samples)), np.array(samples)
        near = np.nonzero(((samples > points.min(0)) & (samples < points.max(0))).all(1))[0]
        if not len(near):
            return deep, above
        normal = self.faces.areas(points)
        if ((self.faces.mean(points) - points.mean(0)) * normal).sum() < 0:         # inside out
            normal = -normal
        normal = normal / np.maximum(_length(normal), 1e-12)[:, None]
        holder = om.MFnMeshData().create()
        om.MFnMesh().create([om.MPoint(*p) for p in points], self.faces.count.tolist(), self.faces.corner.tolist(),
                            parent=holder)
        finder = om.MMeshIntersector()
        finder.create(holder)
        for i in near:
            hit = finder.getClosestPoint(om.MPoint(*samples[i]))
            way = np.array(hit.point)[:3] - samples[i]
            under = way @ normal[hit.face]
            if under > .5 * _length(way):                       # else it lies beside an open border
                deep[i], above[i] = under, samples[i] + way
        return deep, above


def _inner(inside, known):
    """[Inner] of mesh names and components"""
    parts = {}
    for x in [inside] if isinstance(inside, str) else inside or []:
        parts.setdefault(x.split('.')[0], []).append(x)
    out = []
    for name, items in parts.items():
        known[name] = known.get(name) or Mesh(name)
        ids = None
        if all('.' in x for x in items):
            points = mc.ls(mc.polyListComponentConversion(items, tv=True), fl=True)
            ids = [int(p.split('[')[1][:-1]) for p in points]
        out.append(Inner(known[name], ids))
    return out


# ------------------------------------------------------------------------------------------------- looking at it

class Look(object):
    """the meshes from all sides: which faces show their back, and which places nothing hides"""
    def __init__(self, points, tris, owner, centre, radius, front, size, views=VIEWS):
        i = np.arange(views) + .5
        high, turn = 1 - 2 * i / views, np.pi * (1 + 5 ** .5) * i
        flat = np.sqrt(1 - high ** 2)
        away = np.c_[np.cos(turn) * flat, high, np.sin(turn) * flat]
        self.centre, self.radius = centre, radius
        self.size, self.zoom, self.views = size, size / 2. / radius, []
        self.back = np.zeros(owner.max() + 1, int)
        for cam in (np.stack(_camera(d)) for d in away[away @ front > -.35]):
            xy, depth = self._place(points, cam)
            pixel, tri, second, third = _raster(xy, depth, tris, size)
            a, b, c = (xy[tris[tri, k]] for k in range(3))
            turned = (b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0] > 0      # y runs down in a picture
            self.back = np.maximum(self.back, np.bincount(owner[tri[turned]], minlength=len(self.back)))
            wall = np.full(size * size, np.inf)
            wall[pixel] = depth[tris[tri, 0]] * (1 - second - third) + depth[tris[tri, 1]] * second + \
                depth[tris[tri, 2]] * third
            self.views.append((cam, wall))

    def _place(self, points, cam):
        local = (points - self.centre) @ cam.T
        return np.c_[local[:, 0], -local[:, 1]] * self.zoom + self.size / 2., -local[:, 2]

    def open(self, points, out):
        """True for places that one camera sees. They are looked for a pixel outside, in the direction `out`"""
        seen = np.zeros(len(points), bool)
        points = points + out / np.maximum(_length(out), 1e-12)[:, None] * 1.5 / self.zoom
        for cam, wall in self.views:
            xy, depth = self._place(points, cam)
            spot = np.floor(xy).astype(int)
            on = ((spot >= 0) & (spot < self.size)).all(1)
            seen[on] |= depth[on] < wall[spot[on, 1] * self.size + spot[on, 0]]
        return seen


# ------------------------------------------------------------------------------------------------- the check

def _names(mesh, kind, ids):
    """components, runs as ranges"""
    ids = np.unique(np.asarray(ids, int))
    runs = np.split(ids, np.nonzero(np.diff(ids) > 1)[0] + 1) if len(ids) else []
    return ['{}.{}[{}:{}]'.format(mesh, kind, r[0], r[-1]) if len(r) > 1 else '{}.{}[{}]'.format(mesh, kind, r[0])
            for r in runs]


def _ball(points):
    """middle and radius of a ball around these points"""
    low, high = points.min(0), points.max(0)
    return (low + high) / 2, max(_length(high - low) / 2 * 1.1, 1e-3)


def _as_one(rest, now):
    """True when everything moved, turned or grew as one piece: nothing new to see then"""
    rest = np.c_[rest, np.ones(len(rest))]
    return _length(rest @ np.linalg.lstsq(rest, now, rcond=None)[0] - now).max() < 1e-4 * np.ptp(now, axis=0).max()


def check(mesh, poses, inside=None, tol=None, size=260):
    """{pose: dict(cracks, folds, through, deep, where)} of the poses that show a fault, see the top of the file

    poses: {name: {plug: value}} or a list of {plug: value}. inside: what must stay under `mesh`. tol: how deep the skin
    may sink into it, a tenth of the width of its faces when None. size: pixels of the pictures it looks at, more finds
    smaller faults on a big region."""
    if not isinstance(poses, dict):
        poses = {str(i): p for i, p in enumerate(poses)}
    skin = Mesh(mesh)
    known = {mesh: skin}
    inner = _inner(inside, known)
    many, faces = skin.faces.corner.max() + 1, skin.faces
    use = np.ones(many + len(faces.lists), bool)                # points, then the middles of the faces
    tris, owner, base = [faces.tris], [faces.owner], [0, many]
    for part in inner:
        if part.mesh is skin:
            use[part.ids] = False
            use[many:][np.isin(faces.corner[faces.start], part.ids)] = False
        else:                                                   # part of the picture too
            tris.append(part.faces.tris + base[-1])
            owner.append(part.faces.owner + owner[-1].max() + 1)
            base.append(base[-1] + len(part.ids))
    tris, owner = np.concatenate(tris), np.concatenate(owner)

    def state():
        points = {name: m.points() for name, m in known.items()}
        return points, np.r_[points[mesh], faces.mean(points[mesh])], \
            np.concatenate([points[mesh]] + [points[p.mesh.name][p.ids] for p in inner if p.mesh is not skin])

    points, samples, rest = state()
    was = [part.depth(points[part.mesh.name], samples)[0] > 0 for part in inner]
    limits = [tol if tol is not None else
              .1 * np.sqrt(np.median(_length(part.faces.areas(points[part.mesh.name][part.ids])))) for part in inner]
    areas = faces.areas(points[mesh])
    flat = faces.bends(areas) < SHARP - 50
    out, before = {}, None
    for name, pose in poses.items():
        with posed(pose):
            points, samples, now = state()
        moved = _length(now - rest) > 1e-4
        if not moved.any() or moved.all() and _as_one(rest, now):
            continue
        touched = moved[:many][faces.corner[faces.start]]
        front = areas[touched].sum(0) / max(_length(areas[touched]).sum(), 1e-9)      # short when it goes all around
        centre, radius = _ball(now[moved])
        look = Look(now, tris, owner, centre, radius, front, size)

        # the back of a face that did not show it at rest, nor did the faces next to it
        centre, radius = _ball(rest[moved])
        if before is None or _length(centre - before.centre) + radius > before.radius or radius < .5 * before.radius:
            before = Look(rest, tris, owner, centre, radius * 1.3, front * 0, size, 4 * VIEWS)
            known_back = before.back > 0
            for a, b in ((0, 1), (1, 0)):
                known_back[faces.beside[before.back[faces.beside[:, a]] > 0, b]] = True
        cracks = np.nonzero((look.back >= PIXELS) & ~known_back)[0]
        cracks = cracks[cracks < len(faces.lists)]

        new = faces.areas(now[:many])
        big = .02 * np.median(_length(areas)[touched]) if touched.any() else 0
        folds = np.nonzero(flat & (faces.bends(new) > SHARP) & (_length(new)[faces.beside] > big).all(1))[0]
        if len(folds):
            middle = now[faces.edges[folds]].mean(1)
            folds = folds[look.open(middle, middle - samples[many:][faces.beside[folds]].mean(1))]

        through, deep = np.zeros(len(samples), bool), 0.
        for part, already, limit in zip(inner, was, limits):
            d, above = part.depth(points[part.mesh.name], samples)
            hit = np.nonzero(use & ~already & (d > limit))[0]
            hit = hit[look.open(above[hit], above[hit] - samples[hit])]
            through[hit] = True
            deep = max(deep, float(d[hit].max())) if len(hit) else deep
        through = np.nonzero(through)[0]
        if len(cracks) or len(folds) or len(through):
            out[name] = dict(cracks=len(cracks), folds=len(folds), through=len(through), deep=round(deep, 4),
                             where=_names(mesh, 'f', np.r_[cracks, faces.beside[folds].ravel(),
                                                           through[through >= many] - many]) +
                             _names(mesh, 'vtx', through[through < many]))
    return out
