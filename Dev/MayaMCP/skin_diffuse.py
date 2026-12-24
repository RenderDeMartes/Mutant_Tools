"""Skin weights from smooth fields over the mesh instead of joint distance.

Closest-joint skinning breaks on fat, layered or closed shapes: belly points
land on the clavicle, the upper lip follows the jaw, one side of a curled tail
grabs the other. Here every weight comes from the surface itself:

  * Surface      points + faces, shells, cotangent Laplacian
  * spread()     seeds with known weights, the rest is filled in smoothly
                 (harmonic: never negative, always sums to 1)
  * field()      0..1 value that flows from one end of a part to the other,
                 also right on bent or curled shapes
  * chain_weights()  clean falloff along a chain of joints, from a field or
                 from planes at the joints
  * ring_weights()   falloff around a ring of chains (skirt panels)
  * blend()      multiply group weights by the weights inside each group
  * apply()      write the result to a new skinCluster in one call

Needs numpy only (Maya has it); scipy is used when it is there, for speed.
Nothing here imports Maya until read_mesh() / apply(), so the same code runs on
exported points outside Maya.

    from Mutant_Tools.Dev.MayaMCP import skin_diffuse as sd
    s = sd.read_mesh('body')
    side = s.spread({'torso': torso_ids, 'arm': arm_ids})        # {name: weights}
    arm = sd.chain_weights(s.points, arm_joint_points, width=5)  # (points, joints)
"""
import math

import numpy as np

try:
    from scipy import sparse as _sp
    from scipy.sparse import linalg as _spl
except ImportError:
    _sp = _spl = None


