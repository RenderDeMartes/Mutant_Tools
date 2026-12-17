"""Pack what other people need to install, into dist/:

    python package.py [folder of Unreal, like "C:/Program Files/Epic Games/UE_5.8"]

    mutant_usd_blender-<version>.zip    Blender: Edit > Preferences > Get Extensions > Install from Disk
    MutantUSD-<version>.zip             Unreal: unzip into <project>/Plugins

Run native/build.py first for the fast solver. With the folder of Unreal the plugin is compiled for that version, and
opens without Visual Studio. Whatever is missing is left out, and said.
"""
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(ROOT, 'unreal', 'MutantUSD')
SKIP = ('__pycache__', 'Intermediate')


def files(folder, skip):
    for where, folders, names in os.walk(folder):
        folders[:] = sorted(f for f in folders if f not in skip)
        for name in sorted(names):
            if not name.endswith(('.pyc', '.pdb', '.exp', '.lib')):
                path = os.path.join(where, name)
                yield path, os.path.relpath(path, folder).replace(os.sep, '/')


def pack(name, parts, skip=()):
    """parts: (folder or file, where it goes in the zip). skip: folders to leave out"""
    path = os.path.join(ROOT, 'dist', name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as out:
        for source, inside in parts:
            if os.path.isfile(source):
                out.write(source, inside)
                continue
            for found, relative in files(source, SKIP + skip):
                out.write(found, inside + '/' + relative)
    print('{}  {:.1f} MB'.format(path, os.path.getsize(path) / 1e6))
    return path


def compiled(source, unreal, folder):
    """The Binaries of the plugin in this zip, compiled for that Unreal in a folder of its own"""
    with zipfile.ZipFile(source) as plugin:
        plugin.extractall(folder)
    out = os.path.join(folder, 'out')
    subprocess.check_call([os.path.join(unreal, 'Engine', 'Build', 'BatchFiles', 'RunUAT.bat'), 'BuildPlugin',
                           '-Plugin=' + os.path.join(folder, 'MutantUSD', 'MutantUSD.uplugin'), '-Package=' + out,
                           '-TargetPlatforms=Win64', '-Rocket'])
    return os.path.join(out, 'Binaries')


def main():
    library = os.path.join(ROOT, 'mutant_usd')
    with open(os.path.join(library, '__init__.py')) as handle:
        version = re.search(r"__version__ = '(.+?)'", handle.read()).group(1)
    if not os.path.isdir(os.path.join(library, 'bin')):
        print('native/build.py has not run: the Blender add-on will solve in Python, about 10 times slower')
    pack('mutant_usd_blender-{}.zip'.format(version), [
        (os.path.join(ROOT, 'blender', 'mutant_usd_blender'), 'mutant_usd_blender'),
        (library, 'mutant_usd_blender/mutant_usd')])
    plugin = [(PLUGIN, 'MutantUSD'), (library, 'MutantUSD/Content/Python/mutant_usd'),
              (os.path.join(ROOT, 'native', 'mrig.h'), 'MutantUSD/Source/MutantUSD/Private/mrig.h')]
    name, skip = 'MutantUSD-{}.zip'.format(version), ('bin', 'Binaries')        # it has the solver compiled in
    path = pack(name, plugin, skip)
    if len(sys.argv) < 2:
        print('The Unreal plugin is not compiled: the project that gets it will have to do it')
        return
    with tempfile.TemporaryDirectory() as folder:
        pack(name, plugin + [(compiled(path, sys.argv[1], folder), 'MutantUSD/Binaries')], ('bin',))


if __name__ == '__main__':
    main()
