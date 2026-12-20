"""Pose a rig in Maya and compare it with the exported one.

Every channel moves in at least one pose, next to many others. A rig passes when its joints and controls end up in
the same place: a ten thousandth of its size, 0.02 cm in a person. The weights of the blend shapes are compared too, at
the plugs that drive them.

Maya looks for the bend of a two bone IK step by step and stops a few hundredths of a degree early, and a rig can make
a lot more of that: the twist of a straight leg hangs from it. So the IK is compared by itself, with a tenth of a
degree, and what follows in the rig gets the bend that Maya has.
"""
import math
import random

from maya import cmds

from . import reference
from ..mutant_usd.host import MutantRig

POSES = 16
CLOSE = 1e-4                    # of the size of the rig
BEND = math.radians(0.1)
WEIGHT = 0.01                   # a whole blend shape counts as this part of the size of the rig
NUDGES = (0.97, 0.94)


def size_of(rig):
    places = [joint['bind'][12:15] for joint in rig.joints]
    return max(1.0, max(max(p[i] for p in places) - min(p[i] for p in places) for i in range(3)))


def poses(channels, size, count=POSES, seed=1, clock=None):
    """[{(node, attr): value}]: the first one at rest, then the channels dealt out over the others

    clock: the time node of a rig that moves by itself, every pose is at another time."""
    rng, seen = random.Random(seed), {}
    for control in sorted(channels):
        for attr, info in sorted(channels[control].items()):
            seen.setdefault(tuple(info['plug']), (attr, info))
    plugs = sorted(seen)
    rng.shuffle(plugs)
    result = [{} for _ in range(count + 1)]
    for i, plug in enumerate(plugs):
        value = amount(rng, *seen[plug], size=size)
        if value is not None:
            result[1 + i % count][plug] = value
    for pose in result[1:] if clock else ():
        pose[(clock, 'outTime')] = rng.uniform(0.0, 250.0)
    return result


def amount(rng, attr, info, size):
    kind, default = info['kind'], info['default']
    low, high = info.get('min'), info.get('max')
    if attr == 'visibility':
        return None
    if kind == 'enum':
        return float(rng.randrange(len(info['labels'])))
    if kind == 'bool':
        return float(rng.randrange(2))
    if kind == 'int':
        return float(rng.randint(int(0 if low is None else low), int(3 if high is None else high)))
    if attr.startswith('translate'):
        reach = 0.01 * size
    elif kind == 'angle':
        reach = 0.5
    elif attr.lower().startswith(('scale', 'start_scale', 'end_scale')):       # a Scale of -10000 to 10000 too
        return default * rng.uniform(0.85, 1.2)
    elif low is not None and high is not None:
        part = 0.4 if high - low > 20.0 else 1.0        # curls go from -100 to 100
        return rng.uniform(low * part, high * part)
    else:
        reach = 5.0
    value = default + rng.uniform(-reach, reach)
    if low is not None:
        value = max(value, low)
    return value if high is None else min(value, high)


def wake_ik():
    """Connect every two bone IK to its chain again, and say if there was any.

    Maya keeps what it knew of the chain when the handle was made. Until the scene is opened again, a handle made on
    bent bones can hold that bend where it should go straight, and the export would be blamed for it."""
    woken = False
    with reference.untouched_scene():
        for handle in cmds.ls(type='ikHandle', long=True):
            start = cmds.listConnections(handle + '.startJoint', source=True, destination=False, plugs=True)
            if start and cmds.listConnections(handle + '.ikSolver', type='ikRPsolver'):
                cmds.disconnectAttr(start[0], handle + '.startJoint')
                cmds.connectAttr(start[0], handle + '.startJoint')
                woken = True
    return woken


def nearly(solve, there):
    """The solver of a chain, with the rotates Maya has when they are almost the same"""
    def run(*values):
        here = solve(*values)
        return tuple(there) if all(abs(math.remainder(a - b, math.tau)) < BEND for a, b in zip(here, there)) else here
    return run


