"""Joint chain solvers: two bone rotate-plane, single chain and spline.

A joint driven by an ikHandle has no wire to read: its rotate comes out of one
of these, which first put the chain in its preferred pose like Maya does.
"""
from math import atan2, sin

from .spec import xyz
from . import xmath as x
from .xmath import mmul, minv

# what a solver needs to know about each joint, in this order
_JOINT = xyz('translate', 'scale') + ['rotateOrder'] + xyz('jointOrient') + ['segmentScaleCompensate'] + xyz(
    'inverseScale', 'preferredAngle') + ['offsetParentMatrix']
_SIZE = len(_JOINT)


def joint_local(v, rotation):
    """(local matrix, matrix of everything after the rotation) of a joint with a given rotate."""
    tx, ty, tz, sx, sy, sz, _, ox, oy, oz, ssc, ix, iy, iz, _, _, _, offset = v
    after = x.euler_matrix(ox, oy, oz)
    if ssc:
        a, b, c = x.inverse_or_one(ix), x.inverse_or_one(iy), x.inverse_or_one(iz)
        after = (after[0] * a, after[1] * b, after[2] * c, 0.0, after[4] * a, after[5] * b, after[6] * c, 0.0,
                 after[8] * a, after[9] * b, after[10] * c, 0.0, 0.0, 0.0, 0.0, 1.0)
    after = mmul(after[:12] + (tx, ty, tz, 1.0), offset)
    scaled = x.rows(x.mul(rotation[0:3], sx), x.mul(rotation[4:7], sy), x.mul(rotation[8:11], sz))
    return mmul(scaled, after), after


def own_space(joint, parent):
    """(joint, matrix) of a chain root seen from where its rotation happens, right under its jointOrient.

    Maya solves there: no scale above the chain bends or shears it, so the chain reaches its handle also
    under a control scaled along one axis. The joint comes back without what went into the matrix."""
    v = tuple(joint)
    space = mmul(joint_local(v[:7] + (0.0, 0.0, 0.0) + v[10:], x.IDENTITY)[1], parent)
    return (0.0, 0.0, 0.0) + v[3:10] + (0.0,) + v[11:17] + (x.IDENTITY,), space


def to_rotate(world_rotation, after_world, order):
    """Euler rotate that gives a joint these world axes (mirrored if its space is)."""
    return x.matrix_euler(x.ortho(mmul(world_rotation, minv(x.ortho(after_world)))), order)


def rest_rotation(v):
    return x.euler_matrix(v[14], v[15], v[16], v[6])


def euler_axes(joint, rotate, space):
    """World axis each rotate channel turns around, for a joint at this rotate in these axes."""
    axes, order = [None, None, None], x.ORDERS[int(joint[6])]
    for i in reversed(order):                         # the last rotation applied is the outer axis
        axes[i] = space[i * 4:i * 4 + 3]
        turn = [0.0, 0.0, 0.0]
        turn[i] = rotate[i]
        space = mmul(x.euler_matrix(*turn), space)
    return axes


def straight_rotate(joint, rotate, first, parent, bone, space):
    """Closest rotate that points the second bone the way of first."""
    ahead = x.norm(first)
    for _ in range(8):
        world = mmul(joint_local(joint, x.euler_matrix(rotate[0], rotate[1], rotate[2], joint[6]))[0], parent)
        b = x.norm(x.vector(bone, world))
        turn = x.cross(b, ahead)
        size = x.length(turn)
        if size < 1e-9:
            break
        turn = x.mul(turn, atan2(size, x.dot(b, ahead)) / size)
        u = x.norm(turn)
        v = x.cross(b, u)
        axes = euler_axes(joint, rotate, space)
        p, q = [x.dot(a, u) for a in axes], [x.dot(a, v) for a in axes]
        pp, pq, qq = x.dot(p, p), x.dot(p, q), x.dot(q, q)
        det = pp * qq - pq * pq
        if det < 1e-12:
            break
        goal = x.dot(turn, u)
        rotate = [rotate[i] + goal * (p[i] * qq - q[i] * pq) / det for i in (0, 1, 2)]
    return rotate


