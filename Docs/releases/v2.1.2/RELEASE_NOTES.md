# Mutant Tools 2.1.2

Mutant Tools 2.1.2 fixes the hand: the thumb on poses, and rigs with a right hand only or one hand.
Rebuild a rig to get the fixes.

## Hand

- **Thumb on poses.** On hands with a rolled thumb guide, Fist, Point, Claw and Flat moved the thumb
  backwards, away from the fingers. The thumb now closes toward them. The guides stay as they are.
- **Right_Only hands.** The controllers no longer come out with a negative scale, so finger orients,
  Spread, poses and finger IK go the right way.

## Smart Hand

- Builds on rigs with only a left or only a right hand.
- With Custom_Biped_Orients, the Smart Hand control keeps following the wrist on a left-only rig.

**Full changelog**: https://github.com/RenderDeMartes/Mutant_Tools/compare/v2.1.1...v2.1.2
