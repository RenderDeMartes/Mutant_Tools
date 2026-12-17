"""Build the guide templates, export them, compare each with Maya, and write down how they and their blocks did.

    mayapy USD/tests/templates.py run <folder> [template ...]     all of them without names; about an hour in one process
    mayapy USD/tests/templates.py one <folder> <template>         a single one, in this process
    python USD/tests/templates.py record <folder>                 write exporter/tested.json from the results

Each template leaves <name>.json (what happened), <name>.ma (the rig) and <name>.usd in the folder.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))
GUIDES = os.path.join(TOOLS, 'Utils', 'IO', 'Guide_Data')
WITH_CHARACTER = ('HumanGameTemplate',)         # a face needs a mesh to be built on, and this is the one there is
SN = '_SN'                                      # these again with the SN settings, names and shapes, and soft IK
ALSO = ('Human_Body_Template' + SN, 'HumanGameTemplate' + SN)
AT_ONCE = 4


def one(folder, name):
    sys.path.insert(0, HERE)
    import headless_build
    headless_build.start_maya()
    from maya import cmds
    from Mutant_Tools.USD.exporter import blocks, check, export_graph, export_usd
    from Mutant_Tools.USD.mutant_usd import rig_stage
    from Mutant_Tools.Utils.Rigging import main_mutant
    main_mutant.Mutant.ask_name = lambda self, text='', **_: text                   # blocks that ask with a window
    for dialog in ('confirmDialog', 'promptDialog'):
        setattr(cmds, dialog, lambda *_, **__: 'Yes')
    out, start = os.path.join(folder, name).replace('\\', '/'), time.time()
    template = name[:-len(SN)] if name.endswith(SN) else name
    cmds.file(os.path.join(GUIDES, template + '.ma'), o=True, f=True)
    if template in WITH_CHARACTER:
        import fit_character
        fit_character.fit()
    if name.endswith(SN):
        headless_build.add_soft_ik()
        headless_build.use_sn()
    failed = headless_build.build()
    result = {'blocks': blocks.in_scene(), 'failed': dict(failed), 'seconds to build': round(time.time() - start)}
    cmds.file(rename=out + '.ma')
    cmds.file(save=True, type='mayaAscii')
    start = time.time()
    try:
        export_usd.load_pxr()
        made = blocks.makers()
        rig = export_usd.read(name)
        result.update({'nodes': len(rig['graph']), 'left out': export_graph.left_out(rig)})
        result['used'] = sorted({made.get(n.rpartition('|')[2], '') for n in rig['graph']} - {''})
        moving = {made.get(p.rpartition('|')[2], '') for p in cmds.ls(type='transform', l=True) if export_graph.follows(p, rig['graph'])}
        result['stayed'] = sorted(moving - set(result['used']) - {''})         # blocks that only made what nobody exports
        rig_stage.save(rig, out + '.usd')
        result['seconds to read'] = round(time.time() - start)
        start = time.time()
        off, ties = check.run(out + '.usd')
        result.update({'ties': ties, 'off': [[far, node, made.get(node.rpartition('|')[2], '')] for far, node in off]})
        result['seconds to check'] = round(time.time() - start)
    except Exception as error:
        result['refused'] = str(error)
        result['traceback'] = traceback.format_exc()
        result['refused by'] = sorted(set(re.findall(r'\((\w+_Block)\)', str(error))))
    with open(out + '.json', 'w') as handle:
        json.dump(result, handle, indent=1)
    print('DONE', name)
    headless_build.leave()


def run(folder, names):
    os.makedirs(folder, exist_ok=True)
    waiting = list(names or sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(GUIDES, '*.ma'))) + list(ALSO))
    running = []
    while waiting or running:
        running = [p for p in running if p.poll() is None]
        while waiting and len(running) < AT_ONCE:
            name = waiting.pop(0)
            with open(os.path.join(folder, name + '.log'), 'w') as log:
                running.append(subprocess.Popen([sys.executable, __file__, 'one', folder, name], stdout=log, stderr=log))
        time.sleep(1.0)
    show(folder)


def results(folder):
    for path in sorted(glob.glob(os.path.join(folder, '*.json'))):
        with open(path) as handle:
            yield os.path.basename(path)[:-5], json.load(handle)


def show(folder):
    for name, result in results(folder):
        if 'refused' in result:
            text = 'REFUSED  ' + result['refused']
        elif result['off']:
            text = 'OFF  up to {:.2g} cm: {}'.format(result['off'][0][0], ', '.join(
                '{} ({})'.format(n, b) for _, n, b in result['off'][:3]))
        else:
            text = 'like Maya'
        print('{:28} {}{}'.format(name, text, ', {} blocks did not build'.format(len(result['failed'])) if result['failed'] else ''))


def verdicts(folder):
    """{'blocks': {module: 'Verified' or 'Unsupported'}, 'templates': {name: the same}} out of the results. A version of a
    block is

    verified      if it built in a rig that moves like in Maya, and is not to blame in any other
    unsupported   if a rig was refused because of it, and it worked in none: a block that also works only has a setting
                  that does not, and the check of the rig is what looks at settings

    What custom code does wrong is not the fault of the block it is in, and a Code block has nothing else to judge. A
    template is verified in part when some of its blocks could not be built here, most of them because they need the
    mesh of a character that is not in the repository."""
    good, bad, refused, templates = set(), set(), set(), {}
    for name, result in results(folder):
        if result['off'] if 'refused' not in result else result['refused by']:
            templates[name] = 'Unsupported'
        elif 'refused' not in result:
            templates[name] = 'In part' if result['failed'] else 'Verified'
        modules = {b['block']: b['module'] for b in result['blocks'] if not b['module'].startswith('exec_code')}
        coded = {b['block'] for b in result['blocks'] if b['code']}
        refused.update(modules[b] for b in result.get('refused by', []) if b in modules and b not in coded)
        if 'refused' in result:
            continue
        bad.update(modules[b] for _, _, b in result['off'] if b in modules and b not in coded)
        if result['off'] or result['ties']:
            continue
        good.update(m for b, m in modules.items() if b not in result['failed'] and b not in result['stayed'])
    found = dict.fromkeys(good - bad, 'Verified')
    found.update(dict.fromkeys(refused - good, 'Unsupported'))
    return {'blocks': dict(sorted(found.items())), 'templates': {n: v for n, v in templates.items() if n not in ALSO}}


def record(folder):
    found = verdicts(folder)
    with open(os.path.join(TOOLS, 'USD', 'exporter', 'tested.json'), 'w', newline='\n') as handle:
        json.dump(found, handle, indent=1)
        handle.write('\n')
    for what, names in found.items():
        for verdict in ('Verified', 'In part', 'Unsupported'):
            those = [name for name, said in names.items() if said == verdict]
            if those:
                print('{} {} ({}): {}'.format(verdict, what, len(those), ', '.join(those)))


if __name__ == '__main__':
    what, where = sys.argv[1], os.path.abspath(sys.argv[2])
    if what == 'one':
        one(where, sys.argv[3])
    elif what == 'run':
        run(where, sys.argv[3:])
    elif what == 'show':
        show(where)
    elif what == 'record':
        record(where)
