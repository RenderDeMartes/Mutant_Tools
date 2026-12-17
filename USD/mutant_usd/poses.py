"""Test poses: one part at a time, body and face, hands and feet out of reach, then everything at once."""
import random
from math import radians


def _sides(*names):
    return tuple(side + name for side in ('L_', 'R_') for name in names)


# how the controls of each part start: with the Mutant names, then with the SN ones
PARTS = (
    ('rest', ()),
    ('cog', ('COG_', 'Global_', 'Mover_', 'dyn_', 'M_Body', 'M_Global', 'M_Mover')),
    ('spine', ('Spine_', 'M_Spine', 'M_Chest', 'M_Hips')),
    ('neck_head', ('Neck_', 'Head_', 'Eyes_', 'M_Neck', 'M_Head') + _sides('Eyes')),
    ('arms_fk', _sides('Clavicle', 'Shoulder', 'Elbow', 'Wrist', 'Arm')),
    ('hands', _sides('Hand', 'Fingers', 'Thumb', 'Index', 'Middle', 'Pinky', 'Pinkie')),
    ('legs', _sides('Pelvis', 'Hip', 'Knee', 'Ankle', 'Foot', 'Leg')),
)
FACE = (
    ('push', _sides('Push')),
    ('brows', ('Mid_Brow', 'VisAttrs') + _sides('Brow')),
    ('eyelids', _sides('Eyelids', 'Orbicularis')),
    ('mouth', ('Mouth_', 'Mid_Mouth') + _sides('Mouth', 'Mid_')),
    ('tongue_teeth', ('Tongue', 'UpperTeeth', 'LowerTeeth')),
    ('nose_cheeks', ('Nose_',) + _sides('Nostril', 'Cheek')),
)
SMALL = tuple(p for _, names in FACE for p in names)        # these move one centimetre, not four
REACH = {'arm': ('_Wrist_Ik_Ctrl', '_Hand'), 'leg': ('_Ankle_Ik_Ctrl', '_Foot')}


def make(controls, seed=7, full=4):
    """[(name, {(node, attr): value})] from the channels of an exported rig."""
    rng = random.Random(seed)

    def amount(attr, info, far):
        if attr.startswith('translate'):
            return info['default'] + rng.uniform(-far, far)
        if attr.startswith(('scale', 'start_scale', 'end_scale')):     # the last two: between which a push joint moves
            return info['default'] * rng.uniform(0.85, 1.2)
        if info['kind'] == 'angle':
            return info['default'] + radians(rng.uniform(-25.0, 25.0))
        if info['kind'] == 'enum':
            return float(rng.randrange(len(info['labels'])))
        if info['kind'] == 'bool':
            return float(rng.randrange(2))
        if 'min' in info and 'max' in info:
            low, high = info['min'], info['max']
            part = 0.4 if high - low > 20.0 else 1.0    # curls go from -100 to 100
            return rng.uniform(low * part, high * part)
        return rng.uniform(max(info.get('min', -10.0), -10.0), min(info.get('max', 10.0), 10.0))

    def pose(wanted, density):
        values, seen = {}, set()                        # a setting shown on many controls gets one chance
        for control, channels in sorted(controls.items()):
            if not control.startswith(wanted):
                continue
            for attr, info in sorted(channels.items()):
                plug = tuple(info['plug'])
                if attr == 'visibility' or plug in seen:
                    continue
                seen.add(plug)
                if rng.random() <= density:
                    values[plug] = amount(attr, info, 1.0 if control.startswith(SMALL) else 4.0)
        return values

    def reach(far, soft):
        """Hands and feet pulled further than the limbs go: where soft IK and stretch work."""
        values = {}
        for side in 'LR':
            for limb, attr, amount in (
                    ('arm', 'translateX', far), ('leg', 'translateY', -far), ('arm', 'Switch_IK_FK', 0.0),
                    ('leg', 'Switch_IK_FK', 0.0), ('arm', 'ArmsSoftIk', soft), ('leg', 'SoftIk', soft)):
                for name in REACH[limb]:
                    info = controls.get(side + name, {}).get(attr)
                    if info:
                        values[tuple(info['plug'])] = amount
        return values
    result = [(name, pose(parts, 0.6) if parts else {}) for name, parts in PARTS + FACE]
    result = [(name, values) for name, values in result if values or name == 'rest']
    result += [('reach_{:g}_{:g}'.format(*how), reach(*how)) for how in ((2.0, 2.0), (6.0, 10.0), (30.0, 5.0))]
    everything = tuple(p for _, parts in PARTS + FACE for p in parts)
    return result + [('full_{}'.format(i), pose(everything, 0.35)) for i in range(full)]