# --------------------------------------------------------------------------
# Surface
# --------------------------------------------------------------------------
class Surface(object):
    def __init__(self, points, faces, crease=0.):
        """points: (n, 3) world positions, faces: lists of point ids (any size).
        crease: how strongly folds (valleys) hold weights back, 0 = not at all.
        8 or so keeps a nostril wing off the cheek and a lid off the brow."""
        self.crease = crease
        self.points = np.asarray(points, float)
        self.faces = [list(map(int, f)) for f in faces]
        self.n = len(self.points)
        tris = [(f[0], f[i], f[i + 1]) for f in self.faces for i in range(1, len(f) - 1)]
        self.tris = np.array(tris, int).reshape(-1, 3)
        edges = {tuple(sorted((f[i - 1], f[i]))) for f in self.faces for i in range(len(f))}
        self.edges = np.array(sorted(edges), int).reshape(-1, 2)
        self._shell = None
        self._lap = None

    # ---- connectivity
    @property
    def shell(self):
        """shell number of every point (union of connected faces)"""
        if self._shell is None:
            parent = list(range(self.n))

            def find(a):
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a
            for a, b in self.edges:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
            roots = np.array([find(i) for i in range(self.n)])
            order = {r: i for i, r in enumerate(sorted(set(roots.tolist())))}
            self._shell = np.array([order[r] for r in roots])
        return self._shell

    def shells(self):
        return [np.where(self.shell == i)[0] for i in range(self.shell.max() + 1)]

    def rings(self, seeds, steps):
        """points within `steps` edges of the seeds"""
        mask = np.zeros(self.n, bool)
        mask[np.asarray(list(seeds), int)] = True
        a, b = self.edges[:, 0], self.edges[:, 1]
        for _ in range(steps):
            grow = mask.copy()
            grow[b[mask[a]]] = True
            grow[a[mask[b]]] = True
            mask = grow
        return np.where(mask)[0]

    # ---- Laplacian
    def laplacian(self):
        """edge list with cotangent weights (rows, cols, weights), clamped so
        thin triangles cannot make them negative"""
        if self._lap is None:
            p, t = self.points, self.tris
            acc = {}
            for k in range(3):
                i, j, o = t[:, k], t[:, (k + 1) % 3], t[:, (k + 2) % 3]
                u, v = p[i] - p[o], p[j] - p[o]
                area = np.linalg.norm(np.cross(u, v), axis=1)
                cot = np.einsum('ij,ij->i', u, v) / np.maximum(area, 1e-9)
                for a, b, c in zip(np.minimum(i, j), np.maximum(i, j), .5 * cot):
                    acc[(a, b)] = acc.get((a, b), 0.) + c
            e = np.array(list(acc), int).reshape(-1, 2)
            w = np.array(list(acc.values()))
            mid = np.median(w[w > 0]) if (w > 0).any() else 1.
            w = np.clip(w, .05 * mid, 20. * mid)
            if self.crease:
                fold, bend = self.valleys(), self.bends()
                own = np.array([bend.get((a, b), 0.) for a, b in e]) < -20       # edges that run along the fold stay free
                w = np.where(own, w, w / (1 + self.crease * np.maximum(fold[e[:, 0]], fold[e[:, 1]])))
            self._lap = (e[:, 0], e[:, 1], w)
        return self._lap

    def bends(self):
        """{(a, b): degrees} for every edge between two faces, negative = valley"""
        centre = np.array([self.points[f].mean(0) for f in self.faces])
        normal = np.zeros((len(self.faces), 3))
        for i, f in enumerate(self.faces):
            q = self.points[f]
            for k in range(1, len(f) - 1):
                normal[i] += np.cross(q[k] - q[0], q[k + 1] - q[0])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
        sides = {}
        for i, f in enumerate(self.faces):
            for k in range(len(f)):
                sides.setdefault(tuple(sorted((f[k - 1], f[k]))), []).append(i)
        out = {}
        for edge, f in sides.items():
            if len(f) == 2:
                angle = math.degrees(math.acos(max(-1., min(1., float(normal[f[0]] @ normal[f[1]])))))
                out[edge] = angle if (centre[f[1]] - centre[f[0]]) @ normal[f[0]] < 0 else -angle
        return out

    def valleys(self, soft=15., full=60.):
        """0..1 per point: how sharp the deepest fold through it is"""
        out = np.zeros(self.n)
        for (a, b), angle in self.bends().items():
            v = min(1., max(0., (-angle - soft) / (full - soft)))
            out[a], out[b] = max(out[a], v), max(out[b], v)
        return out

    def areas(self):
        """share of the surface that belongs to each point"""
        p, t = self.points, self.tris
        a = np.linalg.norm(np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]), axis=1) / 6.
        out = np.zeros(self.n)
        for k in range(3):
            np.add.at(out, t[:, k], a)
        return out

    def features(self, ids, rows, base, reach):
        """Weight table with small features on top of a broad one: rows (k, joints)
        are fixed at ids, away from them everything eases back to base (n, joints)
        within about `reach` units. Lips, lids, brows and nose over jaw and head."""
        pull = self.areas() / float(reach) ** 2
        out = np.clip(self.solve(ids, rows, pull, base), 0, None)
        return out / np.maximum(out.sum(1, keepdims=True), 1e-9)

    def solve(self, fixed_ids, fixed_values, pull=None, goal=None, eps=1e-9):
        """Harmonic fill: values at fixed_ids are kept, everything else is the
        smoothest surface through them. pull (n,) and goal (n, k): optional
        soft wish per point, weighed against the smoothness."""
        fixed_ids = np.asarray(fixed_ids, int)
        fixed_values = np.asarray(fixed_values, float).reshape(len(fixed_ids), -1)
        k = fixed_values.shape[1] if len(fixed_ids) else np.asarray(goal).shape[1]
        a, b, w = self.laplacian()
        pull = np.zeros(self.n) if pull is None else np.asarray(pull, float)
        goal = np.zeros((self.n, k)) if goal is None else np.asarray(goal, float)
        diag = np.bincount(a, w, self.n) + np.bincount(b, w, self.n) + pull + eps
        x = np.zeros((self.n, k))
        x[fixed_ids] = fixed_values
        free = np.ones(self.n, bool)
        free[fixed_ids] = False
        idx = np.where(free)[0]
        if not len(idx):
            return x
        rhs = pull[:, None] * goal
        # move the fixed points to the right side
        for i, j in ((a, b), (b, a)):
            m = free[i] & ~free[j]
            np.add.at(rhs, i[m], w[m, None] * x[j[m]])
        pos = np.full(self.n, -1)
        pos[idx] = np.arange(len(idx))
        m = free[a] & free[b]
        ia, ib, iw = pos[a[m]], pos[b[m]], w[m]
        if _spl is not None:
            nn = len(idx)
            mat = _sp.coo_matrix((np.r_[-iw, -iw, diag[idx]], (np.r_[ia, ib, np.arange(nn)], np.r_[ib, ia, np.arange(nn)])),
                                 shape=(nn, nn)).tocsc()
            x[idx] = _spl.splu(mat).solve(rhs[idx])
        else:
            x[idx] = _cg(ia, ib, iw, diag[idx], rhs[idx])
        return x

    def spread(self, seeds, pull=None, goal=None):
        """seeds {name: point ids}: weight 1 for that name on its points and 0
        for the others, smooth everywhere else. Returns {name: (n,) weights}
        that sum to 1. Shells without any seed take the seeds of the closest
        seeded point."""
        names = list(seeds)
        ids, vals = [], []
        for c, name in enumerate(names):
            for i in np.asarray(list(seeds[name]), int):
                row = np.zeros(len(names))
                row[c] = 1.
                ids.append(i)
                vals.append(row)
        ids = np.array(ids, int)
        vals = np.array(vals)
        ids, first = np.unique(ids, return_index=True)
        vals = vals[first]
        seeded = set(self.shell[ids].tolist())
        extra_i, extra_v = [], []
        for s in range(self.shell.max() + 1):
            if s in seeded:
                continue
            pts = np.where(self.shell == s)[0]
            near = closest(self.points[pts], self.points[ids])[0]
            extra_i.append(pts)
            extra_v.append(vals[near])
        if extra_i:
            ids = np.r_[ids, np.concatenate(extra_i)]
            vals = np.r_[vals, np.concatenate(extra_v)]
        out = np.clip(self.solve(ids, vals, pull, goal), 0, None)
        out /= np.maximum(out.sum(1, keepdims=True), 1e-9)
        return {name: out[:, c] for c, name in enumerate(names)}

    def field(self, start, end):
        """0 at the start points, 1 at the end points, even flow in between.
        On a tube the value is nearly the same around every cross section,
        however much the tube bends."""
        start, end = np.asarray(list(start), int), np.asarray(list(end), int)
        return self.solve(np.r_[start, end], np.r_[np.zeros(len(start)), np.ones(len(end))])[:, 0]

    def smooth(self, weights, steps=5, amount=.5, keep=None):
        """plain neighbour smoothing of an (n, k) weight table; keep: point ids left as they are"""
        a, b, _ = self.laplacian()
        w = np.array(weights, float)
        w = w.reshape(self.n, -1)
        deg = np.maximum(np.bincount(a, minlength=self.n) + np.bincount(b, minlength=self.n), 1)[:, None]
        src = w.copy()
        for _ in range(steps):
            avg = np.zeros_like(w)
            np.add.at(avg, a, w[b])
            np.add.at(avg, b, w[a])
            w = w * (1 - amount) + avg / deg * amount
            if keep is not None:
                w[keep] = src[keep]
        return w


