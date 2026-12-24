# Finishing a rig that was started earlier

Notes from taking a half-built biped (body and guides from an older template, layers of clothes, props on a belt, small
creatures as props) to a finished game rig with scripts only. Tools named here are in this folder. Use with
[GUIDE_FITTING.md](GUIDE_FITTING.md) for placing guides and [CLOTH_PUSH.md](CLOTH_PUSH.md) for skirts and hair.

## 1. Order that works

1. Save a new version. Read the scene: blocks, meshes and their skins, what is hidden, what has a scale or locked normals.
2. Move the blocks to the versions of the current template (section 2). Build. Fix until it builds clean.
3. Controllers: shapes and sizes, main ones first. They come back after a rebuild, so do it once the blocks are settled.
4. Clothes, props, creatures: guides, then blocks, then build again.
5. Skin, from the inside out: body, layers of clothes, props, face.
6. Automations last. They read the finished rig.
7. Checks (section 7), rebuild, the same checks again. A rig that is only right before a rebuild is not finished.

Save a new version after every step that worked. A rebuild that stops half way leaves a scene that cannot be repaired:
open the last version again instead.

## 2. Old blocks to a newer template

```python
from Mutant_Tools.Dev.MayaMCP import block_upgrade as bu
bu.compare('HumanUnrealGameTemplate')                  # changes nothing: older versions, missing and extra blocks
bu.upgrade_blocks(template='HumanUnrealGameTemplate')  # keeps what the artist set
```

- "Update All Blocks" in the Auto Rigger refreshes settings but keeps each block on its version. This changes it.
- Read `new` in its answer: settings the older version did not have take a default, and that is where the rig can
  behave differently after the build.
- `missing` blocks do things too: add them (`block_build.create_block`), or know why not.
- Code blocks are copied into the scene when they are made. The text in the scene stays old after an upgrade: compare
  it with the template's.

## 3. How Mutant builds, for scripts

- Blocks build in the order of the outliner.
- A rebuild goes: blocks with `RunBeforeBuild`; save skeleton, control shapes and skins; delete the rig; every block;
  load skins; blocks with `RunBeforeLoadCtrls`; load control shapes and joint parents; blocks with `RunAfterBuild`.
- What a script adds to the finished rig belongs in a Code block, or the next rebuild loses it. Without a flag it runs
  at its place in the outliner, before skins and control shapes are back. If it reads or writes those, use `RunAfterBuild`.
- The code of a Code block runs inside a function: import inside your own functions too, not only at the top.
- No digit 1 in a guide name: the build drops every 1 when it duplicates guides (`Toe1_B` becomes `Toe_B`).
- Convert blocks make a game joint for every `*_Bnd` they find at that moment. A chain built after them gets none.
- `GameScale` stays the last block.
- Space switches: the attribute is `Follow`, the first choice is the default. Order the choices so the first one is
  where the thing rests.
- The colour of a control sits on its transform. Shapes swapped by hand keep it.

## 4. What gets a chain, what gets a ribbon

| Part | Setup |
|---|---|
| Skirt, coat tails, apron | FK chains straight down the cloth, one main control for the garment, `cloth_fit` on top |
| Belt, collar, rope around something | Controls around the ring, each with the piece near it, one main for all |
| Rope or strap that spans two places | Ribbon with an end on each place. A chain would let go of one end |
| Beard, hair, mustache | Short FK chains per tuft, bent along the shape when the shape is truly bent |
| Belly | One control that follows the chest and hips by share, not a chain |
| Prop | One main with a gimbal, space switches, then only what moves on it (a handle, a lid, liquid) |
| Small creature | Main, head, tail chain, fins, jaw, lip and eye controls (section 6) |

- A chain in one line with its mesh lets one rotation bend it all. Bend the guides only where the shape bends.
- Give each garment and group of props a visibility toggle. A rig with 600 controls is unusable without.
- A prop that is tied to something is parented to it. One that can be picked up gets switches: where it rests, world,
  global, mover, COG, hands.

## 5. Skin from the surface, not from joint distance

`skin_diffuse` computes weights as smooth fields over the mesh. On fat, layered or closed shapes the closest joint is the
wrong one: belly on the collar bone, upper lip on the jaw.

```python
from Mutant_Tools.Dev.MayaMCP import skin_diffuse as sd, skin_fit
s = sd.read_mesh('body_geo')
```

