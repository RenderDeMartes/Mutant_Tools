"""A rig as a USD stage.

    /Biped                   SkelRoot
    /Biped/Skeleton          UsdSkel skeleton of the bind joints (any USD app can read this much)
    /Biped/Geometry/<mesh>   the character: meshes skinned to that skeleton, also plain UsdSkel, with the blend shapes
                             of each one under it. The weight of a shape is in its `mutant:node`, in the graph
    /Biped/Materials/<name>  what the meshes look like, as UsdPreviewSurface
    /Biped/Controls/<ctrl>   control: curves to draw, and one `channels:` attribute per animator channel
                             (a guide, like the line to a pole vector, is one nobody can grab)
    /Biped/Graph/<node>      rig logic: one prim per node, `inputs:` values, connections as wires

Every wire is a native USD attribute connection, and a channel is connected to
the one plug that stores its value, so an arm setting shown on ten controls is
still one value. Nothing here is a custom schema: the file opens everywhere
without a plugin, the solver in this package gives the graph its behaviour.

Values keep Maya's internal units: centimetres and radians.
"""
import os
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
        shapes = {name: graph_path.AppendChild(ids[name]) for name in rig.get('shapes') or ()}
        write_meshes(stage, rig['meshes'], root_path, shapes, os.path.dirname(os.path.abspath(path)))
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


def write_meshes(stage, sources, root_path, shapes=None, folder=''):
    """Meshes in the format meshes() gives them back. shapes: {node of a blend shape: its path}"""
    from pxr import Gf, Sdf, UsdGeom, UsdSkel, Vt
    skeleton = UsdSkel.Skeleton(stage.GetPrimAtPath(root_path.AppendChild('Skeleton')))
    place = {token.rpartition('/')[2]: i for i, token in enumerate(skeleton.GetJointsAttr().Get())}
    scope = UsdGeom.Scope.Define(stage, root_path.AppendChild('Geometry')).GetPath()
    ids = _identifiers([source['name'] for source in sources])
    looks = write_materials(stage, sources, root_path, folder)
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
        if source.get('shapes'):
            write_shapes(skin, source['shapes'], _identifiers([s['node'] for s in source['shapes']]), shapes or {})
        if source.get('materials'):
            bind_materials(mesh, source, looks)


def write_shapes(skin, targets, names, nodes=()):
    """names: {node of a shape: name of its prim}, nodes: {node: its path in the graph}"""
    from pxr import Gf, UsdSkel
    path = skin.GetPath()
    for target in targets:
        shape = UsdSkel.BlendShape.Define(skin.GetPrim().GetStage(), path.AppendChild(names[target['node']]))
        shape.CreatePointIndicesAttr(list(target['points']))
        shape.CreateOffsetsAttr([Gf.Vec3f(*o) for o in target['offsets']])
        shape.CreateNormalOffsetsAttr([Gf.Vec3f(*t) for t in target['turns']])
        if target['node'] in nodes:
            shape.GetPrim().CreateRelationship('mutant:node').SetTargets([nodes[target['node']]])
    skin.CreateBlendShapesAttr([names[t['node']] for t in targets])
    skin.CreateBlendShapeTargetsRel().SetTargets([path.AppendChild(names[t['node']]) for t in targets])


def write_materials(stage, meshes, root_path, folder=''):
    """The materials of these meshes: {name: UsdShade material}"""
    from pxr import Gf, Sdf, UsdGeom, UsdShade
    types, made = Sdf.ValueTypeNames, {}
    sources = {m['name']: m for mesh in meshes for m in mesh.get('materials') or ()}
    if sources:
        scope = UsdGeom.Scope.Define(stage, root_path.AppendChild('Materials')).GetPath()
    ids = _identifiers(sources)
    for name, source in sources.items():
        path = scope.AppendChild(ids[name])
        made[name] = material = UsdShade.Material.Define(stage, path)
        surface = UsdShade.Shader.Define(stage, path.AppendChild('Surface'))
        surface.CreateIdAttr('UsdPreviewSurface')
        for key in ('opacity', 'metallic', 'roughness'):
            surface.CreateInput(key, types.Float).Set(source[key])
        color = surface.CreateInput('diffuseColor', types.Color3f)
        color.Set(Gf.Vec3f(*source['color']))
        if source['texture']:
            place = UsdShade.Shader.Define(stage, path.AppendChild('Place'))
            place.CreateIdAttr('UsdPrimvarReader_float2')
            place.CreateInput('varname', types.String).Set('st')
            image = UsdShade.Shader.Define(stage, path.AppendChild('Image'))
            image.CreateIdAttr('UsdUVTexture')
            image.CreateInput('file', types.Asset).Set(_beside(source['texture'], folder))
            image.CreateInput('sourceColorSpace', types.Token).Set('sRGB')
            for axis in 'ST':
                image.CreateInput('wrap' + axis, types.Token).Set('repeat')
            image.CreateInput('st', types.Float2).ConnectToSource(place.CreateOutput('result', types.Float2))
            color.ConnectToSource(image.CreateOutput('rgb', types.Float3))
        material.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput('surface', types.Token))
    return made


def _beside(texture, folder):
    """An image next to the file, or under it, by its place from there: both can go to another computer"""
    texture = os.path.abspath(texture)
    if folder and os.path.normcase(texture).startswith(os.path.normcase(os.path.join(folder, ''))):
        texture = './' + os.path.relpath(texture, folder)
    return texture.replace(os.sep, '/')


