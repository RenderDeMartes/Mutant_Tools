"""Run the rig in the C++ library when it has been built (native/build.py), else in Python.

`accelerate(rig)` gives a compiled solver.Rig a fast evaluate(); everything else
about the rig stays the same, so hosts never need to know which one runs.
"""
import ctypes
import os
import sys

from . import program

_HERE = os.path.dirname(os.path.abspath(__file__))
NAME = {'win32': 'mrig.dll', 'darwin': 'libmrig.dylib'}.get(sys.platform, 'libmrig.so')
_library = None


def library():
    """The loaded library, or None when there is none for this machine."""
    global _library
    if _library is None:
        path = os.path.join(_HERE, 'bin', NAME)
        if not os.path.isfile(path):
            return None
        _library = ctypes.CDLL(path)
        _library.mrig_open.restype = ctypes.c_void_p
        _library.mrig_open.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        _library.mrig_close.argtypes = [ctypes.c_void_p]
        _library.mrig_run.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double)]
    return _library


class Native(object):
    """evaluate() of one rig, in C++."""

    def __init__(self, rig, lib):
        self.rig, self.lib, self.handle = rig, lib, None
        data = program.compile_rig(rig)
        self.handle = lib.mrig_open(data, len(data))
        if not self.handle:
            raise ValueError('the library does not understand this rig: rebuild it with native/build.py')
        self.inputs = list(rig.live.values())
        self.outputs, size = [], 0              # (slot, first, size): size 0 for a plain number
        for plug in rig.outputs:
            slot = rig.plugs[plug]
            count = 0 if isinstance(rig.values[slot], (int, float)) else len(program.flat(rig.values[slot]))
            self.outputs.append((slot, size, count))
            size += count or 1
        self._in = (ctypes.c_double * len(self.inputs))()
        self._out = (ctypes.c_double * size)()

    def __del__(self):
        if self.handle:
            self.lib.mrig_close(self.handle)

    def evaluate(self):
        values = self.rig.values
        self._in[:] = [values[slot] for slot in self.inputs]
        ran = self.lib.mrig_run(self.handle, self._in, self._out)
        result = self._out[:]
        for slot, first, count in self.outputs:
            values[slot] = tuple(result[first:first + count]) if count else result[first]
        self.rig.changed = set()
        return ran


def accelerate(rig):
    """Returns True if the rig now runs in C++."""
    lib = library()
    if lib is None:
        return False
    rig.evaluate = Native(rig, lib).evaluate
    return True
