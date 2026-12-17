"""What Maya said: the poses the solver was written against, and more (random, other seeds) it never saw.

The rigs and the poses are 60 MB, so they are not in Mutant Tools but in the repository this tool started in. It is
looked for next to Mutant Tools; MUTANT_USD_DATA says where else it is."""
import gzip
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get('MUTANT_USD_DATA') or os.path.join(os.path.abspath(os.path.join(HERE, *['..'] * 3)), 'Mutant_USD')
THERE = os.path.isdir(os.path.join(DATA, 'examples'))
RIGS = ('biped', 'biped_sn', 'game')       # the same guides built the Default and the SN way, and the one with a face
# cm. A leg one part in a hundred thousand from straight: Maya's IK stops 0.0003 cm before its goal, and that little
# moves the knee this much. The solver gets to the goal.
ALMOST_STRAIGHT = {'biped_sn': {'31337_legs': 0.08, '2024_spine': 0.04}, 'game': {}}


def example(name):
    return os.path.join(DATA, 'examples', name)


def saved(name):
    """Something a test recorded, or is going to write"""
    return os.path.join(DATA, 'tests', name)


def character():
    """What Maya made of the meshes of character.usd (see maya_mesh.py):
    {'poses': like below, 'points': {mesh: [flat points per pose]}, 'step': {mesh: one point out of so many}}"""
    with gzip.open(saved('character_points.json.gz'), 'rt') as handle:
        return json.load(handle)


def load(rig='biped'):
    """{'plugs': [[node, attr]], 'poses': [[name, [[[node, attr], value]]]], 'values': [[matrix per plug] per pose],
    'limits': {pose: cm it may be off, where it is not the usual}}"""
    if rig != 'biped':
        with gzip.open(saved(rig + '_poses.json.gz'), 'rt') as handle:
            return dict(json.load(handle), limits=ALMOST_STRAIGHT[rig])
    with open(saved('biped_poses.json')) as handle:
        reference = dict(json.load(handle), limits={})
    with gzip.open(saved('biped_poses_more.json.gz'), 'rt') as handle:
        more = json.load(handle)
    if more['plugs'] != reference['plugs']:
        raise ValueError('the two pose files were recorded from different rigs')
    reference['poses'] += more['poses']
    reference['values'] += more['values']
    return reference
