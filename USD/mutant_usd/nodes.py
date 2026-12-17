"""What every node type computes.

Each builder reads the inputs of one node through `rig.input()` and emits one
operation per independent output group. Splitting outputs matters: a transform
whose translate is constrained must give its parentInverseMatrix without
needing that translate, or rigs would look cyclic.
"""
from math import copysign, sqrt, sin, cos, atan2, pi

from . import ik
from . import spec
from . import xmath as x
from .spec import DAG, xyz, rgb
from .xmath import IDENTITY, mmul, minv

INFINITE = float('inf')

BUILDERS = {}


def outputs(kind, *attrs):
    def register(fn):
        for attr in attrs:
            BUILDERS[(kind, attr)] = fn
        return fn
    return register


def builder(data, attr):
    """Builder of an output attribute, or None when the plug is a plain input."""
    kind = data['type']
    if kind in DAG:
        if attr in DAG_OUT:
            return DAG_OUT[attr]
        if 'ikHandle' in data and attr in ('rotateX', 'rotateY', 'rotateZ'):
            return ik.build
        if 'splineRoot' in data and attr in ('translateX', 'translateY', 'translateZ'):
            return ik.build
        return limited if fixed_limits(data, attr) is None else None
    if kind == 'uvPin' and attr.startswith('outputMatrix'):      # arrays: any index
        return uv_pin
    if kind == 'curveInfo' and attr.startswith('controlPoints'):
        return curve_cv
    return BUILDERS.get((kind, attr))


# settings read once, when the rig compiles: a wire into one of them would do nothing
MODES = {'operation', 'normalizeOutput', 'useEulerRotation', 'useTranslate', 'useRotate', 'useScale', 'useShear',
         'useMatrix', 'combinationMethod', 'primaryMode', 'secondaryMode', 'normalAxis', 'tangentAxis', 'normalizedIsoParms',
         'fractionMode', 'dTwistControlEnable', 'dWorldUpType', 'dWorldUpAxis', 'inheritsTransform', 'interpType',
         'inputShearX', 'inputShearY', 'inputShearZ', 'rotInterpolation', 'rotateMode', 'translateXMode', 'translateYMode',
         'translateZMode', 'value_Position', 'value_FloatValue', 'value_Interp', 'worldUpType', 'turnOnPercentage',
         'color_Position', 'color_Interp', 'color_ColorR', 'color_ColorG', 'color_ColorB', 'vectorMultiply'}
# settings that only work one way here: {(node type, attribute): values}
SUPPORTED = {('uvPin', 'relativeSpaceMode'): (0.0,),
             ('parentConstraint', 'interpType'): (1.0, 2.0), ('orientConstraint', 'interpType'): (1.0, 2.0),
             ('aimConstraint', 'worldUpType'): (0.0, 1.0, 2.0, 3.0), ('wire', 'crossingEffect'): (0.0,),
             ('wire', 'tension'): (1.0,), ('pairBlend', 'rotateMode'): (0.0,), ('pairBlend', 'translateXMode'): (0.0,),
             ('pairBlend', 'translateYMode'): (0.0,), ('pairBlend', 'translateZMode'): (0.0,)}


def check(node, data):
    """Refuse what would silently behave differently than in Maya."""
    for attr in data['wires']:
        if attr.rpartition('.')[2] in MODES:
            raise NotImplementedError('{}.{} is wired, and the solver reads it only once'.format(node, attr))
    for (kind, attr), allowed in SUPPORTED.items():
        if kind == data['type'] and data['values'].get(attr, allowed[0]) not in allowed and not (
                attr == 'interpType' and len(indices(data, 'target')) < 2):         # nothing to interpolate
            raise NotImplementedError('{}.{} = {:g}'.format(node, attr, data['values'][attr]))


def indices(data, array):
    """Used indices of an array input, from its values and wires."""
    head = array + '['
    return sorted({int(plug[len(head):].split(']')[0])
                   for plug in list(data['values']) + list(data['wires']) if plug.startswith(head)})


def same(a):
    return a


# DAG ---------------------------------------------------------------------------
def simple_matrix(tx, ty, tz, rx, ry, rz, sx, sy, sz, order):
    m = x.euler_matrix(rx, ry, rz, order)
    return (m[0] * sx, m[1] * sx, m[2] * sx, 0.0, m[4] * sy, m[5] * sy, m[6] * sy, 0.0,
            m[8] * sz, m[9] * sz, m[10] * sz, 0.0, tx, ty, tz, 1.0)


def joint_matrix(tx, ty, tz, rx, ry, rz, sx, sy, sz, order, ox, oy, oz, ssc, ix, iy, iz):
    m = x.euler_matrix(rx, ry, rz, order)
    if ox or oy or oz:
        m = mmul(m, x.euler_matrix(ox, oy, oz))
    if ssc:
        ix, iy, iz = x.inverse_or_one(ix), x.inverse_or_one(iy), x.inverse_or_one(iz)
    else:
        ix = iy = iz = 1.0
    return (m[0] * sx * ix, m[1] * sx * iy, m[2] * sx * iz, 0.0, m[4] * sy * ix, m[5] * sy * iy, m[6] * sy * iz, 0.0,
            m[8] * sz * ix, m[9] * sz * iy, m[10] * sz * iz, 0.0, tx, ty, tz, 1.0)


def full_matrix(tx, ty, tz, rx, ry, rz, sx, sy, sz, order, hxy, hxz, hyz, rpx, rpy, rpz, rtx, rty, rtz,
                spx, spy, spz, stx, sty, stz, ax, ay, az):
    scale = (sx, 0.0, 0.0, 0.0, hxy * sy, sy, 0.0, 0.0, hxz * sz, hyz * sz, sz, 0.0, 0.0, 0.0, 0.0, 1.0)
    m = mmul(IDENTITY[:12] + (-spx, -spy, -spz, 1.0), scale)
    m = m[:12] + (m[12] + spx + stx - rpx, m[13] + spy + sty - rpy, m[14] + spz + stz - rpz, 1.0)
    m = mmul(mmul(m, x.euler_matrix(ax, ay, az)), x.euler_matrix(rx, ry, rz, order))
    return m[:12] + (m[12] + rpx + rtx + tx, m[13] + rpy + rty + ty, m[14] + rpz + rtz + tz, 1.0)


def fixed_limits(data, attr):
    """(lowest, highest) value a transform takes, or None when it has to be worked out: something drives
    the value or the limits."""
    names = spec.LIMITS.get(attr, ())
    if not any(n in data['values'] for n in names):
        return -INFINITE, INFINITE
    if any(n in data['wires'] for n in [attr] + names):
        return None
    get = data['values'].get
    return (get(names[1]) if get(names[0]) else -INFINITE), (get(names[3]) if get(names[2]) else INFINITE)


def limited(rig, node, data, attr):
    """A switch of the limits that is wired to a number gets it rounded."""
    def run(value, low_on, low, high_on, high):
        if abs(low_on) >= 0.5:
            value = max(value, low)
        return min(value, high) if abs(high_on) >= 0.5 else value
    rig.op(run, [rig.input(node, attr)] + rig.inputs(node, spec.LIMITS[attr], 0.0), node, [attr], 'limited')


_TRS = xyz('translate', 'rotate', 'scale')
_REST = ['shearXY', 'shearXZ', 'shearYZ'] + xyz('rotatePivot', 'rotatePivotTranslate', 'scalePivot',
                                                'scalePivotTranslate', 'rotateAxis')


