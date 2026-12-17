"""The biped, read from USD and solved without Maya, against matrices recorded in Maya.

    python -m unittest discover tests        (any Python with pxr: usd-core, Blender's)
"""
import copy
import math
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests')]

import recorded                                                 # noqa: E402
from mutant_usd import poses, rig_stage                         # noqa: E402
from mutant_usd.host import MutantRig                           # noqa: E402
from mutant_usd.solver import Rig                               # noqa: E402


def example(name):
    return recorded.example(name + '.usd')


def size_of(matrix):
    """Uniform scale of a matrix: some poses blow the rig up with the global scale."""
    return max(1.0, max(sum(v * v for v in matrix[i:i + 3]) ** 0.5 for i in (0, 4, 8)))


class Checks(object):
    """What has to be true of every rig."""
    name = None

    @classmethod
    def setUpClass(cls):
        cls.data = rig_stage.load(example(cls.name))
        cls.rig = MutantRig(cls.data)
        cls.reference = recorded.load(cls.name)

    def pose(self, values):
        self.rig.reset()
        for plug, value in values:
            self.rig.solver.set(plug[0], plug[1], value)
        self.rig.evaluate()

    def errors(self, index):
        """[(distance in cm at human size, axis error, node)], worst first."""
        self.pose(self.reference['poses'][index][1])
        result = []
        for (node, attr), theirs in zip(self.reference['plugs'], self.reference['values'][index]):
            mine = self.rig.solver.get(node, attr)
            size = size_of(theirs)
            move = max(abs(a - b) for a, b in zip(mine[12:15], theirs[12:15])) / size
            turn = max(abs(a - b) for a, b in zip(mine[:12], theirs[:12])) / size
            result.append((move, turn, node))
        return sorted(result, reverse=True)

    def test_poses_match_maya(self):
        for index, (name, _) in enumerate(self.reference['poses']):
            with self.subTest(pose=name):
                errors = self.errors(index)
                worst, turn = errors[0], max(errors, key=lambda e: e[1])
                print('  {:10s} {:.5f} cm ({}), axes {:.5f} ({})'.format(name, worst[0], worst[2], turn[1], turn[2]))
                self.assertLess(worst[0], self.reference['limits'].get(name, 0.02))
                self.assertLess(turn[1], 0.02)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'again.usda')
            rig_stage.save(self.data, path)
            again = rig_stage.load(path)
        for key in self.data:
            self.assertEqual(self.data[key], again[key], key)

    def test_poses_reach_every_control(self):
        starts = tuple(start for _, part in poses.PARTS + poses.FACE for start in part)
        for control, info in self.rig.controls.items():
            self.assertTrue(info.get('guide') or control.startswith(starts), control)

    def test_incremental_is_the_same(self):
        pose = self.reference['poses'][-1][1]
        self.pose(pose)
        full = [self.rig.joint(j['name']) for j in self.rig.joints]
        self.rig.reset()
        self.rig.evaluate()
        for plug, value in pose:
            self.rig.solver.set(plug[0], plug[1], value)
            self.rig.evaluate()
        for joint, theirs in zip(self.rig.joints, full):
            for a, b in zip(self.rig.joint(joint['name']), theirs):
                self.assertAlmostEqual(a, b, 6)

    def check_settings(self, wanted):
        for control, settings in wanted:
            self.assertLessEqual(set(settings.split()), set(self.rig.channels[control]), control)


@unittest.skipUnless(recorded.THERE, 'the recorded rigs are not here')
class Studio(Checks, unittest.TestCase):
    """Built with the SN orients, bendys, Smart RFL, names and controller shapes."""
    name = 'biped_sn'

    def test_every_control_has_what_maya_shows(self):
        self.check_settings((
            ('L_Hand', 'Switch_IK_FK ArmsSoftIk Stretch_On AutoCurve UpperCurve MainTwist Follow'),
            ('R_Foot', 'Switch_IK_FK SoftIk Stretch_On BendyMain AutoCurve Vis Follow'),
            ('R_FootIKRFL', 'FootRoll BallTwist RollToes PivotBallFloor'),
            ('L_Arm_Bendy_3_Ctrl', 'AutoCurve UpperCurve LowerCurve ShoulderEase WristEase'),
            ('L_IndexBase', 'IndexCurl Spread Fist ThumbIkFk'),
            ('M_Chest', 'PivotSlide ikCtrls BellyFollow'),
            ('M_Head', 'Follow Stretch NeckEndVis'),
            ('M_Global', 'size dynamicPivots')))


