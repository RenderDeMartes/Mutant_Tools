"""Names shared by the importer and the live link."""

# Every solved transform takes two hidden-bone steps, because one bone holds only location,
# rotation and scale while Maya matrices can also be sheared: SPACE_ moves, turns and scales,
# its child turns again (see live.split). The child is the bind joint itself, or TURN_ for the
# space a control moves in.
SPACE, TURN = 'SPACE_', 'TURN_'
ORDERS = ('XYZ', 'YZX', 'ZXY', 'XZY', 'YXZ', 'ZYX')     # Maya rotate order -> rotation mode
TRS = {a + x: (n, i) for a, n in (('translate', 'location'), ('rotate', 'rotation_euler'), ('scale', 'scale'))
       for i, x in enumerate('XYZ')}