def dag_matrix(rig, node, data, attr):
    ins = [rig.slot(node, a) for a in _TRS] + [rig.slot(node, 'rotateOrder')]
    if data['type'] == 'joint':
        ins += rig.inputs(node, xyz('jointOrient') + ['segmentScaleCompensate'] + xyz('inverseScale'))
        rig.op(joint_matrix, ins, node, ['matrix'])
    elif any(a in data['wires'] or (node, a) in rig.live or abs(data['values'].get(a, 0.0)) > 1e-9 for a in _REST):
        rig.op(full_matrix, ins + rig.inputs(node, _REST), node, ['matrix'])
    else:
        rig.op(simple_matrix, ins, node, ['matrix'])


def dag_parent(rig, node, data, attr):
    offset, parent = rig.input(node, 'offsetParentMatrix'), data['parent']
    if not parent or not data['values'].get('inheritsTransform', 1.0):
        rig.op(same, [offset], node, ['parentMatrix'])
        return
    world = rig.slot(parent, 'worldMatrix')
    if 'offsetParentMatrix' not in data['wires'] and tuple(data['values']['offsetParentMatrix']) == IDENTITY:
        rig.op(same, [world], node, ['parentMatrix'])
    else:
        rig.op(mmul, [offset, world], node, ['parentMatrix'])


def dag_world(rig, node, data, attr):
    rig.op(mmul, [rig.slot(node, 'matrix'), rig.slot(node, 'parentMatrix')], node, ['worldMatrix'])


def _inverse_of(source, target):
    def build(rig, node, data, attr):
        rig.op(minv, [rig.slot(node, source)], node, [target])
    return build


def _both(a, b):
    """Maya rounds a number wired into an on/off: a switch at 0.3 does not show what it fades in."""
    return 1.0 if abs(a) >= 0.5 and abs(b) >= 0.5 else 0.0


def dag_visible(rig, node, data, attr):
    """Not a Maya plug: visibility of the node and everything above it."""
    own = rig.input(node, 'visibility', 1.0)
    if data['parent']:
        rig.op(_both, [own, rig.slot(data['parent'], 'visible')], node, ['visible'], 'both')
    else:
        rig.op(same, [own], node, ['visible'])


def dag_shown(rig, node, data, attr):
    """Not a Maya plug: whether the shape of a control can be seen (IK/FK and vis switches)."""
    rig.op(_both, [rig.slot(node, 'visible'), rig.input(node, 'shapeVisibility', 1.0)], node, ['shown'], 'both')


DAG_OUT = {'matrix': dag_matrix, 'parentMatrix': dag_parent, 'worldMatrix': dag_world, 'visible': dag_visible,
           'shown': dag_shown,
           'parentInverseMatrix': _inverse_of('parentMatrix', 'parentInverseMatrix'),
           'worldInverseMatrix': _inverse_of('worldMatrix', 'worldInverseMatrix'),
           'inverseMatrix': _inverse_of('matrix', 'inverseMatrix')}


@outputs('locator', *xyz('worldPosition'))
def locator(rig, node, data, attr):
    rig.op(lambda a, b, c, m: x.point((a, b, c), m),
           rig.inputs(node, xyz('localPosition'), 0.0) + [rig.slot(data['parent'], 'worldMatrix')],
           node, xyz('worldPosition'), 'locator')


# scalars -------------------------------------------------------------------------
@outputs('unitConversion', 'output', *xyz('output'))
def unit_conversion(rig, node, data, attr):
    """One value, or a whole vector converted through a single node (outputX/Y/Z)."""
    rig.op(lambda a, f: a * f, rig.inputs(node, [attr.replace('output', 'input'), 'conversionFactor']), node, [attr],
           'multiply')


def _divide(a, b):
    return a / b if b else 0.0


def _power(a, b):
    try:
        r = a ** b
    except (ZeroDivisionError, OverflowError):
        return 0.0
    return 0.0 if isinstance(r, complex) else r


_MD = {0: (lambda a, b: a, 'same'), 1: (lambda a, b: a * b, 'multiply'), 2: (_divide, 'divide'), 3: (_power, 'power')}


@outputs('multiplyDivide', *xyz('output'))
def multiply_divide(rig, node, data, attr):
    run, code = _MD[int(data['values']['operation'])]
    rig.op(run, rig.inputs(node, ['input1' + attr[-1], 'input2' + attr[-1]]), node, [attr], code)


_PMA = {0: (lambda *v: v[0], 'same'), 1: (lambda *v: sum(v), 'add_all'),
        2: (lambda *v: v[0] - sum(v[1:]), 'subtract_all'), 3: (lambda *v: sum(v) / len(v), 'average')}


@outputs('plusMinusAverage', 'output1D', 'output3Dx', 'output3Dy', 'output3Dz')
def plus_minus_average(rig, node, data, attr):
    if attr == 'output1D':
        ins = [rig.input(node, 'input1D[{}]'.format(i)) for i in indices(data, 'input1D')]
    else:
        ins = [rig.input(node, 'input3D[{}].input3D{}'.format(i, attr[-1])) for i in indices(data, 'input3D')]
    run, code = _PMA[int(data['values']['operation'])]
    rig.op(run, ins or [rig.const(0.0)], node, [attr], code)


@outputs('blendColors', *rgb('output'))
def blend_colors(rig, node, data, attr):
    c = attr[-1]
    rig.op(lambda b, p, q: p * b + q * (1.0 - b), rig.inputs(node, ['blender', 'color1' + c, 'color2' + c]), node, [attr],
           'blend_colors')


@outputs('clamp', *rgb('output'))
def clamp(rig, node, data, attr):
    c = attr[-1]
    rig.op(lambda v, lo, hi: lo if v < lo else (hi if v > hi else v),
           rig.inputs(node, ['input' + c, 'min' + c, 'max' + c]), node, [attr], 'clamp')


_COMPARE = {0: lambda a, b: abs(a - b) < 1e-6, 1: lambda a, b: abs(a - b) >= 1e-6, 2: lambda a, b: a > b,
            3: lambda a, b: a >= b, 4: lambda a, b: a < b, 5: lambda a, b: a <= b}


@outputs('condition', *rgb('outColor'))
def condition(rig, node, data, attr):
    operation, c = int(data['values']['operation']), attr[-1]
    test = _COMPARE[operation]
    rig.op(lambda a, b, t, f: t if test(a, b) else f,
           rig.inputs(node, ['firstTerm', 'secondTerm', 'colorIfTrue' + c, 'colorIfFalse' + c]), node, [attr],
           'condition', [operation])


@outputs('lessThan', 'output')
def less_than(rig, node, data, attr):
    rig.op(lambda a, b, t, f: t if a < b else f, rig.inputs(node, ['input1', 'input2']) + [rig.const(1.0), rig.const(0.0)],
           node, ['output'], 'condition', [4])


@outputs('setRange', *xyz('outValue'))
def set_range(rig, node, data, attr):
    def run(value, low, high, old_low, old_high):
        if old_low == old_high:
            return value
        return low + (min(max(value, old_low), old_high) - old_low) / (old_high - old_low) * (high - low)
    rig.op(run, rig.inputs(node, [k + attr[-1] for k in ('value', 'min', 'max', 'oldMin', 'oldMax')]), node, [attr],
           'set_range')


@outputs('sin', 'output')
def sine(rig, node, data, attr):
    rig.op(sin, [rig.input(node, 'input')], node, ['output'], 'sine')


