"""A skirt that clears the legs, or hair and a beard that clear the chest, start to finish.

cloth_push has the pieces. This runs them in the order that works, over a grid of poses:

    from Mutant_Tools.Dev.MayaMCP import cloth_fit, cloth_push

    # 1. in Maya, rig at rest
    cloth_fit.export('C:/temp/skirt.json', space='Spine_Root_Bnd', bodies=['body_geo'],
                     limbs={'L': ['thigh_l', 'calf_l', 'foot_l'], 'R': ['thigh_r', 'calf_r', 'foot_r']},
                     layers=[dict(mesh='skirt_geo', main='Skirt_Ctrl',
                                  chains=[['L_SkirtFr_A_Ctrl', 'L_SkirtFr_B_Ctrl'], ...])])

    # 2. outside Maya, with any Python that has numpy and scipy. It uses all cores
    python Dev/MayaMCP/cloth_fit.py C:/temp/skirt.json

    # 3. in Maya again, rig at rest
    cloth_push.build_file('C:/temp/skirt_push.json')

See CLOTH_PUSH.md.
"""
import json
import os
import sys
import time

if __name__ == '__main__':          # one thread per process: the poses are shared out instead
    os.environ.setdefault('OMP_NUM_THREADS', '1')
    os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')

try:
    from . import cloth_push as cp
except ImportError:
    import cloth_push as cp
np = cp.np

#: the settings were tuned on a character whose thigh and shin are this long together. Others are
#: scaled to it while solving, so `thick` and the rest mean the same on a toy and on a giant
LIMB_LENGTH = 65.
#: a limb goes through the cloth when it moves further than its own radius from one pose to the next
STEP = 5.
#: the poses. The first number of a pose sweeps from low to high, the other three make the rows:
#:   limb  forward; outward, bend of the middle joint, twist
#:   turn  pitch; yaw, roll, opening (0..1 of `open`)
GRIDS = {
    'limb': dict(sweep=(-50, 100, 10),
                 rows=[(o, b, 0) for o in (-15, 0, 20, 40, 60) for b in (0, 30, 60, 90, 120)] +
                      [(o, b, t) for o in (0, 20) for b in (50, 90) for t in (-35, 35)]),
    'turn': dict(sweep=(-40, 30, 10),
                 rows=[(y, 0, j) for y in (-60, -40, -20, 0, 20, 40, 60) for j in (0, .5, 1)] +
                      [(y, r, 0) for y in (-30, 0, 30) for r in (-25, 25)]),
}
#: what `Drape.solve` gets for each kind, unless a layer says otherwise
SETTINGS = {
    'limb': dict(thick=1., most=88., least=0.),
    'turn': dict(thick=.8, most=70., least=0., stretch=.4, squash=.05, side=.3, hang=.05, spread=.05, bend=.045),
}
REST_WEIGHT = 12.                   # the rest pose has to stay at zero, whatever the others want


# ---------------------------------------------------------------- poses

def unit(v):
    v = np.asarray(v, float)
    return v / max(np.linalg.norm(v), 1e-9)


def limb_moves(points, pose):
    """[upper, lower]: 4x4 moves of a limb that hangs from points[0] (hip, knee, ankle). For a character that
    faces +Z with Y up. Forward lifts the knee, outward spreads the legs, bend takes the heel back"""
    hip, knee = np.asarray(points[0], float), np.asarray(points[1], float)
    forward, out, bend, twist = pose
    s = 1. if hip[0] >= 0 else -1.
    turn = cp.rotation((0, 1, 0), twist * s).dot(cp.rotation((-1, 0, 0), forward)).dot(cp.rotation((0, 0, 1), out * s))
    upper = cp.about(hip, turn)
    return [upper, cp.about(knee, cp.rotation((1, 0, 0), bend)).dot(upper)]


def turn_moves(pivots, joint, pose):
    """4x4 move of something at the end of a neck. pivots: [(point, share of the turn), ...] from the base up,
    joint: where the last number of the pose opens it (a jaw), in degrees"""
    pitch, yaw, roll, opened = pose
    m = np.eye(4)
    for point, share in pivots:
        r = cp.rotation((0, 1, 0), yaw * share).dot(cp.rotation((1, 0, 0), pitch * share))
        m = cp.about(point, r.dot(cp.rotation((0, 0, 1), roll * share))).dot(m)
    return cp.about(joint, cp.rotation((1, 0, 0), opened)).dot(m)