def _cg(ia, ib, w, diag, rhs, tol=1e-7, limit=4000):
    """conjugate gradient for the solver above when scipy is missing"""
    order = np.argsort(np.r_[ia, ib], kind='stable')
    rows, cols, vals = np.r_[ia, ib][order], np.r_[ib, ia][order], np.r_[w, w][order]
    start = np.searchsorted(rows, np.arange(len(diag)))
    empty = np.bincount(rows, minlength=len(diag)) == 0

    def times(v):
        s = np.add.reduceat(np.r_[vals[:, None] * v[cols], np.zeros((1, v.shape[1]))], start, axis=0)
        s[empty] = 0
        return diag[:, None] * v - s
    x = rhs / diag[:, None]
    r = rhs - times(x)
    z = r / diag[:, None]
    p = z.copy()
    rz = (r * z).sum(0)
    goal = tol * max(np.linalg.norm(rhs), 1e-12)
    for _ in range(limit):
        ap = times(p)
        al = rz / np.maximum((p * ap).sum(0), 1e-30)
        x += al * p
        r -= al * ap
        if np.linalg.norm(r) < goal:
            break
        z = r / diag[:, None]
        new = (r * z).sum(0)
        p = z + p * (new / np.maximum(rz, 1e-30))
        rz = new
    return x