@outputs('multDoubleLinear', 'output')
@outputs('addDoubleLinear', 'output')
def two_inputs(rig, node, data, attr):
    run, code = _MD[1] if data['type'] == 'multDoubleLinear' else _PMA[1]
    rig.op(run, rig.inputs(node, ['input1', 'input2']), node, ['output'], code)


@outputs('floatConstant', 'outFloat')
def float_constant(rig, node, data, attr):
    rig.op(same, [rig.input(node, 'inFloat')], node, ['outFloat'])


_FLOAT_MATH = {0: _PMA[1], 1: _PMA[2], 2: _MD[1], 3: _MD[2], 6: _MD[3]}


@outputs('floatMath', 'outFloat')
def float_math(rig, node, data, attr):
    operation, ins = int(data['values']['operation']), rig.inputs(node, ['floatA', 'floatB'])
    if operation in (4, 5):                             # the smaller, the bigger
        test = {4: 4, 5: 3}[operation]
        rig.op(lambda a, b, t, f: t if _COMPARE[test](a, b) else f, ins + ins, node, ['outFloat'], 'condition', [test])
        return
    run, code = _FLOAT_MATH[operation]
    rig.op(run, ins, node, ['outFloat'], code)


@outputs('animCurveUU', 'output')
@outputs('animCurveUA', 'output')
@outputs('animCurveUL', 'output')
def driven_key(rig, node, data, attr):
    """Between two keys a Bezier curve: four inputs and four values."""
    get = data['values'].get
    spans = [[get('span[{}].{}{}'.format(i, k, n)) for k in 'xy' for n in range(4)] for i in indices(data, 'span')]
    before, after = get('slopeBefore'), get('slopeAfter')

    def bezier(a, b, c, d, t):
        s = 1.0 - t
        return s * s * s * a + 3.0 * s * s * t * b + 3.0 * s * t * t * c + t * t * t * d

    def run(at):
        first, last = spans[0], spans[-1]
        if at <= first[0]:
            return first[4] + (at - first[0]) * before
        if at >= last[3]:
            return last[7] + (at - last[3]) * after
        span = next(s for s in spans if at < s[3])
        low, high = 0.0, 1.0
        for _ in range(50):
            middle = 0.5 * (low + high)
            if bezier(*span[:4], middle) < at:
                low = middle
            else:
                high = middle
        return bezier(*span[4:], 0.5 * (low + high))
    rig.op(run, [rig.input(node, 'input')], node, ['output'], 'driven_key', [before, after] + [v for s in spans for v in s])


@outputs('remapValue', 'outValue', *rgb('outColor'))
def remap_value(rig, node, data, attr):
    array, value = ('value', 'FloatValue') if attr == 'outValue' else ('color', 'Color' + attr[-1])
    keys = sorted(tuple(data['values']['{0}[{1}].{0}_{2}'.format(array, i, a)] for a in ('Position', value, 'Interp'))
                  for i in indices(data, array))
    if any(interp == 3.0 for _, _, interp in keys):
        raise NotImplementedError('the spline keys of a remapValue are not known: ' + node)

    def ramp(at):
        if at <= keys[0][0]:
            return keys[0][1]
        for (p, a, interp), (q, b, _) in zip(keys, keys[1:]):
            if at < q:
                part = (at - p) / (q - p)
                return a + (b - a) * (0.0 if interp == 0.0 else part if interp == 1.0 else 0.5 - 0.5 * cos(pi * part))
        return keys[-1][1]

    def run(value, low, high, out_low, out_high):
        part = min(max((value - low) / (high - low), 0.0), 1.0) if high != low else 0.0
        return out_low + (out_high - out_low) * ramp(part)
    rig.op(run, rig.inputs(node, ['inputValue', 'inputMin', 'inputMax', 'outputMin', 'outputMax']), node, [attr],
           'remap', [v for key in keys for v in key])


@outputs('pairBlend', *xyz('outTranslate', 'outRotate'))
def pair_blend(rig, node, data, attr):
    if attr.startswith('outRotate') and data['values']['rotInterpolation']:
        def run(w, a, b, c, d, e, f, order):
            first, second = x.matrix_quat(x.euler_matrix(a, b, c, order)), x.matrix_quat(x.euler_matrix(d, e, f, order))
            return x.matrix_euler(x.quat_matrix(x.slerp(first, second, w)), order)
        rig.op(run, rig.inputs(node, ['weight'] + ['inRotate' + a + n for n in '12' for a in 'XYZ'] + ['rotateOrder']), node,
               xyz('outRotate'), 'pair_blend')
        return
    plug = attr.replace('out', 'in')
    rig.op(lambda b, p, q: p * (1.0 - b) + q * b, rig.inputs(node, ['weight', plug + '1', plug + '2']), node, [attr],
           'blend_two')


@outputs('reverse', *xyz('output'))
def reverse(rig, node, data, attr):
    rig.op(lambda a: 1.0 - a, [rig.input(node, 'input' + attr[-1])], node, [attr], 'reverse')


@outputs('blendTwoAttr', 'output')
def blend_two(rig, node, data, attr):
    rig.op(lambda b, p, q: p * (1.0 - b) + q * b,
           rig.inputs(node, ['attributesBlender', 'input[0]', 'input[1]'], 0.0), node, ['output'], 'blend_two')


@outputs('blendWeighted', 'output')
def blend_weighted(rig, node, data, attr):
    ids = indices(data, 'input')
    count = len(ids)
    ins = [rig.input(node, 'input[{}]'.format(i)) for i in ids]
    ins += [rig.input(node, 'weight[{}]'.format(i), 1.0) for i in ids]
    rig.op(lambda *v: sum(v[i] * v[i + count] for i in range(count)), ins, node, ['output'], 'weighted_sum')


@outputs('combinationShape', 'outputWeight')
def combine(rig, node, data, attr):
    """The weight of a corrective: all of them multiplied, the lowest one, or their harmonic mean"""
    method = int(data['values']['combinationMethod'])

    def run(*values):
        if method == 1:
            return min(values)
        if method == 2:
            return len(values) / sum(1.0 / v for v in values) if min(values) > 0.0 else 0.0
        result = 1.0
        for v in values:
            result *= v
        return result
    rig.op(run, [rig.input(node, 'inputWeight[{}]'.format(i)) for i in indices(data, 'inputWeight')], node, [attr],
           'combine', [method])


@outputs('animBlendNodeAdditiveDA', 'output')
def anim_blend(rig, node, data, attr):
    rig.op(lambda a, b, p, q: a * p + b * q, rig.inputs(node, ['inputA', 'inputB', 'weightA', 'weightB']), node, ['output'],
           'anim_blend')


# vectors --------------------------------------------------------------------------
@outputs('angleBetween', 'angle', *xyz('axis'))
def angle_between(rig, node, data, attr):
    def angle(a, b, c, d, e, f):
        p, q = (a, b, c), (d, e, f)
        axis, along = x.cross(p, q), x.dot(p, q)
        size = x.length(axis)
        if size <= 1e-9 * abs(along):                   # on one line: Z, or what Maya takes to turn around
            axis, big = (0.0, 0.0, 1.0), max(range(3), key=lambda i: abs(p[i]))
            if along < 0.0:
                axis = ((-b, a, 0.0), (0.0, -c, b), (c, 0.0, -a))[big]
        return (atan2(size, along),) + tuple(x.norm(axis, (0.0, 0.0, 1.0)))
    rig.op(angle, rig.inputs(node, xyz('vector1', 'vector2')), node, ['angle'] + xyz('axis'), 'angle_between')