@unittest.skipUnless(recorded.THERE, 'the recorded rigs are not here')
class Game(Checks, unittest.TestCase):
    """The game template: one skeleton that follows the rig, and a face."""
    name = 'game'

    def test_every_control_has_what_maya_shows(self):
        self.check_settings((
            ('L_Mouth_Main_Ctrl', 'Zip MovementMult MidFollow CornerAim DepthWrap Pinch AutoRotate Follow'),
            ('Mouth_Jaw_Ctrl', 'LipCollision PivotCtrl'),
            ('R_Eyelids_BlinkAttrs_Ctrl', 'blinkHeight uprBlinkMult lwrBlinkMult'),
            ('L_Brow_Ctrl', 'InnerRotate OuterRotate'),
            ('VisAttrs_Ctrl', 'browsMainCtrls eyeTweekCtrls lipsMidCtrls'),
            ('L_Wrist_Ik_Ctrl', 'Switch_IK_FK Stretch_On Follow')))

    def test_one_skeleton(self):
        names = [j['name'] for j in self.rig.joints]
        self.assertEqual([j['name'] for j in self.rig.joints if not j['parent']], ['Root_Skl'])
        self.assertTrue(all(name.endswith('_Skl') for name in names))

    def test_face_moves(self):
        """What an animator does first, and the joints it has to move (cm)."""
        for control, attr, value, joint, way in (
                ('L_EyelidsUprBlink_Ctrl', 'translateY', 1.75, 'L_Eyelids_Up__cv3_Skl', (None, -0.8, None)),
                ('Mouth_Jaw_Ctrl', 'rotateX', 0.3, 'Mid_Mouth_Dw_Lip_Skl', (0.0, -2.0, None)),
                ('L_Mouth_Main_Ctrl', 'translateY', 1.0, 'L_Mouth_Up_Lip_10_Skl', (0.0, 1.0, None)),
                ('R_Brow_Ctrl', 'translateY', 1.0, 'R_Brow_2_Skl', (0.0, 1.0, None))):
            self.rig.reset()
            self.rig.evaluate()
            rest = self.rig.joint(joint)[12:15]
            self.rig.set(control, attr, value)
            self.rig.evaluate()
            for a, b, wanted in zip(rest, self.rig.joint(joint)[12:15], way):
                if wanted is not None:
                    self.assertTrue(abs(b - a) < 0.05 if not wanted else (b - a) / wanted > 0.75, (control, b - a, wanted))


