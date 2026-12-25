"""Skirts, aprons, coats and belt props that get out of the way of the limbs.

Three steps, each usable on its own:

1. ``Drape``      solves how skinned cloth hangs over a posed limb: the joints of
                  its FK chains turn until every point of the cloth is outside the
                  limb, the cloth does not stretch and the lower part hangs down.
2. ``fit_push``   turns those solved poses into one curve per joint and limb, read
                  from the direction of the upper and the lower limb.
3. ``build``      makes that in Maya with stock nodes on a group above each control,
                  so the animator still has a clean control and an on/off value.

Steps 1 and 2 only need numpy (scipy makes them faster), so they run in any Python.
See CLOTH_PUSH.md for the whole recipe.
"""
import json

try:
    import numpy as np
except ImportError:         # the Maya side (build, remove) works without it
    np = None

try:
    from scipy.spatial import cKDTree
except ImportError:
    cKDTree = None


# ---------------------------------------------------------------- small helpers

def rotation(axis, degrees):
    """3x3 for row vectors (p * R), turning around a unit axis"""
    x, y, z = np.asarray(axis, float) / np.linalg.norm(axis)
    t = np.radians(degrees)
    c, s, k = np.cos(t), np.sin(t), 1 - np.cos(t)
    return np.array([[c + x * x * k, y * x * k + z * s, z * x * k - y * s],
                     [x * y * k - z * s, c + y * y * k, z * y * k + x * s],
                     [x * z * k + y * s, y * z * k - x * s, c + z * z * k]])


def about(pivot, rot):
    """4x4 turning around a point"""
    m = np.eye(4)
    m[:3, :3] = rot
    m[3, :3] = np.asarray(pivot, float) - np.asarray(pivot, float).dot(rot)
    return m


def triangles(faces):
    return np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])


def edges_of(faces):
    e = {tuple(sorted((f[i], f[(i + 1) % len(f)]))) for f in faces for i in range(len(f))}
    return np.array(sorted(e))


def vertex_normals(points, tris):
    n = np.cross(points[tris[:, 1]] - points[tris[:, 0]], points[tris[:, 2]] - points[tris[:, 0]])
    out = np.zeros_like(points)
    for i in range(3):
        np.add.at(out, tris[:, i], n)
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


def nearest(points, cloud, count=1):
    """(distances, indices) of the nearest cloud points"""
    if cKDTree is not None:
        d, i = cKDTree(cloud).query(points, k=count)
        return (d[:, None], i[:, None]) if count == 1 else (d, i)
    ds, ids = [], []
    for a in range(0, len(points), 512):
        d2 = ((points[a:a + 512, None] - cloud[None]) ** 2).sum(-1)
        i = np.argsort(d2, axis=1)[:, :count]
        ids.append(i)
        ds.append(np.sqrt(np.take_along_axis(d2, i, 1)))
    return np.concatenate(ds), np.concatenate(ids)


# ---------------------------------------------------------------- what pushes

class Solid(object):
    """A skinned body that pushes. weights: {joint: column}. Joints missing from a
    pose stay where they are."""

    def __init__(self, points, faces, weights, keep=None):
        points = np.asarray(points, float)
        tris = triangles(faces)
        names = sorted(weights)
        w = np.stack([weights[n] for n in names], 1)
        normals = vertex_normals(points, tris)
        # face centers too: big faces would leave holes between their corners
        c = points[tris].mean(1)
        cn = np.cross(points[tris[:, 1]] - points[tris[:, 0]], points[tris[:, 2]] - points[tris[:, 0]])
        cn /= np.maximum(np.linalg.norm(cn, axis=1, keepdims=True), 1e-9)
        self.names = names
        self.points = np.r_[points, c]
        self.normals = np.r_[normals, cn]
        self.weights = np.r_[w, w[tris].mean(1)]
        if keep is not None:
            use = keep(self.points)
            self.points, self.normals, self.weights = self.points[use], self.normals[use], self.weights[use]

    def posed(self, moves):
        """moves: {joint: 4x4 that takes rest points to posed points}"""
        p, n = np.zeros_like(self.points), np.zeros_like(self.points)
        for k, name in enumerate(self.names):
            m = moves.get(name)
            w = self.weights[:, k:k + 1]
            if m is None:
                p += w * self.points
                n += w * self.normals
            else:
                p += w * (self.points.dot(m[:3, :3]) + m[3, :3])
                n += w * self.normals.dot(m[:3, :3])
        return p, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)


def join(*clouds):
    return np.concatenate([c[0] for c in clouds]), np.concatenate([c[1] for c in clouds])


