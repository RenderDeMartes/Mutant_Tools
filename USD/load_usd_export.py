"""The USD export window: says which blocks of the rig work outside Maya, checks the rig and writes it.

    from Mutant_Tools.USD import load_usd_export
    load_usd_export.show()
"""
import os
import re
import traceback

from maya import cmds
from maya.api import OpenMaya

from .exporter import blocks, export_graph, export_usd

WINDOW = 'mutantUsdWindow'
NAME, FILE, MESHES, LOG = (WINDOW + part for part in ('Name', 'File', 'Meshes', 'Log'))
FOLDER = 'mutantUsdFolder'              # optionVar: where the last export went
WHICH = ('Every mesh of the rig', 'Selected meshes', 'None, only the rig')
COLORS = {'error': (0.4, 0.14, 0.13), 'warning': (0.42, 0.33, 0.1), 'done': (0.2, 0.42, 0.26), 'note': (0.3, 0.3, 0.3)}
LEFT_OUT = {
    'joints': 'Joints that are not in the file, because their names do not end in _Bnd or _Skl',
    'controls': 'Controls that are not in the file, because their names do not end in _Ctrl',
    'meshes': 'Meshes that are not in the file, because they neither follow joints that are in it nor hang from the rig'}


class Stopped(Exception):
    """The user pressed Esc."""


def show():
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    cmds.window(WINDOW, title='Mutant USD', widthHeight=(400, 460))
    main = cmds.formLayout()
    top = cmds.columnLayout(adjustableColumn=True, rowSpacing=6)
    fields = dict(columnWidth=(1, 50), adjustableColumn=2, columnAlign=(1, 'left'))
    cmds.textFieldGrp(NAME, label='Name', text='Hero', annotation='What the rig is called in Blender and Unreal', **fields)
    cmds.textFieldButtonGrp(FILE, label='File', buttonLabel='Browse', buttonCommand=browse,
                            annotation='The .usd to write', **fields)
    cmds.optionMenuGrp(MESHES, label='Meshes', **fields)
    for label in WHICH:
        cmds.menuItem(label=label)
    cmds.setParent(top)
    _button('Blocks', 'Which blocks of this scene are known to work outside Maya. Guides are enough for this', look)
    _button('Check the rig', 'Poses the rig here and in its USD version, and compares them. Writes nothing', check)
    _button('Export USD', 'Checks the rig and writes it. It has to be in its bind pose: every control at zero', export,
            height=34)

    cmds.setParent(main)
    log = cmds.scrollLayout(childResizable=True)
    cmds.columnLayout(LOG, adjustableColumn=True, rowSpacing=3)
    cmds.formLayout(main, edit=True, attachControl=[(log, 'top', 8, top)], attachForm=[
        (top, 'top', 10), (top, 'left', 10), (top, 'right', 10), (log, 'left', 10), (log, 'right', 10), (log, 'bottom', 10)])
    cmds.showWindow(WINDOW)
    _guarded(look)


def _button(label, tip, run, **more):
    cmds.button(label=label, annotation=tip, command=lambda _: _guarded(run), **more)


def _guarded(run):
    """Run what a button does; what goes wrong is shown in the window, not only in the Script Editor."""
    for line in cmds.columnLayout(LOG, query=True, childArray=True) or []:
        cmds.deleteUI(line)
    warnings = []
    listener = OpenMaya.MCommandMessage.addCommandOutputCallback(
        lambda text, kind, _: warnings.append(text.strip()) if kind == OpenMaya.MCommandMessage.kWarning else None)
    try:
        said = run()
    except Stopped:
        said = [('note', 'Stopped. Nothing was written')]
    except RuntimeError as error:                       # the exporter saying why it stopped
        said = [('error', str(error))]
    except Exception as error:
        traceback.print_exc()
        said = [('error', 'Not expected, the Script Editor has the details: {}'.format(error))]
    finally:
        OpenMaya.MMessage.removeCallback(listener)
    for kind, text in said:
        say(kind, text)
    for text in dict.fromkeys(warnings):
        say('warning', re.sub(r'^(# )?Warning: ', '', text))