@outputs('angleBetween', *xyz('euler'))
def angle_between_euler(rig, node, data, attr):
    def turn(angle, a, b, c):
        return x.matrix_euler(x.axis_angle((a, b, c), angle))
    rig.op(turn, [rig.slot(node, a) for a in ['angle'] + xyz('axis')], node, xyz('euler'), 'axis_angle_euler')


@outputs('axisAngleToQuat', *(xyz('outputQuat') + ['outputQuatW']))
def axis_angle(rig, node, data, attr):
    def quat(angle, a, b, c):
        axis, s = x.norm((a, b, c)), sin(angle * 0.5)
        return axis[0] * s, axis[1] * s, axis[2] * s, cos(angle * 0.5)
    rig.op(quat, rig.inputs(node, ['inputAngle'] + xyz('inputAxis')), node, xyz('outputQuat') + ['outputQuatW'],
           'axis_angle_quat')


@outputs('vectorProduct', *xyz('output'))
def vector_product(rig, node, data, attr):
    operation, unit = int(data['values']['operation']), bool(data['values']['normalizeOutput'])

    def run(m, a, b, c, d, e, f):
        p, q = (a, b, c), (d, e, f)
        if operation == 1:
            if unit:
                p, q = x.norm(p), x.norm(q)
            return (x.dot(p, q),) * 3
        r = {0: lambda: p, 2: lambda: x.cross(p, q), 3: lambda: x.vector(p, m), 4: lambda: x.point(p, m)}[operation]()
        return x.norm(r) if unit else r
    rig.op(run, [rig.input(node, 'matrix')] + rig.inputs(node, xyz('input1', 'input2')), node, xyz('output'),
           'vector_product', [operation, unit])


@outputs('pointMatrixMult', *xyz('output'))
def point_matrix_mult(rig, node, data, attr):
    move, zero = x.vector if data['values']['vectorMultiply'] else x.point, rig.const(0.0)
    rig.op(lambda m, a, b, c, *_: move((a, b, c), m), [rig.input(node, 'inMatrix')] + rig.inputs(node, xyz('inPoint')) + [zero] * 3,
           node, xyz('output'), 'vector_product', [3 if data['values']['vectorMultiply'] else 4, False])


@outputs('distanceBetween', 'distance')
def distance_between(rig, node, data, attr):
    rig.op(lambda m, n, a, b, c, d, e, f: x.length(x.sub(x.point((a, b, c), m), x.point((d, e, f), n))),
           rig.inputs(node, ['inMatrix1', 'inMatrix2'] + xyz('point1', 'point2')), node, ['distance'], 'distance_between')


@outputs('distanceDimShape', 'distance')
def distance_dim(rig, node, data, attr):
    rig.op(lambda a, b, c, d, e, f: sqrt((a - d) ** 2 + (b - e) ** 2 + (c - f) ** 2),
           rig.inputs(node, xyz('startPoint', 'endPoint')), node, ['distance'], 'distance_points')


# matrices -------------------------------------------------------------------------
@outputs('composeMatrix', 'outputMatrix')
def compose_matrix(rig, node, data, attr):
    if any(abs(data['values']['inputShear' + a]) > 1e-9 for a in 'XYZ'):
        raise NotImplementedError('composeMatrix with shear: ' + node)
    move, scale = rig.inputs(node, xyz('inputTranslate')), rig.inputs(node, xyz('inputScale'))
    if data['values']['useEulerRotation']:
        rig.op(simple_matrix, move + rig.inputs(node, xyz('inputRotate')) + scale + [rig.input(node, 'inputRotateOrder')],
               node, ['outputMatrix'])
        return

    def from_quat(tx, ty, tz, a, b, c, w, sx, sy, sz):
        m = x.quat_matrix((a, b, c, w))
        return (m[0] * sx, m[1] * sx, m[2] * sx, 0.0, m[4] * sy, m[5] * sy, m[6] * sy, 0.0,
                m[8] * sz, m[9] * sz, m[10] * sz, 0.0, tx, ty, tz, 1.0)
    rig.op(from_quat, move + rig.inputs(node, xyz('inputQuat') + ['inputQuatW']) + scale, node, ['outputMatrix'],
           'quat_compose')


_DEC_T, _DEC_R, _DEC_S = xyz('outputTranslate'), xyz('outputRotate'), xyz('outputScale')
_DEC_Q = xyz('outputQuat') + ['outputQuatW']


@outputs('decomposeMatrix', *(_DEC_T + _DEC_R + _DEC_S + _DEC_Q))
def decompose_matrix(rig, node, data, attr):
    m = rig.input(node, 'inputMatrix')
    if attr in _DEC_T:
        rig.op(x.translation, [m], node, _DEC_T)
        return
    if (node, '_rotation') not in rig.plugs:
        def split(value):
            scale, rot, _, _ = x.decompose(value)
            return scale[0], scale[1], scale[2], rot
        rig.op(split, [m], node, _DEC_S + ['_rotation'])
    rotation = rig.plugs[(node, '_rotation')]
    if attr in _DEC_R:
        rig.op(x.matrix_euler, [rotation, rig.input(node, 'inputRotateOrder')], node, _DEC_R)
    elif attr in _DEC_Q:
        rig.op(x.matrix_quat, [rotation], node, _DEC_Q)


@outputs('quatToEuler', *xyz('outputRotate'))
def quat_to_euler(rig, node, data, attr):
    rig.op(lambda a, b, c, w, order: x.matrix_euler(x.quat_matrix((a, b, c, w)), order),
           rig.inputs(node, xyz('inputQuat') + ['inputQuatW', 'inputRotateOrder']), node, xyz('outputRotate'), 'quat_euler')


@outputs('eulerToQuat', *(xyz('outputQuat') + ['outputQuatW']))
def euler_to_quat(rig, node, data, attr):
    rig.op(lambda a, b, c, order: x.matrix_quat(x.euler_matrix(a, b, c, order)),
           rig.inputs(node, xyz('inputRotate') + ['inputRotateOrder']), node, _DEC_Q, 'euler_quat')


@outputs('inverseMatrix', 'outputMatrix')
def inverse_matrix(rig, node, data, attr):
    rig.op(minv, [rig.input(node, 'inputMatrix')], node, ['outputMatrix'])


def mult_all(*matrices):
    m = matrices[0]
    for other in matrices[1:]:
        m = mmul(m, other)
    return m


@outputs('fourByFourMatrix', 'output')
def four_by_four(rig, node, data, attr):
    rig.op(lambda *v: v, rig.inputs(node, ['in{}{}'.format(i, j) for i in range(4) for j in range(4)]), node, ['output'],
           'matrix_of')


@outputs('multMatrix', 'matrixSum')
def mult_matrix(rig, node, data, attr):
    ins = [rig.input(node, 'matrixIn[{}]'.format(i)) for i in indices(data, 'matrixIn')]
    rig.op(mult_all, ins or [rig.const(IDENTITY)], node, ['matrixSum'])


@outputs('wtAddMatrix', 'matrixSum')
def wt_add_matrix(rig, node, data, attr):
    ids = indices(data, 'wtMatrix')
    count = len(ids)
    rig.op(lambda *v: tuple(sum(v[i][e] * v[count + i] for i in range(count)) for e in range(16)),
           [rig.input(node, 'wtMatrix[{}].matrixIn'.format(i)) for i in ids]
           + [rig.input(node, 'wtMatrix[{}].weightIn'.format(i)) for i in ids], node, ['matrixSum'], 'weighted_matrix')


