"""Read the dependency graph that drives a set of rig outputs into a plain dict.

The graph is found by walking upstream from the outputs (bind joints and
controls), so helper nodes nothing depends on never get exported. The walk
goes through four kinds of dependency: wires, DAG parents, joint chains driven
by an ikHandle (Maya has no wire for those) and shapes fed by deformers.
"""
import re

from maya import cmds, mel
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

from . import blocks
from ..mutant_usd import solver, spec

ANGLES = {'doubleAngle'}
NUMERIC = {'double', 'float', 'long', 'short', 'byte', 'bool', 'enum', 'doubleLinear', 'doubleAngle', 'time'}
# wires that carry no maths
IGNORED_SOURCES = {'controller', 'dagPose', 'displayLayer', 'objectSet', 'shadingEngine', 'hyperLayout',
                   'ikRPsolver', 'ikSCsolver', 'ikSplineSolver', 'renderLayer', 'dagContainer'}
# inputs read in another way (geometry, weights, chains) or that change nothing
KNOWN_INPUTS = re.compile(r'(inputGeometry|inputGeomTarget|originalGeometry\[\]|endEffector|startJoint|'
                          r'influenceColor\w|lockWeights\[\]|directoryParentVisibility|i_am_\w+|groupId|objectGroupId)$')
TICKS = 6000.0                  # in a second: what Maya counts time in
COMMON = {'time1'}              # what things that have nothing to do with each other share
IDENTITY = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
CONVERT = ('. In a copy of the scene, convert.run() of this folder turns poseInterpolator, deltaMush, uvPin on a mesh '
           'and the twist of wire locators into plain Maya nodes')


def short(node):
    """Shortest unique name of a node (instances: their first path)."""
    name = cmds.ls(node, l=False)[0]
    if '|' in name:
        leaf = name.split('|')[-1]
        paths = cmds.ls(leaf, l=True)
        uuid = {cmds.ls(p, uuid=True)[0] for p in paths}
        if len(uuid) == 1:          # one node, instanced under several controls
            return cmds.ls(leaf, ap=True)[0]
    return name


def driver_of(plug):
    """(node, attribute) that drives a plug, or None. The weight of a blendShape is only a stop on the way."""
    while True:
        source = cmds.listConnections(plug, s=True, d=False, p=True, scn=False)
        if not source:
            return None
        node, attr = source[0].split('.', 1)
        if cmds.nodeType(node) != 'blendShape':
            return short(node), attr
        plug = source[0]