def names_of(rig):
    """Joints and controls to compare. The joint of a mesh without a skin is not in Maya, what it hangs from is."""
    joints = [j['name'] if cmds.objExists(j['name']) else rig.graph[j['name']]['parent'] for j in rig.joints]
    return list(dict.fromkeys(joints + [c for c, info in rig.controls.items() if not info.get('guide')]))


def drivers_of(rig):
    """{(node, attribute) in Maya: blend shape that it drives}"""
    found = {}
    for shape in rig.shapes:
        node, attr = rig.graph[shape]['wires']['weight']
        if not cmds.objExists(node):                    # an in-between: what goes into its curve
            node, attr = rig.graph[node]['wires']['input']
        found[(node, attr)] = shape
    return found


def compare(rig, made, names, progress=None):
    """[{node: how far it is from where Maya has it, as a part of the size of the rig}] per pose, without the close ones"""
    chains = [(op, op.fn) for op in rig.solver.ops if op.code == 'ik_rp']
    bent = {slot: plug for plug, slot in rig.solver.plugs.items() if plug[1].startswith('rotate')}
    bends = [bent[slot] for op, _ in chains for slot in op.outs]
    # the bends last: Maya gives an old rotate, and goes on with it, when nothing has asked for the place of the joint
    drivers = drivers_of(rig)
    plugs, recorded = reference.record(made, [(n, 'worldMatrix') for n in names] + bends + list(drivers), progress)
    size, result = size_of(rig), []
    for pose, values in zip(made, recorded):
        rig.reset()
        for plug, value in pose.items():
            rig.solver.set(plug[0], plug[1], value)
        start = len(names)
        for op, solve in chains:
            op.fn = nearly(solve, values[start:start + len(op.outs)])
            start += len(op.outs)
        rig.solver.evaluate_all()
        for op, solve in chains:
            op.fn = solve
        result.append({})
        for (node, attr), there in zip(plugs[:len(names)], values):
            here = rig.solver.get(node, attr)
            scale = max(1.0, *(abs(v) for v in there[:12]))
            off = max(max(abs(a - b) for a, b in zip(here[12:15], there[12:15])) / size,
                      max(abs(a - b) for a, b in zip(here[:12], there[:12])) / 10.0) / scale
            if not off <= CLOSE:                        # also when it is not a number
                result[-1][node] = off
        for (plug, shape), there in zip(drivers.items(), values[start:]):
            off = abs(rig.solver.get(*plug) - there) * WEIGHT
            if not off <= CLOSE:
                result[-1][shape] = off
    return result


def run(path, progress=None):
    """(nodes that are off [(how far in cm, node), furthest first], nodes that only flip in one exact pose)"""
    rig = MutantRig.open(path, fast=False)
    names, size = names_of(rig), size_of(rig)
    made = poses(rig.channels, size, clock=rig.clock)
    off, ties = look(rig, made, names, progress)
    if off and wake_ik():
        still, _ = look(rig, made, names, progress)
        off = {node: far for node, far in still.items() if node in off}
    return sorted(((far * size, node) for node, far in off.items()), reverse=True), ties


def look(rig, made, names, progress=None):
    """({node that is off: how far, as a part of the size of the rig}, nodes that only flip in one exact pose)

    Two turns that end in the same place are a tie, and rounding decides which one Maya shows. A pose that is off is
    tried again a little to the side: what is right there was a tie."""
    found = compare(rig, made, names, progress)
    switches = {tuple(info['plug']) for channel in rig.channels.values() for info in channel.values()
                if info['kind'] in ('enum', 'bool', 'int')}
    again = []
    for pose, nodes in zip(made, found):
        if nodes and pose:
            start = {plug: rig.graph[plug[0]]['values'][plug[1]] for plug in pose}
            again += [{plug: value if plug in switches else start[plug] + (value - start[plug]) * nudge
                       for plug, value in pose.items()} for nudge in NUDGES]
    off = {}
    for pose, nodes in zip(made, found):
        if not pose:
            off.update(nodes)
    for nodes in compare(rig, again, names, progress) if again else ():
        for node, far in nodes.items():
            off[node] = max(far, off.get(node, 0.0))
    return off, sorted({node for nodes in found for node in nodes} - set(off))
