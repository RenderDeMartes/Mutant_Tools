"""Swaps the nodes of Maya's bundled plugins for plain Maya nodes, so a rig opens clean with every plugin off.

A scene with one inverseMatrix or one quatToEuler in it asks for matrixNodes or quatNodes on every machine and every
farm that opens it. Each of those nodes has an exact twin made of core nodes:

    inverseMatrix        a hidden transform with the matrix as offsetParentMatrix, read at worldInverseMatrix
    quatToEuler          composeMatrix > decomposeMatrix
    eulerToQuat          composeMatrix > decomposeMatrix (may give -q instead of q, the same rotation)
    axisAngleToQuat      half the angle through composeMatrix, its sine and cosine through vectorProduct
    floatConstant        nothing, its readers get the value
    aiStandardSurface    standardSurface, same attributes, same textures

    from Mutant_Tools.Dev.MayaMCP import vanilla_nodes
    vanilla_nodes.report()                      what the scene uses of which plugin, changes nothing
    vanilla_nodes.clean('Miscellaneous_Grp')    swaps, deletes what a renderer left behind, forgets unused plugins
    vanilla_nodes.unload()                      before the last save of a file that goes out, in mayapy only

Run it at the end of a build, blocks that use those nodes make them again every time. clean() reads every plug that
hung on a swapped node before and after and says how far the worst one is off. It needs a Maya where composeMatrix and
decomposeMatrix are core nodes (2026 is one, in older ones they are part of matrixNodes) and stops if they are not.
"""
from collections import OrderedDict

from maya import cmds

QUAT = 'XYZW'


# ---------------------------------------------------------------- looking

def report():
    """{plugin: {node type: [nodes]}} of everything in the scene that comes from a plugin"""
    out = OrderedDict()
    for plugin in cmds.pluginInfo(q=True, listPlugins=True) or []:
        for kind in cmds.pluginInfo(plugin, q=True, dependNode=True) or []:
            nodes = cmds.ls(exactType=kind) or []
            if nodes:
                out.setdefault(plugin, OrderedDict())[kind] = nodes
    return out


def _source(plug):
    found = cmds.listConnections(plug, s=True, d=False, p=True, skipConversionNodes=False)
    return found[0] if found else None


def _targets(plug):
    return cmds.listConnections(plug, s=False, d=True, p=True, skipConversionNodes=False) or []


def _value(plug):
    v = cmds.getAttr(plug)
    if isinstance(v, (list, tuple)):
        return [float(x) for part in v for x in (part if isinstance(part, (list, tuple)) else [part])]
    return [float(v)] if isinstance(v, (int, float)) else []


# ---------------------------------------------------------------- wiring

def _wire(old, new, parts='', kids=None):
    """input of the old node, by connection or by value, compound or part by part, to the input of the new one"""
    src = _source(old)
    if src:
        cmds.connectAttr(src, new, f=True)
        return
    if not parts:
        value = cmds.getAttr(old)
        if isinstance(value, (list, tuple)) and len(value) == 16:
            cmds.setAttr(new, *value, type='matrix')
        else:
            cmds.setAttr(new, value)
        return
    for x in parts:
        a, b = old + x, (kids or new) + x
        src = _source(a)
        if src:
            cmds.connectAttr(src, b, f=True)
        else:
            cmds.setAttr(b, cmds.getAttr(a))


def _hand_over(old, new):
    """everything that read the old plug reads the new one"""
    for dst in _targets(old):
        if cmds.nodeType(dst) in ('defaultRenderUtilityList', 'hyperLayout', 'nodeGraphEditorInfo'):
            continue
        locked = cmds.getAttr(dst, l=True)
        if locked:
            cmds.setAttr(dst, l=False)
        cmds.connectAttr(new, dst, f=True)
        if locked:
            cmds.setAttr(dst, l=True)