@unittest.skipUnless(recorded.THERE, 'the recorded rigs are not here')
class Biped(Checks, unittest.TestCase):
    """Built with the settings of the template."""
    name = 'biped'

    def test_meshes_round_trip(self):
        from pxr import Usd
        stage = Usd.Stage.Open(recorded.saved('character.usd'))
        meshes = rig_stage.meshes(stage)
        self.assertEqual([m['name'] for m in meshes], ['Belt', 'Body', 'Chin', 'Crown', 'Hat', 'Sleeve'])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'again.usd')
            rig_stage.save(dict(rig_stage.load(stage), meshes=meshes), path)
            for mesh, again in zip(meshes, rig_stage.meshes(Usd.Stage.Open(path))):
                for key in mesh:
                    self.assertEqual(mesh[key], again[key], mesh['name'] + ' ' + key)

    def test_scaled_to_nothing(self):
        """Animators hide things by scaling them to zero: every number has to stay a number."""
        slow = MutantRig(self.data, fast=False)
        for rig in (self.rig, slow):
            for arm_leg in (0.0, 1.0):
                rig.reset()
                for node, attr in rig.solver.live:
                    if attr == 'Switch_IK_FK':
                        rig.solver.set(node, attr, arm_leg)
                for control, channels in rig.channels.items():
                    for attr in ('scaleX', 'scaleY', 'scaleZ'):
                        if attr in channels:
                            rig.set(control, attr, 0.0)
                    if control in ('Global_Ctrl', 'L_Arm_GlobalScale_Ctrl', 'COG_Ctrl'):
                        rig.evaluate()
                rig.evaluate()
                for joint in rig.joints:
                    self.assertTrue(all(map(math.isfinite, rig.joint(joint['name']))), joint['name'])

    def test_refuses_what_it_would_get_wrong(self):
        name = next(n for n, d in self.data['graph'].items() if d['type'] == 'condition')
        data = copy.deepcopy(self.data)
        data['graph'][name]['wires']['operation'] = ['L_Shoulder_Jnt_Switch_Loc_Data', 'Switch_IK_FK']
        with self.assertRaisesRegex(NotImplementedError, name):
            MutantRig(data)

    def test_switch_hides_controls(self):
        self.rig.reset()
        self.rig.evaluate()
        for value, shown, hidden in ((1.0, 'L_Shoulder_Fk_Ctrl', 'L_Wrist_Ik_Ctrl'),
                                     (0.0, 'L_Wrist_Ik_Ctrl', 'L_Shoulder_Fk_Ctrl')):
            self.rig.solver.set('L_Shoulder_Jnt_Switch_Loc_Data', 'Switch_IK_FK', value)
            self.rig.evaluate()
            self.assertTrue(self.rig.shown(shown), shown)
            self.assertFalse(self.rig.shown(hidden), hidden)
        for value in (0.3, 0.7):                    # half way Maya rounds
            self.rig.solver.set('L_Shoulder_Jnt_Switch_Loc_Data', 'Switch_IK_FK', value)
            self.rig.evaluate()
            self.assertEqual(self.rig.shown('L_Wrist_Ik_Ctrl'), value < 0.5)
            self.assertEqual(self.rig.shown('L_Shoulder_Fk_Ctrl'), value > 0.5)

    def test_every_control_has_what_maya_shows(self):
        """Mutant keeps most settings on a shape that all the controls of a limb share."""
        self.check_settings((
            ('L_Hand_Index_01_Ctrl', 'IndexCurl Spread Fist ThumbIkFk CupCtrls'),
            ('L_Wrist_Ik_Ctrl', 'Switch_IK_FK ArmsSoftIk Stretch_On BendyCurve MainTwist Follow'),
            ('R_Ankle_Ik_Ctrl', 'Switch_IK_FK SoftIk Stretch_On BendyMain Vis Follow'),
            ('R_Ankle_Ik_RFL_Ctrl', 'FootRoll BallTwist RollToes'),
            ('Spine_Chest_FK_Ctrl', 'ikCtrls BellyFollow MidTwist SSMultiplier'),
            ('Head_Ctrl', 'Follow Stretch CurveAmount NeckEndVis'),
            ('Global_Ctrl', 'size dynamicPivots')))
        one, other = (self.rig.channels[c]['Fist'] for c in ('L_Hand_Index_01_Ctrl', 'L_Hand_Thumb_01_Ctrl'))
        self.assertEqual(one['plug'], other['plug'])                        # one value, shown twice
        self.assertEqual(one['section'], 'Poses')

    def test_lines_join_pole_vectors_and_joints(self):
        self.pose(self.reference['poses'][-1][1])
        for line, start, end in (
                ('L_Ankle_Ik_PoleVector_Ctrl_L_Knee_Ik_Jnt_Connected_Crv', 'L_Ankle_Ik_PoleVector_Ctrl', 'L_Knee_Ik_Jnt'),
                ('R_Wrist_Ik_PoleVector_Ctrl_R_Elbow_Ik_Jnt_Connected_Crv', 'R_Wrist_Ik_PoleVector_Ctrl', 'R_Elbow_Ik_Jnt')):
            self.assertTrue(self.rig.controls[line]['guide'])
            m = self.rig.control(line)
            rig = Rig(self.data['graph'], [(start, 'worldMatrix'), (end, 'worldMatrix')],
                      sorted(self.rig.solver.live))
            for plug, value in self.reference['poses'][-1][1]:
                rig.set(plug[0], plug[1], value)
            rig.evaluate()
            ends = [rig.get(n, 'worldMatrix')[12:15] for n in (start, end)]
            for mine, theirs in zip((m[12:15], [a + b for a, b in zip(m[12:15], m[0:3])]), ends):
                self.assertLess(max(abs(a - b) for a, b in zip(mine, theirs)), 1e-4, line)


if __name__ == '__main__':
    start = time.time()
    data = rig_stage.load(example('biped'))
    print('load {:.2f} s'.format(time.time() - start))
    start = time.time()
    MutantRig(data)
    print('compile {:.2f} s'.format(time.time() - start))
    unittest.main(argv=sys.argv[:1])
