# Finishing a rig that was started earlier

Notes from taking a half-built biped (body and guides from an older template, layers of clothes, props on a belt, small
creatures as props) to a finished rig with scripts only. Tools named here are in this folder. Use with
[GUIDE_FITTING.md](GUIDE_FITTING.md) for placing guides and [CLOTH_PUSH.md](CLOTH_PUSH.md) for skirts and hair.
Ask first what the rig is for. A game rig has a limit of influences and no deformers after the skin; one for film can
have delta mush, shapes and as many influences as it takes.

## 1. Order that works

1. Save a new version. Read the scene: blocks, meshes and their skins, what is hidden, what has a scale or locked normals.
2. Move the blocks to the versions of the current template (section 2). Build. Fix until it builds clean.
3. Controllers: shapes and sizes, main ones first. They come back after a rebuild, so do it once the blocks are settled.
4. Clothes, props, creatures: guides, then blocks, then build again.
5. Skin, from the inside out: body, layers of clothes, props, face.
6. Automations last. They read the finished rig.
7. What the skin cannot do alone: delta mush, shapes for single bends (sections 5 and 6).
8. Checks (section 7), rebuild, the same checks again. A rig that is only right before a rebuild is not finished.
9. Controls that can be seen, textures and looks, no plugins (sections 8 to 10).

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
- The meshes stay through a rebuild, and with them their deformers. A delta mush survives it, on a fresh copy of the
  model it is gone: keep the data in files next to the rig and let a Code block put back what is missing.
- Weights typed into a script age as soon as somebody paints. Save them again after every skin change they came from.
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
- What is worn on a limb (a bracelet, a cuff) hangs on the joint that bends with the skin there, the bendy one, not on
  the straight bone. Else the skin comes through it as soon as somebody bends the limb.
- A thing on a hinge (a bucket under its handle, a lid) gets a control that only tips. Lock the other channels: moved
  off its hinge it is in two pieces. Liquid in it gets limits at the angle where it comes through the wall.
- A ribbon over something soft cuts through it between two controls, a strap on a chest sinks in when the spine bends.
  `ribbon_ride` gives the hidden ribbon the skin of the mesh under it, and the controls work on top of that.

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
- **Hard pieces** (buckle, blade, teeth): one joint per shell. Buttons and rivets on cloth: one set of weights per
  shell, the one of the cloth under it.
- **What lies on cloth** needs all the weights of that cloth, the small ones too. An upper arm with 3 % on the chest of
  a shirt has a long lever: arm up, and a flap without those 3 % is under the shirt. The controls of the flap follow the
  same mix, and one in its middle fades out before the corners that have their own.
- **Points a garment hides** (a neck in a collar) have to be well under it, not just under it. At nearly the same depth
  they come through in every pose, and no weights help: push them in, nobody sees it. The border of a piece on top has
  to stand a little above what it lies on. Keep the moved points in a file, a new copy of the model has the old ones.
- Both sides at once: compute one, mirror the numbers by position. `skin_fit.side_bleed` finds what leaked across.
- Finish with `skin_fit.delete_ng_nodes()`.

Check a skin in poses, not at rest: `sd.report` for sums and influences per point, then bend everything.

### Delta mush

When the weights are as good as they get. It takes out what the skin tears and pinches, not what is weighted wrong.

```python
from Mutant_Tools.Dev.MayaMCP import mush_maps as mm
mm.paint('shirt_geo', [{'Spine_Chest_FK_Ctrl.rx': 30}, {'L_Shoulder_Fk_Ctrl.rz': 60}, ...], mask)
mm.save('C:/rig/mush.json')                             # after painting by hand too
mm.build_file('C:/rig/mush.json', scale='Rig_Scale_DM.outputScale')     # in a Code block of the rig
```

- Painted, never at full strength: it melts folds, lids, fingers, everything that lies close on something else.
- `distanceWeight` at 1. With Maya's 0 the points slide along the mesh: the shape looks fine, the texture swims.
- Not on what has to stay on another mesh (straps, flaps), not on ropes with knots. Cloth: yes, and big smooth bodies.
- Look at the hem and at every place where two meshes touch, with and without it.

## 6. Small creatures as props

- Build them where they lie. A creature on its side has its own up and front: put the guides in its own plane. World X
  mirroring does not fit it, so place left and right of its face by hand, or mirror in its plane.
- A simple face is enough: jaw, upper jaw, one control for each lip and each corner, eyes. Corners follow half of the
  jaw. Lips ride on the jaw or the head and only add a little. A lip control moves the lip, not the gum and the teeth.
- Eyes: one control for the eye with its socket, and one inside it that turns only the ball. Both turn about the middle
  of the centre edge, not of the bounding box: `eye_pivot.find('head_geo', near='L_Eye_Guide')`.
- Where a lip lies close to the socket, the outer side of the lip follows the eye by a half or more. If only the
  socket moves, the strip between them folds and the ball comes through.
- A control follows its part: one axis along the fin or the tail, one across it. A fin whose control stands in world
  axes swings in a direction nobody expects.
- If the mouth is modelled open, find the rest value that closes it and tell the animator.
- Closed tails and fins that touch the body: weight by shell or with `field`, distance grabs the body.

### Shapes from a better head

When a second head with the same points has better looks (a generated face, a sculpt), `shape_steal` bakes the difference
into the rig as correctives. The controls stay, the joints keep doing the big move, the shape adds what they miss.

