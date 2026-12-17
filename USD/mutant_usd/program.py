"""Flatten a compiled rig into bytes that native/mrig.h runs without Python.

Layout, little-endian: 'MRIG', version, number of known operations, then arrays
that start with their count: slot offsets (int32), values (float64), params
(float64), slot lists (int32), operations (7 int32 each), input plugs, output
plugs (slot, name length, name), and the lowest and highest value of every input.
"""
import struct
from array import array

VERSION = 2

# the order is the operation code, the same list is in native/mrig.h
CODES = (
    'same simple_matrix joint_matrix full_matrix mmul minv both locator multiply divide '
    'power add_all subtract_all average blend_colors clamp condition reverse blend_two '
    'weighted_sum anim_blend angle_between axis_angle_quat vector_product distance_between '
    'distance_points quat_compose translation split matrix_euler matrix_quat quat_euler '
    'euler_quat mult_all weighted_matrix pick_matrix blend_matrix aim_matrix parent_constraint '
    'orient_constraint point_constraint pole_vector scale_constraint drive_points world_points '
    'skin blend_shape surface_frame arc_table arc_length motion_path root_on_curve ik_rp '
    'ik_sc ik_spline remap pair_blend aim_constraint wire_places wire follicle curve_at '
    'curve_cv axis_angle_euler set_range sine driven_key matrix_of or_rest limited surface_point '
    'closest_on_surface combine').split()
CODE = {name: number for number, name in enumerate(CODES)}


def flat(value):
    """Doubles of a slot value: a number, a matrix, a list of points or an arc table."""
    if isinstance(value, (int, float)):
        return [float(value)]
    if value and isinstance(value[0], (tuple, list)):
        return [float(v) for row in value for v in row]
    return [float(v) for v in value]


def _array(kind, values):
    return struct.pack('<i', len(values)) + struct.pack('<{}{}'.format(len(values), kind), *values)


def _plugs(plugs):
    data = struct.pack('<i', len(plugs))
    for name, slot in plugs:
        text = name.encode('utf-8')
        data += struct.pack('<ii', slot, len(text)) + text
    return data


def compile_rig(rig):
    """Bytes of a solver.Rig at its current pose."""
    # only the slots something uses, renumbered
    used = {}

    def number(slot):
        return used.setdefault(slot, len(used))
    inputs = [('.'.join(plug), number(slot)) for plug, slot in rig.live.items()]
    slots, params, ops = array('i'), array('d'), array('i')
    for op in rig.ops:
        first_param, first_in = len(params), len(slots)
        params.extend(flat(op.params))
        slots.extend(number(s) for s in op.ins)
        first_out = len(slots)
        slots.extend(number(s) for s in op.outs)
        ops.extend((CODE[op.code], first_param, len(params) - first_param, first_in, len(op.ins), first_out, len(op.outs)))
    published = [('.'.join(plug), number(slot)) for plug, slot in rig.outputs.items()]
    limits = [v for slot in rig.live.values() for v in rig.limits.get(slot, (-float('inf'), float('inf')))]
    offsets, values = [0], []
    for slot in used:
        values += flat(rig.values[slot])
        offsets.append(len(values))
    return (b'MRIG' + struct.pack('<ii', VERSION, len(CODES)) + _array('i', offsets) + _array('d', values)
            + _array('d', params) + _array('i', slots) + _array('i', ops) + _plugs(inputs) + _plugs(published) + _array('d', limits))