def _hand_over_quat(old, new):
    _hand_over(old + '.outputQuat', new + '.outputQuat')
    for x in QUAT:
        _hand_over(old + '.outputQuat' + x, new + '.outputQuat' + x)


def _node(kind, name, **attrs):
    n = cmds.createNode(kind, n=name, ss=True)
    for k, v in attrs.items():
        if isinstance(v, (list, tuple)):
            cmds.setAttr('{}.{}'.format(n, k), *v)
        else:
            cmds.setAttr('{}.{}'.format(n, k), v)
    return n


# ---------------------------------------------------------------- one twin per node type

def _group(parent):
    name = 'Vanilla_Nodes_Grp'
    if not cmds.objExists(name):
        cmds.group(em=True, n=name)
        if parent and cmds.objExists(parent):
            cmds.parent(name, parent)
        cmds.setAttr(name + '.inheritsTransform', 0)
        cmds.setAttr(name + '.v', 0)
    return name


def _inverse_matrix(old, parent):
    new = cmds.createNode('transform', n=old + '_Inv', p=_group(parent), ss=True)
    _wire(old + '.inputMatrix', new + '.offsetParentMatrix')
    _hand_over(old + '.outputMatrix', new + '.worldInverseMatrix[0]')
    return new


def _quat_to_euler(old, parent):
    put = _node('composeMatrix', old + '_CM', useEulerRotation=0)
    new = _node('decomposeMatrix', old + '_DM')
    cmds.setAttr(put + '.inputQuatW', 1)
    _wire(old + '.inputQuat', put + '.inputQuat', QUAT)
    _wire(old + '.inputRotateOrder', new + '.inputRotateOrder')
    cmds.connectAttr(put + '.outputMatrix', new + '.inputMatrix')
    _hand_over(old + '.outputRotate', new + '.outputRotate')
    for x in 'XYZ':
        _hand_over(old + '.outputRotate' + x, new + '.outputRotate' + x)
    return new


def _euler_to_quat(old, parent):
    put = _node('composeMatrix', old + '_CM')
    new = _node('decomposeMatrix', old + '_DM')
    _wire(old + '.inputRotate', put + '.inputRotate', 'XYZ')
    _wire(old + '.inputRotateOrder', put + '.inputRotateOrder')
    cmds.connectAttr(put + '.outputMatrix', new + '.inputMatrix')
    _hand_over_quat(old, new)
    return new


def _axis_angle_to_quat(old, parent):
    """(axis * sin(angle / 2), cos(angle / 2))"""
    half = _node('unitConversion', old + '_Half_UC', conversionFactor=.5)
    _wire(old + '.inputAngle', half + '.input')
    turn = _node('composeMatrix', old + '_CM')
    cmds.connectAttr(half + '.output', turn + '.inputRotateX')
    # the y row of a turn around x is (0, cos, sin)
    wave = _node('vectorProduct', old + '_Wave_VP', operation=3, input1=(0, 1, 0))
    cmds.connectAttr(turn + '.outputMatrix', wave + '.matrix')
    new = _node('multiplyDivide', old + '_MD')
    for x in 'XYZ':
        cmds.connectAttr(wave + '.outputZ', new + '.input1' + x)
    axis, by_parts = _source(old + '.inputAxis'), [_source(old + '.inputAxis' + x) for x in 'XYZ']
    if axis or any(by_parts):
        unit = axis.split('.')[0] if axis else ''
        if not (unit and cmds.nodeType(unit) == 'vectorProduct' and cmds.getAttr(unit + '.normalizeOutput')):
            unit = _node('vectorProduct', old + '_Axis_VP', operation=0, normalizeOutput=1)
            _wire(old + '.inputAxis', unit + '.input1', 'XYZ')
        cmds.connectAttr(unit + '.output', new + '.input2')
    else:
        v = cmds.getAttr(old + '.inputAxis')[0]
        size = sum(x * x for x in v) ** .5 or 1.
        cmds.setAttr(new + '.input2', *[x / size for x in v])
    # whole quaternion: component by component, no core node has a quaternion output to spare
    for dst in _targets(old + '.outputQuat'):
        cmds.disconnectAttr(old + '.outputQuat', dst)
        for x in 'XYZ':
            cmds.connectAttr(new + '.output' + x, dst + x, f=True)
        cmds.connectAttr(wave + '.outputY', dst + 'W', f=True)
    for x in 'XYZ':
        _hand_over(old + '.outputQuat' + x, new + '.output' + x)
    _hand_over(old + '.outputQuatW', wave + '.outputY')
    return new


