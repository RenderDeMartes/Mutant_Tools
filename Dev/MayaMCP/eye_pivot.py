"""Where an eyeball turns: the middle of its centre edge.

Eyeballs are seldom perfect balls. They are squashed, cut open at the back or carry a bulge for the cornea, and then the
middle of the bounding box, or a cluster on the whole ball, lies beside the point it should turn about: the eye slides in
its socket when it looks around. By hand you put a cluster on the centre edge, the loop around the widest part of the
ball, square to where the eye looks. This finds that loop and its middle.

    from Mutant_Tools.Dev.MayaMCP import eye_pivot
    eye = eye_pivot.find('L_eye_geo')                       the mesh is the eyeball
    eye = eye_pivot.find('head_geo', near='L_Eye_Guide')    the eyeball is one piece of a bigger mesh
    eye = eye_pivot.find('L_eye_geo', look=(0, 0, 1))       where it looks: a direction, a node or a point of the pupil
    eye = eye_pivot.picked()                                the loop you selected yourself

    eye['center'], eye['axis'], eye['radius']
    eye_pivot.gaps(eye, ['L_Eye_Ctrl', 'L_Eye_Skl'])        how far these pivots are from it
    eye_pivot.place(eye, 'L_Eye_Guide')                     moves a guide there, its children stay
    eye_pivot.show(eye)                                     a locator in the middle and the loop selected

A ball with poles has loops in one direction only and needs no `look`. One made from a cube has them in three, there you
have to say it. A ball without loops (triangles, a sculpt) is cut in slices square to `look`, the widest slice counts.
What is left of a ball that was cut in front of its middle has no centre edge: the pivot is then where the front is
equally far away, eye['cut'] is True. Ask in the rest pose, everything is in world space. Needs numpy.
"""
import numpy as np

try:
    from . import skin_diffuse as sd
except ImportError:         # loaded as a plain module
    import skin_diffuse as sd

FACING = .85        # a loop belongs to the look direction up to about 30 degrees beside it


# ------------------------------------------------------------------------------------------------- plain geometry

def edge_loops(faces):
    """closed edge loops as lists of point ids: straight on through points with four edges, and along open borders"""
    sides, near = {}, {}
    for i, f in enumerate(faces):
        for a, b in zip(f, f[1:] + f[:1]):
            sides.setdefault((min(a, b), max(a, b)), set()).add(i)
            near.setdefault(a, set()).add(b)
            near.setdefault(b, set()).add(a)

    def of(a, b):
        return sides[min(a, b), max(a, b)]

    def after(a, b):
        """the point that follows on a-b"""
        own, ends = of(a, b), [c for c in near[b] if len(of(b, c)) == 1]
        if len(own) == 1:
            ways = [c for c in ends if c != a]
        else:
            ways = [c for c in near[b] if not own & of(b, c)] if len(near[b]) == 4 and not ends else []
        return ways[0] if len(ways) == 1 else None

    seen, loops = set(), []
    for edge in sides:
        if edge in seen:
            continue
        path, c = list(edge), None
        while len(path) <= len(sides):
            c = after(path[-2], path[-1])
            if c is None or (path[-1], c) == edge:
                break
            path.append(c)
        seen.update((min(a, b), max(a, b)) for a, b in zip(path, path[1:]))
        path.pop()          # the first point again
        if c is not None and len(set(path)) == len(path) > 3:
            loops.append(path)
    return loops


def ring(a, b):
    """middle, area vector (it points along the axis) and radius of a closed ring of pieces a[i]-b[i]"""
    size = np.linalg.norm(b - a, axis=1)
    middle = ((a + b) / 2 * size[:, None]).sum(0) / size.sum()
    return middle, np.cross(a - middle, b - middle).sum(0) / 2, float(np.linalg.norm(a - middle, axis=1).mean())


def cut(points, tris, axis, height):
    """the pieces (a, b) of the ring where the plane at `height` along `axis` goes through the triangles"""
    p = points[tris]
    d = p @ axis - height
    up, down = [(d < 0) & (np.roll(d, -1, 1) >= 0), (d >= 0) & (np.roll(d, -1, 1) < 0)]
    hit = up.any(1)
    out = []
    for way in (up, down):
        i, j = np.nonzero(hit)[0], way[hit].argmax(1)
        k = (j + 1) % 3
        t = d[i, j] / (d[i, j] - d[i, k])
        out.append(p[i, j] + (p[i, k] - p[i, j]) * t[:, None])
    return out


def widest_slice(points, tris, axis):
    """ring() of the widest cut square to `axis`"""
    h = points @ axis
    low, high, best = h.min(), h.max(), None
    for _ in range(3):
        step = (high - low) / 40
        for x in low + step * (np.arange(40) + .5):
            a, b = cut(points, tris, axis, x)
            if len(a) > 2:
                r = ring(a, b)
                if best is None or r[1] @ r[1] > best[0][1] @ best[0][1]:
                    best = r, x
        low, high = best[1] - step, best[1] + step
    return best[0]