# --------------------------------------------------------------------------
# Falloffs
# --------------------------------------------------------------------------
def step(x):
    """smooth 0..1 step, half way at 0, flat beyond +-1"""
    x = np.clip(np.asarray(x, float) * .5 + .5, 0, 1)
    return x * x * x * (x * (6 * x - 15) + 10)


def closest(points, targets, chunk=2000):
    """index of and distance to the closest target of every point"""
    points, targets = np.asarray(points, float), np.asarray(targets, float)
    idx, dist = np.zeros(len(points), int), np.zeros(len(points))
    for s in range(0, len(points), chunk):
        d = np.linalg.norm(points[s:s + chunk, None] - targets[None], axis=2)
        idx[s:s + chunk] = d.argmin(1)
        dist[s:s + chunk] = d.min(1)
    return idx, dist


def _cascade(cuts):
    """cuts (n, joints - 1): how far each point is past joint 1, 2... (0..1)"""
    n, k = cuts.shape
    out, left = np.zeros((n, k + 1)), np.ones(n)
    for j in range(k):
        out[:, j] = left * (1 - cuts[:, j])
        left = left * cuts[:, j]
    out[:, k] = left
    return out


def chain_weights(points, joints, width, value=None, joint_values=None):
    """(n, joints) weights along a chain. Every joint owns the part up to the
    next joint, with a soft change of `width` units either side of the pivot
    (one number, or one per joint after the first).

    Without `value` the change is a plane through each pivot, half way between
    the bone before and after it: right for straight parts. Give value (n,)
    and joint_values (from field(), see joint_field_values) for bent parts;
    width is then in the units of value.
    """
    joints = np.asarray(joints, float)
    k = len(joints)
    width = np.broadcast_to(np.asarray(width, float), (max(k - 1, 1),))
    if k == 1:
        return np.ones((len(points), 1))
    if value is None:
        cuts = []
        for j in range(1, k):
            a = _unit(joints[j] - joints[j - 1])
            b = _unit(joints[j + 1] - joints[j]) if j + 1 < k else a
            cuts.append(step(((np.asarray(points, float) - joints[j]) @ _unit(a + b)) / width[j - 1]))
    else:
        cuts = [step((np.asarray(value) - joint_values[j]) / width[j - 1]) for j in range(1, k)]
    return _cascade(np.array(cuts).T)


def joint_field_values(surface, value, joints, ids=None, reach=None):
    """value of a field at each joint: mean of the points on the cross section
    around the pivot (within `reach`, default: a bit more than the closest ring)"""
    joints = np.asarray(joints, float)
    ids = np.arange(surface.n) if ids is None else np.asarray(ids, int)
    p, out = surface.points[ids], []
    for j, q in enumerate(joints):
        a = _unit(joints[j] - joints[j - 1]) if j else None
        b = _unit(joints[j + 1] - joints[j]) if j + 1 < len(joints) else a
        n = _unit(b if a is None else a + b)
        d = p - q
        along = np.abs(d @ n)
        off = np.linalg.norm(d - np.outer(d @ n, n), axis=1)
        for slab in (.6, 1., 1.6, 2.5, 4., 7., 12.):
            m = along < slab
            if reach:
                m &= off < reach
            if m.sum() >= 5:
                break
        near = off[m].min() if m.any() else 0
        m2 = m & (off < (reach or max(near * 2.6, near + 2)))
        out.append(np.mean(np.asarray(value)[ids][m2 if m2.sum() >= 3 else m]))
    return np.array(out)