@outputs('pickMatrix', 'outputMatrix')
def pick_matrix(rig, node, data, attr):
    t, r, s, h = [bool(data['values'][a]) for a in ('useTranslate', 'useRotate', 'useScale', 'useShear')]

    def run(m):
        scale, rot, shear, trans = x.decompose(m)
        return x.compose(scale if s else (1.0, 1.0, 1.0), rot if r else IDENTITY,
                         shear if h else (0.0, 0.0, 0.0), trans if t else (0.0, 0.0, 0.0))
    rig.op(run, [rig.input(node, 'inputMatrix')], node, ['outputMatrix'], 'pick_matrix', [t, r, s, h])


def lerp(a, b, w):
    return tuple(p + (q - p) * w for p, q in zip(a, b))


@outputs('blendMatrix', 'outputMatrix')
def blend_matrix(rig, node, data, attr):
    ids = [i for i in indices(data, 'target') if data['values'].get('target[{}].useMatrix'.format(i), 1.0)]
    leaves = ('targetMatrix', 'weight', 'translateWeight', 'rotateWeight', 'scaleWeight', 'shearWeight')

    def run(m, envelope, *v):
        for i in range(0, len(v), 6):
            target, w, wt, wr, ws, wh = v[i:i + 6]
            w *= envelope
            if not w:
                continue
            s0, r0, h0, t0 = x.decompose(m)
            s1, r1, h1, t1 = x.decompose(target)
            rot = x.quat_matrix(x.slerp(x.matrix_quat(r0), x.matrix_quat(r1), w * wr))
            m = x.compose(lerp(s0, s1, w * ws), rot, lerp(h0, h1, w * wh), lerp(t0, t1, w * wt))
        return m
    rig.op(run, rig.inputs(node, ['inputMatrix', 'envelope'])
           + [rig.input(node, 'target[{}].{}'.format(i, a), 1.0) for i in ids for a in leaves], node, ['outputMatrix'],
           'blend_matrix')


@outputs('aimMatrix', 'outputMatrix')
def aim_matrix(rig, node, data, attr):
    primary, secondary = int(data['values']['primaryMode']), int(data['values']['secondaryMode'])

    def goal(mode, target, matrix, inside):
        """Direction to reach: 1 aims at a point, 2 aligns with a vector."""
        move = x.point if mode == 1 else x.vector
        return x.norm(move(move(target, matrix), inside))

    def run(m, pm, sm, a, b, c, d, e, f, g, h, i, j, k, l, envelope):
        inside = minv(m)                                # it turns before the scale and shear of the input, not after
        want = goal(primary, (d, e, f), pm, inside) if primary else (0.0, 0.0, 0.0)
        if x.length(want) < 0.5:
            return m
        rot = x.shortest_arc(x.norm((a, b, c)), want)
        if secondary:
            up = x.perp(x.vector((g, h, i), rot), want)
            aim = x.perp(goal(secondary, (j, k, l), sm, inside), want)
            if x.length(aim) > 1e-9 and x.length(up) > 1e-9:
                rot = mmul(rot, x.axis_angle(want, x.signed_angle(up, aim, want)))
        if envelope != 1.0:
            rot = x.quat_matrix(x.slerp((0.0, 0.0, 0.0, 1.0), x.matrix_quat(rot), envelope))
        return mmul(rot, m)
    rig.op(run, rig.inputs(node, ['inputMatrix', 'primaryTargetMatrix', 'secondaryTargetMatrix'] + xyz(
        'primaryInputAxis', 'primaryTargetVector', 'secondaryInputAxis', 'secondaryTargetVector') + ['envelope']),
           node, ['outputMatrix'],
           'aim_matrix', [primary, secondary])


# constraints -------------------------------------------------------------------------
_CT, _CR, _CS = xyz('constraintTranslate'), xyz('constraintRotate'), xyz('constraintScale')


def blend_quats(quats, weights, average):
    """The two interpType of Maya: Average adds them up as they are, Shortest goes from one to the next."""
    if average:
        return tuple(sum(q[i] * w for q, w in zip(quats, weights)) for i in range(4))
    total, result = sum(weights), quats[0]
    for q, w in zip(quats[1:], weights[1:]):
        result = x.slerp(result, q, w / total)
    return result


def _targets(rig, node, data, names):
    return [rig.input(node, 'target[{}].{}'.format(i, n)) for i in indices(data, 'target') for n in names]


def constrain(rig, run, ins, node, outs, code, rest, params=()):
    """rig.op() for a constraint: when no target has weight it goes to its rest position."""
    weights = [rig.input(node, 'target[{}].targetWeight'.format(i)) for i in indices(rig.graph[node], 'target')]
    if any((rig.constant(w) or 0.0) > 0.0 for w in weights):
        rig.op(run, ins, node, outs, code, params)
        return
    pulled = rig.op(run, ins, node, ['_' + o for o in outs], code, params)
    rig.op(lambda a, b, c, d, e, f, *w: (a, b, c) if sum(w) > 0.0 else (d, e, f), list(pulled) + rig.inputs(node, xyz(rest))
           + weights, node, outs, 'or_rest')


def target_quat(turn, parent, parent_inverse):
    """A target's rotation in the space of the constrained node. Only the spaces lose their scale and
    mirroring; the scale of the target itself never counts. The sign is Maya's, and an average depends on it."""
    space = x.constraint_rotation(mmul(parent, parent_inverse))
    return x.quat_mul(turn, x.euler_quat(x.matrix_euler(space)))


def joint_euler(local, ox, oy, oz, order, followed, offset=(0.0, 0.0, 0.0)):
    """Local rotation -> rotate, under a joint orient, with the offset of the constraint applied before it.

    followed: (rotate, rotate order) of every target with weight. A single one in the same rotate
    order hands its turns over: the angles stay next to its own. With an offset they are chosen
    without it, and the result is the set closest to the sum of both."""
    if ox or oy or oz:
        local = mmul(local, minv(x.euler_matrix(ox, oy, oz)))
    if len(followed) == 1 and followed[0][1] == order:
        angles = x.closest_euler(local, followed[0][0], order)
    else:
        angles = x.matrix_euler(local, order)
    if not any(offset):
        return angles
    return x.closest_euler(mmul(x.euler_matrix(*offset, order), local), x.add(angles, offset), order)


@outputs('parentConstraint', *(_CT + _CR))
def parent_constraint(rig, node, data, attr):
    names = xyz('targetTranslate', 'targetRotate', 'targetScale') + ['targetRotateOrder'] + xyz('targetJointOrient') + [
        'targetScaleCompensate'] + xyz('targetInverseScale') + xyz('targetRotatePivot', 'targetRotateTranslate') + [
        'targetParentMatrix', 'targetWeight'] + xyz('targetOffsetTranslate', 'targetOffsetRotate')
    step, average = len(names), data['values']['interpType'] == 1.0

    def run(pim, order, px, py, pz, qx, qy, qz, ox, oy, oz, a, b, c, d, e, f, *v):
        position, quats, weights, followed, total = (0.0, 0.0, 0.0), [], [], [], 0.0
        for n in range(0, len(v), step):
            t = v[n:n + step]
            w = t[24]
            if w <= 0.0:
                continue
            # the frame sits on the target's rotate pivot
            world = mmul(joint_matrix(t[0] + t[17] + t[20], t[1] + t[18] + t[21], t[2] + t[19] + t[22], *t[3:17]), t[23])
            position = x.add(position, x.mul(x.point(t[25:28], world), w))
            own = x.quat_mul(x.euler_quat(t[3:6], t[9]), x.euler_quat(t[10:13]))
            quats.append(target_quat(x.quat_mul(x.euler_quat(t[28:31], order), own), t[23], pim))
            weights.append(w)
            followed.append((t[3:6], t[9]))
            total += w
        if not total:
            return a, b, c, d, e, f
        p = x.point(x.mul(position, 1.0 / total), pim)
        return (p[0] - px - qx, p[1] - py - qy, p[2] - pz - qz) + joint_euler(
            x.quat_matrix(blend_quats(quats, weights, average)), ox, oy, oz, order, followed)
    rig.op(run, rig.inputs(node, ['constraintParentInverseMatrix', 'constraintRotateOrder'] + xyz(
        'constraintRotatePivot', 'constraintRotateTranslate', 'constraintJointOrient', 'restTranslate', 'restRotate'))
        + _targets(rig, node, data, names), node, _CT + _CR, 'parent_constraint', [average])