def natural(kind, pose):
    """how much a pose counts when the curves cannot please them all: far ends and odd mixes less"""
    a, b, c, d = pose
    w = 1.
    if kind == 'limb':
        w *= .4 if a <= -50 else .6 if a >= 90 else 1.
        w *= .5 if b >= 60 else .8 if b < 0 else 1.
        w *= .35 if (c <= 0 and a >= 60) or (c >= 120 and a <= -30) else 1.      # straight kick, heel to the back of a leg that is behind
        w *= .7 if d else 1.
    else:
        w *= .6 if abs(b) > 50 else 1.
        w *= .7 if c else 1.
    return w


def hinge_of(matrix, down, outward):
    """(hinge, side): the local axes that swing something that hangs along `down` outward and sideways.
    A minus sign means that turning the other way goes outward"""
    axes = np.asarray(matrix, float)[:3, :3]
    down = unit(down)
    outward = unit(outward - down * np.dot(outward, down))
    want = np.cross(down, outward)
    fit = axes.dot(want) / np.linalg.norm(axes, axis=1)
    k = int(np.argmax(abs(fit)))
    rest = [i for i in range(3) if i != k]
    s = max(rest, key=lambda i: abs(np.dot(unit(axes[i]), outward)))
    return ('-' if fit[k] < 0 else '') + 'xyz'[k], 'xyz'[s]


# ---------------------------------------------------------------- what the file holds

def _dense(pairs, count):
    out = np.zeros(count)
    out[np.asarray(pairs[0], int)] = pairs[1]
    return out


def _thin(points, limit):
    """ids of at most about `limit` points, spread evenly"""
    if len(points) <= limit:
        return np.arange(len(points))
    size = (points.max(0) - points.min(0)).max() / 200.
    while True:
        _, ids = np.unique(np.floor(points / size).astype(int), axis=0, return_index=True)
        if len(ids) <= limit:
            return np.sort(ids)
        size *= 1.15


