"""Where the solver puts the points of a mesh of the file: its blend shapes, and then its joints, linearly."""
from Mutant_Tools.USD.mutant_usd import xmath


def points_of(mesh, rig):
    binds, points = {j['name']: j['bind'] for j in rig.joints}, [list(p) for p in mesh['points']]
    for shape in mesh['shapes']:
        weight = rig.shape(shape['node'])
        for i, offset in zip(shape['points'], shape['offsets']):
            points[i] = [p + d * weight for p, d in zip(points[i], offset)]
    moves = [xmath.mmul(xmath.minv(binds[j]), rig.joint(j)) for j in mesh['joints']]
    size, result = mesh['size'], []
    for n, p in enumerate(points):
        at = [0.0, 0.0, 0.0]
        for j, w in zip(mesh['influences'][n * size:(n + 1) * size], mesh['weights'][n * size:(n + 1) * size]):
            if w:
                at = [a + b * w for a, b in zip(at, xmath.point(p, moves[j]))]
        result.append(at)
    return result