@outputs('orientConstraint', *_CR)
def orient_constraint(rig, node, data, attr):
    names = xyz('targetRotate') + ['targetRotateOrder'] + xyz('targetJointOrient') + ['targetParentMatrix', 'targetWeight']
    average = data['values']['interpType'] == 1.0

    def run(pim, order, ox, oy, oz, fx, fy, fz, *v):
        quats, weights, followed = [], [], []
        for n in range(0, len(v), 9):
            rx, ry, rz, ro, jx, jy, jz, parent, w = v[n:n + 9]
            if w > 0.0:
                quats.append(target_quat(x.quat_mul(x.euler_quat((rx, ry, rz), ro), x.euler_quat((jx, jy, jz))), parent, pim))
                weights.append(w)
                followed.append(((rx, ry, rz), ro))
        local = x.quat_matrix(blend_quats(quats, weights, average)) if quats else IDENTITY
        return joint_euler(local, ox, oy, oz, order, followed, (fx, fy, fz))
    if 'scaleCompensate' in data['wires']:
        raise NotImplementedError('{}.scaleCompensate is wired, and the solver reads it only once'.format(node))
    inside = rig.input(node, 'constraintParentInverseMatrix')
    stretch = rig.inputs(node, xyz('inverseScale'), 1.0)
    if data['values'].get('scaleCompensate') and any(rig.constant(s) != 1.0 for s in stretch):
        # what the joint does not inherit of the scale of its parent, its constraint does not see either
        none = rig.const(0.0)
        scale, = rig.op(simple_matrix, [none] * 6 + stretch + [none], node, ['_stretch'])
        inside, = rig.op(mmul, [inside, scale], node, ['_inside'])
    constrain(rig, run, [inside] + rig.inputs(node, ['constraintRotateOrder'] + xyz(
        'constraintJointOrient', 'offset')) + _targets(rig, node, data, names), node, _CR, 'orient_constraint', 'restRotate',
        [average])


_POINT = xyz('targetTranslate', 'targetRotatePivot', 'targetRotateTranslate') + ['targetParentMatrix', 'targetWeight']


def _average_point(v):
    total, position = 0.0, (0.0, 0.0, 0.0)
    for n in range(0, len(v), 11):
        a, b, c, d, e, f, g, h, i, parent, w = v[n:n + 11]
        position = x.add(position, x.mul(x.point((a + d + g, b + e + h, c + f + i), parent), w))
        total += w
    return x.mul(position, 1.0 / total) if total else position


@outputs('pointConstraint', *_CT)
def point_constraint(rig, node, data, attr):
    def run(pim, px, py, pz, qx, qy, qz, ox, oy, oz, *v):
        p = x.point(_average_point(v), pim)
        return p[0] - px - qx + ox, p[1] - py - qy + oy, p[2] - pz - qz + oz
    constrain(rig, run, rig.inputs(node, ['constraintParentInverseMatrix'] + xyz(
        'constraintRotatePivot', 'constraintRotateTranslate', 'offset')) + _targets(rig, node, data, _POINT), node, _CT,
        'point_constraint', 'restTranslate')


def _aim(own_aim, own_up, aim, up):
    """Turn that takes own_aim to aim, and then around it own_up as close to up as it gets. Maya skips the second
    part, or takes the wrong axis for it, when an up runs almost along its aim; its limits are the ones here, and up
    has to come with the length that the space gives to a unit vector."""
    own_aim, aim = x.norm(own_aim), x.norm(aim)
    turn = x.shortest_arc(own_aim, aim)
    own_side, side = x.perp(x.vector(x.norm(own_up), turn), aim), x.perp(up, aim)
    size = x.length(own_side) * x.length(side)
    if size < 1e-5:
        return turn
    own_side, side = x.norm(own_side), x.norm(side)
    same, apart = x.dot(own_side, side), x.dot(x.cross(own_side, side), aim)
    axis = aim
    if abs(apart) * size < 1e-5:
        if same > 0.0:
            return turn
        if abs(apart) >= 2e-5:
            axis, apart = x.across(own_side), abs(apart)
    return mmul(turn, x.axis_angle(axis, atan2(apart, same)))


@outputs('aimConstraint', *_CR)
def aim_constraint(rig, node, data, attr):
    kind = int(data['values']['worldUpType'])

    def run(pim, order, upm, compensate, ix, iy, iz, tx, ty, tz, px, py, pz, qx, qy, qz, ox, oy, oz, a, b, c, d, e, f,
            g, h, i, fx, fy, fz, rx, ry, rz, *v):
        if not any(v[10::11]):
            return rx, ry, rz
        size = (ix, iy, iz) if compensate else (1.0, 1.0, 1.0)
        place, parent = (tx + px + qx, ty + py + qy, tz + pz + qz), minv(pim)
        here = x.point(place, parent)
        aim = x.vector(x.sub(_average_point(v), here), pim)
        up = {0: lambda: (0.0, 1.0, 0.0), 1: lambda: x.sub(x.translation(upm), here), 2: lambda: x.vector((g, h, i), upm),
              3: lambda: (g, h, i)}[kind]()
        # the direction goes into the space of the parent, the up vector through the transposed matrix and as it is
        aim = tuple(value * size[n] for n, value in enumerate(aim))
        up = x.norm(up)
        up = tuple(x.dot(up, parent[n * 4:n * 4 + 3]) for n in range(3))
        return joint_euler(_aim((a, b, c), (d, e, f), aim, up), ox, oy, oz, order, (), (fx, fy, fz))
    rig.op(run, rig.inputs(node, ['constraintParentInverseMatrix', 'constraintRotateOrder', 'worldUpMatrix', 'scaleCompensate']
                           + xyz('inverseScale', 'constraintTranslate', 'constraintRotatePivot', 'constraintRotateTranslate',
                                 'constraintJointOrient', 'aimVector', 'upVector', 'worldUpVector', 'offset', 'restRotate'))
           + _targets(rig, node, data, _POINT), node, _CR, 'aim_constraint', [kind])


@outputs('poleVectorConstraint', *_CT)
def pole_vector_constraint(rig, node, data, attr):
    def run(pim, space, px, py, pz, ox, oy, oz, *v):
        p = x.vector(x.sub(_average_point(v), x.point((px, py, pz), space)), pim)
        return p[0] + ox, p[1] + oy, p[2] + oz
    constrain(rig, run, rig.inputs(node, ['constraintParentInverseMatrix', 'pivotSpace'] + xyz(
        'constraintRotatePivot', 'offset')) + _targets(rig, node, data, _POINT), node, _CT, 'pole_vector', 'restTranslate')