class Scene(object):
    """What `export` wrote, ready to solve. data: the loaded json"""

    def __init__(self, data, most_points=14000):
        self.data = data
        self.movers = data['movers']
        lengths = [np.linalg.norm(np.subtract(m['points'][1], m['points'][0])) +
                   np.linalg.norm(np.subtract(m['points'][2], m['points'][1])) for m in self.movers if m['kind'] == 'limb']
        self.scale = data.get('scale') or (LIMB_LENGTH / float(np.mean(lengths)) if lengths else 1.)
        k = self.scale
        self.core = np.asarray(data['core'], float) * k
        for m in self.movers:
            for key in ('points', 'point'):
                if key in m:
                    m[key + '_'] = np.asarray(m[key], float) * k
            if 'pivots' in m:
                m['pivots_'] = [(np.asarray(p, float) * k, share) for p, share in m['pivots']]
        self.bodies = []
        share = most_points // max(len(data['bodies']), 1)
        for b in data['bodies']:
            p = np.asarray(b['points'], float) * k
            held = {g: _dense(w, len(p)) for g, w in b['groups'].items()}
            held['still'] = np.maximum(0, 1 - sum(held.values(), np.zeros(len(p))))
            solid = cp.Solid(p, b['faces'], held)
            use = np.zeros(len(p), bool)
            use[b['use']] = True
            use = np.r_[use, use[cp.triangles(b['faces'])].all(1)]
            if self.movers[0]['kind'] == 'turn':        # what faces the body is an inner layer: hair would end up between the two
                r = solid.points - self.core
                r[:, 1] = 0
                use &= (solid.normals * r).sum(1) > -.25 * np.linalg.norm(r, axis=1)
            ids = np.where(use)[0]
            ids = ids[_thin(solid.points[ids], share)]
            solid.points, solid.normals, solid.weights = solid.points[ids], solid.normals[ids], solid.weights[ids]
            self.bodies.append(solid)
        self.layers = [self._layer(d, k) for d in data['layers']]
        below = self._bodies(self.movers[0], (0, 0, 0, 0))
        for l in self.layers:
            l['rest'] = l['drape'].rest_depth(below)
            below = cp.join(below, l['drape'].cloud(np.zeros(l['drape'].count)))

    def _layer(self, d, k):
        p = np.asarray(d['points'], float) * k
        weights = {c: _dense(w, len(p)) for c, w in d['weights'].items()}
        matrices = {c: np.asarray(m, float).reshape(4, 4).copy() for c, m in d['matrices'].items()}
        for m in matrices.values():
            m[3, :3] *= k
            if np.linalg.det(m[:3, :3]) < 0:            # mirrored with a negative scale: it turns the other way
                m[:3, :3] *= -1
        hinges, sides = {}, {}
        for chain in d['chains']:
            held = sum(weights[c] for c in chain)
            if held.max() <= .02:
                raise ValueError('{}: no points follow {}'.format(d['name'], ', '.join(chain)))
            middle = np.average(p, axis=0, weights=held)
            top, last = matrices[chain[0]][3, :3], matrices[chain[-1]][3, :3]
            away = (middle + top) * .5 - self.core
            away[1] = 0
            for c in chain:
                h, s = hinge_of(matrices[c], (last if len(chain) > 1 else middle) - top, away)
                hinges[c] = d.get('hinge') or h
                if c == chain[0]:
                    sides[c] = d['side'] if 'side' in d else s if len(chain) > 1 else None
        side = sides if all(sides.values()) else None
        kind = self.movers[0]['kind']
        settings = dict(SETTINGS[kind], beside=[(i, i + 1) for i in range(len(d['chains']) - 1)] +
                        ([(len(d['chains']) - 1, 0)] if d.get('closed') else []))
        settings.update(d.get('settings') or {})
        drape = cp.Drape(p, d['faces'], weights, d['chains'], matrices, hinge=hinges, side=side,
                         core=(self.core, (0, 1, 0)) if d.get('around', len(d['chains']) > 1) else None)
        return dict(d, drape=drape, hinges=hinges, side=side, settings=settings)

    # ---- one pose
    def _bodies(self, mover, pose):
        if mover['kind'] == 'limb':
            mv = limb_moves(mover['points_'], pose)
            mv = {mover['name'] + '|upper': mv[0], mover['name'] + '|lower': mv[1]}
            return cp.join(*[b.posed(mv) for b in self.bodies])
        # the cloth rides what turns: seen from there, the body moves the other way
        m = np.linalg.inv(self._turned(mover, pose))
        return (np.concatenate([b.points for b in self.bodies]).dot(m[:3, :3]) + m[3, :3],
                np.concatenate([b.normals for b in self.bodies]).dot(m[:3, :3]))

    def _turned(self, mover, pose):
        return turn_moves(mover['pivots_'], mover['point_'], tuple(pose[:3]) + (pose[3] * mover.get('open', 0),))

    def reading(self, mover, pose):
        """the 6 numbers the curves read, as the rig will"""
        if mover['kind'] == 'limb':
            upper, lower = limb_moves(mover['points_'], pose)
            hip, knee, ankle = mover['points_']
            k = knee.dot(upper[:3, :3]) + upper[3, :3]
            a = ankle.dot(lower[:3, :3]) + lower[3, :3]
            return np.r_[unit(k - hip), unit(a - k)]
        m = self._turned(mover, pose)[:3, :3]
        return np.r_[m[2], m[1]]

    def solve(self, mover, pose, last=None):
        """{layer: angles} from the inside out, every layer pushed by all below. last: the answer of a pose close by"""
        cloud, out = self._bodies(mover, pose), {}
        for l in self.layers:
            x = l['drape'].solve(cloud, (last or {}).get(l['name']), rest_depth=l['rest'], **l['settings'])
            out[l['name']] = x
            cloud = cp.join(cloud, l['drape'].cloud(x))
        return out

    def check(self, mover, pose, angles, again=True, trust=.1):
        """What these angles leave inside, (deepest, share deeper than 1) of every layer, and the closest answer that
        clears. Without `again` no new answer: what each layer would have inside if only that one did not move"""
        cloud, out, left = self._bodies(mover, pose), {}, {}

        def inside(d, x, l):
            deep = d.left_inside(x, cloud, l['rest'])
            return float(deep.max()), float((deep > 1).mean())

        for l in self.layers:
            d, x = l['drape'], angles[l['name']]
            left[l['name']] = inside(d, x, l)
            if not again:
                out[l['name']] = inside(d, np.zeros(d.count), l)
            else:
                how = dict(dict(hang=.012), **dict(l['settings'], rounds=7, trust=trust))
                out[l['name']] = d.solve(cloud, x, rest_depth=l['rest'], prefer=x, **how)
            cloud = cp.join(cloud, d.cloud(x))
        return out, left