def bend_joint(joint, first, parent, effector, normal, reach):
    """Rotate of the middle joint that puts the end of the chain this far from its start.

    Like Maya: to bend less than the rest pose the three rotate values go together to the straight pose. To bend
    more they go down the steepest way, and where that cannot fold the chain any further they turn (conjugate gradients).
    When the steepest way all but ends with one bone on the other, they go together to the pose where they are.
    """
    rest, after = list(joint[14:17]), joint_local(joint, x.IDENTITY)[1]
    bone = [effector[i] * joint[3 + i] for i in (0, 1, 2)]
    goal = reach * reach

    def at(rotate):
        """(squared length of the chain, how much each rotate value changes it)"""
        turned = x.vector(bone, x.euler_matrix(rotate[0], rotate[1], rotate[2], joint[6]))
        whole = x.add(first, x.vector(x.vector(turned, after), parent))
        return x.dot(whole, whole), [2.0 * x.dot(whole, x.vector(x.vector(x.cross(axis, turned), after), parent))
                                     for axis in euler_axes(joint, rotate, x.IDENTITY)]

    def along(start, way, t):
        rotate = [start[i] + way[i] * t for i in (0, 1, 2)]
        size, slopes = at(rotate)
        return size, x.dot(slopes, way), rotate

    def settle(start, way, low, high, wanted):
        """Between two places: where the chain has the wanted squared length, or None for the shortest."""
        rising = wanted is None or along(start, way, high)[0] > wanted
        t = (low + high) * 0.5
        for _ in range(60):
            size, slope, rotate = along(start, way, t)
            over = slope if wanted is None else size - wanted
            if (over > 0.0) == rising:
                high = t
            else:
                low = t
            step = over / slope if wanted is not None and slope else None       # Newton while it stays between them
            last, t = t, (low + high) * 0.5
            if step is not None and low < last - step < high:
                t = last - step
            if abs(t - last) < 1e-12:
                break
        return t

    def together(end):
        """The three values go in a line to this pose"""
        way = [end[i] - rest[i] for i in (0, 1, 2)]
        if (along(rest, way, 1.0)[0] - goal) * (goal - size) <= 0.0:            # out of reach
            return end
        return along(rest, way, settle(rest, way, 0.0, 1.0, goal))[2]

    size, slopes = at(rest)
    tiny = 1e-7 * size
    if abs(size - goal) < 1e-12 * size:
        return rest
    after_world = mmul(after, parent)
    mirrored, space = x.mirrored(after_world), x.ortho(after_world)
    if mirrored:                                      # turning is the other way around in there
        space = tuple(-v for v in space[:12]) + space[12:]
    flat = x.length(slopes) <= tiny
    if goal > size:
        if flat:
            return rest
        return together(straight_rotate(joint, rest, first, parent, effector, space))
    down = [-v for v in slopes]
    way = [x.dot(normal, a) for a in euler_axes(joint, rest, space)] if flat else down      # straight: around the pole
    if not flat:
        unit, t = x.norm(down), 0.0
        while t < 8.0 and along(rest, unit, t + 0.2)[1] < 0.0:
            t += 0.2
        shortest, _, bent = along(rest, unit, settle(rest, unit, t, t + 0.2, None))
        a, b = x.length(first), x.length(x.vector(x.vector(bone, after), parent))
        if shortest - (a - b) ** 2 < 1e-5 * (a + b) ** 2:       # the tolerance of ikRPsolver
            return together(straight_rotate(joint, bent, x.mul(first, -1.0), parent, effector, space))
    rotate = rest
    for _ in range(8):
        length = x.length(way)
        if length <= tiny:
            break
        unit, t = x.mul(way, 1.0 / length), 0.0
        while t < 8.0:                                # the first place short enough, or where it gets longer again
            size, slope, bent = along(rotate, unit, t + 0.2)
            if size <= goal or slope >= 0.0:
                break
            t += 0.2
        end = t + 0.2
        if size > goal:
            end = settle(rotate, unit, t, end, None)
            size, slope, bent = along(rotate, unit, end)
        if size <= goal:
            return along(rotate, unit, settle(rotate, unit, t, end, goal))[2]
        rotate = bent
        before, down = down, [-v for v in at(rotate)[1]]
        square = x.dot(before, before)
        more = x.dot(down, x.sub(down, before)) / square if square > tiny * tiny else 0.0
        way = [down[i] + more * way[i] for i in (0, 1, 2)]
    return rotate


