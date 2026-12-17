"""What a host application (Blender, a standalone viewer, a test) talks to.

    rig = MutantRig.open('biped.usd')
    rig.set('L_Wrist_Ik_Ctrl', 'translateX', 10.0)
    rig.evaluate()
    rig.joint('L_Wrist_Bnd')        # world matrix, 16 floats, row vectors (Maya and USD layout)
"""
from . import native, rig_stage
from .solver import Rig


class MutantRig(object):

    def __init__(self, data, fast=True):
        """fast: run in the C++ library if there is one."""
        self.name = data['name']
        self.controls = data['controls']        # {name: {curves, color, guide: True if only to look at}}
        self.channels = data['channels']        # {control: {attr: {plug, default, kind, min, max, labels}}}
        self.joints = data['joints']            # [{name, parent, bind}]
        self.graph = data['graph']
        live = sorted({tuple(c['plug']) for channels in self.channels.values() for c in channels.values()})
        # something moves by itself, like a spine that breathes: the node with the time, for set_time()
        self.clock = next((node for node, data in self.graph.items() if data['type'] == 'time'), None)
        live += [(self.clock, 'outTime')] if self.clock else []
        plugs = [(j['name'], 'worldMatrix') for j in self.joints]
        for control in self.controls:
            plugs += [(control, 'worldMatrix'), (control, 'parentMatrix'), (control, 'shown')]
        self.shapes = data.get('shapes') or []  # names of the blend shapes of the character, see shape()
        plugs += [(shape, 'weight') for shape in self.shapes]
        self.solver = Rig(self.graph, plugs, live)
        self.fast = fast and native.accelerate(self.solver)

    @classmethod
    def open(cls, path, fast=True):
        return cls(rig_stage.load(path), fast)

    def set(self, control, attr, value):
        node, plug = self.channels[control][attr]['plug']
        self.solver.set(node, plug, value)

    def set_time(self, seconds):
        """Does nothing on most rigs, see clock. Maya counts frame 1 as one frame after zero, and so do the others."""
        if self.clock:
            self.solver.set(self.clock, 'outTime', seconds * self.graph[self.clock]['values']['framesPerSecond'])

    def get(self, control, attr):
        return self.solver.values[self.solver.live[tuple(self.channels[control][attr]['plug'])]]

    def reset(self):
        for plug, slot in self.solver.live.items():
            self.solver.set(plug[0], plug[1], self.graph[plug[0]]['values'][plug[1]])

    def evaluate(self):
        return self.solver.evaluate()

    def joint(self, name):
        return self.solver.get(name, 'worldMatrix')

    control = joint

    def space(self, name):
        """World matrix of the space a control's channels live in."""
        return self.solver.get(name, 'parentMatrix')

    def shape(self, name):
        """Weight of a blend shape"""
        return self.solver.get(name, 'weight')

    def shown(self, name):
        return bool(self.solver.get(name, 'shown'))