def ring_weights(angles, chain_angles, soft=1., closed=False):
    """(n, chains) share of every point between its two neighbour chains, by
    angle in degrees. soft 1: straight ramp, lower: each chain keeps a wider
    zone of its own. closed: the last chain neighbours the first."""
    chain_angles = np.asarray(chain_angles, float)
    order = np.argsort(chain_angles)
    ca = chain_angles[order]
    out = np.zeros((len(angles), len(ca)))
    for i, a in enumerate(np.asarray(angles, float)):
        if closed:
            a = (a - ca[0]) % 360 + ca[0]
        j = int(np.searchsorted(ca, a, side='right') - 1)
        if not closed and (j < 0 or j >= len(ca) - 1):
            out[i, max(0, min(j, len(ca) - 1))] = 1
            continue
        nxt = (j + 1) % len(ca)
        span = (ca[nxt] - ca[j]) % 360
        t = (a - ca[j]) / max(span, 1e-6)
        t = float(step((t * 2 - 1) / max(soft, 1e-3)) * (1 - soft) + t * soft) if soft < 1 else t
        out[i, j], out[i, nxt] = 1 - t, t
    back = np.zeros_like(out)
    back[:, order] = out
    return back


def blend(groups):
    """groups: [(share (n,), {joint: weights (n,)})...]. Multiplies every group
    by its share and adds joints that show up more than once. {joint: (n,)}"""
    out = {}
    for share, weights in groups:
        for j, w in weights.items():
            out[j] = out.get(j, 0) + np.asarray(share) * np.asarray(w)
    return out


def named(joints, table):
    """{joint: column} from an (n, joints) table"""
    return {j: table[:, i] for i, j in enumerate(joints)}


def limit(weights, most=8, tiny=.004):
    """keep the `most` biggest influences of every point, drop tiny ones, sum to 1"""
    names = list(weights)
    w = np.stack([np.asarray(weights[n], float) for n in names], 1)
    w[w < tiny] = 0
    if len(names) > most:
        cut = np.sort(w, 1)[:, -most - 1][:, None]      # biggest one that has to go: a tie goes as a pair,
        w[w <= cut] = 0                                 # so points on the middle line stay even
    w /= np.maximum(w.sum(1, keepdims=True), 1e-9)
    return {n: w[:, i] for i, n in enumerate(names)}


def _unit(v):
    v = np.asarray(v, float)
    return v / max(np.linalg.norm(v), 1e-9)


# --------------------------------------------------------------------------
# Maya side
# --------------------------------------------------------------------------
def read_mesh(mesh, crease=0.):
    """Surface of a Maya mesh, world space. crease: see Surface"""
    import maya.api.OpenMaya as om
    fn = om.MFnMesh(om.MSelectionList().add(mesh).getDagPath(0).extendToShape())
    pts = np.array([[p.x, p.y, p.z] for p in fn.getPoints(om.MSpace.kWorld)])
    counts, ids = fn.getVertices()
    faces, k = [], 0
    ids = list(ids)
    for c in counts:
        faces.append(ids[k:k + c])
        k += c
    return Surface(pts, faces, crease)


