"""A rig as a USD stage.

    /Biped                   SkelRoot
    /Biped/Skeleton          UsdSkel skeleton of the bind joints (any USD app can read this much)
    /Biped/Geometry/<mesh>   the character: meshes skinned to that skeleton, also plain UsdSkel
    /Biped/Controls/<ctrl>   control: curves to draw, and one `channels:` attribute per animator channel
                             (a guide, like the line to a pole vector, is one nobody can grab)
    /Biped/Graph/<node>      rig logic: one prim per node, `inputs:` values, connections as wires

Every wire is a native USD attribute connection, and a channel is connected to
the one plug that stores its value, so an arm setting shown on ten controls is
still one value. Nothing here is a custom schema: the file opens everywhere
without a plugin, the solver in this package gives the graph its behaviour.

Values keep Maya's internal units: centimetres and radians.
"""
import re

VERSION = 1
_INDEX = re.compile(r'\[(\d+)\]')
_KEY = re.compile(r':_(\d+)')
_FLAGS = ('splineRoot',)


def encode(attr):
    """target[0].targetWeight -> target:_0:targetWeight"""
    return _INDEX.sub(r':_\1', attr).replace('.', ':')


def decode(name):
    return re.sub(r':', '.', _KEY.sub(r'[\1]', name))


def _identifiers(names):
    """{name: unique valid prim name}"""
    from pxr import Tf
    result, used = {}, set()
    for name in names:
        base = ident = Tf.MakeValidIdentifier(name)
        count = 1
        while ident in used:
            count += 1
            ident = '{}_{}'.format(base, count)
        used.add(ident)
        result[name] = ident
    return result


def _matrix(m):
    from pxr import Gf
    return Gf.Matrix4d(*m)


def save(rig, path):
    """Write a rig (the dict of maya/export_graph.read_rig, and its `meshes` if any) to a .usd/.usda/.usdc file."""
    from pxr import Usd, UsdGeom, UsdSkel, Sdf, Gf, Vt, Tf
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 0.01)
    root_path = Sdf.Path('/' + Tf.MakeValidIdentifier(rig['name']))
    root = UsdSkel.Root.Define(stage, root_path)
    stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetCustomDataByKey('mutantRig:version', VERSION)
    graph = rig['graph']
    ids = _identifiers(graph)
    graph_path = root_path.AppendChild('Graph')
    with Sdf.ChangeBlock():
        _write_graph(stage.GetRootLayer(), graph, ids, graph_path)
    _write_skeleton(stage, rig['joints'], root_path, Vt, UsdSkel, Gf)
    if rig.get('meshes'):
        _write_meshes(stage, rig['meshes'], root_path)
    # controls
    scope = UsdGeom.Scope.Define(stage, root_path.AppendChild('Controls')).GetPath()
    for name, info in rig['controls'].items():
        prim = UsdGeom.BasisCurves.Define(stage, scope.AppendChild(ids[name]))
        curves = info['curves']
        points = [p for c in curves for p in (c['points'] + c['points'][:1] if c['closed'] else c['points'])]
        prim.CreateTypeAttr('linear')
        prim.CreatePointsAttr([Gf.Vec3f(*p) for p in points])
        prim.CreateCurveVertexCountsAttr([len(c['points']) + (1 if c['closed'] else 0) for c in curves])
        prim.CreateWidthsAttr([0.2])
        prim.SetWidthsInterpolation('constant')
        prim.CreateDisplayColorAttr([Gf.Vec3f(*info['color'])])
        prim.CreatePurposeAttr('guide')
        prim.AddTransformOp().Set(_matrix(info['rest']))
        prim = prim.GetPrim()
        prim.CreateRelationship('mutant:node').SetTargets([graph_path.AppendChild(ids[name])])
        if info.get('guide'):
            prim.SetCustomDataByKey('guide', True)
        for attr, channel in rig['channels'].get(name, {}).items():
            node, plug = channel['plug']
            out = prim.CreateAttribute('channels:' + attr, Sdf.ValueTypeNames.Double)
            out.Set(channel['default'])
            out.SetConnections([graph_path.AppendChild(ids[node]).AppendProperty('inputs:' + encode(plug))])
            out.SetCustomData({k: (Vt.StringArray(v) if k == 'labels' else v)
                               for k, v in channel.items() if k in ('kind', 'min', 'max', 'labels', 'section')})
        prim.SetPropertyOrder(['channels:' + attr for attr in rig['channels'].get(name, {})])     # as in Maya
    stage.GetRootLayer().Export(path)
    return path


