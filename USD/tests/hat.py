"""A second skinned mesh for the biped: a box on the head, with UVs and points stored away from where it is bound."""
import os

import recorded

CENTER, HALF, AWAY = (0.0, 178.0, 0.0), 6.0, (100.0, 0.0, 0.0)


def corners():
    """Where the corners of the box are at bind pose, in Maya axes."""
    return [tuple(c + (HALF if n >> a & 1 else -HALF) for a, c in enumerate(CENTER)) for n in range(8)]


def write(folder):
    """Path of a new file with the biped, its body and the box."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdSkel
    path = os.path.join(folder, 'biped_hat.usda')
    layer = Sdf.Layer.CreateNew(path)
    layer.subLayerPaths.append(recorded.example('biped_body.usd').replace(os.sep, '/'))
    stage = Usd.Stage.Open(layer)
    stage.SetDefaultPrim(stage.GetPrimAtPath('/Biped'))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 0.01)
    box = UsdGeom.Mesh.Define(stage, '/Biped/Hat')
    box.CreatePointsAttr([Gf.Vec3f(*p) - Gf.Vec3f(*AWAY) for p in corners()])
    box.CreateFaceVertexCountsAttr([4] * 6)
    box.CreateFaceVertexIndicesAttr([0, 4, 6, 2, 1, 3, 7, 5, 0, 1, 5, 4, 2, 6, 7, 3, 0, 2, 3, 1, 4, 5, 7, 6])
    box.CreateSubdivisionSchemeAttr('none')
    uvs = UsdGeom.PrimvarsAPI(box).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'faceVarying')
    uvs.Set([Gf.Vec2f(*uv) for uv in ((0, 0), (1, 0), (1, 1), (0, 1))] * 6)
    skin = UsdSkel.BindingAPI.Apply(box.GetPrim())
    skin.CreateSkeletonRel().SetTargets(['/Biped/Skeleton'])
    skin.CreateGeomBindTransformAttr(Gf.Matrix4d().SetTranslate(Gf.Vec3d(*AWAY)))
    names = [j.rpartition('/')[2] for j in UsdSkel.Skeleton(stage.GetPrimAtPath('/Biped/Skeleton')).GetJointsAttr().Get()]
    skin.CreateJointIndicesPrimvar(True, 1).Set([names.index('Head_Bnd')])      # one influence for the whole mesh
    skin.CreateJointWeightsPrimvar(True, 1).Set([1.0])
    layer.Save()
    return path