def apply(mesh, weights, most=8, name=None, replace=True):
    """Bind mesh to the joints of {joint: (n,) weights} and set every weight in
    one call. Joints with no weight anywhere are left out. The rig has to be in
    its rest pose. Returns the skinCluster."""
    import maya.cmds as mc
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma
    weights = limit(weights, most)
    joints = [j for j, w in weights.items() if w.max() > 0]
    missing = [j for j in joints if not mc.objExists(j)]
    if missing:
        raise ValueError('no such joints: {}'.format(', '.join(missing)))
    old = mc.ls(mc.listHistory(mesh, pdo=True) or [], type='skinCluster')
    if old and not replace:
        raise ValueError('{} already has {}'.format(mesh, old[0]))
    for s in old:
        mc.skinCluster(s, e=True, ub=True)
    skin = mc.skinCluster(joints, mesh, tsb=True, mi=most, omi=False, nw=1, dr=4, n=name or mesh.split('|')[-1] + '_Skin')[0]
    fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
    path = om.MSelectionList().add(mesh).getDagPath(0).extendToShape()
    order = [p.partialPathName().split('|')[-1] for p in fn.influenceObjects()]
    table = np.stack([weights[j.split(':')[-1]] if j not in weights else weights[j] for j in order], 1)
    comp = om.MFnSingleIndexedComponent()
    obj = comp.create(om.MFn.kMeshVertComponent)
    comp.setCompleteData(len(table))
    fn.setWeights(path, obj, om.MIntArray(range(len(order))), om.MDoubleArray(table.ravel().tolist()), False)
    mc.setAttr(skin + '.maintainMaxInfluences', 0)
    return skin


def report(mesh):
    """numbers to check a skin: influences per point, sums, points per joint"""
    import maya.cmds as mc
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma
    skin = mc.ls(mc.listHistory(mesh, pdo=True) or [], type='skinCluster')[0]
    fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
    path = om.MSelectionList().add(mesh).getDagPath(0).extendToShape()
    comp = om.MFnSingleIndexedComponent()
    obj = comp.create(om.MFn.kMeshVertComponent)
    comp.setCompleteData(mc.polyEvaluate(mesh, v=True))
    w, k = fn.getWeights(path, obj)
    w = np.array(w).reshape(-1, k)
    names = [p.partialPathName().split('|')[-1] for p in fn.influenceObjects()]
    used = (w > 1e-4).sum(1)
    return {'skin': skin, 'max_influences': int(used.max()), 'mean_influences': float(used.mean()),
            'worst_sum': float(np.abs(w.sum(1) - 1).max()),
            'points': {n: int((w[:, i] > .001).sum()) for i, n in enumerate(names)}}


if __name__ == '__main__':
    # self check on a bent tube: field, chain falloff and sums
    rings, sides = 40, 12
    pts, faces = [], []
    for r in range(rings):
        t = r / (rings - 1) * math.pi
        c = np.array([math.cos(t) * 10, math.sin(t) * 10, 0])
        o = np.array([math.cos(t), math.sin(t), 0])
        for s in range(sides):
            a = 2 * math.pi * s / sides
            pts.append(c + o * math.cos(a) * 2 + np.array([0, 0, 1]) * math.sin(a) * 2)
    for r in range(rings - 1):
        for s in range(sides):
            a, b = r * sides + s, r * sides + (s + 1) % sides
            faces.append([a, b, b + sides, a + sides])
    tube = Surface(pts, faces)
    f = tube.field(range(sides), range((rings - 1) * sides, rings * sides))
    spread = max(np.ptp(f[r * sides:(r + 1) * sides]) for r in range(rings))
    jp = [np.array([math.cos(t) * 10, math.sin(t) * 10, 0]) for t in np.linspace(0, math.pi, 5)[:-1]]
    jv = joint_field_values(tube, f, jp)
    w = chain_weights(tube.points, jp, .08, f, jv)
    print('field change around a ring', round(float(spread), 4), 'joint values', jv.round(2), 'sum error', abs(w.sum(1) - 1).max())
    solver, _spl = _spl, None
    g = tube.field(range(sides), range((rings - 1) * sides, rings * sides))
    _spl = solver
    print('numpy solver matches', float(np.abs(f - g).max()) < 1e-3)