- One shape per control direction, full at the value where the joints match the look best (`closest_pose`).
- Two looks that share a region need a pair shape (`both`), or the same skin is pushed twice.
- Leave out what has something lying on it that only follows joints, a beard on a chin: `mask=1 - jaw_share(...)`.
- Locked normals hide the new folds: `free_normals`. They also cost speed, every frame turns them.
- Compare the posed rig with the other head by eye, then after a rebuild and through an FBX.

The same tool fixes a bend that weights and delta mush leave broken, a groin with the knee up: pose it, sculpt or relax
the mesh there, `solve`, and drive the shape with `aim`. That reads where the limb points, so IK and FK fire it alike.
Put examples through `cloth_push.fit_push` to get the direction and the keys.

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

### Look at every control

The checks above say whether a control works. Only a picture says whether it makes sense, and a rigger will open every
single one of them. `ctrl_sheet` draws each control in its worst pose, 54 to a page:

```
mayapy Dev/MayaMCP/ctrl_sheet.py grab C:/rig.ma C:/temp/now 6
python Dev/MayaMCP/ctrl_sheet.py pages C:/temp/now
python Dev/MayaMCP/ctrl_sheet.py compare C:/temp/before C:/temp/now
```

- What to look for: a pivot beside the joint, hinge or root it should turn on; an axis that points nowhere; a shape that
  does not say what it moves; something that moves along and should not, or stays behind; left and right that differ.
- Then the attributes. One that changes nothing in any pose is a bug or has to go.
- Put a pose next to the same view at rest. Half of what looks wrong was modelled like that.
- One control at a time is not how a shot looks. Random poses of the whole body, every main control somewhere in its
  range, find the layers that only meet when spine and arm work together. Sixteen poses were enough.
- Do it once more with the textures on. A painted border shows a slip that a grey mesh hides.
- After a fix, `compare` with the version before. A better groin can cost a worse hip.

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

### Cracks, folds and what comes through

```python
from Mutant_Tools.Dev.MayaMCP import skin_check as sc, eye_pivot
eye = eye_pivot.find('head_geo', near='L_Eye_Ctrl')
sc.check('head_geo', sc.ways('L_Eye_Ctrl'), inside=eye['points'])
```

- It looks from all sides, also into an open mouth: an eyeball pushed down can come out of the palate, and from the
  front everything seems fine.
- Run it on eyes, lids and lips after every change of weights, and put the pose on to look at what it reports.

## 8. Controls that can be seen

A control inside the mesh cannot be picked. Drawing it on top of everything is not the answer: with fifty of those
nobody can tell what is in front. Carry the shape outside and leave a line to its pivot.

```python
from Mutant_Tools.Dev.MayaMCP import ctrl_show as cs
cs.report()             # the ones that show less than a third of their curve from any side
cs.bring_out()          # grows them a little, lifts out what is still hidden
cs.flat()               # nothing is drawn on top any more
```

- Only count meshes that show. A body under its clothes hides nothing.
- `bring_out` takes the shortest way, and that is not always the best one. For tweakers of one row use `lift` by hand:
  all in one direction, in the order of their pivots, left and right alike.
- Pivots stay where they are. Control shapes come back after a rebuild.

## 9. Textures, a look to animate with and a look to render

`look_switch` makes two copies of every map, small and full size, and puts a switch on a control: the light look loads
in a moment, the render look adds shine and smoothing.

- Black meshes or green stripes in Viewport 2.0, and the same map fine in a render: it is bigger than 2048 and has no
  alpha channel. The viewport clamps to 2048 and scrambles it. Give it an alpha channel or make it smaller.
- Normal and roughness maps are numbers: Raw, not sRGB. Maya's file rules say sRGB for everything that ends in .png.
- Bumps that look like dents: the green channel of the normal map points the other way. `twist` tells from the map.
- A model that looks like facets or keeps its light while it bends has locked normals from its import: `free_normals`.
- Smoothing rounds a border that lies exactly on another mesh, dark notches show up. Crease that border.
- Missing maps: write paths as `project folder//rest`, then Maya finds them in the current project on any drive.
- Do not shrink maps with `MImage`: it multiplies the colours with the alpha and skips pixels. Qt does it right.

## 10. No plugins in the file

A rig that needs `matrixNodes`, `quatNodes` or a renderer asks for it on every machine that opens it.

```python
from Mutant_Tools.Dev.MayaMCP import vanilla_nodes as vn
vn.report()                     # which node of which plugin
vn.clean('Rig_Grp')             # swaps them for core nodes that give the same numbers, last step of the build
vn.unload()                     # in the mayapy that saves the file, never in an open session
```

- Blocks that use such nodes make them again in every build, so `clean` belongs in the last Code block.
- A renderer that is loaded writes its `requires` line into every file it saves, used or not.

## 11. Before the last save

- Tools that take pictures leave a camera behind, or switch `renderable` off on `persp`. Compare cameras and render
  settings with the version before.
- Time slider, evaluation, selection: as the artist had them. Rig at rest, looks and toggles at their default.
- Measure the speed in Parallel, that is what animators use. A rig with thousands of joints that does 4 fps in DG can
  do 40 there. Both have to give the same shapes: compare a few frames.
- Open the saved file in a new Maya window, not only in mayapy. Loading textures, the draw order of curves and warnings
  on open are only seen there.