def bind_materials(mesh, source, looks):
    from pxr import UsdGeom, UsdShade
    materials, faces = [looks[m['name']] for m in source['materials']], source['faces']
    used = sorted(set(faces))
    if len(used) == 1:
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(materials[used[0]])
        return
    for number in used:
        part = UsdGeom.Subset.CreateUniqueGeomSubset(
            mesh, materials[number].GetPrim().GetName(), UsdGeom.Tokens.face, [i for i, n in enumerate(faces) if n == number],
            UsdShade.Tokens.materialBind)
        UsdShade.MaterialBindingAPI.Apply(part.GetPrim()).Bind(materials[number])
    UsdShade.MaterialBindingAPI(mesh).SetMaterialBindSubsetsFamilyType(UsdGeom.Tokens.partition)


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
    geometry = root.GetChild('Geometry')
    rig['shapes'] = sorted({names[node] for mesh in (geometry.GetChildren() if geometry else ()) for shape in mesh.GetChildren()
                            for node in shape.GetRelationship('mutant:node').GetTargets()})
    return rig


def meshes(stage):
    """Every mesh skinned to the skeleton, in the space of the skeleton at bind pose.

    [{name, points, counts, indices, normals, uvs, joints, size, influences, weights, dual, materials, faces, shapes}]

    normals and uvs are (values, interpolation) or None, every point has `size` influences (indices into joints), and
    dual says that it was made for dual quaternion skinning. materials: [{name, color, opacity, metallic, roughness,
    texture}], faces: which of them each face has. shapes: [{name, node, points, offsets, turns}], where node is the
    one of the graph that has the weight, and offsets and turns are what it adds to these points and their normals."""
    from pxr import Gf, Usd, UsdGeom, UsdSkel
    found, graph = [], stage.GetDefaultPrim().GetChild('Graph')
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
        else:
            place = None
        uvs = UsdGeom.PrimvarsAPI(prim).GetPrimvar('st')
        uvs = (uvs.ComputeFlattened(), uvs.GetInterpolation()) if uvs and uvs.HasValue() else None
        joints = skin.GetJointsAttr().Get() or UsdSkel.Skeleton(
            stage.GetDefaultPrim().GetChild('Skeleton')).GetJointsAttr().Get()
        materials, faces = _read_materials(prim, len(mesh.GetFaceVertexCountsAttr().Get()))
        found.append({
            'materials': materials, 'faces': faces, 'shapes': _read_shapes(skin, place, graph),
            'name': prim.GetName(), 'points': points, 'counts': mesh.GetFaceVertexCountsAttr().Get(),
            'indices': mesh.GetFaceVertexIndicesAttr().Get(),
            'normals': (normals, mesh.GetNormalsInterpolation()) if normals else None, 'uvs': uvs,
            'joints': [j.rpartition('/')[2] for j in joints], 'size': influences.GetElementSize(),
            'influences': list(influences.Get()) * rows, 'weights': list(weights) * rows,
            'dual': skin.GetSkinningMethodAttr().Get() == UsdSkel.Tokens.dualQuaternion})
    return found


def _read_shapes(skin, place, graph):
    from pxr import Gf, UsdSkel
    found = []
    for name, path in zip(skin.GetBlendShapesAttr().Get() or (), skin.GetBlendShapeTargetsRel().GetTargets()):
        shape = UsdSkel.BlendShape(skin.GetPrim().GetStage().GetPrimAtPath(path))
        offsets, turns = shape.GetOffsetsAttr().Get() or [], shape.GetNormalOffsetsAttr().Get()
        points, node = shape.GetPointIndicesAttr().Get(), shape.GetPrim().GetRelationship('mutant:node').GetTargets()
        if place is not None:
            offsets = [Gf.Vec3f(place.TransformDir(Gf.Vec3d(o))) for o in offsets]
        node = graph.GetStage().GetPrimAtPath(node[0]) if node else None
        found.append({'name': name, 'node': (node.GetCustomDataByKey('name') or node.GetName()) if node else None,
                      'points': range(len(offsets)) if points is None else points, 'offsets': offsets,
                      'turns': turns or [Gf.Vec3f(0.0)] * len(offsets)})
    return found


def _read_materials(prim, count):
    """([material], [which one each face has]), or ([], None)"""
    from pxr import UsdGeom, UsdShade
    made, faces, place = [], [-1] * count, {}
    parts = UsdShade.MaterialBindingAPI(prim).GetMaterialBindSubsets()
    for part, where in [(prim, range(count))] + [(p.GetPrim(), p.GetIndicesAttr().Get()) for p in parts]:
        material = UsdShade.MaterialBindingAPI(part).ComputeBoundMaterial()[0]
        if not material or (part != prim and not where):
            continue
        path = material.GetPath()
        if path not in place:
            place[path] = len(made)
            made.append(_read_material(material))
        for i in where:
            faces[i] = place[path]
    if not made:
        return [], None
    used = sorted(set(faces) - {-1})                    # every part can have its own, and then the one of the mesh is not seen
    return [made[i] for i in used], [used.index(i) if i in used else 0 for i in faces]


def _read_material(material):
    found = {'name': material.GetPrim().GetName(), 'color': (0.5, 0.5, 0.5), 'opacity': 1.0, 'metallic': 0.0,
             'roughness': 0.5, 'texture': ''}
    surface = material.ComputeSurfaceSource()[0]
    for key, name in (('color', 'diffuseColor'), ('opacity',) * 2, ('metallic',) * 2, ('roughness',) * 2):
        plug = surface.GetInput(name) if surface else None
        value = plug.Get() if plug else None
        if value is not None:
            found[key] = tuple(value) if key == 'color' else value
        source = plug.GetConnectedSource() if plug and plug.HasConnectedSource() else None
        image = source[0].GetPrim().GetAttribute('inputs:file').Get() if source and key == 'color' else None
        if image:
            found['texture'] = image.resolvedPath or image.path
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