def solve_rp(parent, handle, pole, twist, effector, joints):
    """Two bone rotate-plane solver. Returns the rotate of both joints."""
    second = joints[1]
    first, space = own_space(joints[0], parent)
    inside = minv(space)
    handle, pole = x.point(handle, inside), x.vector(pole, inside)
    w1, after1 = joint_local(first, rest_rotation(first))
    w2 = mmul(joint_local(second, rest_rotation(second))[0], w1)
    s, m, e = x.translation(w1), x.translation(w2), x.point(effector, w2)
    a, b = x.sub(m, s), x.sub(e, m)
    la, lb = x.length(a), x.length(b)
    goal = x.sub(handle, s)
    normal = x.cross(a, b)
    if x.length(normal) < 1e-7 * la * lb:            # straight rest pose: bend around the pole
        normal = x.cross(pole, a)
    normal = x.norm(normal, (0.0, 0.0, 1.0))
    rot2 = bend_joint(second, a, w1, effector, normal, x.length(goal))
    w2 = mmul(joint_local(second, x.euler_matrix(rot2[0], rot2[1], rot2[2], second[6]))[0], w1)
    # swing: move the plane (reach axis, knee side) onto (handle axis, pole)
    axis0 = x.norm(x.sub(x.point(effector, w2), s))
    side0 = x.norm(x.cross(axis0, normal))           # a x b = normal, so the knee sits on this side
    axis1 = x.norm(goal, axis0)
    side1 = x.norm(x.perp(pole, axis1))
    if x.length(side1) < 0.5:
        side1 = x.norm(x.vector(side0, x.shortest_arc(axis0, axis1)))
    r1 = mmul(minv(x.rows(axis0, side0, x.cross(axis0, side0))), x.rows(axis1, side1, x.cross(axis1, side1)))
    if twist:
        r1 = mmul(r1, x.axis_angle(axis1, twist))
    return to_rotate(mmul(x.ortho(w1), r1), after1, first[6]) + tuple(rot2)


def solve_sc(parent, handle, handle_parent, effector, joint):
    """Single joint: follows the handle rotation, then aims the bone at the handle.

    In a stretched space Maya reads the rotation by putting the stretched matrix in the formula for the quaternion
    of a rotation. Only the scale of the handle itself is left out."""
    scale = joint[3:6]
    joint, space = own_space(joint, parent)
    handle = mmul(mmul(x.ortho(handle)[:12] + tuple(handle[12:]), handle_parent), minv(space))
    after = joint_local(joint, x.IDENTITY)[1]
    world = mmul(x.quat_matrix(x.matrix_quat(mmul(handle, minv(after)))), after)
    bone = x.norm(x.vector([a * b for a, b in zip(effector, scale)], world), (1.0, 0.0, 0.0))
    goal = x.norm(x.sub(x.translation(handle), x.translation(after)), bone)
    world = mmul(world, x.shortest_arc(bone, goal))
    return to_rotate(world, after, joint[6])