def _constant(old, parent, name='Float'):
    """a constant is a value that sits in a node: the readers get the value, or what drove it"""
    put, get = old + '.in' + name, old + '.out' + name
    src = _source(put)
    for dst in _targets(get):
        locked = cmds.getAttr(dst, l=True)
        if locked:
            cmds.setAttr(dst, l=False)
        if src:
            cmds.connectAttr(src, dst, f=True)
        else:
            cmds.disconnectAttr(get, dst)
            cmds.setAttr(dst, cmds.getAttr(put))
        if locked:
            cmds.setAttr(dst, l=True)


def _standard_surface(old, parent):
    name = old.replace('aiStandardSurface', 'standardSurface') + '_'
    new = cmds.shadingNode('standardSurface', asShader=True, n=name)
    for a in cmds.listAttr(new, settable=True) or []:
        a = a.split('.')[0]
        if a in ('message', 'caching', 'frozen', 'nodeState', 'isHistoricallyInteresting') \
                or not cmds.attributeQuery(a, n=old, ex=True) or cmds.attributeQuery(a, n=new, listParent=True):
            continue
        plug_a, plug_b = '{}.{}'.format(old, a), '{}.{}'.format(new, a)
        if cmds.getAttr(plug_a, type=True) != cmds.getAttr(plug_b, type=True):
            continue
        kids = cmds.attributeQuery(a, n=new, listChildren=True) or []
        srcs = [(p, q) for p, q in [(plug_a, plug_b)] + [('{}.{}'.format(old, k), '{}.{}'.format(new, k)) for k in kids]
                if _source(p)]
        try:
            v = cmds.getAttr(plug_a)
            cmds.setAttr(plug_b, *(v[0] if isinstance(v, list) else [v]))
        except (RuntimeError, TypeError):
            pass
        for p, q in srcs:
            cmds.connectAttr(_source(p), q, f=True)
    for dst in _targets(old + '.outColor'):
        cmds.connectAttr(new + '.outColor', dst, f=True)
    for dst in _targets(old + '.message'):
        if cmds.nodeType(dst) == 'materialInfo':
            cmds.connectAttr(new + '.message', dst, f=True, na='[' in dst and dst.endswith('[-1]'))
    return new


TWINS = OrderedDict((
    ('inverseMatrix', _inverse_matrix),
    ('eulerToQuat', _euler_to_quat),
    ('quatToEuler', _quat_to_euler),
    ('axisAngleToQuat', _axis_angle_to_quat),
    ('floatConstant', _constant),
    ('aiStandardSurface', _standard_surface),
))
# what a renderer puts in every scene it touches, it makes them again when it needs them
LEFTOVERS = ('aiOptions', 'aiAOVDriver', 'aiAOVFilter', 'aiImagerDenoiserOidn')


def _need_core():
    for plugin in cmds.pluginInfo(q=True, listPlugins=True) or []:
        mine = set(cmds.pluginInfo(plugin, q=True, dependNode=True) or []) & {'composeMatrix', 'decomposeMatrix'}
        if mine:
            raise RuntimeError('{} come from the plugin {} in this Maya, nothing was changed'.format(
                sorted(mine), plugin))