def middle(points, faces, look=None):
    """dict(center, axis, radius, loop, cut) of one ball. look: a direction, needed when its loops run several ways"""
    points = np.asarray(points, float)
    loops = [np.array(x) for x in edge_loops(faces)]
    rings = [ring(points[x], points[np.roll(x, -1)]) for x in loops]
    area = np.array([np.linalg.norm(r[1]) for r in rings])
    big = [i for i in range(len(rings)) if area[i] > .3 * area.max()]
    if look is None:
        if not big:
            raise ValueError('no closed edge loop on this ball: say where it looks')
        axis = _unit(rings[int(area.argmax())][1])
        if any(abs(_unit(rings[i][1]) @ axis) < FACING for i in big):
            raise ValueError('the edge loops of this ball run in several directions: say where it looks')
        # both ends are alike: the front of the character is +Z, else its outside
        if (axis[2] if abs(axis[2]) > .3 else axis[0] * points[:, 0].mean()) < 0:
            axis = -axis
    else:
        axis = _unit(look)
    big = [i for i in big if abs(_unit(rings[i][1]) @ axis) > FACING]
    if big:
        # an even number of loops has two in the middle, the center is then between them
        big = [i for i in big if area[i] > .995 * max(area[big])]
        loop = [int(k) for i in big for k in loops[i]]
        center, radius = np.mean([rings[i][0] for i in big], 0), float(np.mean([rings[i][2] for i in big]))
        axis = _unit(sum(rings[i][1] * np.sign(rings[i][1] @ axis) for i in big))
    else:
        tris = np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])
        loop, (center, _, radius) = [], widest_slice(points, tris, axis)

    # nothing behind the ring: the ball was cut there. Its middle is as far from the front as from the sides
    q = points - center
    deep = q @ axis
    open_back = bool(deep.min() > -.05 * radius)
    if open_back:
        side = np.linalg.norm(q - np.outer(deep, axis), axis=1) > .5 * radius      # not the bulge of a cornea
        far, deep = (q[side] ** 2).sum(1), deep[side]
        center = center + axis * ((far - far.mean()) @ (deep - deep.mean())
                                  / max(2 * ((deep - deep.mean()) ** 2).sum(), 1e-9))
        radius = float(np.linalg.norm(points[side] - center, axis=1).mean())
    return dict(center=center, axis=axis, radius=radius, loop=loop, cut=open_back)


def _unit(v):
    v = np.asarray(v, float)
    return v / max(np.linalg.norm(v), 1e-12)


# ------------------------------------------------------------------------------------------------- in Maya

def _where(x):
    """world position of a node (its pivot), a component or three numbers"""
    from maya import cmds
    if not isinstance(x, str):
        return np.array(x, float)
    if '.' in x:
        return np.array(cmds.xform(x, q=True, ws=True, t=True), float).reshape(-1, 3).mean(0)
    return np.array(cmds.xform(x, q=True, ws=True, rp=True))


def _names(mesh, ids):
    """components of these points, runs as ranges"""
    ids = np.sort(np.asarray(ids, int))
    runs = np.split(ids, np.nonzero(np.diff(ids) > 1)[0] + 1) if len(ids) else []
    return ['{}.vtx[{}:{}]'.format(mesh, r[0], r[-1]) if len(r) > 1 else '{}.vtx[{}]'.format(mesh, r[0]) for r in runs]


def piece(surface, near):
    """point ids of the connected piece that lies around `near`. A big one with its middle far away loses"""
    def off(ids):
        low, high = surface.points[ids].min(0), surface.points[ids].max(0)
        return np.linalg.norm((low + high) / 2 - near) / max(np.linalg.norm(high - low), 1e-9)
    return min((ids for ids in surface.shells() if len(ids) > 7), key=off)


def find(mesh, near=None, look=None):
    """the centre edge of the eyeball `mesh`, or of the piece of it that lies around `near`

    near: a node or a position close to the middle of the eyeball. look: a direction (x, y, z), or a node or a point of
    the pupil to look at. Returns dict(mesh, center, axis, radius, loop, cut, points, box): loop and points are
    components to select, box is how far the middle of the bounding box is from the center."""
    s = sd.read_mesh(mesh)
    if near is not None:
        ids = piece(s, _where(near))
    elif s.shell.max():
        raise ValueError('{} has {} pieces: say where the eyeball is with near='.format(mesh, s.shell.max() + 1))
    else:
        ids = np.arange(s.n)
    points = s.points[ids]
    box = (points.min(0) + points.max(0)) / 2
    if isinstance(look, str):
        look = _where(look) - box
    new = {int(i): k for k, i in enumerate(ids)}
    eye = middle(points, [[new[i] for i in f] for f in s.faces if f[0] in new], look)
    eye.update(mesh=mesh, loop=_names(mesh, ids[eye['loop']]) if eye['loop'] else [], points=_names(mesh, ids),
               box=float(np.linalg.norm(box - eye['center'])))
    return _plain(eye)