def point_at_distance(points, knots, degree, center, distance, start):
    """First parameter after start whose point is this far from center (bones are chords)."""
    end, steps, low = knots[len(points)], 16, start

    def far(u):
        return x.length(x.sub(x.curve_point(points, knots, degree, u)[0], center)) >= distance
    for i in range(1, steps + 1):
        high = start + (end - start) * i / steps
        if far(high):
            for _ in range(40):
                mid = (low + high) * 0.5
                if far(mid):
                    high = mid
                else:
                    low = mid
            return (low + high) * 0.5
        low = high
    return None


_UP = {0: (0.0, 1.0, 0.0), 1: (0.0, -1.0, 0.0), 3: (0.0, 0.0, 1.0), 4: (0.0, 0.0, -1.0),
       6: (1.0, 0.0, 0.0), 7: (-1.0, 0.0, 0.0)}


def root_on_curve(points, parent, offset):
    """Translate of the root joint of a spline chain."""
    return x.point(points[0], minv(mmul(offset, parent)))


def solve_spline(points, degree, knots, parent, effector, up0, up1, up_axis, roll, twist, joints):
    """Spline chain with object up at both ends (advanced twist). The root joint sits on the curve."""
    rotates, u, last = (), knots[degree], len(joints) - 1
    root, space = own_space(root_on_curve(points, parent, joints[0][17]) + joints[0][3:], parent)
    inside, parent, joints = minv(space), x.IDENTITY, [root] + joints[1:]
    points = [x.point(p, inside) for p in points]
    up0, up1 = x.norm(up0), x.norm(up1)
    between = atan2(x.length(x.cross(up0, up1)), x.dot(up0, up1))
    for n, joint in enumerate(joints):
        after = mmul(joint_local(joint, x.IDENTITY)[1], parent)
        here = x.translation(after)
        offset = effector if n == last else joints[n + 1][0:3]
        size = x.length(x.vector(x.mul(offset, joint[3]), after))
        found = point_at_distance(points, knots, degree, here, size, u)
        if found is None:                             # bone longer than what is left of the curve
            end, tangent = x.curve_point(points, knots, degree, knots[len(points)])
            to_end = x.sub(end, here)
            ahead = x.norm(to_end) if x.length(to_end) > 1e-4 else x.norm(tangent)
        else:
            u = found
            ahead = x.norm(x.sub(x.curve_point(points, knots, degree, u)[0], here))
        t = float(n) / last if last else 0.0
        # up turns evenly from one to the other in the world, and gets the stretch of the space after that
        start, end = (1.0 - t, t) if sin(between) < 1e-6 else (sin(between * (1.0 - t)), sin(between * t))
        up = x.vector(x.add(x.mul(up0, start), x.mul(up1, end)), inside)
        up = x.norm(x.perp(up, ahead))
        up = x.vector(up, x.axis_angle(ahead, roll + twist * t))
        forward = x.norm(offset, (1.0, 0.0, 0.0))
        local = x.rows(forward, up_axis, x.cross(forward, up_axis))
        side = x.cross(ahead, up)
        world = mmul(minv(local), x.rows(ahead, up, x.mul(side, -1.0) if x.mirrored(after) else side))
        rotate = to_rotate(world, after, joint[6])
        rotates += rotate
        parent = mmul(joint_local(joint, x.euler_matrix(rotate[0], rotate[1], rotate[2], joint[6]))[0], parent)
    return rotates


def blend(weight, solved, rest, joints):
    """ikBlend: between the stored rotate and the solved one."""
    if weight >= 1.0:
        return solved
    result = ()
    for i, joint in enumerate(joints):
        a, b = [x.matrix_quat(x.euler_matrix(v[i * 3], v[i * 3 + 1], v[i * 3 + 2], joint[6])) for v in (rest, solved)]
        result += x.matrix_euler(x.quat_matrix(x.slerp(a, b, weight)), joint[6])
    return result