def say(kind, text):
    cmds.text(label=text, align='left', wordWrap=True, backgroundColor=COLORS[kind], parent=LOG, width=350,
              height=8 + 16 * sum(1 + len(line) // 58 for line in text.split('\n')))


def listed(names, most=6):
    more = len(names) - most
    return ', '.join(names[:most]) + (' and {} more'.format(more) if more > 0 else '')


# what the buttons do: each returns [(kind, text)] to show -----------------------------------
def look():
    """How the blocks of the scene did in the tests, or without any how the templates did"""
    built = blocks.in_scene()
    if not built:
        said, known = [('note', 'No blocks in this scene. Export works with any rig of Mutant Tools, also without them')], {}
        for name, verdict in blocks.tested()['templates'].items():
            known.setdefault(verdict, []).append(name)
        for verdict, kind, text in ((blocks.VERIFIED, 'done', 'Templates that work outside Maya'),
                                    (blocks.IN_PART, 'warning', 'Templates that work as far as they could be tested, some of '
                                                                'their blocks need the mesh of a character'),
                                    (blocks.UNSUPPORTED, 'error', 'Templates that only work in Maya')):
            if verdict in known:
                said.append((kind, '{}:\n{}'.format(text, listed(sorted(known[verdict]), 40))))
        return said
    groups, said = {}, []
    for block in built:
        groups.setdefault(block['usd'], []).append(block['title'])
    for verdict, kind, text in ((blocks.UNSUPPORTED, 'error', 'Only work in Maya, a rig with them cannot be exported'),
                                (blocks.UNTESTED, 'warning', 'Not tested yet, the check of the rig will tell'),
                                (blocks.VERIFIED, 'done', 'Work outside Maya')):
        if verdict in groups:
            said.append((kind, '{}:\n{}'.format(text, listed(sorted(set(groups[verdict])), 40))))
    code = [block['block'] for block in built if block['code']]
    if code:
        said.append(('note', 'With custom code, the check of the rig will tell: ' + listed(code)))
    return said


def check():
    return _export(None)


def export():
    if not cmds.textFieldButtonGrp(FILE, query=True, text=True).strip():
        _ready()
        if not browse():
            return [('note', 'Nothing was exported')]
    path = cmds.textFieldButtonGrp(FILE, query=True, text=True).strip().replace('\\', '/')
    if not path.lower().endswith(('.usd', '.usda', '.usdc')):
        path += '.usd'
    if not os.path.isdir(os.path.dirname(path)):
        raise RuntimeError('There is no folder {}'.format(os.path.dirname(path) or path))
    said = _export(path)
    cmds.textFieldButtonGrp(FILE, edit=True, text=path)
    cmds.optionVar(stringValue=(FOLDER, os.path.dirname(path)))
    return said


def browse(*_):
    path = cmds.textFieldButtonGrp(FILE, query=True, text=True)
    folder = os.path.dirname(path) or cmds.optionVar(query=FOLDER) or cmds.workspace(query=True, rootDirectory=True)
    name = os.path.basename(path) or cmds.textFieldGrp(NAME, query=True, text=True) + '.usd'
    found = cmds.fileDialog2(fileMode=0, caption='Export USD', fileFilter='USD (*.usd *.usda *.usdc)',
                             startingDirectory='{}/{}'.format(folder.rstrip('/'), name))
    if found:
        cmds.textFieldButtonGrp(FILE, edit=True, text=found[0])
    return bool(found)


def _ready():
    """(name, meshes) as the window has them, or why this scene cannot be exported"""
    name = cmds.textFieldGrp(NAME, query=True, text=True).strip()
    if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
        raise RuntimeError('The name can only have letters, numbers and _, and cannot start with a number')
    if not (export_graph.bind_joints() and export_graph.all_controls()):
        raise RuntimeError('These are guides, not a rig yet: press Build in the Auto Rigger first' if cmds.objExists('Mutant_Build')
                           else 'There is no rig of Mutant Tools in this scene. A referenced one has to be imported first')
    which = cmds.optionMenuGrp(MESHES, query=True, select=True)
    if which == 3:
        return name, []
    if which == 1:
        return name, None
    meshes = cmds.ls(selection=True, dagObjects=True, noIntermediate=True, type='mesh', long=True)
    if not meshes:
        raise RuntimeError('No mesh is selected')
    return name, meshes


def _export(path):
    """Check the rig, and write it if there is a path"""
    name, meshes = _ready()

    def progress(part, what):
        if cmds.progressWindow(query=True, isCancelled=True):
            raise Stopped()
        cmds.progressWindow(edit=True, progress=int(100 * part), status=what)
    cmds.progressWindow(title='Mutant USD', progress=0, status='Reading the rig', isInterruptable=True)
    try:
        rig = export_usd.export(path, name, meshes=meshes, progress=progress)
    finally:
        cmds.progressWindow(endProgress=True)
    report, shown = rig['report'], sum(1 for info in rig['controls'].values() if not info.get('guide'))
    said = [('done', '{}\n{} controls, {} joints{}'.format(
        path or 'This rig moves outside Maya like it does here', shown, len(rig['joints']), ''.join(
            '\n{}: {} points{}'.format(mesh['name'], len(mesh['points']), ', {} blend shapes'.format(
                len(mesh['shapes'])) if mesh['shapes'] else '') for mesh in rig['meshes'])))]
    said += [('warning', '{}: {}'.format(LEFT_OUT[what], listed(nodes))) for what, nodes in sorted(report['left out'].items())]
    if meshes is None and not rig['meshes']:
        said.append(('warning', 'No mesh follows this rig, so it goes out without a character'))
    if report['ties']:
        said.append(('note', 'In an exact half turn these may go to the other side than in Maya: ' + listed(report['ties'])))
    untested = sorted(set(report['not tested'] + report['code']))
    if untested:
        said.append(('note', 'Nobody had tested these blocks or their custom code before, in this rig they match Maya: '
                     + listed(untested)))
    return said
