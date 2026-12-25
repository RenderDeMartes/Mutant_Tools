"""Bring the blocks of an old rig scene up to the versions a template uses.

Runs INSIDE Maya, no dialogs. The Auto Rigger's "Update All Blocks" keeps every
block on the version it already has (it only refreshes its settings). This one
moves them to the version a template was built with, keeping what the artist set,
and tells what the template has that the scene does not.

    from Mutant_Tools.Dev.MayaMCP import block_upgrade as bu
    bu.compare('HumanUnrealGameTemplate')                  # read only
    bu.upgrade_blocks(template='HumanUnrealGameTemplate')  # then build and check

Always save a new scene version first, and rebuild after: an upgrade only changes
the guides' settings, the rig in the scene is still the old one.
"""
import glob
import json
import os
import re

import maya.cmds as mc

_IMPORT = re.compile(r'import\s+(\w+?)(?:_v(\d+))?\s*$')
_SKIP = ('precode', 'postcode', 'Build_Command', 'Import_Command', 'MutantBackup', 'Help')


def _repo():
    """Folder of the Mutant_Tools package that Maya is using (not a work copy of it)."""
    import Mutant_Tools
    return os.path.dirname(os.path.abspath(Mutant_Tools.__file__)) if Mutant_Tools.__file__ else list(
        Mutant_Tools.__path__)[0]


def split_import(command):
    """'import exec_limb_v002 ' -> ('exec_limb', 2); no version -> ('exec_limb', 1), old scenes build with v001."""
    match = _IMPORT.search((command or '').strip())
    if not match:
        return None, None
    return match.group(1), int(match.group(2) or 1)


def available_versions():
    """{exec module: {version: block json}} for every block in the repo."""
    found = {}
    for path in glob.glob(os.path.join(_repo(), 'Blocks', '*', '*', '*.json')):
        try:
            with open(path) as handle:
                data = json.load(handle)
        except (ValueError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        base, version = split_import(data.get('import', ''))
        if base:
            data['_path'] = path
            found.setdefault(base, {})[version] = data
    return found


def template_path(template):
    """Path of a guide template from its name, or the path itself."""
    if os.path.isfile(template):
        return template
    path = os.path.join(_repo(), 'Utils', 'IO', 'Guide_Data', template if template.endswith('.ma') else template + '.ma')
    if not os.path.isfile(path):
        raise ValueError('no template called {}'.format(template))
    return path


def template_versions(template):
    """{exec module: version} a template scene uses, read from the file without opening it."""
    versions = {}
    with open(template_path(template), errors='ignore') as handle:
        for line in handle:
            if '".Import_Command"' not in line:
                continue
            match = re.search(r'"(import [^"]+)"', line)
            base, version = split_import(match.group(1)) if match else (None, None)
            if base:
                versions[base] = max(version, versions.get(base, 0))
    return versions


def scene_blocks(root='Mutant_Build'):
    """Blocks in build order: [(block, config, group)]."""
    out = []

    def walk(node, group):
        for child in mc.listRelatives(node, c=True, f=True) or []:
            kind = mc.nodeType(child)
            if kind == 'dagContainer':
                nets = [n for n in mc.listConnections(child) or [] if mc.nodeType(n) == 'network'
                        and mc.attributeQuery('Import_Command', n=n, exists=True)]
                if nets:
                    out.append((child.split('|')[-1], nets[0], group))
            elif kind == 'transform':
                walk(child, child.split('|')[-1])
    if not mc.objExists(root):
        raise ValueError('{} is not in the scene'.format(root))
    walk(root, root)
    return out


def _template_block_names(template):
    """Block names of a template, read from its createNode lines."""
    names = []
    with open(template_path(template), errors='ignore') as handle:
        for line in handle:
            match = re.match(r'createNode dagContainer -n "([^"]+)"', line)
            if match:
                names.append(match.group(1))
    return names


def compare(template):
    """What an upgrade to this template would change. Changes nothing.

    Returns {'version': [(block, old, new)], 'missing': blocks only in the template,
    'extra': blocks only in the scene}.
    """
    wanted = template_versions(template)
    rows, names = [], []
    for block, config, _group in scene_blocks():
        names.append(block)
        base, version = split_import(mc.getAttr(config + '.Import_Command'))
        if base in wanted and wanted[base] != version:
            rows.append((block, version, wanted[base]))
    in_template = _template_block_names(template)
    return {'version': rows, 'missing': [b for b in in_template if b not in names],
            'extra': [b for b in names if b not in in_template]}


def upgrade_blocks(template=None, blocks=None, versions=None, skip=()):
    """Move blocks to a newer version, keeping the values the artist set.

    template: use the versions of this template (other blocks take the version their launcher uses).
    versions: {exec module: version} on top of that. blocks: only these. skip: leave these alone.
    A setting the new version does not have goes to the block's MutantBackup, like the Auto Rigger does.
    Returns [{'block', 'from', 'to', 'kept', 'backed_up', 'new'}], 'new' being the settings that took
    the default of the new version: read them, that is where the behaviour of the rig can change.
    """
    from Mutant_Tools.UI.AutoRigger import config_update
    from Mutant_Tools.Utils.Rigging import main_mutant
    mt = main_mutant.Mutant()
    modules = available_versions()
    wanted = template_versions(template) if template else {}
    wanted.update(versions or {})
    icons = os.path.join(_repo(), 'Icons')
    unknown = set(blocks or ()) - {b for b, _config, _group in scene_blocks()}
    if unknown:
        raise ValueError('not in the scene: {}'.format(', '.join(sorted(unknown))))
    report = []
    mc.undoInfo(openChunk=True, chunkName='UpgradeBlocks')
    try:
        for block, config, _group in scene_blocks():
            if block in skip or (blocks and block not in blocks):
                continue
            base, version = split_import(mc.getAttr(config + '.Import_Command'))
            if base not in modules:
                report.append({'block': block, 'from': version, 'to': None, 'error': 'not in the repo'})
                continue
            target = wanted.get(base)
            if target is None:
                launchers = [v for v, d in modules[base].items()
                             if os.path.basename(os.path.dirname(d['_path'])) + '.json' == os.path.basename(d['_path'])]
                target = launchers[0] if launchers else max(modules[base])
            if target not in modules[base]:
                report.append({'block': block, 'from': version, 'to': None, 'error': 'no v{:03d}'.format(target)})
                continue
            result = config_update.update_config(mt, block, config, modules[base][target], icons_folder=icons)
            report.append({'block': block, 'from': version, 'to': target, 'kept': result['kept'] + result['restored'],
                           'backed_up': result['backed_up'],
                           'new': [a for a in result['defaults'] if a not in _SKIP]})
    finally:
        mc.undoInfo(closeChunk=True)
    return report