def build(rig, node, data, attr):
    """Emit the solver of the chain this joint belongs to."""
    from .nodes import topology
    handle = data['ikHandle']
    info = rig.graph[handle]
    chain, effector, solver = info['ik']['joints'], info['ik']['effector'], info['ik']['solver']
    parent = rig.graph[chain[0]]['parent']
    count = len(chain)
    ins = [rig.input(handle, 'ikBlend'), rig.slot(parent, 'worldMatrix') if parent else rig.const(x.IDENTITY)]
    ins += rig.inputs(effector, xyz('translate') + ['offsetParentMatrix'])
    stored = [rig.const(rig.graph[j]['values']['rotate' + a]) for j in chain for a in 'XYZ']
    if solver == 'ikSplineSolver' and attr.startswith('translate'):
        curve = info['wires']['inCurve'][0]
        rig.op(root_on_curve, [rig.slot(curve, 'worldSpace'), ins[1], rig.input(chain[0], 'offsetParentMatrix')],
               chain[0], xyz('translate'))
        return
    joints = [slot for joint in chain for slot in rig.inputs(joint, _JOINT)]

    def unpack(v):
        v = v[count * 3:]
        return [v[i * _SIZE:(i + 1) * _SIZE] for i in range(count)]

    code, params = None, ()
    if solver == 'ikRPsolver' and count == 2:
        code = 'ik_rp'
        ins += [rig.slot(handle, 'worldMatrix'), rig.slot(handle, 'parentMatrix')]
        ins += rig.inputs(handle, xyz('poleVector') + ['twist'])

        def run(weight, parent, ex, ey, ez, offset, hm, hp, px, py, pz, twist, *v):
            rest, chain_values = v[:count * 3], unpack(v)
            if weight <= 0.0:
                return rest
            solved = solve_rp(parent, x.translation(hm), x.vector((px, py, pz), hp), twist,
                              x.point((ex, ey, ez), offset), chain_values)
            return blend(weight, solved, rest, chain_values)
    elif solver == 'ikSCsolver' and count == 1:
        code = 'ik_sc'
        ins += [rig.slot(handle, 'matrix'), rig.slot(handle, 'parentMatrix')]

        def run(weight, parent, ex, ey, ez, offset, hm, hp, *v):
            rest, chain_values = v[:count * 3], unpack(v)
            if weight <= 0.0:
                return rest
            solved = solve_sc(parent, hm, hp, x.point((ex, ey, ez), offset), chain_values[0])
            return blend(weight, solved, rest, chain_values)
    elif solver == 'ikSplineSolver':
        curve = info['wires']['inCurve'][0]
        degree, knots, _ = topology(rig, curve)
        values = info['values']
        if 'ikBlend' in info['wires'] or values['ikBlend'] != 1.0:
            raise NotImplementedError('spline ik with ikBlend: ' + handle)
        if not values['dTwistControlEnable'] or int(values['dWorldUpType']) != 4:
            raise NotImplementedError('spline ik without object rotation up (start/end): ' + handle)
        axis = _UP[int(values['dWorldUpAxis'])]
        code, params = 'ik_spline', list(axis) + [degree[0]] + knots[0]
        ins += [rig.slot(curve, 'worldSpace')]
        ins += rig.inputs(handle, ['dWorldUpMatrix', 'dWorldUpMatrixEnd'] + xyz('dWorldUpVector', 'dWorldUpVectorEnd')
                          + ['roll', 'twist'])

        def run(weight, parent, ex, ey, ez, offset, points, m0, m1, a, b, c, d, e, f, roll, twist, *v):
            return solve_spline(points, degree[0], knots[0], parent, x.point((ex, ey, ez), offset),
                                x.vector((a, b, c), m0), x.vector((d, e, f), m1), axis, roll, twist, unpack(v))
    else:
        raise NotImplementedError('{} with {} joints: {}'.format(solver, count, handle))
    rig.emit(run, ins + stored + joints, [(j, 'rotate' + a) for j in chain for a in 'XYZ'], handle,
             code, params)