def _write_skeleton(stage, joints, root_path, Vt, UsdSkel, Gf):
    parents = {j['name']: j['parent'] for j in joints}

    def token(name):
        return (token(parents[name]) + '/' if parents[name] else '') + name
    # UsdSkel wants parents before children
    joints = sorted(joints, key=lambda j: token(j['name']).count('/'))
    worlds = {j['name']: _matrix(j['bind']) for j in joints}
    skeleton = UsdSkel.Skeleton.Define(stage, root_path.AppendChild('Skeleton'))
    skeleton.CreateJointsAttr([token(j['name']) for j in joints])
    skeleton.CreateJointNamesAttr([j['name'] for j in joints])
    skeleton.CreateBindTransformsAttr(Vt.Matrix4dArray([worlds[j['name']] for j in joints]))
    skeleton.CreateRestTransformsAttr(Vt.Matrix4dArray([
        worlds[j['name']] * worlds[j['parent']].GetInverse() if j['parent'] else worlds[j['name']] for j in joints]))


def _write_meshes(stage, sources, root_path):
    """Meshes in the format meshes() gives them back."""
    from pxr import Gf, Sdf, UsdGeom, UsdSkel, Vt
    skeleton = UsdSkel.Skeleton(stage.GetPrimAtPath(root_path.AppendChild('Skeleton')))
    place = {token.rpartition('/')[2]: i for i, token in enumerate(skeleton.GetJointsAttr().Get())}
    scope = UsdGeom.Scope.Define(stage, root_path.AppendChild('Geometry')).GetPath()
    ids = _identifiers([source['name'] for source in sources])
    for source in sources:
        mesh = UsdGeom.Mesh.Define(stage, scope.AppendChild(ids[source['name']]))
        points = Vt.Vec3fArray([Gf.Vec3f(*p) for p in source['points']])
        mesh.CreatePointsAttr(points)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
        mesh.CreateFaceVertexCountsAttr(source['counts'])
        mesh.CreateFaceVertexIndicesAttr(source['indices'])
        mesh.CreateSubdivisionSchemeAttr('none')
        if source['normals']:
            mesh.CreateNormalsAttr([Gf.Vec3f(*n) for n in source['normals'][0]])
            mesh.SetNormalsInterpolation(source['normals'][1])
        if source['uvs']:
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, source['uvs'][1]).Set(
                [Gf.Vec2f(*uv) for uv in source['uvs'][0]])
        skin = UsdSkel.BindingAPI.Apply(mesh.GetPrim())
        skin.CreateSkeletonRel().SetTargets([skeleton.GetPath()])
        skin.CreateGeomBindTransformAttr(Gf.Matrix4d(1.0))
        if source['dual']:
            skin.CreateSkinningMethodAttr(UsdSkel.Tokens.dualQuaternion)
        numbers = [place[joint] for joint in source['joints']]
        skin.CreateJointIndicesPrimvar(False, source['size']).Set(Vt.IntArray([numbers[i] for i in source['influences']]))
        skin.CreateJointWeightsPrimvar(False, source['size']).Set(Vt.FloatArray(source['weights']))