def depth(points, cloud, near=3, reach=14.):
    """signed distance to a cloud of (points, normals) and the way out. Positive = outside.
    Points further than reach count as free."""
    d, i = nearest(points, cloud[0], near)
    w = 1. / (d * d + .05)
    w /= w.sum(1, keepdims=True)
    n = (cloud[1][i] * w[..., None]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    side = (((points[:, None] - cloud[0][i]) * cloud[1][i]).sum(-1) * w).sum(1)
    side = np.where(d[:, 0] > reach, reach, side)
    return side, n


# ---------------------------------------------------------------- what gets pushed

class Drape(object):
    """Skinned cloth on FK chains.

    chains    [[joint, ...], ...] from the top down
    matrices  {joint: rest 4x4, world, rows}
    hinge     the local axis that swings the chain outward, 'z' or {joint: 'x'}; a minus
              sign flips it ('-x'): positive has to be outward
    side      the local axis that swings it sideways, only for the first joint of a chain: 'y' or
              {first joint: 'y'}, None for no sideways motion
    core      (point, direction) of the line the cloth goes around. Cloth with thickness
              has an inner layer that faces the body; only the outer one may push the next
              layer, or thin things end up between the two
    """

    def __init__(self, points, faces, weights, chains, matrices, hinge='z', side='y', samples=True, core=None):
        self.points = np.asarray(points, float)
        self.chains = chains
        self.joints = [j for c in chains for j in c]
        self.at = {j: k for k, j in enumerate(self.joints)}
        free = np.stack([weights.get(j, np.zeros(len(self.points))) for j in self.joints], 1)
        rest = np.maximum(0, 1 - free.sum(1))
        tris = triangles(faces)
        self.tris = tris
        use = np.where(free.sum(1) > .02)[0]
        moving = np.zeros(len(self.points), bool)
        moving[use] = True
        rows = [np.eye(len(self.points))[use]]
        if samples:
            ed = edges_of(faces)
            ed = ed[moving[ed].any(1)]
            tr = tris[moving[tris].any(1)]
            for block, n in ((ed, 2), (tr, 3)):
                b = np.zeros((len(block), len(self.points)))
                for k in range(n):
                    b[np.arange(len(block)), block[:, k]] = 1. / n
                rows.append(b)
        b = np.concatenate(rows)
        hom = np.c_[self.points, np.ones(len(self.points))]
        # each sample as one weighted rest point per joint: posing is a plain sum
        self.held = np.einsum('sv,vj,vk->sjk', b, free, hom)
        self.still = b.dot(rest[:, None] * self.points)
        full = np.eye(len(self.points))
        self.v_held = np.einsum('vj,vk->vjk', free, hom)
        self.v_still = rest[:, None] * self.points
        self.rest_matrix = {j: np.asarray(matrices[j], float).reshape(4, 4) for j in self.joints}
        self.unbind = {j: np.linalg.inv(m) for j, m in self.rest_matrix.items()}
        self.hinge = {j: (hinge.get(j, 'z') if isinstance(hinge, dict) else hinge) for j in self.joints}
        self.side = {c[0]: side[c[0]] if isinstance(side, dict) else side for c in chains} if side else None
        e = edges_of(faces)
        self.edges = e[moving[e].any(1)]
        self.length = np.linalg.norm(self.points[self.edges[:, 0]] - self.points[self.edges[:, 1]], axis=1)
        self.outer = np.unique(self.edges)
        if core is not None:
            c, d = np.asarray(core[0], float), np.asarray(core[1], float) / np.linalg.norm(core[1])
            r = self.points - c
            r = r - r.dot(d)[:, None] * d
            facing = (vertex_normals(self.points, tris) * r).sum(1) > .15 * np.linalg.norm(r, axis=1)
            self.outer = self.outer[facing[self.outer]]
        # unknowns: one hinge angle per joint, then one side angle per chain
        self.count = len(self.joints) + (len(chains) if side else 0)

    def _axis(self, name, code):
        s = -1. if code.startswith('-') else 1.
        return s * self.rest_matrix[name]['xyz'.index(code[-1]), :3]

    def moves(self, x):
        """x: angles in degrees relative to rest. Hinge angles are totals down the chain (how far
        each piece leans out), not the turn of each joint. Returns moves, axes, pivots."""
        t, axes, pivots = {}, np.zeros((self.count, 3)), np.zeros((self.count, 3))
        for c, chain in enumerate(self.chains):
            parent, before = np.eye(4), 0.
            for k, j in enumerate(chain):
                i = self.at[j]
                p = self.rest_matrix[j][3, :3]
                hinge = self._axis(j, self.hinge[j])
                r = rotation(hinge, x[i] - before)
                if k == 0 and self.side:
                    s = len(self.joints) + c
                    a = self._axis(j, self.side[j])
                    r = r.dot(rotation(a, x[s]))
                    axes[s], pivots[s] = a, p
                m = about(p, r).dot(parent)
                # turning this joint, with everything above it already in place
                axes[i] = (hinge.dot(rotation(self._axis(j, self.side[j]), x[len(self.joints) + c]))
                           if k == 0 and self.side else hinge.dot(parent[:3, :3]))
                pivots[i] = p.dot(parent[:3, :3]) + parent[3, :3]
                t[j] = parent = m
                before = x[i]
        return t, axes, pivots

    def _parts(self, held, t):
        m = np.stack([t[j] for j in self.joints])
        return np.einsum('sjk,jkl->sjl', held, m)[..., :3]

    def posed(self, x):
        t, _, _ = self.moves(x)
        return self._parts(self.v_held, t).sum(1) + self.v_still

    def cloud(self, x):
        """the cloth itself as something that pushes the next layer"""
        p = self.posed(x)
        n = vertex_normals(p, self.tris)
        return p[self.outer], n[self.outer]

    def _jacobian(self, held, parts, axes, pivots):
        """d sample / d unknown, unknown hinge angles being totals"""
        n = len(held)
        out = np.zeros((n, self.count, 3))
        for c, chain in enumerate(self.chains):
            ids = [self.at[j] for j in chain]
            acc, w = np.zeros((n, 3)), np.zeros(n)
            turn = {}
            for i in reversed(ids):
                acc = acc + parts[:, i]
                w = w + held[:, i, 3]
                turn[i] = np.cross(axes[i][None], acc - w[:, None] * pivots[i])
            for k, i in enumerate(ids):
                # a total angle turns this joint one way and the next one back
                out[:, i] = turn[i] - (turn[ids[k + 1]] if k + 1 < len(ids) else 0)
            if self.side:
                s = len(self.joints) + c
                out[:, s] = np.cross(axes[s][None], acc - w[:, None] * pivots[s])
        return out * np.pi / 180

    def solve(self, cloud, start=None, thick=.6, rounds=14, hang=.03, bend=.02, stretch=2.5, squash=.25,
              side=.05, rest_depth=None, most=120., least=-2., beside=None, spread=.02,
              prefer=None, trust=.08):
        """angles that clear the cloud. start: the answer of a pose close by, so the cloth stays
        on the right side of the limb (its far end may move less than its own radius from one pose
        to the next). beside: [(chain, chain)] neighbours that move alike.
        prefer: angles to stay close to (weight trust), used to pull the poses towards what the
        curves of the rig can do."""
        x = np.zeros(self.count) if start is None else np.array(start, float)
        nj = len(self.joints)
        want = np.full(len(self.held), thick) if rest_depth is None else np.minimum(rest_depth, thick)
        a, b = self.edges.T
        # it hangs, bends little and does not swing sideways without a reason: the same rows every time
        rows = [np.eye(self.count) * np.r_[np.full(nj, hang), np.full(self.count - nj, side)]]
        pairs = [(j, k, bend) for chain in self.chains for j, k in zip(chain, chain[1:])]
        pairs += [(j, k, spread) for c, o in beside or [] for j, k in zip(self.chains[c], self.chains[o])]
        for j, k, w in pairs:
            r = np.zeros((1, self.count))
            r[0, self.at[j]], r[0, self.at[k]] = w, -w
            rows.append(r)
        goal = [np.zeros(sum(len(r) for r in rows))]
        if prefer is not None:
            rows.append(np.eye(self.count) * trust)
            goal.append(np.asarray(prefer) * trust)
        keep, goal = np.concatenate(rows), np.concatenate(goal)

        def look(x):
            """where everything is with these angles, and how bad that is"""
            t, axes, pivots = self.moves(x)
            parts = self._parts(self.held, t)
            d, n = depth(parts.sum(1) + self.still, cloud)
            vp = self._parts(self.v_held, t)
            v = vp.sum(1) + self.v_still
            e = v[a] - v[b]
            l = np.linalg.norm(e, axis=1)
            off = (l - self.length) / self.length
            w = np.where(off > 0, stretch, squash)
            cost = ((np.maximum(0, want - d) ** 2).sum() + ((off * w) ** 2).sum() + ((goal - keep.dot(x)) ** 2).sum())
            return dict(cost=cost, axes=axes, pivots=pivots, parts=parts, d=d, n=n, vp=vp, e=e, l=l, off=off, w=w)

        now = look(x)
        for _ in range(rounds):
            axes, pivots = now['axes'], now['pivots']
            hit = np.where(now['d'] < want)[0]
            jac = self._jacobian(self.held[hit], now['parts'][hit], axes, pivots)
            # cloth keeps its size
            jv = self._jacobian(self.v_held, now['vp'], axes, pivots)
            je = (np.einsum('ekl,el->ek', jv[a] - jv[b], now['e'] / np.maximum(now['l'], 1e-9)[:, None])
                  / self.length[:, None])
            m = np.concatenate([np.einsum('skl,sl->sk', jac, now['n'][hit]), je * now['w'][:, None], keep])
            y = np.concatenate([want[hit] - now['d'][hit], -now['off'] * now['w'], goal - keep.dot(x)])
            dx = np.clip(np.linalg.solve(m.T.dot(m) + np.eye(self.count) * 1e-4, m.T.dot(y)), -12, 12)
            # a full step can clear everything, then nothing holds the cloth and the next one drops it back
            # into the limb: only take what makes the whole thing better
            for part in (1., .5, .25, .1, .03):
                new = x + dx * part
                new[:nj] = np.clip(new[:nj], least, most)
                new[nj:] = np.clip(new[nj:], -45, 45)
                there = look(new)
                if there['cost'] < now['cost']:
                    break
            else:
                break
            moved, gain = abs(new - x).max(), now['cost'] - there['cost']
            x, now = new, there
            if moved < .15 or gain < 1e-4 * now['cost']:
                break
        return x

    def left_inside(self, x, cloud, rest_depth=None):
        """how far samples are still inside the cloud, compared with the rest pose"""
        t, _, _ = self.moves(x)
        d, _ = depth(self._parts(self.held, t).sum(1) + self.still, cloud)
        ok = np.zeros(len(d)) if rest_depth is None else np.minimum(rest_depth, 0)
        return np.maximum(0, ok - d)

    def rest_depth(self, cloud):
        return depth(self.held[..., :3].sum(1) + self.still, cloud)[0]


# ---------------------------------------------------------------- poses to curves

def nnls(a, b, rounds=60):
    """least squares with no negative answers (small problems)"""
    n = a.shape[1]
    ata, atb = a.T.dot(a) + np.eye(n) * 1e-9, a.T.dot(b)
    x, on = np.zeros(n), np.zeros(n, bool)
    for _ in range(rounds):
        g = atb - ata.dot(x)
        g[on] = -np.inf
        k = int(np.argmax(g))
        if g[k] < 1e-8:
            break
        on[k] = True
        while True:
            z = np.zeros(n)
            z[on] = np.linalg.solve(ata[np.ix_(on, on)], atb[on])
            if (z[on] > 0).all():
                break
            low = on & (z <= 0)
            step = np.min(x[low] / np.maximum(x[low] - z[low], 1e-12))
            x = x + step * (z - x)
            on &= x > 1e-12
        x = z
    return x


def _steps(s, knots):
    return np.clip((s[:, None] - knots[:-1]) / (knots[1:] - knots[:-1]), 0, 1)


def fit_push(inputs, values, weights=None, keys=8, starts=None, rounds=40, under=2.):
    """One rising curve of one reading: values ~ curve(inputs . direction).

    inputs   (poses, n) numbers that describe the limb, normally the unit directions of the
             upper and the lower limb side by side (6 numbers)
    under    how much worse too little push is than too much
    Returns dict(direction, keys [(reading, value)], error) with the first value at 0.
    """
    x, y = np.asarray(inputs, float), np.asarray(values, float)
    w = np.ones(len(y)) if weights is None else np.asarray(weights, float)
    n = x.shape[1]
    mean = np.average(x, axis=0, weights=w)
    if starts is None:
        d = np.linalg.lstsq((x - mean) * w[:, None], (y - np.average(y, weights=w)) * w, rcond=None)[0]
        starts = [d] + [np.eye(n)[i] * s for i in range(n) for s in (1, -1)] + \
                 [np.eye(n)[i] * s + np.eye(n)[i + n // 2] * s for i in range(n // 2) for s in (1, -1)]
    best = None
    for d in starts:
        d = np.array(d, float)
        if np.linalg.norm(d) < 1e-9:
            continue
        d /= np.linalg.norm(d)
        lam, last = 1., None
        for _ in range(rounds):
            s = x.dot(d)
            knots = np.linspace(s.min(), s.max() + 1e-6, keys)
            a = _steps(s, knots)
            c = nnls(a * w[:, None], y * w)
            for _ in range(2):                          # lean towards enough push
                lw = w * np.where(a.dot(c) < y, np.sqrt(under), 1)
                c = nnls(a * lw[:, None], y * lw)
            f = a.dot(c)
            lw = w * np.where(f < y, np.sqrt(under), 1)
            e = float((((y - f) * lw) ** 2).sum() / (w ** 2).sum()) ** .5
            if best is None or e < best['error'] - 1e-9:
                best = dict(direction=d.copy(), keys=np.c_[knots, np.r_[0, np.cumsum(c)]], error=e)
            if last is not None and e > last - 1e-4:
                lam *= 4
                if lam > 1e5:
                    break
            last = e if last is None else min(last, e)
            k = np.clip(np.searchsorted(knots, s, side='right') - 1, 0, keys - 2)
            slope = c[k] / (knots[1:] - knots[:-1])[k]
            j = x * slope[:, None] * lw[:, None]
            scale = np.trace(j.T.dot(j)) / n + 1e-9
            dd = np.linalg.solve(j.T.dot(j) + np.eye(n) * scale * .01 * lam, j.T.dot((y - f) * lw))
            d = d + dd * min(1., .5 / max(np.linalg.norm(dd), 1e-9))
            d /= np.linalg.norm(d)
    return best


def zero_at(fit, rest, both_ways=False):
    """makes the push exactly 0 at the rest reading (and below it, unless both_ways)"""
    k = np.asarray(fit['keys'], float)
    s = float(np.dot(rest, fit['direction']))
    v = float(np.interp(s, k[:, 0], k[:, 1]))
    near = abs(k[:, 0] - s) < (k[-1, 0] - k[0, 0]) * .02
    k = np.r_[k[~near], [[s, v]]]
    k = k[np.argsort(k[:, 0])]
    k[:, 1] -= v
    if not both_ways:
        k[k[:, 0] < s, 1] = 0
        first = int(np.where(k[:, 0] >= s)[0][0])
        k = k[max(0, first - 1):]
    return dict(fit, keys=k)


def read_push(fit, inputs):
    s = np.atleast_2d(inputs).dot(fit['direction'])
    k = np.asarray(fit['keys'])
    return np.interp(s, k[:, 0], k[:, 1]) * fit.get('sign', 1)


# ---------------------------------------------------------------- Maya side

def as_spec(name, space, limbs, chains, swing=None, only=None):
    """everything ``build`` needs, ready for json. See ``build``"""
    def plain(v):
        if isinstance(v, dict):
            return {str(k): plain(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)) or hasattr(v, 'tolist'):
            return [plain(x) for x in (v.tolist() if hasattr(v, 'tolist') else v)]
        return round(float(v), 5) if hasattr(v, 'dtype') or isinstance(v, float) else v
    return plain(dict(name=name, space=space, limbs=limbs, chains=chains, swing=swing or {}, only=only or {}))


def _mat(node):
    from maya import cmds
    m = cmds.xform(node, q=True, ws=True, m=True)
    rows = [m[i * 4:i * 4 + 3] for i in range(3)]
    return [[v / (sum(x * x for x in r) ** .5) for v in r] for r in rows]


def _turns(node):
    """the world axes a node turns around: the other way when it is mirrored with a negative scale"""
    m = _mat(node)
    return [[-v for v in r] for r in m] if _dot(_cross(m[0], m[1]), m[2]) < 0 else m


def _into(vector, rows):
    """world direction in the space of a node"""
    return [sum(vector[k] * r[k] for k in range(3)) for r in rows]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


class _Maker(object):
    def __init__(self, name):
        self.name = name

    def node(self, kind, label, **attrs):
        from maya import cmds
        n = cmds.createNode(kind, n='{}_{}'.format(self.name, label), ss=True)
        for k, v in attrs.items():
            if isinstance(v, (list, tuple)):
                cmds.setAttr(n + '.' + k, *v)
            else:
                cmds.setAttr(n + '.' + k, v)
        return n

    def columns(self, node, attr, cols):
        """a constant matrix whose columns are the given vectors: vector * matrix = 3 dot products"""
        from maya import cmds
        cols = list(cols) + [[0, 0, 0]] * (3 - len(cols))
        m = [cols[0][0], cols[1][0], cols[2][0], 0, cols[0][1], cols[1][1], cols[2][1], 0,
             cols[0][2], cols[1][2], cols[2][2], 0, 0, 0, 0, 1]
        cmds.setAttr(node + '.' + attr, *m, type='matrix')


def _attr(node, name, default=1., low=None, high=None, keyable=True):
    from maya import cmds
    if not cmds.attributeQuery(name, n=node, ex=True):
        kw = {}
        if low is not None:
            kw['min'] = low
        if high is not None:
            kw['max'] = high
        cmds.addAttr(node, ln=name, at='double', dv=default, k=keyable, **kw)
    return node + '.' + name


def _title(node, name):
    from maya import cmds
    if not cmds.attributeQuery(name, n=node, ex=True):
        cmds.addAttr(node, ln=name, nn=name.replace('_', ' '), at='enum', en='------------:')
        cmds.setAttr(node + '.' + name, cb=True, l=True)


def remove(name):
    """takes a push off again: controls go back under their old parent"""
    from maya import cmds
    for grp in cmds.ls('*_Push_Grp', type='transform') or []:
        if cmds.attributeQuery('clothPush', n=grp, ex=True) and cmds.getAttr(grp + '.clothPush') == name:
            up = cmds.listRelatives(grp, p=True, f=True)
            for a in 'xyz':
                src = cmds.listConnections(grp + '.r' + a, s=True, d=False, p=True) or []
                for s in src:
                    cmds.disconnectAttr(s, grp + '.r' + a)
                cmds.setAttr(grp + '.r' + a, 0)
            for c in cmds.listRelatives(grp, c=True, f=True, type='transform') or []:
                cmds.parent(c, up[0]) if up else cmds.parent(c, w=True)
            cmds.delete(grp)
    old = [n for n in cmds.ls(name + '_*') or [] if cmds.nodeType(n) in
           ('multMatrix', 'decomposeMatrix', 'plusMinusAverage', 'vectorProduct', 'animCurveUU', 'condition', 'multiplyDivide', 'clamp')]
    # the readers first: one that loses its inputs before it goes prints errors
    for part in ([n for n in old if cmds.nodeType(n) == 'vectorProduct'], old):
        part = [n for n in part if cmds.objExists(n)]
        if part:
            cmds.delete(part)


def build(spec):
    """Makes the push in the scene, with the rig in its rest pose.

    spec (all plain json, see ``as_spec``):
      name    prefix of every node
      space   the joint that carries the cloth
      limbs   {limb: [reading, reading]}, a reading being [joint, joint] (the direction from one
              to the other) or [joint, [x, y, z]] (a world direction at rest that the joint carries)
      chains  [{ctrls: [...], hinge: 'z', side: 'y' or None, push: [{limb: fit}, ...] one per
              control, side_push: {limb: fit}, main: control with the settings of the garment,
              rides: {main: control, amount: .8} for something that hangs over a garment}]
              fit = {direction: 6 numbers, keys: [[reading, degrees], ...], sign}. The degrees of
              push are how far each piece leans out from its rest, not the turn of each control
      swing   {main control: {front: [0,0,1], side: [1,0,0]}} adds Flare, SwingFront, SwingSide
              and Swirl on that control
      only    {control: {attr: value}} the push only works while the attribute has that value,
              for props that can follow other things
    """
    from maya import cmds
    name = spec['name']
    remove(name)
    make = _Maker(name)
    space = spec['space']
    into = _mat(space)
    local = {}

    def place(joint):
        """position of a joint in the space"""
        if joint not in local:
            mm = make.node('multMatrix', joint + '_MM')
            cmds.connectAttr(joint + '.worldMatrix[0]', mm + '.matrixIn[0]')
            cmds.connectAttr(space + '.worldInverseMatrix[0]', mm + '.matrixIn[1]')
            local[joint] = mm
        return local[joint]

    def position(joint):
        key = joint + '|p'
        if key not in local:
            dm = make.node('decomposeMatrix', joint + '_DM')
            cmds.connectAttr(place(joint) + '.matrixSum', dm + '.inputMatrix')
            local[key] = dm + '.outputTranslate'
        return local[key]

    readings = {}
    for limb, both in spec['limbs'].items():
        readings[limb] = []
        for k, (a, b) in enumerate(both):
            tag = '{}_{}'.format(limb, 'Upper' if k == 0 else 'Lower')
            vp = make.node('vectorProduct', tag + '_VP', normalizeOutput=1)
            if isinstance(b, (list, tuple)):
                cmds.setAttr(vp + '.operation', 3)
                cmds.setAttr(vp + '.input1', *_into(b, _mat(a)))
                cmds.connectAttr(place(a) + '.matrixSum', vp + '.matrix')
            else:
                cmds.setAttr(vp + '.operation', 0)
                pma = make.node('plusMinusAverage', tag + '_PMA', operation=2)
                cmds.connectAttr(position(b), pma + '.input3D[0]')
                cmds.connectAttr(position(a), pma + '.input3D[1]')
                cmds.connectAttr(pma + '.output3D', vp + '.input1')
            readings[limb].append(vp + '.output')

    for main, how in spec.get('swing', {}).items():
        _title(main, 'CLOTH')
        for a in ('Flare', 'SwingFront', 'SwingSide', 'Swirl'):
            _attr(main, a, 0.)

    made = []
    for chain in spec['chains']:
        ctrls, hinge, side = chain['ctrls'], chain.get('hinge', 'z'), chain.get('side')
        main = chain.get('main')
        tag = ctrls[0][:-5] if ctrls[0].endswith('_Ctrl') else ctrls[0]
        master = _attr(main, 'LegPush' if not chain.get('master') else chain['master'], 1., 0., 1.) if main else None
        groups = []
        for c in ctrls:
            _title(c, 'AUTO_PUSH')
            _attr(c, 'AutoPush', 1., 0., 1.)
            up = cmds.listRelatives(c, p=True, f=True)[0]
            g = cmds.group(em=True, n=c + '_Push_Grp', p=up)
            cmds.xform(g, ws=True, m=cmds.xform(c, q=True, ws=True, m=True))
            axis = hinge[-1]
            second = side or [x for x in 'xyz' if x != axis][0]
            first = [x for x in 'xyz' if x not in (axis, second)][0]
            order = ['xyz', 'yzx', 'zxy', 'xzy', 'yxz', 'zyx'].index(first + axis + second)
            cmds.setAttr(g + '.rotateOrder', order)
            cmds.addAttr(g, ln='clothPush', dt='string')
            cmds.setAttr(g + '.clothPush', name, type='string')
            cmds.parent(c, g)
            for v in ('t', 'r'):
                for a in 'xyz':
                    p = '{}.{}{}'.format(c, v, a)
                    if cmds.getAttr(p, se=True) and abs(cmds.getAttr(p)) < 1e-6:
                        cmds.setAttr(p, 0)
            groups.append(g)
        # what to work out: one line per control for the hinge, one more for the side swing
        jobs = [dict(ctrl=c, fits=f, how='max', key='Lean') for c, f in zip(ctrls, chain['push'])]
        if side and chain.get('side_push'):
            jobs.append(dict(ctrl=ctrls[0], fits=chain['side_push'], how='sum', key='Side'))
        jobs = [j for j in jobs if j['fits']]
        done = {}
        for g in range(0, len(jobs), 3):
            three = jobs[g:g + 3]
            part = '{}_{}'.format(tag, 'ABCDEFGH'[g // 3])
            curves = [[] for _ in three]
            for limb, (upper, lower) in readings.items():
                fits = [j['fits'].get(limb) for j in three]
                if not any(fits):
                    continue
                read = make.node('plusMinusAverage', '{}_{}_Read_PMA'.format(part, limb))
                for k, plug in enumerate((upper, lower)):
                    vp = make.node('vectorProduct', '{}_{}_{}_VP'.format(part, limb, 'Upper' if k == 0 else 'Lower'), operation=3)
                    cmds.connectAttr(plug, vp + '.input1')
                    make.columns(vp, 'matrix', [_into(f['direction'][k * 3:k * 3 + 3], into) if f else [0, 0, 0] for f in fits])
                    cmds.connectAttr(vp + '.output', '{}.input3D[{}]'.format(read, k))
                for i, (j, f) in enumerate(zip(three, fits)):
                    if not f:
                        continue
                    cu = make.node('animCurveUU', '{}_{}_{}'.format(j['ctrl'], j['key'], limb))
                    for s, v in f['keys']:
                        cmds.setKeyframe(cu, float=s, value=v * f.get('sign', 1), itt='auto', ott='auto')
                    cmds.connectAttr('{}.output3D{}'.format(read, 'xyz'[i]), cu + '.input')
                    curves[i].append(cu + '.output')
            weight = make.node('multiplyDivide', part + '_Weight_MD')
            out = make.node('multiplyDivide', part + '_Push_MD')
            for i, (j, cu) in enumerate(zip(three, curves)):
                a = 'XYZ'[i]
                cmds.connectAttr(j['ctrl'] + '.AutoPush', weight + '.input1' + a)
                amount, rule = master, spec.get('only', {}).get(j['ctrl'])
                if rule:
                    (attr, value), = rule.items()
                    on = make.node('condition', '{}_{}_On_COND'.format(j['ctrl'], j['key']), operation=0, secondTerm=value,
                                   colorIfTrueR=1, colorIfFalseR=0)
                    cmds.connectAttr('{}.{}'.format(j['ctrl'], attr), on + '.firstTerm')
                    if master:
                        cmds.connectAttr(master, on + '.colorIfTrueR')
                    amount = on + '.outColorR'
                if amount:
                    cmds.connectAttr(amount, weight + '.input2' + a)
                src = cu[0]
                if j['how'] == 'max':
                    for k, other in enumerate(cu[1:]):
                        big = make.node('condition', '{}_Max{}_COND'.format(j['ctrl'], k), operation=2)
                        cmds.connectAttr(src, big + '.firstTerm')
                        cmds.connectAttr(other, big + '.secondTerm')
                        cmds.connectAttr(src, big + '.colorIfTrueR')
                        cmds.connectAttr(other, big + '.colorIfFalseR')
                        src = big + '.outColorR'
                elif len(cu) > 1:
                    add = make.node('plusMinusAverage', '{}_{}_Sum_PMA'.format(j['ctrl'], j['key']))
                    for k, p in enumerate(cu):
                        cmds.connectAttr(p, '{}.input1D[{}]'.format(add, k))
                    src = add + '.output1D'
                cmds.connectAttr(src, out + '.input1' + a)
                cmds.connectAttr(weight + '.output' + a, out + '.input2' + a)
                done[j['ctrl'], j['key']] = out + '.output' + a
        # the garment moves as a whole: swing totals grow down the chain, each control adds its share
        swing = spec.get('swing', {}).get(main)
        share = {}
        if swing:
            amount = [.55, .25, .15, .05] if len(ctrls) == 4 else [1. / len(ctrls)] * len(ctrls)
            for g in range(0, len(ctrls), 3):
                part = '{}_{}'.format(tag, 'ABCDEFGH'[g // 3])
                lean, turn = [], []
                for c, k in zip(ctrls[g:g + 3], amount[g:g + 3]):
                    m = _turns(c)
                    tip = [x for x in ctrls if x != c]
                    a, b = cmds.xform(ctrls[0], q=True, ws=True, t=True), cmds.xform(ctrls[-1], q=True, ws=True, t=True)
                    down = [y - x for x, y in zip(a, b)] if tip else [0, -1, 0]
                    l = max(_dot(down, down) ** .5, 1e-9)
                    down = [v / l for v in down]
                    h = [v * (-1 if hinge.startswith('-') else 1) for v in m['xyz'.index(hinge[-1])]]
                    s = m['xyz'.index(side)] if side else [0, 0, 0]
                    out_way, side_way = _cross(h, down), _cross(s, down)
                    around = _cross([0, 1, 0], out_way)
                    lean.append([-k, -k * _dot(out_way, swing['front']), -k * _dot(out_way, swing['side'])])
                    turn.append([k * (1 if _dot(side_way, around) > 0 else -1), k * _dot(side_way, swing['front']), k * _dot(side_way, swing['side'])])
                for key, rows, first in (('Lean', lean, 'Flare'), ('Side', turn, 'Swirl')):
                    if key == 'Side' and not side:
                        continue
                    vp = make.node('vectorProduct', '{}_Swing{}_VP'.format(part, key), operation=3)
                    for a, at in zip('XYZ', (first, 'SwingFront', 'SwingSide')):
                        cmds.connectAttr('{}.{}'.format(main, at), vp + '.input1' + a)
                    make.columns(vp, 'matrix', rows)
                    for i, c in enumerate(ctrls[g:g + 3]):
                        share[c, key] = vp + '.output' + 'XYZ'[i]
        # things that hang over a garment lean out with it, but never into it
        rides = chain.get('rides')
        if rides:
            how, m, k = spec['swing'][rides['main']], _turns(ctrls[0]), rides.get('amount', .8)
            h = [v * (-1 if hinge.startswith('-') else 1) for v in m['xyz'.index(hinge[-1])]]
            out_way = _cross(h, [0, -1, 0])
            vp = make.node('vectorProduct', tag + '_Rides_VP', operation=1,
                           input2=[-k, -k * _dot(out_way, how['front']), -k * _dot(out_way, how['side'])])
            for a, at in zip('XYZ', ('Flare', 'SwingFront', 'SwingSide')):
                cmds.connectAttr('{}.{}'.format(rides['main'], at), vp + '.input1' + a)
            stop = make.node('clamp', tag + '_Rides_Clamp', minR=-120, maxR=0)
            cmds.connectAttr(vp + '.outputX', stop + '.inputR')
            share[ctrls[0], 'Lean'] = stop + '.outputR'
        before = None
        for c, g in zip(ctrls, groups):
            # own lean - lean of the control above - swing (its matrix is negative). The first
            # one always has to exist, or the node subtracts from the next
            lean = make.node('plusMinusAverage', c + '_Lean_PMA', operation=2)
            cmds.setAttr(lean + '.input1D[0]', 0)
            for i, p in enumerate((done.get((c, 'Lean')), before, share.get((c, 'Lean')))):
                if p:
                    cmds.connectAttr(p, '{}.input1D[{}]'.format(lean, i))
            before = done.get((c, 'Lean'))
            plug = lean + '.output1D'
            if hinge.startswith('-'):
                neg = make.node('multiplyDivide', c + '_Flip_MD', input2X=-1)
                cmds.connectAttr(plug, neg + '.input1X')
                plug = neg + '.outputX'
            cmds.connectAttr(plug, '{}.r{}'.format(g, hinge[-1]))
            sides = [p for p in (done.get((c, 'Side')), share.get((c, 'Side'))) if p]
            if side and sides:
                add = make.node('plusMinusAverage', c + '_Side_PMA')
                for i, p in enumerate(sides):
                    cmds.connectAttr(p, '{}.input1D[{}]'.format(add, i))
                cmds.connectAttr(add + '.output1D', '{}.r{}'.format(g, side))
            made.append(g)
    return made


def build_file(path):
    with open(path) as f:
        data = json.load(f)
    out = []
    for spec in (data if isinstance(data, list) else [data]):
        out += build(spec)
    return out
