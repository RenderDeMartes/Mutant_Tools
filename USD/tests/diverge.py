"""Find the first nodes that do not give what Maya gives, in a rig that templates.py says is off.

    mayapy USD/tests/diverge.py <folder of templates.py> <template> [how many nodes to print] [pose number]
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import headless_build                                           # noqa: E402
headless_build.start_maya()

from maya import cmds                                           # noqa: E402

from Mutant_Tools.USD.exporter import check, export_usd, reference      # noqa: E402
from Mutant_Tools.USD.mutant_usd.host import MutantRig          # noqa: E402


def flat(value):
    if value is None or isinstance(value, (int, float)):
        return [value]
    return [v for item in value for v in flat(item)]


def main(folder, name, most=12, number=None):
    cmds.file('{}/{}.ma'.format(folder, name), o=True, f=True)
    export_usd.load_pxr()
    rig = MutantRig.open('{}/{}.usd'.format(folder, name), fast=False)
    solver = rig.solver
    names = [j['name'] for j in rig.joints] + [c for c, info in rig.controls.items() if not info.get('guide')]
    made = check.poses(rig.channels, check.size_of(rig))
    if number is None:
        size, found = check.size_of(rig), check.compare(rig, made, names)
        for i, off in enumerate(found):
            print('OFF pose {}: {} {}'.format(i, len(off), ['{} {:.3g} cm'.format(n, off[n] * size)
                                                           for n in sorted(off, key=off.get, reverse=True)[:6]]))
        if not any(found):
            return
        number = next(i for i, off in enumerate(found) if off)
    pose = made[number]
    plugs = [p for p in solver.plugs if p[0] in rig.graph and not p[1].startswith('_')]
    plugs, (there,) = reference.record([pose], plugs)
    there = dict(zip(plugs, there))
    rig.reset()
    for plug, value in pose.items():
        solver.set(plug[0], plug[1], value)
    solver.evaluate_all()
    kinds = ('rotate', 'outRotate', 'outputRotate', 'constraintRotate')
    for node, kind in {(n, a[:-1]) for n, a in there if a[:-1] in kinds}:       # the same turn written in the other way
        plugs = [(node, kind + axis) for axis in 'XYZ']
        if all(p in there for p in plugs):
            here, value = [solver.values[solver.plugs[p]] for p in plugs], [there[p] for p in plugs]
            middle = {0: 1, 1: 2, 2: 0, 3: 2, 4: 0, 5: 1}[int(rig.graph[node]['values'].get('rotateOrder') or 0)]
            other = [math.pi - v if i == middle else v + math.pi for i, v in enumerate(value)]
            apart = [sum(abs(math.remainder(a - b, math.tau)) for a, b in zip(here, way)) for way in (value, other)]
            if apart[1] < apart[0]:
                there.update(zip(plugs, other))
    wrong = {}
    for plug, value in there.items():
        here, value = flat(solver.values[solver.plugs[plug]]), flat(value)
        if rig.graph[plug[0]]['type'] == 'angleBetween' and plug[1].startswith('axis'):
            continue                                    # Maya only works it out when it needs the angle
        if plug[1].startswith(kinds) and len(here) == len(value) == 1:
            here = [value[0] + math.remainder(here[0] - value[0], math.tau)]
        if len(here) != len(value) or None in value or None in here:
            continue
        far = max(abs(a - b) for a, b in zip(here, value))
        if not far <= 1e-3 * max(1.0, *map(abs, value)):
            wrong[solver.plugs[plug]] = (far, plug, value, here)
    shown = 0
    for op in solver.ops:
        bad = [s for s in op.outs if s in wrong]
        if bad and not any(s in wrong for s in op.ins):
            for slot in bad[:3]:
                far, (node, attr), value, here = wrong[slot]
                print('OFF {} {}.{} ({}) by {:.4g}\n      Maya   {}\n      solver {}\n      inputs {}'.format(
                    number, node, attr, rig.graph[node]['type'], far, [round(v, 5) for v in value[:16]],
                    [round(v, 5) for v in here[:16]],
                    [(next((p for p, s in solver.plugs.items() if s == i), '-'), solver.values[i]) for i in op.ins[:8]
                     if not isinstance(solver.values[i], list)]))
            shown += 1
            if shown >= most:
                break
    data = [n for n in {w[1][0] for w in wrong.values()}]
    print('OFF', len(data), 'nodes in all')


if __name__ == '__main__':
    import traceback
    try:
        main(*sys.argv[1:3], *map(int, sys.argv[3:]))
    except Exception:
        traceback.print_exc()
    headless_build.leave()
