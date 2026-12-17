"""Build the C++ runtime into mutant_usd/bin.   python native/build.py

Windows needs Visual Studio with C++; Linux and macOS a c++ compiler.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), 'mutant_usd', 'bin')
SOURCE = os.path.join(HERE, 'mrig.cpp')


def visual_studio():
    """vcvars64.bat of the newest Visual Studio."""
    where = os.path.join(os.environ['ProgramFiles(x86)'], 'Microsoft Visual Studio', 'Installer', 'vswhere.exe')
    root = subprocess.check_output([where, '-latest', '-products', '*', '-requires',
                                    'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                                    '-property', 'installationPath'], text=True).strip()
    if not root:
        raise SystemExit('Visual Studio with C++ was not found')
    return os.path.join(root, 'VC', 'Auxiliary', 'Build', 'vcvars64.bat')


def main():
    os.makedirs(OUT, exist_ok=True)
    if sys.platform != 'win32':
        name = 'libmrig.dylib' if sys.platform == 'darwin' else 'libmrig.so'
        subprocess.check_call(['c++', '-std=c++17', '-O2', '-shared', '-fPIC', '-fvisibility=hidden', SOURCE,
                               '-o', os.path.join(OUT, name)])
        return
    library = os.path.join(OUT, 'mrig.dll')
    if os.path.exists(library):         # an open Blender keeps it: it cannot be overwritten, but it can be moved
        os.replace(library, os.path.join(tempfile.mkdtemp(dir=tempfile.gettempdir()), 'mrig.dll'))
    with tempfile.TemporaryDirectory() as work:
        script = os.path.join(work, 'build.bat')
        with open(script, 'w') as handle:
            handle.write('@call "{}" >nul\n@cl /nologo /std:c++17 /O2 /W4 /EHsc /LD "{}" /Fe:"{}" /link /NOIMPLIB\n'.format(
                visual_studio(), SOURCE, library))
        subprocess.check_call(['cmd', '/c', script], cwd=work)


if __name__ == '__main__':
    main()
    print('built in', OUT)