def _write_graph(layer, graph, ids, graph_path):
    from pxr import Sdf, Gf, Vt
    types = Sdf.ValueTypeNames
    Sdf.CreatePrimInLayer(layer, graph_path).specifier = Sdf.SpecifierDef
    layer.GetPrimAtPath(graph_path).typeName = 'Scope'

    def attribute(prim, name, kind, value=None):
        spec = prim.properties.get(name) or Sdf.AttributeSpec(prim, name, kind)
        if value is not None:
            spec.default = value
        return spec

    prims = {}
    for name in graph:
        prim = Sdf.PrimSpec(layer.GetPrimAtPath(graph_path), ids[name], Sdf.SpecifierDef)
        prims[name] = prim
    for name, data in graph.items():
        prim = prims[name]
        attribute(prim, 'mutant:type', types.Token, data['type'])
        if ids[name] != name:
            prim.customData['name'] = name
        for attr, value in data['values'].items():
            if isinstance(value, (list, tuple)):
                attribute(prim, 'inputs:' + encode(attr), types.Matrix4d, Gf.Matrix4d(*value))
            else:
                attribute(prim, 'inputs:' + encode(attr), types.Double, float(value))
        if data['custom']:
            attribute(prim, 'mutant:custom', types.TokenArray, Vt.TokenArray(data['custom']))
        for flag in _FLAGS:
            if data.get(flag):
                attribute(prim, 'mutant:' + flag, types.Bool, True)
        if data.get('origin') is not None:
            attribute(prim, 'mutant:origin', types.Int, int(data['origin']))
        links = {'parent': [data['parent']] if data['parent'] else None,
                 'ikHandle': [data['ikHandle']] if data.get('ikHandle') else None}
        if 'ik' in data:
            attribute(prim, 'mutant:solver', types.Token, data['ik']['solver'])
            links.update(joints=data['ik']['joints'], effector=[data['ik']['effector']])
        for key, targets in links.items():
            if targets:
                rel = Sdf.RelationshipSpec(prim, 'mutant:' + key)
                for target in targets:
                    rel.targetPathList.Append(graph_path.AppendChild(ids[target]))
        if 'geo' in data:
            geo = data['geo']
            for key in ('degree', 'shape', 'form'):
                attribute(prim, 'geo:' + key, types.IntArray, Vt.IntArray([int(v) for v in geo[key]]))
            attribute(prim, 'geo:points', types.Point3dArray, Vt.Vec3dArray([Gf.Vec3d(*p) for p in geo['points']]))
            for axis, knots in zip('UV', geo['knots']):
                attribute(prim, 'geo:knots' + axis, types.DoubleArray, Vt.DoubleArray(knots))
        if 'weights' in data:
            rows = data['weights']['rows']
            attribute(prim, 'skin:influences', types.IntArray, Vt.IntArray(list(data['weights']['influences'])))
            attribute(prim, 'skin:weights', types.DoubleArray, Vt.DoubleArray([w for row in rows for w in row]))
    for name, data in graph.items():
        for dst, (src, attr) in data['wires'].items():
            source = graph[src]
            side = 'inputs:' if attr in source['values'] else 'outputs:'
            plug = side + encode(attr)
            kind = types.Opaque if _geometry_plug(attr) else (types.Matrix4d if 'atrix' in attr else types.Double)
            if side == 'outputs:':
                kind = attribute(prims[src], plug, kind).typeName
            own = prims[name].properties.get('inputs:' + encode(dst)) or Sdf.AttributeSpec(
                prims[name], 'inputs:' + encode(dst), kind)
            own.connectionPathList.explicitItems = [graph_path.AppendChild(ids[src]).AppendProperty(plug)]


def _geometry_plug(attr):
    return attr.startswith(('worldSpace', 'local', 'outputGeometry')) and 'Position' not in attr and 'Scale' not in attr


def load(path_or_stage):
    """Read a rig back into the dict save() takes."""
    from pxr import Usd, UsdSkel, UsdGeom
    stage = path_or_stage if isinstance(path_or_stage, Usd.Stage) else Usd.Stage.Open(str(path_or_stage))
    root = stage.GetDefaultPrim()
    version = root.GetCustomDataByKey('mutantRig:version') if root else None
    if version is None:
        raise ValueError('there is no Mutant rig in this file')
    if version > VERSION:
        raise ValueError('rig format {} is newer than this package ({})'.format(version, VERSION))
    names, graph = {}, {}
    nodes = root.GetChild('Graph').GetChildren()
    for prim in nodes:
        names[prim.GetPath()] = prim.GetCustomDataByKey('name') or prim.GetName()
    for prim in nodes:
        graph[names[prim.GetPath()]] = _read_node(prim, names)
    rig = {'name': root.GetName(), 'graph': graph, 'channels': {}, 'controls': {}, 'joints': []}
    for prim in root.GetChild('Controls').GetChildren():
        name = names[prim.GetRelationship('mutant:node').GetTargets()[0]]
        curves = UsdGeom.BasisCurves(prim)
        points, start, shapes = curves.GetPointsAttr().Get() or [], 0, []
        for count in curves.GetCurveVertexCountsAttr().Get() or []:
            part = [tuple(p) for p in points[start:start + count]]
            closed = count > 2 and part[0] == part[-1]
            shapes.append({'points': part[:-1] if closed else part, 'closed': closed})
            start += count
        rest = curves.GetLocalTransformation()
        rig['controls'][name] = {'curves': shapes, 'color': list(curves.GetDisplayColorAttr().Get()[0]),
                                 'rest': [v for row in rest for v in row]}
        if prim.GetCustomDataByKey('guide'):
            rig['controls'][name]['guide'] = True
        channels = rig['channels'][name] = {}
        for attr in prim.GetAuthoredPropertiesInNamespace('channels'):
            source = attr.GetConnections()[0]
            node, plug = names[source.GetPrimPath()], decode(source.name[len('inputs:'):])
            info = dict(attr.GetCustomData())
            if 'labels' in info:
                info['labels'] = list(info['labels'])
            info.update(plug=[node, plug], default=graph[node]['values'][plug])
            channels[attr.GetName()[len('channels:'):]] = info
    skeleton = UsdSkel.Skeleton(root.GetChild('Skeleton'))
    tokens = list(skeleton.GetJointsAttr().Get())
    for token, bind in zip(tokens, skeleton.GetBindTransformsAttr().Get()):
        parent, _, name = token.rpartition('/')
        rig['joints'].append({'name': name, 'parent': parent.rpartition('/')[2] or None,
                              'bind': [v for row in bind for v in row]})
    return rig


