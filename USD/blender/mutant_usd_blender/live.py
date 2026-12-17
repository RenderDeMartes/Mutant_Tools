"""Keep the armature in step with the rig graph.

After any change (a control moved, a property edited, a new frame) the channels
are read from the bones, the solver runs what they reach, and the result goes
back as the transforms of the space bones (parents of the controls) and of the
bind joints.
"""
import json
import zlib

import bpy
import numpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

from mutant_usd.host import MutantRig

from .names import ORDERS, SPACE, TRS, TURN

RIGS = {}                       # object session uid -> Link
SHAPES = 'mutant_shapes'        # property of the object with the weights of the blend shapes, for the drivers of their keys
HIDDEN = ('rotatePivot', 'scalePivot', 'rotateAxis', 'shear')       # parts of a Maya transform a bone lacks
_busy = False


def is_rig(obj):
    return bool(obj and obj.type == 'ARMATURE' and 'mutant_links' in obj)     # set last by the importer


def split(m):
    """4x4 (column vectors) -> two matrices without shear whose product it is.

    The upper 3x3 is U.S.V' (singular values): U.S goes to the first bone, V' to the second."""
    linear = m[:3, :3]
    gram = linear.T @ linear
    size = numpy.sqrt(numpy.maximum(gram.diagonal(), 1e-30))
    cosines = gram / numpy.outer(size, size)
    if abs(cosines[0, 1]) + abs(cosines[0, 2]) + abs(cosines[1, 2]) < 2e-5:
        return m, None
    u, s, vt = numpy.linalg.svd(linear)
    if numpy.linalg.det(vt) < 0.0:
        u, vt = -u, -vt
    first, second = m.copy(), numpy.identity(4)
    first[:3, :3] = u * s
    second[:3, :3] = vt
    return first, second


def plain(node):
    """True when translate, rotate and scale channels are all there is to a control's matrix."""
    for attr, value in node['values'].items():
        if attr.startswith(HIDDEN) and (attr in node['wires'] or abs(value) > 1e-9):
            return False
    return not any(attr.startswith(('translate', 'rotateX', 'rotateY', 'rotateZ', 'scaleX', 'scaleY', 'scaleZ',
                                    'offsetParentMatrix')) for attr in node['wires'])


def rotation(bone):
    """3x3 rotation of a pose bone, whatever mode it is in."""
    if bone.rotation_mode == 'QUATERNION':
        return bone.rotation_quaternion.normalized().to_matrix()
    if bone.rotation_mode == 'AXIS_ANGLE':
        angle, *axis = bone.rotation_axis_angle
        return Matrix.Rotation(angle, 3, Vector(axis)) if any(axis) else Matrix.Identity(3)
    return bone.rotation_euler.to_matrix()


