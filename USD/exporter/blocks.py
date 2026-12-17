"""The blocks a rig was built from, and which of them are known to work outside Maya.

tested.json, next to this file, says how every version of a block and every guide template did in tests/templates.py.
Nothing of this is written in the blocks themselves:

    Verified      the rigs it was tested in move like in Maya
    Unsupported   it makes something that only works in Maya
    In part       only templates: what could be built works, some blocks need a mesh that was not there
    (not there)   nobody has tested it

It is a hint for who picks the blocks. What decides is check.py, which compares the rig itself: the settings of a
block change what it builds, and so does custom code.
"""
import glob
import json
import os
import re

from maya import cmds

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT, TESTED = os.path.dirname(os.path.dirname(HERE)), os.path.join(HERE, 'tested.json')
VERIFIED, IN_PART, UNSUPPORTED, UNTESTED = 'Verified', 'In part', 'Unsupported', 'Not tested'


def tested():
    """{'blocks': {python module of a block version: verdict}, 'templates': {name: verdict}}"""
    if not os.path.isfile(TESTED):
        return {'blocks': {}, 'templates': {}}
    with open(TESTED, encoding='utf-8') as handle:
        return json.load(handle)


def catalog():
    """{python module of a block version: {'title', 'usd'}}"""
    found, known = {}, tested()['blocks']
    for path in sorted(glob.glob(os.path.join(ROOT, 'Blocks', '*', '*', '*.json'))):
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
        module = module_of(data.get('import', ''))
        title = re.sub(r'^\d+_|(_v\d+)?\.json$', '', os.path.basename(path))         # 004_Limb_v002.json: Limb
        found.setdefault(module, {'title': title, 'usd': known.get(module, UNTESTED)})
    return found


def module_of(command):
    """exec_spine_v002 out of 'import exec_spine_v002'"""
    match = re.search(r'\bimport\s+(\w+)', command or '')
    return match.group(1) if match else ''


def resolve(module, known):
    """The version the Auto Rigger builds for a block of a scene made before there were versions."""
    first = module + '_v001'
    return first if first in known and not re.search(r'_v\d+$', module) else module


def read(config, attr):
    if not cmds.attributeQuery(attr, n=config, ex=True):
        return ''
    return cmds.getAttr('{}.{}'.format(config, attr)) or ''


def in_scene():
    """[{'block', 'module', 'title', 'usd', 'code': [attributes with custom code]}] of the enabled blocks.

    A Code block is what its code does, so it has no verdict, and an empty one is left out."""
    if not cmds.objExists('Mutant_Build'):
        return []
    known, result = catalog(), []
    for top in cmds.listRelatives('Mutant_Build', c=True, f=True) or []:
        for block in [top] if top.endswith('_Block') else cmds.listRelatives(top, c=True, f=True) or []:
            if not block.endswith('_Block') or not cmds.getAttr(block + '.lodVisibility'):
                continue
            configs = cmds.listConnections(block, type='network')
            if not configs:
                continue
            module = resolve(module_of(read(configs[0], 'Import_Command')), known)
            info = known.get(module, {})
            code = [a for a in ('precode', 'Code', 'postcode') if str(read(configs[0], a)).strip()]
            only_code = module.startswith('exec_code')
            if only_code and not code:
                continue
            result.append({'block': block.rpartition('|')[2], 'module': module, 'title': info.get('title', module),
                           'usd': None if only_code else info.get('usd', UNTESTED), 'code': code})
    return result


def makers(custom=True):
    """{node: block that made it}. The Auto Rigger writes what each block built in its notes; blocks that rename
    nodes at the end of a build leave names behind that are not there any more.

    custom: with what the code of a user made too"""
    found, coded = {}, {b['block'] for b in in_scene() if b['code']}
    for block in cmds.ls('*_Block', type='transform'):
        if block in coded and not custom:
            continue
        for node in re.findall(r"'([^']+)'", read(block, 'notes')):
            found[node] = block
    return found


def named(nodes, made, most=3):
    """'a, b and 4 more (L_Hip_Block)' for a message"""
    groups = {}
    for node in nodes:
        groups.setdefault(made.get(node.rpartition('|')[2], ''), []).append(node)
    text = []
    for block, found in sorted(groups.items()):
        more = ' and {} more'.format(len(found) - most) if len(found) > most else ''
        text.append(', '.join(found[:most]) + more + (' ({})'.format(block) if block else ''))
    return '; '.join(text)