def swap(parent=None):
    """every node with a twin is replaced. Returns {type: count} and the largest change of a plug that read them"""
    _need_core()
    counts, worst = OrderedDict(), (0., '')
    for kind, twin in TWINS.items():
        nodes = cmds.ls(exactType=kind) if kind in (cmds.allNodeTypes() or []) else []
        for old in nodes:
            readers = [d for o in cmds.listConnections(old, s=False, d=True, p=True, c=False) or [] for d in [o]
                       if cmds.nodeType(d) not in ('defaultRenderUtilityList', 'defaultShaderList', 'materialInfo',
                                                   'shadingEngine', 'nodeGraphEditorInfo')]
            before = [(d, _value(d)) for d in readers]
            new = twin(old, parent)
            for d, v in before:
                off = max([abs(a - b) for a, b in zip(v, _value(d))] or [0.])
                if off > worst[0]:
                    worst = (off, d)
            if cmds.objExists(old):
                cmds.lockNode(old, l=False)
                cmds.delete(old)
            if new:
                cmds.rename(new, old if kind != 'aiStandardSurface' else new.rstrip('_'))
        if nodes:
            counts[kind] = len(nodes)
    return counts, worst


def forget(leftovers=LEFTOVERS, renderer='mayaHardware2'):
    """deletes what a renderer left behind and the `requires` lines of plugins nothing here comes from

    A renderer that is the current one makes its nodes again on the next open, so the scene is set to one of Maya's
    own."""
    gone = []
    if renderer and leftovers:
        now = cmds.getAttr('defaultRenderGlobals.currentRenderer')
        if now not in ('mayaSoftware', 'mayaHardware2', 'mayaVector'):
            cmds.setAttr('defaultRenderGlobals.currentRenderer', renderer, type='string')
            gone.append('renderer ' + str(now))
    for kind in leftovers:
        if kind in cmds.allNodeTypes():
            for n in cmds.ls(exactType=kind) or []:
                cmds.lockNode(n, l=False)
                cmds.delete(n)
                gone.append(n)
    for plugin in cmds.unknownPlugin(q=True, list=True) or []:
        try:
            cmds.unknownPlugin(plugin, remove=True)
            gone.append(plugin)
        except RuntimeError as e:
            cmds.warning('{} stays: {}'.format(plugin, e))
    used = report()
    for plugin in cmds.pluginInfo(q=True, listPlugins=True) or []:
        if plugin not in used and cmds.pluginInfo(plugin, q=True, writeRequires=True):
            cmds.pluginInfo(plugin, e=True, writeRequires=False)
            gone.append(plugin)
    return gone


def unload(plugins=('mtoa', 'stereoCamera', 'lookdevKit', 'quatNodes', 'matrixNodes')):
    """turns off plugins nothing in the scene needs, for the last save of a file that goes out.

    Some plugins add attributes to Maya's own nodes. As long as they are loaded those are saved too, and with them the
    line that asks for the plugin. A renderer only goes off by force, so do this in a mayapy that ends after the save,
    never in a session somebody works in."""
    if not cmds.about(batch=True):
        raise RuntimeError('unload() is for a mayapy that saves a file and ends')
    cmds.flushUndo()
    used, off = report(), []
    for p in plugins:
        if p not in used and cmds.pluginInfo(p, q=True, loaded=True):
            try:
                cmds.unloadPlugin(p, force=not cmds.pluginInfo(p, q=True, unloadOk=True))
                off.append(p)
            except RuntimeError as e:
                cmds.warning('{} stays loaded: {}'.format(p, e))
    return off


def clean(parent=None, limit=1e-4):
    counts, (off, where) = swap(parent)
    gone = forget()
    left = {p: {k: len(n) for k, n in kinds.items()} for p, kinds in report().items()}
    print('swapped {}, largest change {:.1e} {}'.format(dict(counts), off, where))
    print('forgotten {}'.format(gone))
    print('still from plugins: {}'.format(left or 'nothing'))
    if off > limit:
        raise RuntimeError('{} changed by {}'.format(where, off))
    return dict(swapped=dict(counts), worst=off, left=left)