class Link(object):
    """Pairs the solver inputs and outputs of one rig with Blender data."""

    def __init__(self, obj, rig):
        from . import build
        self.rig = rig
        solver, bones = rig.solver, obj.pose.bones
        self.transforms = []    # (bone name, [(path, [(index, slot), ..]), ..])
        self.orders = []        # (bone name, slot of its rotate order or None, order of the rig)
        self.properties = []    # (bone name or '', property name, slot)
        links = obj['mutant_links'].to_dict()
        seen = set()
        for control, channels in rig.channels.items():
            if control not in rig.controls:
                continue
            paths = {}
            for channel, info in channels.items():
                plug = tuple(info['plug'])
                slot = solver.live[plug]
                if channel in TRS:
                    if plug[0] == control:
                        path, index = TRS[channel]
                        paths.setdefault(path, []).append((index, slot))
                elif channel in links.get(control, {}) and slot not in seen:
                    seen.add(slot)
                    self.properties.append(tuple(links[control][channel][:2]) + (slot,))
            self.transforms.append((control, sorted(paths.items())))
            own = channels.get('RotateOrder')
            self.orders.append((control, solver.live[tuple(own['plug'])] if own else None,
                                ORDERS[int(solver.input_value(control, 'rotateOrder'))]))
        self.outputs = []       # (first bone, second bone, slot, rest inverse, joint axes -> bone axes)
        for joint in rig.joints:
            rest = bones[joint['name']].bone.matrix_local
            turn = build.matrix(joint['bind']).inverted() @ rest        # mirrored joints have unmirrored bones
            self.outputs.append((SPACE + joint['name'], joint['name'],
                                 solver.plugs[(joint['name'], 'worldMatrix')],
                                 numpy.array(rest.inverted()), numpy.array(turn)))
        self.special = []       # controls that do more than their channels say: the space makes up for it
        for control in rig.controls:
            rest = bones[control].bone.matrix_local
            if not plain(rig.graph[control]):
                self.special.append((control, solver.plugs[(control, 'worldMatrix')],
                                     solver.plugs[(control, 'parentMatrix')], numpy.array(rest.inverted())))
                continue
            self.outputs.append((SPACE + control, TURN + control,
                                 solver.plugs[(control, 'parentMatrix')],
                                 numpy.array(rest.inverted()), numpy.identity(4)))
        self.visible = [(c, solver.plugs[(c, 'shown')]) for c in rig.controls]
        self.shapes = [solver.plugs[(s, 'weight')] for s in rig.shapes]
        self.sent = {}          # last value written, by slot
        self.turned = set()     # second bones away from their rest

    def read(self, obj, scene):
        """Blender -> solver. True when something is waiting to be solved.

        obj is the evaluated object when there is one: while rendering, only that one knows the animated values."""
        solver, bones = self.rig.solver, obj.pose.bones
        self.rig.set_time((scene.frame_current + scene.frame_subframe) * scene.render.fps_base / scene.render.fps)
        for (name, paths), (_, order_slot, order) in zip(self.transforms, self.orders):
            bone = bones[name]
            mode = bone.rotation_mode
            if order_slot is not None and mode in ORDERS:
                solver.set_slot(order_slot, ORDERS.index(mode))
                order = mode
            for path, channels in paths:
                value = getattr(bone, path)
                if path == 'rotation_euler' and mode != order:      # quaternions, or an order the rig does not have
                    value = rotation(bone).to_euler(order)
                for index, slot in channels:
                    solver.set_slot(slot, value[index])
        for name, key, slot in self.properties:
            solver.set_slot(slot, (bones[name] if name else obj)[key])
        return bool(solver.changed)

    def place(self, bones, name, inner, local):
        first, second = split(local)
        bones[name].matrix_basis = Matrix(first)
        if second is not None:
            bones[inner].matrix_basis = Matrix(second)
            self.turned.add(inner)
        elif inner in self.turned:
            bones[inner].matrix_basis = Matrix()
            self.turned.discard(inner)

    def write(self, obj, source):
        """Solver -> Blender, only what moved. source: the object the channels were read from."""
        values, bones, sent = self.rig.solver.values, obj.pose.bones, self.sent
        for name, inner, slot, rest_inverse, turn in self.outputs:
            value = values[slot]
            if sent.get(name) == value:
                continue
            sent[name] = value
            self.place(bones, name, inner, rest_inverse @ numpy.array(value).reshape(4, 4).T @ turn)
        for control, world, parent, rest_inverse in self.special:
            basis = numpy.array(source.pose.bones[control].matrix_basis)
            key = (values[world], basis.tobytes())
            if sent.get(control) == key:
                continue
            sent[control] = key
            if abs(numpy.linalg.det(basis)) > 1e-9:
                space = rest_inverse @ numpy.array(values[world]).reshape(4, 4).T @ numpy.linalg.inv(basis)
            else:
                space = rest_inverse @ numpy.array(values[parent]).reshape(4, 4).T
            self.place(bones, SPACE + control, TURN + control, space)
        for name, slot in self.visible:
            hide = not values[slot]
            if sent.get(slot) != hide:
                sent[slot] = bones[name].hide = hide
        weights = [values[slot] for slot in self.shapes]
        if weights and sent.get(SHAPES) != weights:
            sent[SHAPES] = obj[SHAPES] = weights
            obj.update_tag()