# ---------------------------------------------------------------- the grid, on all cores

_NOW = {}


def _open(path):
    with open(path) as f:
        _NOW['scene'] = Scene(json.load(f))


def _row(job):
    """one row of the grid, walked in small steps from the rest pose"""
    which, row, sweep, step = job
    scene = _NOW['scene']
    mover, low, high, each = scene.movers[which], sweep[0], sweep[1], sweep[2]
    degrees = np.array([1, 1, 1, 1 if mover['kind'] == 'limb' else mover.get('open', 0)])

    def go(a, b, last):
        far = float((abs(np.subtract(b, a)) * degrees).max())
        n = max(1, int(np.ceil(far / step)))
        for i in range(1, n + 1):
            last = scene.solve(mover, tuple(np.asarray(a) + np.subtract(b, a) * i / n), last)
        return last

    start = (0,) + tuple(row)
    base = go((0, 0, 0, 0), start, None)
    out = [(which, start, base)]
    for end in (high, low):
        last, at = base, 0
        while at != end:
            to = at + float(np.clip(end - at, -each, each))
            last = go((at,) + tuple(row), (to,) + tuple(row), last)
            out.append((which, (to,) + tuple(row), last))
            at = to
    return out


def _check(job):
    which, pose, angles, again = job
    return _NOW['scene'].check(_NOW['scene'].movers[which], pose, angles, again)


class _Here(object):
    """the pool for one process"""

    def map(self, fn, jobs, chunk=1):
        return [fn(j) for j in jobs]

    def close(self):
        pass


def _curve(job):
    """one unknown: readings and angles of the poses, how much each counts, the reading at rest, and the most it
    may turn (None for the sideways ones, which go both ways)"""
    x, y, w, rest, most = job
    if most is not None:
        return cp.zero_at(cp.fit_push(x, np.minimum(y, most), w), rest)
    fits = [dict(cp.fit_push(x, y * s, w, under=1.), sign=s) for s in (1., -1.)]          # whichever sign rises better
    return cp.zero_at(min(fits, key=lambda f: f['error']), rest, True)


def _curves(scene, found, weights, pool):
    """{(mover, layer, unknown): fit}"""
    keys, jobs = [], []
    for w, mover in enumerate(scene.movers):
        mine = [i for i, f in enumerate(found) if f[0] == w]
        rest = scene.reading(mover, (0, 0, 0, 0))
        x = np.r_[np.array([scene.reading(mover, found[i][1]) for i in mine]), rest[None]]
        ww = np.r_[weights[mine], REST_WEIGHT]
        for l in scene.layers:
            joints = len(l['drape'].joints)
            for k in range(l['drape'].count):
                y = np.r_[[found[i][2][l['name']][k] for i in mine], 0.]
                if abs(y).max() >= 3:
                    keys.append((w, l['name'], k))
                    jobs.append((x, y, ww, rest, l['settings']['most'] if k < joints else None))
    return dict(zip(keys, pool.map(_curve, jobs, 1)))


def _read(scene, fits, which, pose):
    """{layer: angles} the rig will make"""
    r = scene.reading(scene.movers[which], pose)
    out = {l['name']: np.zeros(l['drape'].count) for l in scene.layers}
    for (w, name, k), f in fits.items():
        if w == which:
            out[name][k] = cp.read_push(f, r)[0]
    return out


def _table(results, weights):
    """the average of {layer: (deepest, share)} over the poses"""
    return {k: tuple(float(np.average([r[k][i] for r in results], weights=weights)) for i in (0, 1)) for k in results[0]}


