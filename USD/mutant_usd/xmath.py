"""Matrix, euler, quaternion and NURBS maths. Pure Python: no numpy, no host.

Matrices are flat 16-tuples, row vectors (v * M), the convention of both Maya
and USD. All of them are affine, so the last column is assumed (0, 0, 0, 1).
"""
from math import acos, asin, atan2, cos, pi, sin, sqrt

IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
EPS = 1e-12
# Maya rotate orders: 0 xyz, 1 yzx, 2 zxy, 3 xzy, 4 yxz, 5 zyx
_TURN = 2.0 * pi
ORDERS = ((0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1), (1, 0, 2), (2, 1, 0))


# vectors ---------------------------------------------------------------------
def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a):
    return sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def norm(a, fallback=(0.0, 0.0, 0.0)):
    n = length(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > EPS else fallback


def perp(a, axis):
    """Part of a perpendicular to the unit vector axis."""
    return sub(a, mul(axis, dot(a, axis)))


def inverse_or_one(value):
    return 1.0 / value if value else 1.0


# matrices --------------------------------------------------------------------
def mmul(a, b):
    a0, a1, a2, _, a4, a5, a6, _, a8, a9, a10, _, a12, a13, a14, _ = a
    b0, b1, b2, _, b4, b5, b6, _, b8, b9, b10, _, b12, b13, b14, _ = b
    return (a0 * b0 + a1 * b4 + a2 * b8, a0 * b1 + a1 * b5 + a2 * b9, a0 * b2 + a1 * b6 + a2 * b10, 0.0,
            a4 * b0 + a5 * b4 + a6 * b8, a4 * b1 + a5 * b5 + a6 * b9, a4 * b2 + a5 * b6 + a6 * b10, 0.0,
            a8 * b0 + a9 * b4 + a10 * b8, a8 * b1 + a9 * b5 + a10 * b9, a8 * b2 + a9 * b6 + a10 * b10, 0.0,
            a12 * b0 + a13 * b4 + a14 * b8 + b12, a12 * b1 + a13 * b5 + a14 * b9 + b13,
            a12 * b2 + a13 * b6 + a14 * b10 + b14, 1.0)


def minv(m):
    a, b, c, _, d, e, f, _, g, h, i, _, x, y, z, _ = m
    p, q, r = e * i - f * h, f * g - d * i, d * h - e * g
    det = a * p + b * q + c * r
    if abs(det) < 1e-300:
        return IDENTITY
    s = 1.0 / det
    n0, n1, n2 = p * s, (c * h - b * i) * s, (b * f - c * e) * s
    n3, n4, n5 = q * s, (a * i - c * g) * s, (c * d - a * f) * s
    n6, n7, n8 = r * s, (b * g - a * h) * s, (a * e - b * d) * s
    return (n0, n1, n2, 0.0, n3, n4, n5, 0.0, n6, n7, n8, 0.0,
            -(x * n0 + y * n3 + z * n6), -(x * n1 + y * n4 + z * n7), -(x * n2 + y * n5 + z * n8), 1.0)


def rows(x, y, z, t=(0.0, 0.0, 0.0)):
    return (x[0], x[1], x[2], 0.0, y[0], y[1], y[2], 0.0, z[0], z[1], z[2], 0.0, t[0], t[1], t[2], 1.0)


def translation(m):
    return m[12:15]


def point(p, m):
    x, y, z = p
    return (x * m[0] + y * m[4] + z * m[8] + m[12], x * m[1] + y * m[5] + z * m[9] + m[13],
            x * m[2] + y * m[6] + z * m[10] + m[14])


def vector(p, m):
    x, y, z = p
    return (x * m[0] + y * m[4] + z * m[8], x * m[1] + y * m[5] + z * m[9], x * m[2] + y * m[6] + z * m[10])


def ortho(m):
    """Axes of m made orthonormal (Gram-Schmidt on the rows). A mirrored matrix stays mirrored."""
    x = norm(m[0:3])
    y = norm(perp(m[4:7], x))
    z = cross(x, y)
    if dot(z, m[8:11]) < 0.0:
        z = mul(z, -1.0)
    return rows(x, y, z)


def mirrored(m):
    return dot(cross(m[0:3], m[4:7]), m[8:11]) < 0.0


def constraint_rotation(m):
    """Rotation a constraint reads from m: mirroring is taken out of all three axes."""
    r = ortho(m)
    return tuple(-v for v in r[:12]) + r[12:] if mirrored(r) else r


def decompose(m):
    """(scale, rotation matrix, shear (xy, xz, yz), translation), the way Maya does it."""
    x, y, z = m[0:3], m[4:7], m[8:11]
    sx = length(x)
    x = norm(x)
    xy = dot(x, y)
    y = sub(y, mul(x, xy))
    sy = length(y)
    y = norm(y)
    xy = xy / sy if sy > EPS else 0.0
    xz, yz = dot(x, z), dot(y, z)
    z = sub(sub(z, mul(x, xz)), mul(y, yz))
    sz = length(z)
    z = norm(z)
    if sz > EPS:
        xz, yz = xz / sz, yz / sz
    if dot(cross(x, y), z) < 0.0:
        sz, z, xz, yz = -sz, mul(z, -1.0), -xz, -yz     # a mirrored matrix carries it all on z
    return (sx, sy, sz), rows(x, y, z), (xy, xz, yz), m[12:15]


def compose(scale, rot, shear, trans):
    sx, sy, sz = scale
    xy, xz, yz = shear
    x, y, z = rot[0:3], rot[4:7], rot[8:11]
    ry = add(y, mul(x, xy))
    rz = add(add(z, mul(x, xz)), mul(y, yz))
    return rows(mul(x, sx), mul(ry, sy), mul(rz, sz), trans)


# eulers ----------------------------------------------------------------------
def euler_matrix(x, y, z, order=0):
    if not (x or y or z):
        return IDENTITY
    cx, sx, cy, sy, cz, sz = cos(x), sin(x), cos(y), sin(y), cos(z), sin(z)
    order = int(order)
    if order == 0:
        return (cy * cz, cy * sz, -sy, 0.0,
                sx * sy * cz - cx * sz, sx * sy * sz + cx * cz, sx * cy, 0.0,
                cx * sy * cz + sx * sz, cx * sy * sz - sx * cz, cx * cy, 0.0, 0.0, 0.0, 0.0, 1.0)
    axes = ((1.0, 0.0, 0.0, 0.0, 0.0, cx, sx, 0.0, 0.0, -sx, cx, 0.0, 0.0, 0.0, 0.0, 1.0),
            (cy, 0.0, -sy, 0.0, 0.0, 1.0, 0.0, 0.0, sy, 0.0, cy, 0.0, 0.0, 0.0, 0.0, 1.0),
            (cz, sz, 0.0, 0.0, -sz, cz, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0))
    i, j, k = ORDERS[order]
    return mmul(mmul(axes[i], axes[j]), axes[k])


def matrix_euler(m, order=0):
    """Angles of a rotation. There are always two sets: like Maya, the one with the smaller sum."""
    r = _principal_euler(m, order)
    other = _other_euler(r, order)
    return other if sum(map(abs, other)) < sum(map(abs, r)) else r


def closest_euler(m, goal, order=0):
    """The set of angles closest to goal, full turns included."""
    r = _principal_euler(m, order)
    sets = [tuple(a - _TURN * round((a - b) / _TURN) for a, b in zip(s, goal)) for s in (r, _other_euler(r, order))]
    return min(sets, key=lambda s: sum(abs(a - b) for a, b in zip(s, goal)))


def _other_euler(r, order):
    i, j, k = ORDERS[int(order)]
    other = [0.0, 0.0, 0.0]
    other[i], other[j], other[k] = r[i] + pi, pi - r[j], r[k] + pi
    return tuple(other)


def _principal_euler(m, order=0):
    order = int(order)
    i, j, k = ORDERS[order]
    sign = 1.0 if order < 3 else -1.0
    s = -sign * m[i * 4 + k]
    s = 1.0 if s > 1.0 else (-1.0 if s < -1.0 else s)
    out = [0.0, 0.0, 0.0]
    if abs(s) < 0.9999999999:
        out[i] = atan2(sign * m[j * 4 + k], m[k * 4 + k])
        out[k] = atan2(sign * m[i * 4 + j], m[i * 4 + i])
        out[j] = atan2(s, sqrt(m[i * 4 + i] ** 2 + m[i * 4 + j] ** 2))
    else:                                           # gimbal lock: put it all on the first axis
        out[i] = atan2(-sign * m[k * 4 + j], m[j * 4 + j])
        out[j] = asin(s)
    return tuple(out)


# quaternions (x, y, z, w) ------------------------------------------------------
def quat_matrix(q):
    x, y, z, w = q
    n = x * x + y * y + z * z + w * w
    if n < EPS:
        return IDENTITY
    s = 2.0 / n
    xx, yy, zz = x * x * s, y * y * s, z * z * s
    xy, xz, yz, wx, wy, wz = x * y * s, x * z * s, y * z * s, w * x * s, w * y * s, w * z * s
    return (1 - yy - zz, xy + wz, xz - wy, 0.0, xy - wz, 1 - xx - zz, yz + wx, 0.0,
            xz + wy, yz - wx, 1 - xx - yy, 0.0, 0.0, 0.0, 0.0, 1.0)


def matrix_quat(m):
    a, e, i = m[0], m[5], m[10]
    t = a + e + i
    if t > 0.0:
        s = sqrt(t + 1.0) * 2.0
        return ((m[6] - m[9]) / s, (m[8] - m[2]) / s, (m[1] - m[4]) / s, 0.25 * s)
    if a > e and a > i:
        s = sqrt(1.0 + a - e - i) * 2.0
        return (0.25 * s, (m[1] + m[4]) / s, (m[2] + m[8]) / s, (m[6] - m[9]) / s)
    if e > i:
        s = sqrt(1.0 + e - a - i) * 2.0
        return ((m[1] + m[4]) / s, 0.25 * s, (m[6] + m[9]) / s, (m[8] - m[2]) / s)
    s = sqrt(1.0 + i - a - e) * 2.0
    return ((m[2] + m[8]) / s, (m[6] + m[9]) / s, 0.25 * s, (m[1] - m[4]) / s)


def slerp(a, b, t):
    d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if d < 0.0:
        b, d = (-b[0], -b[1], -b[2], -b[3]), -d
    if d > 0.9999999:
        p, q = 1.0 - t, t
    else:
        angle = acos(d)
        s = sin(angle)
        p, q = sin((1.0 - t) * angle) / s, sin(t * angle) / s
    return tuple(p * a[n] + q * b[n] for n in range(4))


def quat_mul(a, b):
    """Turn a, then b: the same as multiplying their matrices."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (bw * ax + bx * aw + by * az - bz * ay, bw * ay - bx * az + by * aw + bz * ax,
            bw * az + bx * ay - by * ax + bz * aw, bw * aw - bx * ax - by * ay - bz * az)


def euler_quat(angles, order=0):
    """One turn after the other. A full turn changes the sign: matrix_quat() cannot tell."""
    result = None
    for axis in ORDERS[int(order)]:
        half = angles[axis] * 0.5
        q = [0.0, 0.0, 0.0, cos(half)]
        q[axis] = sin(half)
        result = q if result is None else quat_mul(result, q)
    return tuple(result)


def axis_angle(axis, angle):
    s = sin(angle * 0.5)
    return quat_matrix((axis[0] * s, axis[1] * s, axis[2] * s, cos(angle * 0.5)))


def across(a):
    """The direction at a right angle to a that Maya takes when any would do."""
    x, y, z = map(abs, a)
    return norm((-a[1], a[0], 0.0) if x > y and x > z else (0.0, -a[2], a[1]) if y > z else (a[2], 0.0, -a[0]))


def shortest_arc(a, b):
    """Smallest rotation matrix taking unit a to unit b; with opposite ones there is no smallest"""
    d, c = dot(a, b), cross(a, b)
    if d < 0.0 and length(c) < 1e-5:
        return axis_angle(across(a), pi)
    return quat_matrix((c[0], c[1], c[2], 1.0 + d))


def signed_angle(a, b, axis):
    """Angle from a to b around axis."""
    return atan2(dot(cross(a, b), axis), dot(a, b))


# NURBS -----------------------------------------------------------------------
def full_knots(knots):
    """Maya leaves out the first and last knot."""
    return [knots[0]] + list(knots) + [knots[-1]]


def basis(knots, degree, count, u):
    """(first cv, basis values, derivatives) at u. knots: the full vector."""
    last = count - 1
    u = min(max(u, knots[degree]), knots[last + 1])
    span = degree
    while span < last and u >= knots[span + 1]:
        span += 1
    levels = [[1.0]]
    left, right = [0.0] * (degree + 1), [0.0] * (degree + 1)
    for j in range(1, degree + 1):
        left[j], right[j] = u - knots[span + 1 - j], knots[span + j] - u
        prev, row, saved = levels[-1], [], 0.0
        for r in range(j):
            d = right[r + 1] + left[j - r]
            temp = prev[r] / d if d else 0.0
            row.append(saved + right[r + 1] * temp)
            saved = left[j - r] * temp
        row.append(saved)
        levels.append(row)
    low, ders = levels[degree - 1], []
    for r in range(degree + 1):
        a = b = 0.0
        if r > 0:
            d = knots[span + r] - knots[span + r - degree]
            a = low[r - 1] / d if d else 0.0
        if r < degree:
            d = knots[span + r + 1] - knots[span + r + 1 - degree]
            b = low[r] / d if d else 0.0
        ders.append(degree * (a - b))
    return span - degree, levels[-1], ders


def curve_point(points, knots, degree, u):
    first, n, d = basis(knots, degree, len(points), u)
    p, t = [0.0] * 3, [0.0] * 3
    for i in range(degree + 1):
        cv = points[first + i]
        for a in range(3):
            p[a] += n[i] * cv[a]
            t[a] += d[i] * cv[a]
    return tuple(p), tuple(t)


def surface_point(points, degree, knots, shape, u, v):
    """(point, tangent along U, tangent along V) at (u, v)."""
    nv = shape[1]
    fu, bu, du = basis(knots[0], degree[0], shape[0], u)
    fv, bv, dv = basis(knots[1], degree[1], nv, v)
    p, tu, tv = [0.0] * 3, [0.0] * 3, [0.0] * 3
    for i in range(degree[0] + 1):
        for j in range(degree[1] + 1):
            cv = points[(fu + i) * nv + fv + j]
            for a in range(3):
                p[a] += cv[a] * (bu[i] * bv[j])
                tu[a] += cv[a] * (du[i] * bv[j])
                tv[a] += cv[a] * (bu[i] * dv[j])
    return tuple(p), tuple(tu), tuple(tv)


def closest_on_surface(points, degree, knots, shape, closed, goal, cuts=6):
    """(u, v) of the closest point to goal: the best of a grid, then Newton, then smaller and smaller steps.

    Newton is enough on a smooth surface; the steps are for the edges of a faceted one. closed: the directions in which
    it ends where it starts, so the search goes on from there."""
    tries = []
    for n in (0, 1):
        spans = sorted(set(knots[n][degree[n]:shape[n] + 1]))
        tries.append([a + (b - a) * i / cuts for a, b in zip(spans, spans[1:]) for i in range(cuts)] + [spans[-1]])

    def look(at):
        """Half the square of the distance, and how it changes along u and v"""
        p, tu, tv = surface_point(points, degree, knots, shape, at[0], at[1])
        away = sub(p, goal)
        return 0.5 * dot(away, away), dot(away, tu), dot(away, tv)
    low, high = [t[0] for t in tries], [t[-1] for t in tries]
    cell = [(high[n] - low[n]) / (len(tries[n]) - 1) for n in (0, 1)]

    def inside(value, n):
        if closed[n]:
            return low[n] + (value - low[n]) % (high[n] - low[n])
        return min(max(value, low[n]), high[n])
    best, at = None, None
    for u in tries[0]:
        for v in tries[1]:
            found = look((u, v))
            if best is None or found[0] < best[0]:
                best, at = found, (u, v)
    for _ in range(20):
        # at a border, only what goes back inside counts
        free = [closed[n] or not (at[n] <= low[n] and best[n + 1] > 0.0 or at[n] >= high[n] and best[n + 1] < 0.0) for n in (0, 1)]
        bend = [[0.0, 0.0], [0.0, 0.0]]
        for n in (0, 1):
            step = cell[n] * 1e-4 * (-1.0 if at[n] + cell[n] * 1e-4 > high[n] else 1.0)
            near = look((at[0] + step, at[1]) if n == 0 else (at[0], at[1] + step))
            bend[n] = [(near[1] - best[1]) / step, (near[2] - best[2]) / step]
        a, b, c = bend[0][0], 0.5 * (bend[0][1] + bend[1][0]), bend[1][1]
        size = a * c - b * b
        if free[0] and free[1] and a > 0.0 and size > 1e-12 * a * abs(c):
            move = ((b * best[2] - c * best[1]) / size, (b * best[1] - a * best[2]) / size)
        else:
            move = (-best[1] / a if free[0] and a > 0.0 else 0.0, -best[2] / c if free[1] and c > 0.0 else 0.0)
        part, better = 1.0, False
        for _ in range(8):
            new = tuple(inside(at[n] + move[n] * part, n) for n in (0, 1))
            found = look(new)
            if found[0] < best[0]:
                better = True
                break
            part *= 0.5
        if not better:
            break
        best, at = found, new
        if max(abs(move[n]) / cell[n] for n in (0, 1)) * part < 1e-9:
            break
    step = 0.25
    while step > 1e-9:
        better = False
        for du, dv in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
            new = inside(at[0] + du * step * cell[0], 0), inside(at[1] + dv * step * cell[1], 1)
            found = look(new)
            if found[0] < best[0] * (1.0 - 1e-15):
                best, at, better = found, new, True
        if not better:
            step *= 0.25
    return at


_GAUSS = ((-0.9061798459386640, 0.2369268850561891), (-0.5384693101056831, 0.4786286704993665),
          (0.0, 0.5688888888888889), (0.5384693101056831, 0.4786286704993665),
          (0.9061798459386640, 0.2369268850561891))


def closest_param(points, knots, degree, p):
    """Where on a curve is the closest point to p."""
    def miss(u):
        d = sub(curve_point(points, knots, degree, u)[0], p)
        return dot(d, d)
    spans = sorted(set(knots[degree:len(points) + 1]))
    tries = [a + (b - a) * i / 8 for a, b in zip(spans, spans[1:]) for i in range(8)] + [spans[-1]]
    best = min(range(len(tries)), key=lambda i: miss(tries[i]))
    low, high = tries[max(best - 1, 0)], tries[min(best + 1, len(tries) - 1)]
    for _ in range(40):
        a, b = low + (high - low) * 0.382, low + (high - low) * 0.618
        if miss(a) < miss(b):
            high = b
        else:
            low = a
    return (low + high) * 0.5


def arc_length(points, knots, degree, a, b):
    half, mid = (b - a) * 0.5, (a + b) * 0.5
    return half * sum(w * length(curve_point(points, knots, degree, mid + half * x)[1]) for x, w in _GAUSS)


def arc_table(points, knots, degree, cuts=4):
    """[(u, length from start)] with every knot span cut in pieces."""
    spans = sorted(set(knots[degree:len(points) + 1]))
    table = [(spans[0], 0.0)]
    for a, b in zip(spans, spans[1:]):
        for i in range(cuts):
            u0, u1 = a + (b - a) * i / cuts, a + (b - a) * (i + 1) / cuts
            table.append((u1, table[-1][1] + arc_length(points, knots, degree, u0, u1)))
    return table


def length_to_param(points, knots, degree, table, target):
    if target <= 0.0:
        return table[0][0]
    if target >= table[-1][1]:
        return table[-1][0]
    for (u0, l0), (u1, l1) in zip(table, table[1:]):
        if target <= l1:
            break
    u = u0 + (u1 - u0) * (target - l0) / (l1 - l0)
    for _ in range(4):
        speed = length(curve_point(points, knots, degree, u)[1])
        if speed < EPS:
            break
        u = min(max(u - (l0 + arc_length(points, knots, degree, u0, u) - target) / speed, u0), u1)
    return u