def attach(obj, rig):
    RIGS[obj.session_uid] = Link(obj, rig)


def keep(obj, content):
    """Store the rig in the .blend, so that it goes wherever the .blend goes."""
    obj['mutant_rig'] = zlib.compress(json.dumps(content).encode(), 9)


def kept(obj):
    return MutantRig(json.loads(zlib.decompress(obj['mutant_rig'])))


def link_of(obj):
    """Link of a rig object, rebuilt when the .blend was just opened."""
    if obj.session_uid not in RIGS:
        attach(obj, kept(obj))
    return RIGS[obj.session_uid]


def sync(obj, depsgraph=None, force=False):
    """Solve and place the bones. Returns True if anything was done."""
    global _busy
    if _busy or not (force or obj.get('mutant_live')):
        return False
    _busy = True
    try:
        link, source = link_of(obj), obj.evaluated_get(depsgraph) if depsgraph else obj
        if not (link.read(source, depsgraph.scene if depsgraph else bpy.context.scene) or force):
            return False
        link.rig.evaluate()
        link.write(obj, source)
        return True
    finally:
        _busy = False


def reset(obj):
    link = link_of(obj)
    for control, slot, order in link.orders:
        default = ORDERS[int(link.rig.channels[control]['RotateOrder']['default'])] if slot is not None else order
        obj.pose.bones[control].rotation_mode = default
    for control, channels in link.rig.channels.items():
        if control not in link.rig.controls:
            continue
        bone = obj.pose.bones[control]
        for channel, info in channels.items():
            if channel in TRS and info['plug'][0] == control:
                path, index = TRS[channel]
                getattr(bone, path)[index] = info['default']
    for name, key, _ in link.properties:
        owner = obj.pose.bones[name] if name else obj
        owner[key] = owner.id_properties_ui(key).as_dict()['default']
    sync(obj)


def shown_properties(obj, bone):
    """(label, owner, data path, section) of every extra channel the control shows in Maya."""
    links = obj['mutant_links'].get(bone.name)
    for channel, (name, key, *section) in links.to_dict().items() if links else ():       # no section: older files
        yield channel, (obj.pose.bones[name] if name else obj), '["{}"]'.format(key), section[0] if section else ''


# handlers --------------------------------------------------------------------------
@persistent
def on_update(scene, depsgraph):
    if _busy:
        return
    touched = {u.id.original.session_uid for u in depsgraph.updates if isinstance(u.id, bpy.types.Object)}
    for obj in scene.objects:
        if is_rig(obj) and obj.session_uid in touched:
            sync(obj, depsgraph)


@persistent
def on_frame(scene, depsgraph=None):
    for obj in scene.objects:
        if is_rig(obj):
            sync(obj, depsgraph)


@persistent
def on_new_data(*_):
    RIGS.clear()


@persistent
def on_undo(scene, depsgraph=None):
    """The bones went back in time: what was last written to them no longer holds."""
    for obj in scene.objects:
        if is_rig(obj) and obj.session_uid in RIGS:
            link = RIGS[obj.session_uid]
            link.sent.clear()
            link.turned.update(inner for _, inner, *_ in link.outputs)
            link.turned.update(TURN + special[0] for special in link.special)
            sync(obj, force=True)


HANDLERS = (('depsgraph_update_post', on_update), ('frame_change_post', on_frame), ('load_post', on_new_data),
            ('undo_post', on_undo), ('redo_post', on_undo))


def register():
    for name, function in HANDLERS:
        getattr(bpy.app.handlers, name).append(function)


def unregister():
    for name, function in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if function in handlers:
            handlers.remove(function)
    RIGS.clear()