def picked():
    """the same from the edge loop that is selected"""
    from maya import cmds
    edges = cmds.filterExpand(sm=32) or []
    if len(edges) < 4:
        raise ValueError('select the edge loop around the middle of the eyeball')
    ends = [cmds.ls(cmds.polyListComponentConversion(e, fe=True, tv=True), fl=True) for e in edges]
    a, b = (np.array([_where(e[k]) for e in ends]) for k in (0, 1))
    size = np.linalg.norm(b - a, axis=1)
    center = ((a + b) / 2 * size[:, None]).sum(0) / size.sum()
    axis = np.linalg.svd(np.r_[a, b] - center)[2][2]
    if (axis[2] if abs(axis[2]) > .3 else axis[0] * center[0]) < 0:
        axis = -axis
    mesh = edges[0].split('.')[0]
    s = sd.read_mesh(mesh)
    ids = np.nonzero(s.shell == s.shell[int(ends[0][0].split('[')[1][:-1])])[0]
    box = (s.points[ids].min(0) + s.points[ids].max(0)) / 2
    return _plain(dict(mesh=mesh, center=center, axis=axis, radius=np.linalg.norm(a - center, axis=1).mean(), cut=False,
                       loop=sorted({v for e in ends for v in e}), points=_names(mesh, ids),
                       box=np.linalg.norm(box - center)))


def _plain(eye):
    """numbers and lists only, so it goes through the bridge and into a file"""
    for k in ('center', 'axis'):
        eye[k] = [round(float(x), 5) for x in eye[k]]
    for k in ('radius', 'box'):
        eye[k] = round(float(eye[k]), 5)
    return eye


def gaps(eye, nodes):
    """{node: distance of its pivot from the center}"""
    return {n: round(float(np.linalg.norm(_where(n) - eye['center'])), 4)
            for n in ([nodes] if isinstance(nodes, str) else nodes)}


def place(eye, nodes):
    """moves guides to the center, what is under them stays. Before the build: a control in a finished rig keeps its
    place through its block"""
    try:
        from .guide_fit import put_keep_children
    except ImportError:
        from guide_fit import put_keep_children
    for n in [nodes] if isinstance(nodes, str) else nodes:
        put_keep_children(n, eye['center'])


def show(eye, name='eye_pivot_loc'):
    """a locator in the center with its Z where the eye looks, and the loop selected"""
    from maya import cmds
    z = np.array(eye['axis'])
    x = _unit(np.cross((0, 1, 0) if abs(z[1]) < .95 else (0, 0, 1), z))
    loc = cmds.spaceLocator(n=name)[0]
    cmds.xform(loc, ws=True, m=[*x, 0, *np.cross(z, x), 0, *z, 0, *eye['center'], 1])
    cmds.setAttr(loc + '.localScale', *[eye['radius'] * 1.5] * 3)
    cmds.select(eye['loop'] or eye['points'])
    return loc


if __name__ == '__main__':
    # self check without Maya: a squashed ball with a bulge, whole and cut open, and the same ball in triangles
    rows, sides, want = 24, 32, np.array([3., 5., -2.])
    v = np.linspace(0, np.pi, rows + 1)[1:-1]
    u = np.arange(sides) * 2 * np.pi / sides
    ball = np.array([(np.sin(a) * np.cos(b) * 1.2, np.sin(a) * np.sin(b), np.cos(a) * .9 * (1.25 if np.cos(a) > .9 else 1))
                     for a in v for b in u])
    ball = np.r_[ball, [(0, 0, 1.2)], [(0, 0, -.9)]] + want
    quads = [[r * sides + k, r * sides + (k + 1) % sides, (r + 1) * sides + (k + 1) % sides, (r + 1) * sides + k]
             for r in range(rows - 2) for k in range(sides)]
    n = len(ball)
    caps = [[(k + 1) % sides, k, n - 2] for k in range(sides)] + \
           [[(rows - 2) * sides + k, (rows - 2) * sides + (k + 1) % sides, n - 1] for k in range(sides)]
    whole = middle(ball, quads + caps)
    tri = middle(ball, [t for f in quads for t in (f[:3], [f[0], f[2], f[3]])] + caps, look=(0, 0, 1))
    print('box middle is off by ', np.linalg.norm((ball.min(0) + ball.max(0)) / 2 - want).round(3))
    print('loop is off by       ', np.linalg.norm(whole['center'] - want).round(4), 'axis', whole['axis'].round(3))
    print('slice is off by      ', np.linalg.norm(tri['center'] - want).round(4))
