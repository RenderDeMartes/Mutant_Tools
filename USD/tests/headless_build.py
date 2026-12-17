"""Build a guide template in mayapy, without the Auto Rigger UI.

    mayapy USD/tests/headless_build.py <template.ma> <out.ma> [--soft-ik] [--sn] [--character] [--guides]

--character brings the character of Mutant Tools and fits the guides to it: a face needs one to be built on. A build
    with that character in it binds it to the game skeleton, if the template makes one.
--guides saves the guides with those settings instead of building them.

The loop mirrors AutoRigger.build_autorigger(): blocks in outliner order, import command, precode, build command,
postcode, and the nodes each block made in its notes. Blocks set to run before or after the others do.
"""
import os
import sys
import traceback

SCRIPTS = os.environ.get('MUTANT_SCRIPTS') or os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..'))


def start_maya():
    for stream in (sys.stdout, sys.stderr):             # blocks print signs the Windows console cannot
        stream.reconfigure(errors='replace')
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(['mayapy'])
    import maya.standalone
    maya.standalone.initialize()
    from maya import cmds
    for plugin in ('matrixNodes', 'quatNodes', 'lookdevKit'):
        try:
            cmds.loadPlugin(plugin, quiet=True)
        except RuntimeError as error:
            print('plugin', plugin, error)
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    return app


def leave(code=0):
    """End mayapy at once: a normal exit after a Qt build crashes in Maya's cleanup."""
    sys.stdout.flush()
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), code)
    os._exit(code)


def block_order():
    from maya import cmds
    blocks = []
    for top in cmds.listRelatives('Mutant_Build', c=True) or []:
        for node in ([top] if top.endswith('_Block') else cmds.listRelatives(top, c=True) or []):
            if node.endswith('_Block') and cmds.getAttr(node + '.lodVisibility'):
                blocks.append(node)
    return blocks


def block_folders():
    import glob
    for folder in glob.glob(SCRIPTS + '/Mutant_Tools/Blocks/*/*/'):
        if folder not in sys.path:
            sys.path.append(folder)


def add_soft_ik():
    """What an artist does before building to get soft IK: turn it on in the arms, and add the block for the legs."""
    from maya import cmds
    for config in cmds.ls(type='network'):
        if cmds.attributeQuery('ArmsSoftIk', n=config, ex=True):
            cmds.setAttr(config + '.ArmsSoftIk', 1)
    if cmds.objExists('LegSoftIK_Block'):
        return
    block_folders()
    import exec_leg_softik_v003 as leg
    leg.mt.ask_name = lambda text='', **_: text         # it asks with a window
    leg.create_leg_softik_block()


def use_sn():
    """The studio way of every block: SN in each setting that offers it (orients, bendys, Smart RFL), then the
    SN names and the SN controller shapes, which go last because the other blocks look for the Mutant names."""
    from maya import cmds
    configs = {block: cmds.listConnections(block, type='network')[0] for block in block_order()}
    for config in configs.values():
        for attr in cmds.listAttr(config, ud=True) or []:
            if cmds.attributeQuery(attr, n=config, at=True) == 'enum':
                labels = cmds.attributeQuery(attr, n=config, listEnum=True)[0].split(':')
                if 'SN' in labels:
                    cmds.setAttr('{}.{}'.format(config, attr), labels.index('SN'))
    block_folders()
    import exec_sn_renamer_v001 as renamer
    import exec_load_ctrls_v001 as shapes
    for module in (renamer, shapes):
        module.mt.ask_name = lambda text='', **_: text
    name = 'SN_Renamer_Block'
    if not cmds.objExists(name):
        before = set(block_order())
        renamer.create_sn_renamer_block()
        name, = set(block_order()) - before
    cmds.setAttr(cmds.listConnections(name, type='network')[0] + '.RunBeforeLoadCtrls', 0)      # run in its place
    loaders = [b for b, config in configs.items() if cmds.attributeQuery('File', n=config, ex=True)]
    if not loaders:
        before = set(block_order())
        shapes.create_load_ctrls_block()
        loaders = list(set(block_order()) - before)
    for block in loaders:
        cmds.setAttr(cmds.listConnections(block, type='network')[0] + '.File', 'SN', type='string')
        parent = cmds.listRelatives(block, p=True)[0]
        if parent != 'Mutant_Build':
            block, = cmds.parent(block, 'Mutant_Build')
        cmds.reorder(block, back=True)


def build(skip=()):
    """Build every block. Returns [(block, traceback)] for the ones that failed."""
    from maya import cmds, mel
    import importlib
    from Mutant_Tools.USD.exporter import blocks
    from Mutant_Tools.Utils.Rigging import main_mutant
    # the logger writes to the artist's own Mutant_log.txt: keep it out of headless runs
    main_mutant.Mutant.Mutant_logger = lambda self, mode='create': None
    block_folders()
    known = blocks.catalog()
    failed, steps = [], {'RunBeforeBuild': [], '': [], 'RunBeforeLoadCtrls': [], 'RunAfterBuild': []}
    for block in block_order():
        config = cmds.listConnections(block, type='network')[0]
        when = [a for a in ('RunBeforeBuild', 'RunBeforeLoadCtrls', 'RunAfterBuild')
                if cmds.attributeQuery(a, n=config, ex=True) and cmds.getAttr('{}.{}'.format(config, a))]
        steps[when[0] if when else ''].append((block, config))
    for when, block, config in [(when, *step) for when, found in steps.items() for step in found]:
        if block in skip:
            continue
        get = lambda attr: blocks.read(config, attr)
        module = blocks.module_of(get('Import_Command'))
        version = blocks.resolve(module, known)
        command = get('Build_Command').replace(module + '.', version + '.', 1)
        command = command.replace('()', '(force=True)') if when else command
        before = set(cmds.ls('*'))
        print('[block]', block, command, flush=True)
        ns = {'cmds': cmds, 'mel': mel, 'reload': importlib.reload, 'importlib': importlib}
        try:
            exec(get('Import_Command').strip().replace(module, version, 1), ns)
            for code in ('', None, '') if when else (get('precode'), None, get('postcode')):
                cmds.select(block)
                if code is None:
                    eval(command, ns)
                elif code:
                    exec(code, ns)
        except Exception:
            failed.append((block, traceback.format_exc()))
            print(failed[-1][1], flush=True)
        if not cmds.attributeQuery('notes', n=block, ex=True):
            cmds.addAttr(block, ln='notes', sn='nts', dt='string')
        cmds.setAttr(block + '.notes', str(sorted(set(cmds.ls('*')) - before)), type='string')
    cmds.setAttr('Mutant_Build.v', 0)
    return failed


if __name__ == '__main__':
    template, out = sys.argv[1:3]
    app = start_maya()
    from maya import cmds
    cmds.file(template, i=True, type='mayaAscii')
    if '--character' in sys.argv:
        import fit_character
        fit_character.fit()
    if '--soft-ik' in sys.argv:
        add_soft_ik()
    if '--sn' in sys.argv:
        use_sn()
    failures = build() if '--guides' not in sys.argv else []
    if '--guides' not in sys.argv and cmds.objExists('Body_Geo') and cmds.objExists('Mouth_Jaw_Skl'):
        import fit_character
        fit_character.skin()
    cmds.file(rename=os.path.abspath(out).replace('\\', '/'))
    cmds.file(save=True, type='mayaAscii')
    print('FAILED', [f[0] for f in failures])
    leave(1 if failures else 0)
