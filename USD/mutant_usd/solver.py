"""Compile a rig graph into a flat list of operations, then run it.

`Rig(graph, outputs, live)` resolves every requested output plug back to the
live inputs (control channels, settings). Anything that no live input can
change is computed once and folded away. `set()` + `evaluate()` only re-run
operations downstream of what changed.

The graph is the dict made by maya/export_graph.py, or read from a USD stage
by rig_stage.load().
"""
import re
import sys

from . import nodes

_INDEX0 = re.compile(r'\[0\]$')


class RigError(Exception):
    pass


class Op(object):
    __slots__ = ('fn', 'ins', 'outs', 'label', 'code', 'params')

    def __init__(self, fn, ins, outs, label, code, params):
        self.fn, self.ins, self.outs, self.label = fn, ins, outs, label
        self.code, self.params = code, params           # the same operation for native/mrig.h


class Rig(object):

    def __init__(self, graph, outputs, live):
        """outputs: plugs (node, attr) to compute. live: plugs that can be set at runtime."""
        self.graph = graph
        self.values = []            # one value per slot
        self.plugs = {}             # (node, attr) -> slot
        self.ops = []
        self.live = {}
        self._consts = {}
        self._busy = {}
        self.limits = {}            # live slot -> (lowest, highest): set() keeps the value inside
        for node, attr in live:
            limits = nodes.fixed_limits(graph[node], attr)
            slot = self.live[(node, attr)] = self._new(graph[node]['values'][attr], (node, attr) if limits else None)
            if limits and limits != (-nodes.INFINITE, nodes.INFINITE):
                self.limits[slot] = limits
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(max(limit, 60000))
        try:
            self.outputs = {plug: self.slot(*plug) for plug in outputs}
        finally:
            sys.setrecursionlimit(limit)
        self._fold()
        self._reach = {}
        self.changed = set()        # live slots set since the last evaluate()
        for op in self.ops:
            self._run(op)

    # compile -------------------------------------------------------------------
    def _new(self, value, plug=None):
        self.values.append(value)
        if plug is not None:
            self.plugs[plug] = len(self.values) - 1
        return len(self.values) - 1

    def const(self, value):
        if value not in self._consts:
            self._consts[value] = self._new(value)
        return self._consts[value]

    def slot(self, node, attr):
        """Slot holding the value of a plug, emitting the operations it needs."""
        if attr.startswith(('world', 'parent', 'outputGeometry', 'local')):
            attr = _INDEX0.sub('', attr)
        plug = (node, attr)
        if plug in self.plugs:
            return self.plugs[plug]
        data = self.graph[node]
        if plug in self._busy:
            order = list(self._busy)
            loop = order[order.index(plug):] + [plug]
            raise RigError('cycle: ' + ' <- '.join('.'.join(p) for p in loop))
        self._busy[plug] = True
        try:
            build = nodes.builder(data, attr)
            if build:
                nodes.check(node, data)
                build(self, node, data, attr)
                if plug not in self.plugs:
                    raise RigError('{} ({}) does not output {}'.format(node, data['type'], attr))
            else:
                self.plugs[plug] = self.input(node, attr)
        finally:
            del self._busy[plug]
        return self.plugs[plug]

    def input(self, node, attr, default=None):
        """Slot of an input: its wire, else its stored value."""
        data = self.graph[node]
        wire = data['wires'].get(attr)
        if wire:
            return self.slot(*wire)
        if (node, attr) in self.live:
            return self.live[(node, attr)]
        if attr in data['values']:
            value = data['values'][attr]
            return self.const(tuple(value) if isinstance(value, (list, tuple)) else value)
        if default is None:
            raise RigError('{}.{} ({}) has no value and no wire'.format(node, attr, data['type']))
        return self.const(default)

    def inputs(self, node, attrs, default=None):
        return [self.input(node, a, default) for a in attrs]

    def constant(self, slot):
        """Its value, if nothing can ever change it"""
        return self.values[slot] if slot in self._consts.values() else None

    def emit(self, fn, ins, plugs, label, code=None, params=()):
        """Add an operation writing the given (node, attr) plugs.

        code and params say the same to the C++ runtime: an operation listed in program.py (the name
        of the function if not given) and the constants fn has inside."""
        slots = tuple(self._new(None, plug) for plug in plugs)
        self.ops.append(Op(fn, tuple(ins), slots, label, code or fn.__name__, params))
        return slots

    def op(self, fn, ins, node, outs, code=None, params=()):
        """Emit fn(*ins); outs are attribute names on node."""
        return self.emit(fn, ins, [(node, o) for o in outs], node, code, params)

    def _fold(self):
        """Run what no live input reaches, keep the rest."""
        moving = set(self.live.values())
        kept = []
        for op in self.ops:
            if moving.isdisjoint(op.ins):
                self._run(op)
            else:
                moving.update(op.outs)
                kept.append(op)
        self.ops = kept

    # run -----------------------------------------------------------------------
    def _run(self, op):
        values = self.values
        result = op.fn(*[values[i] for i in op.ins])
        if len(op.outs) == 1:
            values[op.outs[0]] = result
        else:
            for slot, value in zip(op.outs, result):
                values[slot] = value

    def _downstream(self, slot):
        """Indices of the operations a live slot reaches."""
        if slot not in self._reach:
            hit, found = {slot}, []
            for index, op in enumerate(self.ops):
                if not hit.isdisjoint(op.ins):
                    hit.update(op.outs)
                    found.append(index)
            self._reach[slot] = frozenset(found)
        return self._reach[slot]

    def set(self, node, attr, value):
        self.set_slot(self.live[(node, attr)], value)

    def set_slot(self, slot, value):
        if slot in self.limits:
            low, high = self.limits[slot]
            value = min(max(value, low), high)
        if abs(self.values[slot] - value) > 1e-12:
            self.values[slot] = float(value)
            self.changed.add(slot)

    def evaluate(self):
        """Bring every output up to date. Returns how many operations ran."""
        if not self.changed:
            return 0
        todo = sorted(frozenset().union(*[self._downstream(s) for s in self.changed]))
        for index in todo:
            self._run(self.ops[index])
        self.changed = set()
        return len(todo)

    def evaluate_all(self):
        """The same for a pose that moves everything: without working out what each channel reaches."""
        for op in self.ops:
            self._run(op)
        self.changed = set()

    def get(self, node, attr):
        return self.values[self.plugs[(node, attr)]]

    def input_value(self, node, attr):
        """Value of an input right now, whether it is wired, live or stored."""
        data = self.graph[node]
        wire = data['wires'].get(attr)
        plug = tuple(wire) if wire else (node, attr)
        return self.values[self.plugs[plug]] if plug in self.plugs else data['values'][attr]