class GraphReader(object):

    def __init__(self):
        self.nodes = {}
        self.controls = set()
        self.missing = {}
        self.dropped = set()        # wires into attributes the solver does not use
        self.ik_of_joint = {}
        self.spline_roots = set()
        for handle in cmds.ls(type='ikHandle'):
            for joint in cmds.ikHandle(handle, q=True, jl=True) or []:
                self.ik_of_joint[short(joint)] = short(handle)

    # values ------------------------------------------------------------------
    def value(self, plug, leaf):
        base = re.sub(r'\[\d+\]', '', leaf)
        if base in spec.MATRIX_ATTRS:
            value = cmds.getAttr(plug)
            return list(value) if value else list(IDENTITY)
        if not cmds.objExists(plug):        # the vocabulary covers several node types and Maya versions
            return None
        kind = cmds.getAttr(plug, type=True)
        if kind not in NUMERIC:
            return None
        value = float(cmds.getAttr(plug))
        if kind in ANGLES:
            value = om.MAngle(value, om.MAngle.uiUnit()).asRadians()
        return value

    def leaves(self, node, kind):
        """Every stored input leaf of a node, as (plug suffix, leaf name)."""
        for attr in spec.INPUTS[kind]:
            yield attr, attr
        for array, children in spec.ARRAYS.get(kind, {}).items():
            for index in cmds.getAttr('{}.{}'.format(node, array), mi=True) or []:
                for child in children:
                    item = '{}[{}]'.format(array, index)
                    yield (item + '.' + child if child else item), (child or array)

    # wires -------------------------------------------------------------------
    def wires(self, node):
        """{leaf input: (source node, source leaf)}, compound wires split to their leaves."""
        found = {}
        pairs = cmds.listConnections(node, s=True, d=False, p=True, c=True, scn=False) or []
        alias = cmds.aliasAttr(node, q=True) or []      # the weights of a blendShape go by the name of their target
        alias = dict(zip(alias[::2], alias[1::2]))
        for dst, src in zip(pairs[::2], pairs[1::2]):
            src_node, src_attr = src.split('.', 1)
            src_kind = cmds.nodeType(src_node)
            if src_kind in IGNORED_SOURCES:
                continue
            dst_attr = dst.split('.', 1)[1]
            dst_attr = alias.get(dst_attr, dst_attr)
            if src_kind == 'blendShape' and not src_attr.startswith('outputGeometry'):
                driver = driver_of(src)
                if driver:                              # if not, nothing moves it: the value there is now stays
                    found[dst_attr] = driver
                continue
            source = short(src_node)
            # an integer path through unitConversion etc. is already explicit: keep it
            dst_kids = self.children(node, dst_attr)
            src_kids = self.children(src_node, src_attr)
            # unitConversion is typeless: a vector goes through it as three wires
            if src_kids and len(src_kids) == 3 and cmds.nodeType(node) == 'unitConversion':
                dst_kids = spec.xyz('input')
            if dst_kids and len(dst_kids) == 3 and src_kind == 'unitConversion':
                src_kids = spec.xyz('output')
            if dst_kids and src_kids and len(dst_kids) <= len(src_kids):
                for d, s in zip(dst_kids, src_kids):
                    found[d] = (source, s)
            else:
                found[dst_attr] = (source, src_attr)
        return found

    def children(self, node, attr):
        """Leaf children of a compound plug, keeping any array prefix."""
        head, _, tail = attr.rpartition('.')
        last = re.sub(r'\[\d+\]$', '', tail or attr)
        try:
            kids = cmds.attributeQuery(last, n=node, lc=True)
        except RuntimeError:
            kids = None
        if not kids:
            return None
        prefix = attr + '.' if attr.endswith(']') else (head + '.' if head else '')
        return [prefix + k for k in kids]

    # nodes -------------------------------------------------------------------
    def read(self, joints, controls, others=(), extras=()):
        """Graph behind these joints, controls and other nodes: {node: {type, values, wires, parent, ...}}.

        extras: (node, attribute) the rig can do without. The ones it cannot have go in `refused`, with the reason."""
        self.controls = {short(c) for c in controls}
        self.walk([short(o) for o in joints] + sorted(self.controls) + list(others))
        self.refused, own = {}, set(self.nodes)
        for extra in dict.fromkeys(extras) if not self.missing else ():
            before, dropped = set(self.nodes), set(self.dropped)
            try:
                self.walk([extra[0]])
                if self.missing:
                    why = 'only Maya knows ' + ', '.join(sorted(self.missing))
                elif not self.reaches(extra[0], own):
                    why = 'nothing of this rig moves it'
                else:
                    solver.Rig(self.nodes, [extra], [])
                    continue
            except (RuntimeError, NotImplementedError, solver.RigError) as error:
                why = str(error)
            self.refused[extra] = why
            self.missing, self.dropped = {}, dropped
            for node in set(self.nodes) - before:
                del self.nodes[node]
        for joint in self.spline_roots.intersection(self.nodes):
            self.nodes[joint]['splineRoot'] = True
        self.prune()
        return self.nodes

    def reaches(self, node, goal):
        """Does anything behind a node belong to these ones"""
        stack, seen = [node], set()
        while stack:
            node = stack.pop()
            if node in goal and node not in COMMON:
                return True
            if node not in seen and node in self.nodes:
                seen.add(node)
                data = self.nodes[node]
                stack += [src for src, _ in data['wires'].values()] + [n for n in (data['parent'], data.get('ikHandle')) if n]
        return False

    def walk(self, stack):
        while stack:
            node = stack.pop()
            if node in self.nodes:
                continue
            own_kind = cmds.nodeType(node)
            kind = spec.RENAMED.get(own_kind, own_kind)
            if kind not in spec.INPUTS:
                self.missing.setdefault(kind, []).append(node)
                continue
            data = {'type': kind, 'values': {}, 'wires': {}, 'custom': [], 'parent': None}
            self.nodes[node] = data
            wires = self.wires(node)
            stored = set()
            for plug, leaf in self.leaves(node, kind):
                stored.add(plug)            # typeless plugs (unitConversion.input) only have a wire
                if leaf in spec.GEO_ATTRS:
                    continue
                value = self.value('{}.{}'.format(node, plug), leaf)
                if value is not None:
                    data['values'][plug] = value
            for attr in cmds.listAttr(node, ud=True) or []:
                plug = '{}.{}'.format(node, attr)
                if '.' in attr or not cmds.attributeQuery(attr, n=node, ex=True):
                    continue
                if cmds.attributeQuery(attr, n=node, multi=True):
                    continue
                if cmds.getAttr(plug, type=True) in NUMERIC:
                    data['values'][attr] = self.value(plug, attr)
                    data['custom'].append(attr)
            if kind in ('transform', 'joint'):
                data['values'].update(self.transform_limits(node, wires))
            if node in self.controls:
                self.shape_visibility(node, data, wires)
            if kind in ('nurbsSurface', 'nurbsCurve', 'bezierCurve'):
                data['geo'] = self.geometry(node, kind)
            if kind == 'time':
                data['values']['framesPerSecond'] = frames_per_second()
            if own_kind == 'timeToUnitConversion':
                data['values']['conversionFactor'] *= TICKS / frames_per_second()
            if kind.startswith('animCurveU'):
                data['values'].update(self.driven_key(node))
            if kind == 'skinCluster':
                data['weights'] = self.skin_weights(node)
                wires['inputGeometry'] = self.shape_into(node)
            if kind == 'blendShape':
                targets = []
                for i in cmds.getAttr(node + '.weight', mi=True) or []:
                    plug = '{}.inputTarget[0].inputTargetGroup[{}].inputTargetItem[6000].inputGeomTarget'.format(node, i)
                    wires['targetGeometry[{}]'.format(i)] = self.whole(plug)
                    data['values']['weight[{}]'.format(i)] = cmds.getAttr('{}.weight[{}]'.format(node, i))
                    targets.append(i)
                wires['inputGeometry'] = self.shape_into(node)
                data['origin'] = cmds.getAttr(node + '.origin')
            if kind == 'wire':                          # its curves are in the world, the points it moves are not
                if cmds.getAttr(node + '.weightList', mi=True):
                    raise RuntimeError('painted weights on ' + node)
                moved = cmds.listRelatives(cmds.deformer(node, q=True, g=True)[0], p=True, f=True)[0]
                wires['inputGeometry'] = self.shape_into(node)
                wires['deformedMatrix'] = (short(moved), 'worldMatrix')
            if kind == 'ikHandle':
                chain = [short(j) for j in cmds.ikHandle(node, q=True, jl=True)]
                effector = short(cmds.ikHandle(node, q=True, ee=True))
                data['ik'] = {'solver': cmds.ikHandle(node, q=True, sol=True), 'joints': chain, 'effector': effector}
                stack += chain + [effector]
                if data['ik']['solver'] == 'ikSplineSolver' and cmds.getAttr(node + '.rootOnCurve'):
                    self.spline_roots.add(chain[0])
            if node in self.ik_of_joint:
                data['ikHandle'] = self.ik_of_joint[node]
                stack.append(self.ik_of_joint[node])
            parent = cmds.listRelatives(node, p=True, f=True) if cmds.objectType(node, isAType='dagNode') else None
            if parent:
                data['parent'] = short(parent[0])
                stack.append(data['parent'])
            stored.update(data['values'])
            for dst, (src, attr) in wires.items():
                if dst in stored or re.sub(r'\[\d+\]', '', dst) in spec.GEO_ATTRS | {'deformedMatrix'}:
                    data['wires'][dst] = [src, attr]
                    stack.append(src)
                else:
                    self.dropped.add(kind + '.' + re.sub(r'\[\d+\]', '[]', dst))

    def transform_limits(self, node, wires):
        """Only the ones that are on, or that something can turn on"""
        found, on = {}, {}
        for side in ('min', 'max'):
            for what in ('Trans', 'Rot', 'Scale'):
                for axis, value in zip('XYZ', cmds.getAttr('{}.{}{}LimitEnable'.format(node, side, what))[0]):
                    on['{}{}{}LimitEnable'.format(side, what, axis)] = value
        for switch, value in on.items():
            if value or switch in wires:
                limit = switch[:-len('Enable')]
                found[switch], found[limit] = float(value), self.value('{}.{}'.format(node, limit), limit)
        return found

    def shape_visibility(self, node, data, wires):
        """Controls are hidden through their curves: keep that as an input of the control itself."""
        for shape in cmds.listRelatives(node, s=True, f=True, type='nurbsCurve') or []:
            data['values']['shapeVisibility'] = float(cmds.getAttr(shape + '.visibility'))
            source = cmds.listConnections(shape + '.visibility', s=True, d=False, p=True, scn=False)
            if source:
                name, attr = source[0].split('.', 1)
                wires['shapeVisibility'] = (short(name), attr)
            return

    def prune(self):
        """Drop wires whose source node type is not part of the vocabulary."""
        for name, data in self.nodes.items():
            for dst, (src, _) in list(data['wires'].items()):
                if src not in self.nodes:
                    del data['wires'][dst]

    def source(self, plug):
        src = cmds.listConnections(plug, s=True, d=False, p=True)[0]
        node, attr = src.split('.', 1)
        return short(node), attr

    def shape_into(self, deformer):
        tags = cmds.getAttr(deformer + '.input[0].componentTagExpression')
        if tags not in (None, '', '*'):
            raise RuntimeError('{} moves only a part of its shape: {}'.format(deformer, tags))
        return self.whole(deformer + '.input[0].inputGeometry')

    def whole(self, plug):
        """Where a shape comes from. With the older deformer preferences Maya puts nodes in between that choose points
        (groupParts) or move them by hand (tweak): they add nothing when they choose all and move none."""
        node, attr = self.source(plug)
        while cmds.nodeType(node) in ('groupParts', 'tweak'):
            if cmds.nodeType(node) == 'tweak':
                if any(cmds.getAttr('{}.{}'.format(node, a), mi=True) for a in ('plist', 'vlist')):
                    raise RuntimeError('{} has points moved by hand: delete them or bake them into the shape'.format(node))
                plug = node + '.input[0].inputGeometry'
            else:
                chosen = cmds.getAttr(node + '.inputComponents') or []
                if not any(re.match(r'\w+(\[\*\])+$', c) for c in chosen):
                    raise RuntimeError('{} chooses only a part of a shape: {}'.format(node, ', '.join(chosen)))
                plug = node + '.inputGeometry'
            node, attr = self.source(plug)
        return node, attr

    # animator facing channels ----------------------------------------------------
    def channels(self, controls):
        """{control: {attr: {...}}} of every keyable channel, following proxy attributes.

        A proxy channel (the arm settings shown on many controls) names the one
        plug that holds the value, so hosts store it once. Most of those are not
        on the control but on a locator shape instanced under all of them.
        """
        result = {}
        for control in controls:
            control = short(control)
            found = result.setdefault(control, {})
            for shown, owner, attr, section in self.channel_box(control):
                source, name = owner, attr
                while True:                       # proxies can chain
                    if source in self.nodes:
                        wire = self.nodes[source]['wires'].get(name)
                    else:                         # a shape that only shows proxies: nothing in the graph reads it
                        wire = cmds.connectionInfo('{}.{}'.format(source, name), isDestination=True) and (
                            self.source('{}.{}'.format(source, name)))
                    if not wire:
                        break
                    source, name = wire
                holder = self.nodes.get(source)
                if not holder or name not in holder['values'] or holder['type'] not in ('transform', 'network', 'locator'):
                    continue
                if source != control and name not in holder['custom']:
                    continue
                found[shown] = {'plug': [source, name], 'default': holder['values'][name]}
                if section:
                    found[shown]['section'] = section
                found[shown].update(self.limits(source, name))
        return result

    def channel_box(self, control):
        """(name to show, node, attribute, section) as Maya lists them: the control, then its shapes."""
        own = set(cmds.listAttr(control, ud=True) or [])
        for attr in (cmds.listAttr(control, k=True, u=True) or []) + (cmds.listAttr(control, cb=True, u=True) or []):
            if '.' not in attr and attr not in own and cmds.getAttr(control + '.' + attr, type=True) in NUMERIC:
                yield attr, control, attr, ''
        names = set()
        for node in [control] + (cmds.listRelatives(control, s=True, f=True) or []):
            section = ''
            for attr in cmds.listAttr(node, ud=True) or []:
                plug = '{}.{}'.format(node, attr)
                if '.' in attr or not (cmds.getAttr(plug, k=True) or cmds.getAttr(plug, cb=True)):
                    continue
                if not attr.strip('_'):                 # Mutant's separators: a locked enum called ____
                    section = (cmds.attributeQuery(attr, n=node, le=True) or [''])[0]
                    continue
                if cmds.getAttr(plug, l=True) or cmds.getAttr(plug, type=True) not in NUMERIC:
                    continue
                # on a shape it is the order of the joints of the limb, not of the control
                shown = 'JointRotateOrder' if attr == 'RotateOrder' and node != control else attr
                if shown not in names:
                    names.add(shown)
                    yield shown, short(node), attr, section

    def limits(self, node, attr):
        kind = cmds.getAttr('{}.{}'.format(node, attr), type=True)
        info = {'kind': 'angle' if kind in ANGLES else 'int' if kind in ('long', 'short') else
                kind if kind in ('bool', 'enum') else 'float'}
        if kind == 'enum':
            info['labels'] = cmds.attributeQuery(attr, n=node, le=True)[0].split(':')
        for key, has, get in (('min', 'minExists', 'minimum'), ('max', 'maxExists', 'maximum')):
            if cmds.attributeQuery(attr, n=node, **{has: True}):
                info[key] = cmds.attributeQuery(attr, n=node, **{get: True})[0]
        return info

    # geometry ------------------------------------------------------------------
    def geometry(self, node, kind):
        sel = om.MSelectionList().add(node)
        path = sel.getDagPath(0)
        if kind != 'nurbsSurface':
            fn = om.MFnNurbsCurve(path)
            return {'degree': [fn.degree], 'knots': [list(fn.knots())],
                    'points': [tuple(p)[:3] for p in fn.cvPositions()], 'shape': [fn.numCVs], 'form': [fn.form]}
        fn = om.MFnNurbsSurface(path)
        return {'degree': [fn.degreeInU, fn.degreeInV], 'knots': [list(fn.knotsInU()), list(fn.knotsInV())],
                'points': [tuple(p)[:3] for p in fn.cvPositions()], 'shape': [fn.numCVsInU, fn.numCVsInV],
                'form': [fn.formInU, fn.formInV]}

    def driven_key(self, node):
        """The curve between every two keys as a Bezier one, and how it goes on outside of them."""
        fn = oma.MFnAnimCurve(om.MSelectionList().add(node).getDependNode(0))
        if not fn.numKeys:
            raise RuntimeError('{} has no keys'.format(node))
        result, last = {}, fn.numKeys - 1
        for i in range(max(last, 1)):
            j = min(i + 1, last)
            start, end, a, b = fn.input(i), fn.input(j), fn.value(i), fn.value(j)
            third = (end - start) / 3.0
            (ox, oy), (ix, iy) = fn.getTangentXY(i, False), fn.getTangentXY(j, True)
            if fn.outTangentType(i) in (fn.kTangentStep, fn.kTangentStepNext) or i == j:
                a = b = b if fn.outTangentType(i) == fn.kTangentStepNext else a
                span = (start, start + third, end - third, end, a, a, a, a)
            elif fn.isWeighted:
                span = (start, start + ox / 3.0, end - ix / 3.0, end, a, a + oy / 3.0, b - iy / 3.0, b)
            else:
                span = (start, start + third, end - third, end,
                        a, a + (oy / ox * third if ox else 0.0), b - (iy / ix * third if ix else 0.0), b)
            result.update(('span[{}].{}{}'.format(i, 'xy'[n // 4], n % 4), v) for n, v in enumerate(span))
        for key, how, at, step in (('slopeBefore', fn.preInfinityType, fn.input(0), -1.0),
                                   ('slopeAfter', fn.postInfinityType, fn.input(last), 1.0)):
            if how not in (fn.kConstant, fn.kLinear):
                raise RuntimeError('{} repeats outside of its keys, only constant and linear are known'.format(node))
            result[key] = (fn.evaluate(at + step) - fn.evaluate(at)) * step if how == fn.kLinear else 0.0
        return result

    def skin_weights(self, node):
        """Dense rows [cv][influence index], influence order = matrix[] indices."""
        influences = cmds.getAttr(node + '.matrix', mi=True)
        rows = []
        for cv in cmds.getAttr(node + '.weightList', mi=True) or []:
            plug = '{}.weightList[{}].weights'.format(node, cv)
            have = cmds.getAttr(plug, mi=True) or []
            rows.append([cmds.getAttr('{}[{}]'.format(plug, i)) if i in have else 0.0 for i in influences])
        # a closed shape ends in a copy of its first points, that share their weights
        skinned = cmds.skinCluster(node, q=True, g=True)[0]
        geo = self.geometry(skinned, cmds.nodeType(skinned))
        own = [n - d if form == om.MFnNurbsCurve.kPeriodic else n for n, d, form in zip(
            geo['shape'], geo['degree'], geo['form'])] + [1]
        if len(rows) < len(geo['points']):
            rows = [rows[(u % own[0]) * own[1] + v % own[1]] for u in range(geo['shape'][0]) for v in range(
                geo['shape'][1] if len(geo['shape']) > 1 else 1)]
        return {'influences': influences, 'rows': rows}


def frames_per_second():
    return float(mel.eval('currentTimeUnitToFPS()'))


# what a host draws and deforms ------------------------------------------------------
# Maya's override palette: cmds.colorIndex only answers with the UI running
PALETTE = ((0.47, 0.47, 0.47), (0, 0, 0), (0.25, 0.25, 0.25), (0.6, 0.6, 0.6), (0.61, 0, 0.16), (0, 0.02, 0.38),
           (0, 0, 1), (0, 0.28, 0.1), (0.15, 0, 0.26), (0.78, 0, 0.78), (0.54, 0.28, 0.2), (0.25, 0.14, 0.12),
           (0.6, 0.15, 0), (1, 0, 0), (0, 1, 0), (0, 0.25, 0.6), (1, 1, 1), (1, 1, 0), (0.39, 0.86, 1),
           (0.26, 1, 0.64), (1, 0.69, 0.69), (0.89, 0.67, 0.47), (1, 1, 0.39), (0, 0.6, 0.33), (0.63, 0.41, 0.19),
           (0.62, 0.63, 0.19), (0.41, 0.63, 0.19), (0.19, 0.63, 0.36), (0.19, 0.63, 0.63), (0.19, 0.4, 0.63),
           (0.44, 0.19, 0.63), (0.63, 0.19, 0.41))


def color_of(control):
    """RGB of a control curve, from its drawing overrides, or of the material of a mesh."""
    nodes = (cmds.listRelatives(control, s=True, f=True, type='nurbsCurve') or []) + [control]
    for node in nodes:
        if cmds.getAttr(node + '.overrideEnabled'):
            if cmds.getAttr(node + '.overrideRGBColors'):
                return list(cmds.getAttr(node + '.overrideColorRGB')[0])
            index = cmds.getAttr(node + '.overrideColor')
            if index:
                return [float(v) for v in PALETTE[index]]
    for group in cmds.listConnections(cmds.listRelatives(control, s=True, f=True) or [], type='shadingEngine') or []:
        for material in cmds.listConnections(group + '.surfaceShader') or []:
            if cmds.attributeQuery('color', n=material, ex=True):
                return list(cmds.getAttr(material + '.color')[0])
    return [0.2, 0.4, 1.0]


def control_curves(control, samples=6):
    """Control shape as polylines in the space of the control."""
    result = []
    for shape in cmds.listRelatives(control, s=True, f=True, type='nurbsCurve') or []:
        if cmds.getAttr(shape + '.intermediateObject'):
            continue
        fn = om.MFnNurbsCurve(om.MSelectionList().add(shape).getDagPath(0))
        closed = fn.form != om.MFnNurbsCurve.kOpen
        if fn.degree == 1:
            points = [tuple(p)[:3] for p in fn.cvPositions()]
        else:
            low, high = fn.knotDomain
            count = fn.numSpans * samples
            points = [tuple(fn.getPointAtParam(low + (high - low) * i / count))[:3] for i in range(count + 1)]
        if closed and len(points) > 2 and max(abs(a - b) for a, b in zip(points[0], points[-1])) < 1e-5:
            points.pop()
        result.append({'points': points, 'closed': closed})
    return result


# what Maya shows and nobody grabs ----------------------------------------------------
def ends_of(line):
    """The two nodes a line is drawn between: each end is a cluster that follows one of them. None if it is not so."""
    ends = []
    for cluster in (h for h in cmds.listHistory(line) if cmds.nodeType(h) == 'cluster'):
        for constraint in cmds.listRelatives(cmds.listConnections(cluster + '.matrix')[0], type='parentConstraint', f=True) or []:
            ends += [short(target) for target in cmds.parentConstraint(constraint, q=True, tl=True)]
    points = cmds.xform(line + '.cv[*]', q=True, ws=True, t=True)
    places = [v for node in ends for v in cmds.xform(node, q=True, ws=True, t=True)]
    for nodes, where in ((ends, places), (ends[::-1], places[3:] + places[:3])):
        if len(points) == len(where) == 6 and max(abs(p - q) for p, q in zip(points, where)) < 0.01:
            return nodes
    return None


def guides():
    """{transform: {curves, ends}}: lines from pole vectors to their joints, boxes of the feet."""
    result = {}
    for line in cmds.ls('*_Connected_Crv', type='transform'):
        ends = ends_of(line)
        if ends:
            result[short(line)] = {'curves': [{'points': [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], 'closed': False}], 'ends': ends}
        else:
            cmds.warning('{} does not join two nodes, it was left out'.format(line))
    for box in cmds.ls('*_FootBox', type='transform'):
        for shape in cmds.listRelatives(box, s=True, f=True, type='mesh') or []:
            mesh = om.MFnMesh(om.MSelectionList().add(shape).getDagPath(0))
            points = [tuple(p)[:3] for p in mesh.getPoints()]
            result[short(box)] = {'ends': None, 'curves': [
                {'points': [points[v] for v in mesh.getEdgeVertices(e)], 'closed': False} for e in range(mesh.numEdges)]}
    return result


def add_node(graph, name, kind, wires, custom=(), parent=None, **values):
    """A node that is not in Maya. Returns its name"""
    rest = {attr: list(IDENTITY) if attr in spec.MATRIX_ATTRS else 0.0 for attr in spec.INPUTS[kind]}
    graph[name] = {'type': kind, 'values': dict(rest, **values), 'wires': wires, 'custom': list(custom), 'parent': parent}
    return name


def stretch_between(graph, line, start, end):
    """Nodes that lay the X axis of a transform from one node to another. Maya deforms the curve, hosts move a shape."""
    def node(suffix, kind, wires, **values):
        return add_node(graph, line + suffix, kind, wires, **values)
    place = node('_Start', 'pickMatrix', {'inputMatrix': [start, 'worldMatrix']}, useTranslate=1.0)
    aim = node('_Aim', 'aimMatrix', {'inputMatrix': [place, 'outputMatrix'], 'primaryTargetMatrix': [end, 'worldMatrix']},
               primaryInputAxisX=1.0, primaryMode=1.0, envelope=1.0)
    length = node('_Length', 'distanceBetween', {'inMatrix1': [start, 'worldMatrix'], 'inMatrix2': [end, 'worldMatrix']})
    size = node('_Scale', 'composeMatrix', {'inputScaleX': [length, 'distance']},
                useEulerRotation=1.0, inputScaleY=1.0, inputScaleZ=1.0)
    both = node('_Place', 'multMatrix', {'matrixIn[0]': [size, 'outputMatrix'], 'matrixIn[1]': [aim, 'outputMatrix']})
    graph[line]['wires']['offsetParentMatrix'] = [both, 'matrixSum']


def add_carriers(graph, joints, meshes):
    """Joints for the meshes without a skin: [(name, Maya node)].

    What hangs from a joint of the skeleton goes with it. For the rest, it is a new node under the one it hangs from,
    that rests straight: no host can draw a bone with the scale or the mirroring that a group or a control may have."""
    found = {}
    for mesh in meshes:
        if 'carrier' not in mesh:
            continue
        node = mesh['carrier']
        if node not in joints and node not in found:
            there = om.MSelectionList().add(node).getDagPath(0).inclusiveMatrix()
            place = om.MMatrix()
            for axis in range(3):
                place.setElement(3, axis, there.getElement(3, axis))
            found[node] = add_node(graph, free_name(graph, node + '_Rigid'), 'transform', {}, parent=node,
                                   inheritsTransform=1.0, visibility=1.0, scaleX=1.0, scaleY=1.0, scaleZ=1.0,
                                   offsetParentMatrix=list(place * there.inverse()))
        mesh['joints'] = [found.get(node, node)]
    return [(name, node) for node, name in found.items()]


def add_shapes(graph, meshes):
    """A node with the weight of every blend shape, for the hosts: [name]. Two meshes that share a target share it."""
    found = {}
    for mesh in meshes:
        own = set()
        for target in mesh['shapes']:
            key = target['name'], target['source'], str(target['keys'])
            if key not in found or found[key] in own:
                name = target['name'] if target['name'] not in graph else free_name(
                    graph, '{}_{}'.format(mesh['name'], target['name']))
                wire = list(target['source'])
                if target['keys']:
                    wire = [add_node(graph, free_name(graph, name + '_Between'), 'animCurveUU', {'input': wire},
                                     **straight(target['keys'])), 'output']
                found[key] = add_node(graph, name, 'network', {'weight': wire}, ['weight'], weight=target['now'])
            target['node'] = found[key]
            own.add(found[key])
    return sorted({target['node'] for mesh in meshes for target in mesh['shapes']})


def free_name(graph, name):
    number = 1
    while name in graph or cmds.objExists(name):
        number += 1
        name = '{}_{}'.format(name if number == 2 else name.rpartition('_')[0], number)
    return name


def straight(keys):
    """The values of a driven key that goes straight from key to key and on."""
    values, slopes = {}, []
    for i, ((a, low), (b, high)) in enumerate(zip(keys, keys[1:])):
        slopes.append((high - low) / (b - a))
        for n in range(4):
            values['span[{}].x{}'.format(i, n)] = a + (b - a) * n / 3.0
            values['span[{}].y{}'.format(i, n)] = low + (high - low) * n / 3.0
    return dict(values, slopeBefore=slopes[0], slopeAfter=slopes[-1])


def controls_of(controls):
    return {short(c): {'curves': control_curves(c), 'color': color_of(c),
                       'rest': cmds.xform(c, q=True, ws=True, m=True)} for c in controls}


def skeleton_of(joints, carriers=()):
    """Bind joints, parents first, with the world matrix they have now. carriers: see add_carriers()"""
    paths = sorted(cmds.ls(joints, l=True), key=lambda p: p.count('|'))
    names = [short(p) for p in paths]
    result = []
    for path, name in zip(paths, names):
        parent = cmds.listRelatives(path, p=True, f=True, type='joint')
        parent = short(parent[0]) if parent else None
        result.append({'name': name, 'parent': parent if parent in names else None,
                       'bind': cmds.xform(path, q=True, ws=True, m=True)})
    for name, node in carriers:
        above = cmds.ls(node, l=True)[0].rpartition('|')[0]
        while above and short(above) not in names:
            above = above.rpartition('|')[0]
        result.append({'name': name, 'parent': short(above) if above else None,
                       'bind': IDENTITY[:12] + cmds.xform(node, q=True, ws=True, m=True)[12:]})
    return result


def bind_joints():
    """The skeleton made for a game, if the rig has one, or the joints it skins to."""
    return cmds.ls('*_Skl', type='joint') or cmds.ls('*_Bnd', type='joint')


def all_controls():
    """Curves called *_Ctrl (_ctrl: dynamic pivots), and the ones a renaming block left tagged as controls."""
    tagged = [c for c in cmds.ls('*.MutantController', o=True, type='transform')
              if cmds.getAttr(c + '.MutantController')]
    found = cmds.ls('*_Ctrl', '*_ctrl', type='transform') + tagged
    return [c for c in dict.fromkeys(found) if cmds.listRelatives(c, s=True, type='nurbsCurve')]


def read_rig(name, joints=None, controls=None, meshes=()):
    """Everything a host needs, as plain data. The rig must be in its bind pose. meshes: from export_mesh.read()"""
    unit = cmds.currentUnit(q=True, linear=True)
    cmds.currentUnit(linear='cm')               # what getAttr and xform answer in
    try:
        return _read_rig(name, joints, controls, list(meshes))
    finally:
        cmds.currentUnit(linear=unit)


def left_out(rig):
    """{what: [nodes]} that move with the rig in Maya and are not in the file, because nothing says what they are.

    Blocks make helpers that nobody has to see, so this looks at what did not come from a block."""
    helpers = blocks.makers(custom=False)
    if not helpers:
        return {}
    graph, controls, joints = rig['graph'], rig['controls'], {j['name'] for j in rig['joints']}
    meshes = {m['name'] for m in rig['meshes']}
    found = {'controls': [], 'joints': [], 'meshes': []}
    guides = set(cmds.ls('Mutant_Build', dag=True, l=True) or [])
    for path in cmds.ls(type='transform', l=True):
        node = short(path)
        if path in guides or node in controls or node in joints or path.rpartition('|')[2] in helpers:
            continue
        shapes = cmds.listRelatives(path, s=True, ni=True, f=True) or []
        kinds = {cmds.nodeType(s) for s in shapes}
        if kinds == {'nurbsCurve'} and node in graph and cmds.ls(shapes, v=True) and animated_by_hand(path):
            found['controls'].append(node)
        elif 'mesh' in kinds and cmds.ls(shapes, v=True) and path.rpartition('|')[2] not in meshes and (
                follows(path, graph) or any(follows(j, graph) for j in influences(shapes))):
            found['meshes'].append(node)
        elif cmds.nodeType(path) == 'joint' and node not in graph and follows(path, graph):
            found['joints'].append(node)
    return {what: nodes for what, nodes in found.items() if nodes}


def animated_by_hand(path):
    return any(cmds.getAttr('{}.{}'.format(path, attr), se=True) and cmds.getAttr('{}.{}'.format(path, attr), k=True)
               for attr in spec.xyz('translate', 'rotate'))


def influences(shapes):
    skins = cmds.ls(cmds.listHistory(shapes, pdo=True) or [], type='skinCluster')
    return cmds.ls([j for skin in skins for j in cmds.skinCluster(skin, q=True, inf=True) or []], l=True)


def follows(path, graph):
    """Is it constrained or connected to the rig, or inside something that is"""
    if short(path) in graph:
        return True
    for source in cmds.listConnections([path + '.' + a for a in ('t', 'r', 's')] + [
            path + '.' + a for a in spec.xyz('translate', 'rotate', 'scale')], s=True, d=False) or []:
        if short(source) in graph or cmds.listConnections(source, s=True, d=False):
            return True
    if not cmds.getAttr(path + '.inheritsTransform'):
        return False
    parent = path.rpartition('|')[0]
    return bool(parent) and follows(parent, graph)


def carried_by(mesh):
    return mesh['carrier'], 'worldMatrix'


def push(points, target, weight):
    """Add a blend shape to the points of its mesh."""
    for i, offset in zip(target['points'], target['offsets']):
        points[i] = tuple(p + d * weight for p, d in zip(points[i], offset))


def without(meshes, refused):
    """Leave out the meshes and the shapes that hang from what is not of the rig, and say so."""
    kept = []
    for mesh in meshes:
        why = refused.get(carried_by(mesh)) if 'carrier' in mesh else None
        if why:
            cmds.warning('{} is not exported, it moves with {}: {}'.format(mesh['name'], mesh['carrier'], why))
            continue
        for target in list(mesh['shapes']):
            why = refused.get(target['source'])
            if why:
                cmds.warning('{}: the shape {} is not exported, it is driven by {}: {}'.format(
                    mesh['name'], target['name'], '.'.join(target['source']), why))
                mesh['shapes'].remove(target)
                push(mesh['points'], target, target['now'])         # it stays as it is now
        kept.append(mesh)
    return kept


def _read_rig(name, joints, controls, meshes):
    joints = joints or bind_joints()
    controls = controls or all_controls()
    for found, what in ((joints, 'joints called *_Bnd or *_Skl'), (controls, 'controls of Mutant Tools')):
        if not found:
            raise RuntimeError('no {} in the scene: import a referenced rig, or pass their names'.format(what))
    reader, drawn = GraphReader(), guides()
    extras = [carried_by(m) for m in meshes if 'carrier' in m] + [s['source'] for m in meshes for s in m['shapes']]
    graph = reader.read(joints, controls, [n for name, info in drawn.items() for n in [name] + (info['ends'] or [])], extras)
    if reader.missing:
        made = blocks.makers()
        raise RuntimeError('Only Maya knows these nodes, so this rig cannot leave it. ' + '. '.join(
            '{}: {}'.format(kind, blocks.named(nodes, made))
            for kind, nodes in sorted(reader.missing.items())) + CONVERT)
    ignored = sorted(d for d in reader.dropped if not KNOWN_INPUTS.search(d))
    if ignored:
        cmds.warning('these connections are left out of the file, the check says if that matters: ' + ', '.join(ignored)
                     + (CONVERT if any('wireLocatorTwist' in i for i in ignored) else ''))
    meshes = without(meshes, reader.refused)
    rig = {'name': name, 'graph': graph, 'channels': reader.channels(controls), 'controls': controls_of(controls),
           'joints': skeleton_of(joints, add_carriers(graph, joints, meshes)), 'shapes': add_shapes(graph, meshes),
           'meshes': meshes}
    for guide, info in drawn.items():
        if info['ends']:
            stretch_between(graph, guide, *info['ends'])
        rig['channels'][guide] = {}
        rig['controls'][guide] = {'curves': info['curves'], 'color': color_of(guide), 'guide': True,
                                  'rest': cmds.xform(guide, q=True, ws=True, m=True)}
    return rig
