"""Utility nodes that outlive a deleted rig.

Deleting the rig groups does not always take the utility nodes wired to them: a node
that still has a connection to another utility node (the switch data node and the
reverse / multiplyDivide reading it) stays in the scene, and every Delete and Rebuild
adds a new set. Take the list before the rig is deleted, then delete the groups of
those nodes that are left connected to nothing.

    nodes = rebuild_cleanup.rig_utility_nodes(['Mutant_Tools_Grp'])
    cmds.delete('Mutant_Tools_Grp')
    rebuild_cleanup.delete_dead_utility_nodes(nodes)
"""
from maya import cmds

# node types only: anything else (shaders, anim curves, deformers, sets...) is never deleted
UTILITY_TYPES = {
    'network', 'reverse', 'remapValue', 'multiplyDivide', 'plusMinusAverage', 'blendColors', 'condition', 'clamp',
    'setRange', 'blendTwoAttr', 'unitConversion', 'choice', 'floatConstant', 'floatMath', 'distanceBetween',
    'vectorProduct', 'multMatrix', 'decomposeMatrix', 'composeMatrix', 'pickMatrix',
    'addDoubleLinear', 'multDoubleLinear', 'addDL', 'multDL',
}
# bookkeeping connections that do not mean a node is in use
_IGNORED_TYPES = {'defaultRenderUtilityList', 'nodeGraphEditorInfo', 'hyperLayout'}


def _is_rig_utility(node):
    kind = cmds.nodeType(node)
    if kind not in UTILITY_TYPES or cmds.referenceQuery(node, isNodeReferenced=True):
        return False
    if kind == 'network':
        # only network nodes that drive attributes (switch data, matrix offsets), never message-only records
        plugs = cmds.listConnections(node, s=False, d=True, c=True, p=True) or []
        return any(not plug.endswith('.message') for plug in plugs[::2])
    return True


def rig_utility_nodes(roots):
    """Utility nodes wired to anything under roots, directly or through other utility nodes."""
    roots = [r for r in roots if cmds.objExists(r)]
    if not roots:
        return []
    frontier = roots + (cmds.listRelatives(roots, ad=True, f=True) or [])
    seen, found = set(), []
    while frontier:
        linked = set(cmds.listConnections(frontier, s=True, d=True) or []) - seen
        seen |= linked
        frontier = [n for n in linked if _is_rig_utility(n)]
        found.extend(frontier)
    return found


def delete_dead_utility_nodes(nodes):
    """Delete the connected groups of `nodes` that no longer reach any other node. Returns the deleted names."""
    alive = set(n for n in nodes if cmds.objExists(n))
    todo, dead = set(alive), []
    while todo:
        island, stack, used = [], [todo.pop()], False
        while stack:
            node = stack.pop()
            island.append(node)
            for other in cmds.listConnections(node, s=True, d=True) or []:
                if other in todo:
                    todo.remove(other)
                    stack.append(other)
                elif other not in alive and cmds.nodeType(other) not in _IGNORED_TYPES:
                    used = True
        if not used:
            dead.extend(island)
    for node in dead:
        # deleting one node of a group can take others with it
        if cmds.objExists(node):
            cmds.delete(node)
    return dead
