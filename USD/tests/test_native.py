"""The C++ runtime gives the same numbers as the Python solver, at every slot of the rigs."""
import os
import random
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests')]

import recorded                                                 # noqa: E402
from mutant_usd import native, program                          # noqa: E402
from mutant_usd.host import MutantRig                           # noqa: E402


@unittest.skipIf(native.library() is None, 'native/build.py has not been run')
@unittest.skipUnless(recorded.THERE, 'the recorded rigs are not here')
class Native(unittest.TestCase):
    example, body, hand = 'biped.usd', 'COG_Ctrl', 'L_Wrist_Ik_Ctrl'

    @classmethod
    def setUpClass(cls):
        cls.python = MutantRig.open(recorded.example(cls.example), fast=False)
        cls.native = MutantRig(dict(name=cls.python.name, controls=cls.python.controls, channels=cls.python.channels,
                                    joints=cls.python.joints, graph=cls.python.graph))

    def set_random(self, rng, how_many):
        for (node, attr) in rng.sample(sorted(self.python.solver.live), how_many):
            value = self.python.graph[node]['values'][attr]
            if attr.startswith('rotate') and attr != 'rotateOrder':
                value += rng.uniform(-1.5, 1.5)
            elif attr.startswith('translate'):
                value += rng.uniform(-20.0, 20.0)
            elif attr.startswith('scale'):
                value = rng.uniform(0.6, 1.5)
            elif attr == 'RotateOrder':
                value = float(rng.randrange(6))
            else:
                info = next(i for c in self.python.channels.values() for i in c.values()
                            if tuple(i['plug']) == (node, attr))
                low, high = info.get('min', value - 1.0), info.get('max', value + 1.0)
                smooth = info['kind'] in ('float', 'angle')
                value = rng.uniform(low, high) if smooth else float(rng.randint(int(low), int(high)))
            self.python.solver.set(node, attr, value)
            self.native.solver.set(node, attr, value)

    def test_same_numbers(self):
        rng, worst = random.Random(11), (0.0, '')
        for step in range(60):
            if step % 10 == 0:
                self.python.reset()
                self.native.reset()
            self.set_random(rng, 40)
            self.python.evaluate()
            self.native.evaluate()
            for plug, slot in self.python.solver.outputs.items():
                a, b = [program.flat(r.solver.values[r.solver.plugs[plug]]) for r in (self.python, self.native)]
                size = max(1.0, max(map(abs, a)))
                worst = max(worst, (max(abs(p - q) for p, q in zip(a, b)) / size, '.'.join(plug)))
        print('  worst difference {:.1e} ({})'.format(*worst))
        self.assertLess(worst[0], 1e-5)

    def test_speed(self):
        for name, rig in (('python', self.python), ('c++', self.native)):
            for control in (self.body, self.hand):
                start, times = time.perf_counter(), 20
                for i in range(times):
                    rig.set(control, 'translateX', 1.0 + i * 0.1)
                    rig.evaluate()
                print('  {:6s} {:16s} {:.2f} ms'.format(name, control, (time.perf_counter() - start) / times * 1000.0))

    def test_damaged_data_is_refused(self):
        data = program.compile_rig(self.python.solver)
        lib = native.library()
        for bad in (b'', b'MRIG', data[:200], data[:-3], b'XXXX' + data[4:]):
            self.assertIsNone(lib.mrig_open(bad, len(bad)))


class Studio(Native):
    example, body, hand = 'biped_sn.usd', 'M_Body', 'L_Hand'


class Game(Native):
    example, body, hand = 'game.usd', 'COG_Ctrl', 'Mouth_Jaw_Ctrl'


if __name__ == '__main__':
    unittest.main()