def fit(path, out=None, workers=None, rounds=4, grid=None, log=print):
    """Solves the poses, makes the curves and writes what cloth_push.build_file needs.

    rounds   how often curves and poses are pulled together. One curve per control cannot follow every
             pose exactly; solving again close to what the curves say finds answers they can follow
    grid     {'sweep': (low, high, step), 'rows': [...]}, see GRIDS
    workers  processes; 1 stays in this one, which is the only way inside Maya (and slow: use a Python outside)
    Returns the spec and {layer: ((deepest, share deeper than 1) without its push, (the same) with it)}, averaged over
    the poses and measured against the rest pose. The layers below are pushed in both.
    """
    began = time.time()
    _open(path)
    scene = _NOW['scene']
    grid = dict(GRIDS[scene.movers[0]['kind']], **grid or {})
    workers = workers or max(1, (os.cpu_count() or 2) - 2)
    if workers > 1:
        from multiprocessing import Pool
        pool = Pool(workers, initializer=_open, initargs=(path,))
    else:
        pool = _Here()
    try:
        jobs = [(w, row, grid['sweep'], STEP) for w, m in enumerate(scene.movers) for row in grid['rows']
                if m['kind'] == 'limb' or m.get('open') or not row[2]]
        found = [f for rows in pool.map(_row, jobs, 1) for f in rows]
        kinds = [m['kind'] for m in scene.movers]
        weights = np.array([natural(kinds[f[0]], f[1]) for f in found])
        log('{} poses, {:.0f} s'.format(len(found), time.time() - began))
        for n in range(rounds + 1):
            fits = _curves(scene, found, weights, pool)
            made = [_read(scene, fits, f[0], f[1]) for f in found]
            results = pool.map(_check, [(f[0], f[1], m, n < rounds) for f, m in zip(found, made)], 8)
            after = _table([r[1] for r in results], weights)
            log('round {}, {:.0f} s: '.format(n, time.time() - began) +
                ', '.join('{} {:.1f} deep, {:.1%} over 1'.format(k, *v) for k, v in after.items()))
            if n < rounds:
                found = [(f[0], f[1], r[0]) for f, r in zip(found, results)]
        before = _table([r[0] for r in results], weights)
    finally:
        pool.close()
    made = spec(scene, fits)
    out = out or os.path.splitext(path)[0] + '_push.json'
    with open(out, 'w') as f:
        json.dump(made, f, indent=0)
    report = {k: (before[k], after[k]) for k in after}
    for k, (b, a) in report.items():
        log('{}: without push {:.1f} deep and {:.1%} of it over 1, with push {:.1f} and {:.1%}'.format(k, *(b + a)))
    log('{} curves in {}'.format(len(fits), out))
    return made, report


def spec(scene, fits):
    """the curves as cloth_push.build reads them"""
    data = scene.data

    def of(layer, k):
        return {m['name']: {a: fits[w, layer, k][a] for a in ('direction', 'keys', 'sign') if a in fits[w, layer, k]}
                for w, m in enumerate(scene.movers) if (w, layer, k) in fits}

    chains, only, mains = [], {}, []
    for l in scene.layers:
        d = l['drape']
        for c, chain in enumerate(l['chains']):
            hinge = {l['hinges'][j] for j in chain}
            if len(hinge) > 1:
                raise ValueError('the controls of {} do not hinge on one axis: {}'.format(', '.join(chain), l['hinges']))
            one = dict(ctrls=chain, hinge=hinge.pop(), push=[of(l['name'], d.at[j]) for j in chain])
            if l['side']:
                one.update(side=l['side'][chain[0]], side_push=of(l['name'], len(d.joints) + c))
            if l.get('main'):
                one.update(main=l['main'], master=data['name'])
                mains.append(l['main'])
            if l.get('rides'):
                one['rides'] = l['rides']
            chains.append(one)
            only.update({j: l['only'] for j in chain if l.get('only')})
    readings = {m['name']: m['readers'] for m in scene.movers}
    swing = {m: dict(front=[0, 0, 1], side=[1, 0, 0]) for m in mains}
    return cp.as_spec(data['name'], data['space'], readings, chains, swing=swing, only=only)


