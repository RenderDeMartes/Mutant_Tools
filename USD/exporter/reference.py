"""Record what Maya computes for a set of poses, to check the portable solver against."""
import contextlib

from maya import cmds
import maya.api.OpenMaya as om

ANGLE = om.MAngle(1.0, om.MAngle.kDegrees).asRadians()
NOT_IN_MAYA = {'visible', 'shown', 'shapeVisibility', '_rotation', 'arcTable', 'local'}


def read(node, attr):
    if attr == 'worldSpace':
        path = om.MSelectionList().add(node).getDagPath(0)
        if cmds.nodeType(node) == 'mesh':
            points = om.MFnMesh(path).getPoints(om.MSpace.kWorld)
        else:
            fn = om.MFnNurbsCurve(path) if cmds.nodeType(node) == 'nurbsCurve' else om.MFnNurbsSurface(path)
            points = fn.cvPositions(om.MSpace.kWorld)
        return [c for p in points for c in (p.x, p.y, p.z)]
    if attr.startswith('worldPosition'):
        attr = 'worldPosition[0].' + attr
    plug = '{}.{}'.format(node, attr)
    try:
        value = cmds.getAttr(plug)
    except (RuntimeError, ValueError):            # typeless or mixed compound plugs cannot be read
        return None
    if value is None or isinstance(value, str):
        return None
    if isinstance(value, (list, tuple)):
        return list(value)
    return value * ANGLE if cmds.getAttr(plug, type=True) == 'doubleAngle' else float(value)


def write(node, attr, value):
    plug = '{}.{}'.format(node, attr)
    if attr == 'outTime':
        cmds.currentTime(value)
        return
    kind = cmds.getAttr(plug, type=True)
    cmds.setAttr(plug, value / ANGLE if kind == 'doubleAngle' else int(round(value)) if kind in (
        'enum', 'long', 'short', 'bool', 'byte') else value)


def record(poses, plugs, progress=None):
    """(plugs, [[value per plug] per pose]) for poses like {(node, attr): value}; channels return to rest in between.

    progress(part done) is called after each pose. The scene is left as it was found."""
    touched = {p for pose in poses for p in pose}
    plugs = [p for p in plugs if p[1] not in NOT_IN_MAYA]
    result = []
    with untouched_scene():
        rest = {p: read(*p) for p in touched}
        now = dict(rest)
        try:
            for i, pose in enumerate(poses):
                for plug in touched:
                    value = pose.get(plug, rest[plug])
                    if value != now[plug]:
                        write(*plug, value=value)
                        now[plug] = value
                result.append([read(*p) for p in plugs])
                if progress:
                    progress((i + 1.0) / len(poses))
        finally:
            for plug in touched:
                write(*plug, value=rest[plug])
    return plugs, result


@contextlib.contextmanager
def untouched_scene():
    """No undo steps, no keys, no redraws, and what was saved stays saved."""
    manager, keying = cmds.evaluationManager(q=True, mode=True)[0], cmds.autoKeyframe(q=True, state=True)
    modified, undo = cmds.file(q=True, modified=True), cmds.undoInfo(q=True, state=True)
    cmds.undoInfo(stateWithoutFlush=False)
    cmds.autoKeyframe(state=False)
    cmds.evaluationManager(mode='off')
    cmds.refresh(suspend=True)
    try:
        yield
    finally:
        cmds.refresh(suspend=False)
        cmds.evaluationManager(mode=manager)
        cmds.autoKeyframe(state=keying)
        cmds.undoInfo(stateWithoutFlush=undo)
        if not modified:
            cmds.file(modified=False)