def meshes(stage):
    """Every mesh skinned to the skeleton, in the space of the skeleton at bind pose.

    [{name, points, counts, indices, normals, uvs, joints, size, influences, weights, dual}]; normals and uvs are
    (values, interpolation) or None, every point has `size` influences (indices into joints), and dual says that it
    was made for dual quaternion skinning."""
    from pxr import Gf, Usd, UsdGeom, UsdSkel
    found = []
    for prim in Usd.PrimRange(stage.GetDefaultPrim()):
        if not prim.IsA(UsdGeom.Mesh) or not prim.HasAPI(UsdSkel.BindingAPI):
            continue
        mesh, skin = UsdGeom.Mesh(prim), UsdSkel.BindingAPI(prim)
        points, influences = mesh.GetPointsAttr().Get(), skin.GetJointIndicesPrimvar()
        weights, place = skin.GetJointWeightsPrimvar().Get(), skin.GetGeomBindTransformAttr().Get()
        if not points or not influences.Get() or not weights:
            continue
        rows = len(points) if influences.GetInterpolation() == 'constant' else 1      # one row for the whole mesh
        normals = mesh.GetNormalsAttr().Get()
        if place is not None and place != Gf.Matrix4d(1.0):
            points = [Gf.Vec3f(place.Transform(Gf.Vec3d(p))) for p in points]
            turn = place.GetInverse().GetTranspose()
            normals = normals and [Gf.Vec3f(turn.TransformDir(Gf.Vec3d(n)).GetNormalized()) for n in normals]
        uvs = UsdGeom.PrimvarsAPI(prim).GetPrimvar('st')
        uvs = (uvs.ComputeFlattened(), uvs.GetInterpolation()) if uvs and uvs.HasValue() else None
        joints = skin.GetJointsAttr().Get() or UsdSkel.Skeleton(
            stage.GetDefaultPrim().GetChild('Skeleton')).GetJointsAttr().Get()
        found.append({
            'name': prim.GetName(), 'points': points, 'counts': mesh.GetFaceVertexCountsAttr().Get(),
            'indices': mesh.GetFaceVertexIndicesAttr().Get(),
            'normals': (normals, mesh.GetNormalsInterpolation()) if normals else None, 'uvs': uvs,
            'joints': [j.rpartition('/')[2] for j in joints], 'size': influences.GetElementSize(),
            'influences': list(influences.Get()) * rows, 'weights': list(weights) * rows,
            'dual': skin.GetSkinningMethodAttr().Get() == UsdSkel.Tokens.dualQuaternion})
    return found


def _read_node(prim, names):
    data = {'type': None, 'values': {}, 'wires': {}, 'custom': [], 'parent': None}
    geo, skin, ik = {}, {}, {}
    for prop in prim.GetAuthoredProperties():
        space, _, name = prop.GetName().partition(':')
        if space == 'inputs':
            plug, value = decode(name), prop.Get()
            if value is not None:
                data['values'][plug] = value if isinstance(value, float) else [v for row in value for v in row]
            sources = prop.GetConnections()
            if sources:
                data['wires'][plug] = [names[sources[0].GetPrimPath()], decode(sources[0].name.partition(':')[2])]
        elif space == 'geo':
            geo[name] = prop.Get()
        elif space == 'skin':
            skin[name] = prop.Get()
        elif space == 'mutant':
            if name in ('parent', 'ikHandle', 'effector', 'joints'):
                targets = [names[t] for t in prop.GetTargets()]
                if name in ('effector', 'joints'):
                    ik[name] = targets if name == 'joints' else targets[0]
                else:
                    data[name] = targets[0]
            elif name == 'solver':
                ik['solver'] = prop.Get()
            else:
                value = prop.Get()
                data[name] = list(value) if name == 'custom' else value
    if geo:
        data['geo'] = {'degree': list(geo['degree']), 'shape': list(geo['shape']), 'form': list(geo['form']),
                       'points': [tuple(p) for p in geo['points']],
                       'knots': [list(geo[k]) for k in ('knotsU', 'knotsV') if k in geo]}
    if skin:
        count, flat = len(skin['influences']), list(skin['weights'])
        data['weights'] = {'influences': list(skin['influences']),
                           'rows': [flat[i:i + count] for i in range(0, len(flat), count)]}
    if ik:
        data['ik'] = ik
    return data