# ---------------------------------------------------------------- Maya side

def _short(node):
    return node.split('|')[-1]


def _under(joint):
    from maya import cmds
    return {_short(j) for j in [joint] + (cmds.listRelatives(joint, ad=True, f=True, type='joint') or [])}


def _above(joint):
    from maya import cmds
    return {_short(p) for p in (cmds.ls(joint, l=True) or [''])[0].split('|')[1:-1]}


def _point(node):
    from maya import cmds
    return [round(v, 5) for v in cmds.xform(node, q=True, ws=True, t=True)]


def _read_mesh(mesh):
    """points, faces and {joint: [ids, weights]} ({} when it has no skinCluster)"""
    from maya import cmds
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma
    path = om.MSelectionList().add(mesh).getDagPath(0).extendToShape()
    fn = om.MFnMesh(path)
    points = [[round(p.x, 4), round(p.y, 4), round(p.z, 4)] for p in fn.getPoints(om.MSpace.kWorld)]
    counts, ids = fn.getVertices()
    faces, k, ids = [], 0, list(ids)
    for c in counts:
        faces.append(ids[k:k + c])
        k += c
    skin = cmds.ls(cmds.listHistory(mesh, pdo=True) or [], type='skinCluster')
    if not skin:
        return points, faces, {}
    sk = oma.MFnSkinCluster(om.MSelectionList().add(skin[0]).getDependNode(0))
    comp = om.MFnSingleIndexedComponent()
    obj = comp.create(om.MFn.kMeshVertComponent)
    comp.setCompleteData(len(points))
    flat, count = sk.getWeights(path, obj)
    names = [_short(p.partialPathName()) for p in sk.influenceObjects()]
    out = {}
    for k, name in enumerate(names):
        column = [flat[i * count + k] for i in range(len(points))]
        on = [i for i, w in enumerate(column) if w > 1e-4]
        if on:
            out[name] = [on, [round(column[i], 5) for i in on]]
    return points, faces, out


def joint_of(ctrl, influences):
    """the influence a control moves: the same name with another ending"""
    base = ctrl[:-5] if ctrl.endswith('_Ctrl') else ctrl
    for end in ('_Skl', '_Bnd', '_Jnt', ''):
        if base + end in influences:
            return base + end
    return None


def _grouped(weights, groups, count):
    """{group: [ids, weights]} of the joints in each group"""
    out = {}
    for name, joints in groups.items():
        total = {}
        for j in joints:
            for i, w in zip(*weights.get(j, ([], []))):
                total[i] = total.get(i, 0.) + w
        if total:
            out[name] = [sorted(total), [round(total[i], 5) for i in sorted(total)]]
    return out


