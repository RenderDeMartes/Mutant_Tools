"""Export a built Mutant rig to USD.

Inside Maya, with the rig in its bind pose:

    from Mutant_Tools.USD.exporter import export_usd
    export_usd.export('C:/hero.usd', 'Hero')

or from a terminal, for a scene that holds a rig:

    mayapy -m Mutant_Tools.USD.exporter.export_usd <rig.ma> <out.usd> [--name Hero]     (in the scripts folder)

Meshes skinned to the rig go in the same file. A rig that does not move like in Maya is not written: see check.py.
"""
import os
import re
import shutil
import tempfile

from maya import cmds

from . import blocks, check, export_graph, export_mesh
from ..mutant_usd import rig_stage


class NotLikeMaya(RuntimeError):
    """The rig was read, but it moves in another way outside Maya."""


def load_pxr():
    """pxr comes with the mayaUSD plugin, which comes with Maya."""
    try:
        import pxr.Usd      # noqa: F401
    except ImportError:
        cmds.loadPlugin('mayaUsdPlugin', quiet=True)


def export(path, name='Biped', joints=None, controls=None, meshes=None, checked=True, progress=None):
    """Write the rig and the character, after checking that it moves like in Maya. Without a path it only checks.

    meshes: names, [] for none; by default every visible mesh skinned to the joints. progress(part done, what) is
    called along the way. Returns the rig, with what there is to say about it in rig['report']."""
    say = progress or (lambda part, what: None)
    built = blocks.in_scene()
    banned = sorted({'{} ({})'.format(b['title'], b['block']) for b in built if b['usd'] == blocks.UNSUPPORTED})
    if banned:
        raise RuntimeError('These blocks only work in Maya: ' + ', '.join(banned))
    load_pxr()
    say(0.0, 'Reading the rig')
    rig = read(name, joints, controls, meshes)
    report = {'left out': export_graph.left_out(rig), 'ties': [],
              'not tested': sorted({b['title'] for b in built if b['usd'] == blocks.UNTESTED}),
              'code': sorted({b['block'] for b in built if b['code']})}
    folder = tempfile.mkdtemp()
    try:
        draft = os.path.join(folder, 'draft' + (os.path.splitext(path)[1] if path else '.usd'))
        say(0.3, 'Writing')
        rig_stage.save(rig, draft)
        if checked:
            report['ties'] = compare(draft, lambda part: say(0.4 + 0.6 * part, 'Comparing with Maya'))
        if path:
            shutil.move(draft, path)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    rig['report'] = report
    return rig


def read(name='Biped', joints=None, controls=None, meshes=None):
    """The rig and its meshes as plain data, which is what rig_stage.save() writes."""
    joints = [export_graph.short(j) for j in joints or export_graph.bind_joints()]
    character = export_mesh.read(joints, meshes)
    for mesh in character:                      # it may also follow joints with other names
        joints += [j for j in mesh['joints'] if j not in joints]
    rig = export_graph.read_rig(name, joints, controls)
    rig['meshes'] = character
    return rig


def compare(path, progress=None):
    """Raise if the exported rig does not move like the one in the scene."""
    try:
        off, ties = check.run(path, progress)
    except NotImplementedError as error:
        made = blocks.makers()
        by = next((' ({})'.format(made[word]) for word in re.findall(r'\w+', str(error)) if word in made), '')
        raise RuntimeError('This rig uses a setting that only Maya knows, so it cannot leave it. {}{}'.format(error, by))
    if off:
        far = max(how_far for how_far, _ in off)
        raise NotLikeMaya('This rig moves in another way outside Maya, up to {:.2g} cm, so it was not exported. Off: {}'.format(
            far, blocks.named([node for _, node in off], blocks.makers())))
    return ties


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('scene')
    parser.add_argument('out')
    parser.add_argument('--name', default='Biped')
    args = parser.parse_args()
    cmds.file(args.scene, o=True, f=True)
    rig = export(args.out, args.name)
    print('exported {}: {} nodes, {} controls, {} joints'.format(
        args.out, len(rig['graph']), len(rig['controls']), len(rig['joints'])))
    for mesh in rig['meshes']:
        print('  {}: {} points, {} joints, up to {} on a point'.format(
            mesh['name'], len(mesh['points']), len(mesh['joints']), mesh['size']))


if __name__ == '__main__':
    import maya.standalone
    maya.standalone.initialize()
    main()