@outputs('scaleConstraint', *_CS)
def scale_constraint(rig, node, data, attr):
    def part(value, weight):
        return value if weight == 1.0 else copysign(abs(value) ** weight, value)

    def run(pim, ox, oy, oz, compensate, *v):
        """The weights are powers. Every target brings the offset and its sign, also without weight."""
        total = sum(v[4::5]) or 1.0
        s = (1.0, 1.0, 1.0) if compensate else x.decompose(pim)[0]      # a joint that ignores the scale of its parent
        for n in range(0, len(v), 5):
            p, w = x.decompose(v[n + 3])[0], v[n + 4] / total
            s = [a * part(b * c, w) * part(o, 1.0 / total) for a, b, c, o in zip(s, v[n:n + 3], p, (ox, oy, oz))]
        return tuple(s)
    constrain(rig, run, rig.inputs(node, ['constraintParentInverseMatrix'] + xyz('offset') + ['constraintScaleCompensate'])
              + _targets(rig, node, data, xyz('targetScale') + ['targetParentMatrix', 'targetWeight']), node, _CS,
              'scale_constraint', 'restScale')


# geometry: a slot holds the list of points, the topology stays in the node ----------------
def local_points(rig, node, data, attr):
    wire = data['wires'].get('create')
    if wire:
        rig.op(same, [rig.slot(*wire)], node, ['local'])
        return
    base = [tuple(p) for p in data['geo']['points']]
    driven = [(i, a, 'controlPoints[{}].{}Value'.format(i, 'xyz'[a]))
              for i in indices(data, 'controlPoints') for a in range(3)]
    driven = [d for d in driven if d[2] in data['wires']]
    if not driven:
        rig.op(lambda: base, [], node, ['local'])
        return

    def run(*v):
        points = [list(p) for p in base]
        for (i, a, _), value in zip(driven, v):
            points[i][a] = value
        return [tuple(p) for p in points]
    rig.op(run, [rig.input(node, plug) for _, _, plug in driven], node, ['local'], 'drive_points',
           [v for p in base for v in p] + [v for i, a, _ in driven for v in (i, a)])


def world_points(rig, node, data, attr):
    rig.op(lambda points, m: [x.point(p, m) for p in points],
           [rig.slot(node, 'local'), rig.slot(data['parent'], 'worldMatrix')], node, ['worldSpace'],
           'world_points')


def shape_world(rig, node, data, attr):
    rig.op(same, [rig.slot(data['parent'], 'worldMatrix')], node, ['worldMatrix'])


for _kind in ('nurbsCurve', 'bezierCurve', 'nurbsSurface'):
    BUILDERS[(_kind, 'worldMatrix')] = shape_world
    BUILDERS[(_kind, 'local')] = local_points
    BUILDERS[(_kind, 'worldSpace')] = world_points


def topology(rig, node):
    """(degrees, full knot vectors, cv counts) of a shape."""
    geo = rig.graph[node]['geo']
    return geo['degree'], [x.full_knots(k) for k in geo['knots']], geo['shape']


def deformer_input(rig, node, data):
    """Deformers work on the local points of the shape plugged in, whatever space the wire says."""
    source, attr = data['wires']['inputGeometry']
    return rig.slot(source, 'local' if attr.startswith('worldSpace') else attr)


@outputs('skinCluster', 'outputGeometry')
def skin_cluster(rig, node, data, attr):
    ids = data['weights']['influences']
    table = [[(n, w) for n, w in enumerate(row) if w] for row in data['weights']['rows']]
    geom = tuple(data['values']['geomMatrix'])
    back, count = minv(geom), len(ids)

    def run(points, *m):
        skin = [mmul(mmul(mmul(geom, m[count + i]), m[i]), back) for i in range(count)]
        result = []
        for p, row in zip(points, table):
            q = (0.0, 0.0, 0.0)
            for n, w in row:
                q = x.add(q, x.mul(x.point(p, skin[n]), w))
            result.append(q)
        return result
    rig.op(run, [deformer_input(rig, node, data)] + [rig.input(node, 'matrix[{}]'.format(i)) for i in ids]
           + [rig.input(node, 'bindPreMatrix[{}]'.format(i)) for i in ids], node, ['outputGeometry'], 'skin',
           list(geom) + [v for row in table for v in [len(row)] + [e for pair in row for e in pair]])


@outputs('blendShape', 'outputGeometry')
def blend_shape(rig, node, data, attr):
    ids = indices(data, 'weight')
    space = 'worldSpace' if data.get('origin', 1) == 0 else 'local'
    ins = [deformer_input(rig, node, data)]
    for i in ids:
        ins += [rig.slot(data['wires']['targetGeometry[{}]'.format(i)][0], space), rig.input(node, 'weight[{}]'.format(i))]

    def run(points, *v):
        result = points
        for n in range(0, len(v), 2):
            result = [x.add(r, x.mul(x.sub(t, p), v[n + 1])) for r, t, p in zip(result, v[n], points)]
        return result
    rig.op(run, ins, node, ['outputGeometry'], 'blend_shape')


@outputs('wire', 'outputGeometry')
def wire(rig, node, data, attr):
    """Every point keeps its place next to the closest point of the base curve while that one becomes the wire."""
    if 'baseWire[1]' in data['wires']:
        raise NotImplementedError('more than one wire: ' + node)
    points, space = deformer_input(rig, node, data), rig.slot(*data['wires']['deformedMatrix'])
    base, wires = [data['wires'][name + '[0]'][0] for name in ('baseWire', 'deformedWire')]
    degree, knots, _ = topology(rig, base)
    degree, knots = degree[0], knots[0]

    def closest(points, space, curve):
        return [x.closest_param(curve, knots, degree, x.point(p, space)) for p in points]

    def run(points, space, base, wire, places, envelope, dropoff, scale, rotation):
        result, back = [], minv(space)
        for local, u in zip(points, places):
            p = x.point(local, space)
            start, tangent = x.curve_point(base, knots, degree, u)
            end, turned = x.curve_point(wire, knots, degree, u)
            away = x.sub(p, start)
            fade = 1.0 - x.dot(away, away) / (dropoff * dropoff) if dropoff else 0.0
            fade = max(fade, 0.0) * envelope
            away = x.mul(away, 1.0 + (scale - 1.0) * fade)
            axis = x.cross(x.norm(tangent), x.norm(turned))
            size = x.length(axis)
            if size > 1e-12:
                angle = atan2(size, x.dot(x.norm(tangent), x.norm(turned)))
                away = x.vector(away, x.axis_angle(x.mul(axis, 1.0 / size), angle * rotation * fade))
            p = x.add(x.add(start, away), x.mul(x.sub(end, start), fade))
            result.append(x.point(p, back))
        return result
    base, wires = rig.slot(base, 'worldSpace'), rig.slot(wires, 'worldSpace')
    rig.op(closest, [points, space, base], node, ['_places'], 'wire_places', [degree] + knots)
    rig.op(run, [points, space, base, wires, rig.plugs[(node, '_places')]]
           + rig.inputs(node, ['envelope', 'dropoffDistance[0]', 'scale[0]', 'rotation']), node, ['outputGeometry'],
           'wire', [degree] + knots)