def export(path, space, layers, bodies, limbs=None, turn=None, readers=None, still=(), core=None, scale=None, name=None):
    """Writes everything `fit` needs. The rig has to be in its rest pose.

    space    the joint that carries the cloth (hips for a skirt; chest for hair, which the head carries over it)
    limbs    {'L': [hip, knee, ankle], 'R': [...]}: joints of the skin of the bodies. Everything below the hip moves
             with the thigh, everything below the knee with the shin
    turn     {'Head': {'joint': what carries the cloth, 'pivots': [[neck, .35], [head, .65]], 'open': 20}} instead of
             limbs, for hair and beards. open: degrees the joint itself opens (a jaw), 0 when it does not
    bodies   what pushes: meshes, or {'mesh': name, 'rides': ['L', 'lower']} for something tied to a limb. Only what
             belongs to the limbs and the joints above them counts; still: more joints whose skin pushes too
    layers   what gets pushed, from the inside out:
               mesh      the skinned mesh. One without a skin follows its only control
               name      what the report calls it, default: the mesh
               chains    [[control, ...], ...], every chain from the top down, chains next to each other in order
               main      control that gets LegPush, Flare, SwingFront, SwingSide and Swirl for this garment
               closed    True when the last chain is next to the first
               rides     {'main': control, 'amount': .85}: hangs over that garment and swings out with it
               only      {attribute: value}: works only while the controls have that value (space switches)
               hinge, side   axes, when the ones found are not right. side None: never sideways, which is
                             what a single control gets
               joints    {control: joint} when the names do not match
               settings  anything Drape.solve takes: thick, most, stretch...
    readers  {'L': [joint, joint, joint]}: joints of the rig to read the directions from, when not those of limbs
    core     a point on the middle line of the body, default: the space joint
    scale    see LIMB_LENGTH
    """
    if bool(limbs) == bool(turn):
        raise ValueError('give limbs or turn')
    from maya import cmds
    movers, groups, count = [], {}, set()
    for k, joints in (limbs or {}).items():
        read = (readers or {}).get(k, joints)
        movers.append(dict(name=k, kind='limb', points=[_point(j) for j in joints], readers=[read[:2], read[1:3]]))
        lower = _under(joints[1])
        groups[k + '|lower'], groups[k + '|upper'] = lower, _under(joints[0]) - lower
        count |= _under(joints[0]) | _above(joints[0])
    for k, how in (turn or {}).items():
        read = (readers or {}).get(k, how['joint'])
        movers.append(dict(name=k, kind='turn', point=_point(how['joint']), open=how.get('open', 0),
                           pivots=[[_point(j), share] for j, share in how.get('pivots') or [[how['joint'], 1.]]],
                           readers=[[read, [0, 0, 1]], [read, [0, 1, 0]]]))
    turning = set().union(*[_under((how.get('pivots') or [[how['joint']]])[0][0]) for how in (turn or {}).values()])
    out_bodies = []
    for b in bodies:
        b = b if isinstance(b, dict) else dict(mesh=b)
        points, faces, weights = _read_mesh(b['mesh'])
        everything = list(range(len(points)))
        if b.get('rides'):
            held, use = {'|'.join(b['rides']): [everything, [1.] * len(points)]}, everything
        else:
            if not weights:
                raise ValueError('{} has no skinCluster: say what it rides'.format(b['mesh']))
            mine = (count | set(still)) if limbs else set(weights) - turning
            held = _grouped(weights, groups, len(points)) if limbs else {}
            total = [0.] * len(points)
            for j in mine:
                for i, w in zip(*weights.get(j, ([], []))):
                    total[i] += w
            use = [i for i in everything if total[i] > .5]
        if not use:
            raise ValueError('nothing of {} is on the joints that push'.format(b['mesh']))
        out_bodies.append(dict(name=b['mesh'], points=points, faces=faces, groups=held, use=use))
    out_layers, meshes = [], [l['mesh'] for l in layers]
    for l in layers:
        points, faces, weights = _read_mesh(l['mesh'])
        ctrls = [c for chain in l['chains'] for c in chain]
        held = {}
        for c in ctrls:
            j = (l.get('joints') or {}).get(c) or joint_of(c, weights)
            if weights and j not in weights:
                raise ValueError('{}: no influence for {} (give joints)'.format(l['mesh'], c))
            held[c] = weights[j] if weights else [list(range(len(points))), [1.] * len(points)]
        if not weights and len(ctrls) > 1:
            raise ValueError('{} has no skinCluster and more than one control'.format(l['mesh']))
        rows = {}
        for c in ctrls:
            m = cmds.xform(c, q=True, ws=True, m=True)
            size = [sum(v * v for v in m[r * 4:r * 4 + 3]) ** .5 for r in range(3)]
            rows[c] = [m[i] / size[i // 4] if i // 4 < 3 and i % 4 < 3 else m[i] for i in range(16)]
        out_layers.append(dict({k: v for k, v in l.items() if k not in ('mesh', 'joints')}, points=points, faces=faces,
                               name=l.get('name') or _short(l['mesh']) + ('_' + ctrls[0] if meshes.count(l['mesh']) > 1 else ''),
                               weights=held, matrices=rows))
    data = dict(name=name or ('LegPush' if limbs else 'HeadPush'), space=space, core=core or _point(space), scale=scale,
                movers=movers, bodies=out_bodies, layers=out_layers)
    with open(path, 'w') as f:
        json.dump(data, f)
    return path


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit('python cloth_fit.py exported.json [workers]')
    fit(sys.argv[1], workers=int(sys.argv[2]) if len(sys.argv) > 2 else None, log=lambda text: print(text, flush=True))