- **Seeds and spread.** Name the points that are surely arm and surely torso, `spread` fills in between along the
  surface. Good seeds leave the free band where the skin should stretch: the armpit, the groin.
- **Chains.** `chain_weights` cuts with planes half way between bones: arms, legs, straight cloth. Bent or curled parts:
  `field(start, end)` runs 0..1 along the part, and `joint_field_values` puts the joints on it.
- **Skirt.** `ring_weights` (which chain, by angle) times `chain_weights` (which link). Points of the inner and the
  outer layer at one place then get the same weights and cannot cross.
- **Layers.** Weight the shirt by a function of position, and give the same function to whatever lies on it: straps,
  apron, buttons. Same place, same weights: nothing pokes through. Copying weights by closest point is not the same,
  it jumps in folds.
- **Face.** `features`: lips, lids, brows and nose as small regions over a broad base of head and jaw.
  `read_mesh('head_geo', crease=8)` makes weights stop at folds. The upper lip never gets jaw, the corner of the mouth gets half.
- **Hard pieces** (buckle, blade, teeth): one joint per shell.
- Both sides at once: compute one, mirror the numbers by position. `skin_fit.side_bleed` finds what leaked across.
- Finish with `skin_fit.delete_ng_nodes()`.

Check a skin in poses, not at rest: `sd.report` for sums and influences per point, then bend everything.

## 6. Small creatures as props

- Build them where they lie. A creature on its side has its own up and front: put the guides in its own plane. World X
  mirroring does not fit it, so place left and right of its face by hand, or mirror in its plane.
- A simple face is enough: jaw, upper jaw, one control for each lip and each corner, eyes. Corners follow half of the
  jaw. Lips ride on the jaw or the head and only add a little.
- If the mouth is modelled open, find the rest value that closes it and tell the animator.
- Closed tails and fins that touch the body: weight by shell or with `field`, distance grabs the body.

### Shapes from a better head

When a second head with the same points has better looks (a generated face, a sculpt), `shape_steal` bakes the difference
into the rig as correctives. The controls stay, the joints keep doing the big move, the shape adds what they miss.

- One shape per control direction, full at the value where the joints match the look best (`closest_pose`).
- Two looks that share a region need a pair shape (`both`), or the same skin is pushed twice.
- Leave out what has something lying on it that only follows joints, a beard on a chin: `mask=1 - jaw_share(...)`.
- Locked normals hide the new folds: `free_normals`.
- Compare the posed rig with the other head by eye, then after a rebuild and through an FBX.

## 7. Checks after every rebuild

```python
from Mutant_Tools.Dev.MayaMCP import rig_sweep as rs
rs.check_travel('Global_Ctrl')                                    # and Mover_Ctrl
rs.check_travel('Global_Ctrl', {'Global_Ctrl.size': 2})           # and Mover_Ctrl.size
rs.check_controls('geo')
rs.spaces('Lantern_Ctrl', 'Follow', {'hips': {'COG_Ctrl.tx': 10}, 'hand': {'L_Hand_Ctrl.ty': 10}})
```

What rests in world space stays behind when the mover moves, on purpose.

| Finds | Means |
|---|---|
| Mesh or joint left behind after a move | It is outside the rig, or its constraint is gone |
| Mesh or joint at twice the distance | Double transform: parented and constrained, or skinned under a moving group |
| Scale ratio 2 with `size` 2 | Scaled twice (below) |
| Scale ratio .5 | Never scaled |
| Jump when a space changes | The offset was made in another pose |
| Dead control | No weights, or its limb is in the other of IK/FK |

Then poses: arms up, deep crouch, a stride, sit, twist, side bend, mouth wide open with every lip control at its end.
Look at pictures from two sides. Numbers do not see a collar that cuts a beard.

**Scale traps**

- A joint under a joint compensates its parent's scale (`segmentScaleCompensate`), but a `scaleConstraint` reads the
  target's scale without that. A chain on another chain, a fin on a tail, then grows twice. A Code block of the rig can
  correct it: a `decomposeMatrix` on the joint's world matrix into the constraint's `targetScale`, and an identity
  `targetParentMatrix`.
- Stretch is measured by length. If only the global size is taken out of it, scaling the mover looks like a stretch and
  the volume goes. Take the scale of the mover's world matrix out of it instead.
- A delta mush, a wrap or a push made of distances needs the rig's scale as an input too.

**For the animator, in the notes of the rig**: where the cloth attributes are, what full blink is (upper and lower lid
controls), what each space is called, what is known not to work.