def surface_frame(points, degree, knots, shape, u, v, normal_axis, tangent_axis):
    """Matrix at (u, v): the normal and the U tangent on the chosen axes."""
    p, tu, tv = x.surface_point(points, degree, knots, shape, u, v)
    axes, n, t = [None] * 3, normal_axis % 3, tangent_axis % 3
    axes[n] = x.mul(x.norm(x.cross(tu, tv)), 1.0 if normal_axis < 3 else -1.0)
    axes[t] = x.mul(x.norm(tu), 1.0 if tangent_axis < 3 else -1.0)
    last = 3 - n - t
    axes[last] = x.cross(axes[(last + 1) % 3], axes[(last + 2) % 3])
    return x.rows(axes[0], axes[1], axes[2], p)


def uv_pin(rig, node, data, attr):
    index = int(attr.split('[')[1][:-1]) if '[' in attr else 0
    source, values = data['wires']['deformedGeometry'][0], data['values']
    degree, knots, shape = topology(rig, source)
    normal_axis, tangent_axis = int(values['normalAxis']), int(values['tangentAxis'])
    unit = bool(values['normalizedIsoParms'])
    (u0, u1), (v0, v1) = [(knots[n][degree[n]], knots[n][shape[n]]) for n in (0, 1)]

    def run(points, u, v):
        if unit:
            u, v = u0 + u * (u1 - u0), v0 + v * (v1 - v0)
        return surface_frame(points, degree, knots, shape, u, v, normal_axis, tangent_axis)
    leaf = 'coordinate[{}].coordinate'.format(index)
    rig.op(run, [rig.slot(source, 'worldSpace')] + rig.inputs(node, [leaf + 'U', leaf + 'V'], 0.0), node, [attr],
           'surface_frame', list(degree) + list(shape) + [normal_axis, tangent_axis, unit] + knots[0] + knots[1])


@outputs('follicle', *xyz('outTranslate', 'outRotate'))
def follicle(rig, node, data, attr):
    """X along U, Z out of the surface. The normal of a mirrored surface stays on its side."""
    source = data['wires']['inputSurface'][0]
    degree, knots, shape = topology(rig, source)
    (u0, u1), (v0, v1) = [(knots[n][degree[n]], knots[n][shape[n]]) for n in (0, 1)]

    def run(points, world, u, v):
        points = [x.point(p, world) for p in points]
        m = surface_frame(points, degree, knots, shape, u0 + u * (u1 - u0), v0 + v * (v1 - v0), 5 if x.mirrored(world) else 2, 0)
        return x.translation(m) + x.matrix_euler(m)
    rig.op(run, [rig.slot(source, 'local')] + rig.inputs(node, ['inputWorldMatrix', 'parameterU', 'parameterV']), node,
           xyz('outTranslate', 'outRotate'), 'follicle', list(degree) + list(shape) + knots[0] + knots[1])


@outputs('pointOnSurfaceInfo', *(xyz('position', 'normal', 'normalizedNormal', 'normalizedTangentU', 'normalizedTangentV')
                                 + ['tangent' + side + a for side in 'UV' for a in 'xyz']))
def point_on_surface(rig, node, data, attr):
    """What Maya calls normal has a length of one as well"""
    source, fraction = data['wires']['inputSurface'][0], bool(data['values']['turnOnPercentage'])
    degree, knots, shape = topology(rig, source)
    (u0, u1), (v0, v1) = [(knots[n][degree[n]], knots[n][shape[n]]) for n in (0, 1)]

    def run(points, u, v):
        if fraction:
            u, v = u0 + u * (u1 - u0), v0 + v * (v1 - v0)
        p, tu, tv = x.surface_point(points, degree, knots, shape, u, v)
        normal = x.norm(x.cross(tu, tv))
        return p + normal + normal + x.norm(tu) + x.norm(tv) + tu + tv
    rig.op(run, [rig.slot(source, 'worldSpace')] + rig.inputs(node, ['parameterU', 'parameterV']), node,
           xyz('position', 'normal', 'normalizedNormal', 'normalizedTangentU', 'normalizedTangentV')
           + ['tangent' + side + a for side in 'UV' for a in 'xyz'],
           'surface_point', list(degree) + list(shape) + [fraction] + knots[0] + knots[1])


@outputs('closestPointOnSurface', *(xyz('position') + ['parameterU', 'parameterV']))
def closest_on_surface(rig, node, data, attr):
    source = data['wires']['inputSurface'][0]
    degree, knots, shape = topology(rig, source)
    closed = [form > 1 for form in rig.graph[source]['geo']['form']]        # 1 open, 2 closed, 3 periodic

    def run(points, a, b, c):
        at = x.closest_on_surface(points, degree, knots, shape, closed, (a, b, c))
        return x.surface_point(points, degree, knots, shape, *at)[0] + at
    rig.op(run, [rig.slot(source, 'worldSpace')] + rig.inputs(node, xyz('inPosition')), node,
           xyz('position') + ['parameterU', 'parameterV'], 'closest_on_surface',
           list(degree) + list(shape) + closed + knots[0] + knots[1])


def arc_slot(rig, shape):
    """Arc length table of a curve, shared by everything that measures it."""
    if (shape, 'arcTable') not in rig.plugs:
        degree, knots, _ = topology(rig, shape)
        rig.op(lambda points: x.arc_table(points, knots[0], degree[0]), [rig.slot(shape, 'worldSpace')], shape, ['arcTable'],
               'arc_table', [degree[0]] + knots[0])
    return rig.plugs[(shape, 'arcTable')]


@outputs('curveInfo', 'arcLength')
def curve_info(rig, node, data, attr):
    rig.op(lambda table: table[-1][1], [arc_slot(rig, data['wires']['inputCurve'][0])], node, ['arcLength'],
           'arc_length')


def curve_cv(rig, node, data, attr):
    head, index = attr.split('.')[0], int(attr.split('[')[1].split(']')[0])
    rig.op(lambda points: points[index], [rig.slot(data['wires']['inputCurve'][0], 'worldSpace')], node,
           [head + '.' + a + 'Value' for a in 'xyz'], 'curve_cv', [index])


@outputs('pointOnCurveInfo', *xyz('position'))
def point_on_curve(rig, node, data, attr):
    source, fraction = data['wires']['inputCurve'][0], bool(data['values']['turnOnPercentage'])
    degree, knots, shape = topology(rig, source)
    degree, knots, start, end = degree[0], knots[0], knots[0][degree[0]], knots[0][shape[0]]

    def run(points, u):
        return x.curve_point(points, knots, degree, start + (end - start) * u if fraction else u)[0]
    rig.op(run, [rig.slot(source, 'worldSpace'), rig.input(node, 'parameter')], node, xyz('position'), 'curve_at',
           [fraction, degree] + knots)


@outputs('motionPath', 'xCoordinate', 'yCoordinate', 'zCoordinate')
def motion_path(rig, node, data, attr):
    source, fraction = data['wires']['geometryPath'][0], bool(data['values']['fractionMode'])
    degree, knots, _ = topology(rig, source)

    def run(points, table, u):
        if fraction:
            u = x.length_to_param(points, knots[0], degree[0], table, min(max(u, 0.0), 1.0) * table[-1][1])
        return x.curve_point(points, knots[0], degree[0], u)[0]
    rig.op(run, [rig.slot(source, 'worldSpace'), arc_slot(rig, source), rig.input(node, 'uValue')], node,
           ['xCoordinate', 'yCoordinate', 'zCoordinate'], 'motion_path', [fraction, degree[0]] + knots[0])
