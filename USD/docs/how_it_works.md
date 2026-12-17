# How it works

## Why not plain USD, or OpenExec

**USD** describes scenes. UsdSkel has joints, skin weights and animation, but no constraints, no IK and no controls. A
rig saved as UsdSkel arrives as a skeleton you can play, not as a rig you can animate.

**OpenExec** is the part of OpenUSD that computes values from a scene, and rigging is one of its goals. Today it is a
framework: each computation has to be written as a C++ plugin, the rigging pieces that ship with it stop at a simple FK
controller, and Blender and Unreal do not run it. It is the right place for this to end up, not something to ship on yet.

So the file uses USD for what it does well, storing and connecting data, and the solver comes with us. Maya needs neither:
nothing of this runs in there once the file is written.

## The file

```
/Biped                  SkelRoot
/Biped/Skeleton         UsdSkel skeleton of the bind joints, readable by any USD application
/Biped/Geometry/<mesh>  the character: meshes skinned to that skeleton, plain UsdSkel too, with their blend shapes
/Biped/Materials/<name> UsdPreviewSurface materials
/Biped/Controls/<name>  the curves of a control, and a channels: attribute for each animator channel
/Biped/Graph/<node>     the rig: one prim per Maya node, its values as inputs: and its wires as USD connections
```

There is no custom schema, so the file opens everywhere without a plugin. A channel shown on ten controls in Maya (the
arm settings are proxy attributes) is connected to the one plug that stores it, so it stays one value everywhere.

## The character

`exporter/export_mesh.py` reads the meshes where they are in the world, with the rig in its bind pose. Maya's linear skinning
is then the same sum every application does, and the transform of the mesh drops out. That only holds if the joints are
where the mesh was bound, so the exporter measures it: it moves the box around the points of each joint by what that joint
has moved since the bind, and stops above 0.05 cm.

Joints with other names that a mesh follows are added to the skeleton, and to the graph.

A mesh without a skin follows the first thing above it that moves. If that is a joint of the file, the mesh is skinned to it.
If not, a joint called `<that>_Rigid` is made in the file, with a clean rest pose where the mesh is, because neither
application wants a bone that rests scaled or mirrored. Every application then sees one more skinned mesh.

A blend shape is stored as a UsdSkel one, and its weight is one more value of the graph: a node with the name of the shape and
a `weight`, with the wire it had in Maya. An in-between is a shape of its own, with a curve that says how much of it there is
at each weight. The shapes are measured against the mesh at rest, so one that was on during the export is taken out first.

## From Maya nodes to a solver

1. `exporter/export_graph.py` walks upstream from the bind joints and the controls and writes down every node that matters:
   7,239 nodes of 43 types for the biped, 5,447 for the same one built the SN way, 13,237 of 50 types for the game rig with
   its face.
2. `mutant_usd/solver.py` resolves each joint and control back to the channels an animator can touch. Whatever no channel
   can change is computed once and removed. What is left is a flat list of 13,097 operations.
3. When a channel changes, only what depends on it runs.
4. `mutant_usd/program.py` turns that list into bytes, and `native/mrig.h` runs them. The Python library and the Unreal
   plugin compile the same header.

`export_graph.py` knows three kinds of plugs: the ones the solver reads, the ones that change nothing it has to give, and the
rest. A wire or a value in the last kind stops the export, so nothing is left out in silence.

Each application then needs little code: read the controls, run the solver, place the bones.

- **Blender:** each control hangs from a space bone that the solver places, and the bind joints are bones too. Bones cannot
  hold shear, so a sheared matrix is split over two bones, which makes it exact.
- **Unreal:** a Control Rig with one node, Mutant Solve, and one space (null) per control.

## The check of a rig

`exporter/check.py` poses the rig in Maya and in the file that was written, before that file goes where it was asked for.
The channels are dealt out over 16 poses, so each one moves at least once, next to many others. Most of the time goes in
Maya.

A joint or control passes when its place is within a ten thousandth of the size of the rig, and its axes within a
thousandth. Two things are not held against a rig:

- **Ties.** Two turns that end in the same place, like half a turn to the left or to the right, where rounding decides which one
  Maya shows. A pose that is off is tried twice more, with everything moved 3% and 6% less. What is right there was a tie, and
  it is listed.
- **The bend of a two bone IK.** Maya looks for it step by step and stops a few hundredths of a degree early. A rig can make a
  lot more of that: the twist of a straight leg hangs from it. So the IK is compared by itself, with a tenth of a degree, and
  what follows gets the bend Maya has.

The weights of the blend shapes are compared like the places, and where something moves with the time of the scene, each
pose is at another frame.

When a joint is off, the check connects the IK handles to their chains again and looks once more. In a rig that has just been
built, Maya can still know a chain as it was when its handle was made, and gives another pose than after opening the scene.

What is known about each block, in `exporter/tested.json`, comes from the same check, run over the templates of Mutant Tools by
`tests/templates.py`.

## How Maya behaves

What the solver had to reproduce, found by comparing with Maya node by node:

- `decomposeMatrix`, constraints and IK give the set of euler angles with the smaller sum. A constraint with a single
  target in the same rotate order keeps the turns of its target instead.
- The offset of an aim or orient constraint is added to the angles it would have without one, and the set closest to that
  sum is the result. It matters when a node reads one of the angles alone, as the brows do.
- Constraints take the mirroring of a space out of all three axes, not one.
- The scale of a constraint's target does not affect the rotation; the scale and mirroring of its parents is removed first.
- A two bone IK starts from the preferred angles. To bend less it moves the three rotate values in a straight line towards
  the straight pose. To bend more it looks for the length with conjugate gradients: the first step goes straight down, and
  when that line can fold no further it turns and goes on. A middle joint that rests almost straight gets its side from this.
  When that first line ends with one bone on the other, but for the tolerance of the solver (a hundred thousandth of the
  squared length), the values go in a straight line to the pose where they are.
- `closestPointOnSurface` looks around a closed surface as if it had no border: a point on the seam can go to either side of
  it.
- The single chain IK takes the stretched matrix of its space for a rotation as it is, with the formula that reads a
  quaternion out of a matrix. Only the scale of the handle itself is left out.
- The spline IK puts the end of each bone on the curve measured in a straight line, not along the curve. Between its two
  up vectors it goes around an even arc in the world, and the stretch of the space comes after that.
- The aim constraint first takes its aim to the target the shortest way, then turns around it to the up vector. When the up
  is almost along the aim, the second turn is skipped, or done around the wrong axis: that depends on the length of a cross
  product of vectors that are not normalized, where the scale of the parent counts. Rigs that use the target as the up object
  are in that case all the time.
- A half turn has no shortest way. Maya takes an axis that depends on which part of the vector is the largest.
- `scaleCompensate` of an aim constraint changes the aim but not the up vector. In an orient constraint it changes the
  space the rotation is read in.
- With the limits of a transform crossed, the highest wins.
- The rotate of a joint with IK is an old one until something asks for the place of the joint.
- Skin and blend shape nodes work on local points, whatever space their wire says.
- A wire deformer moves each point like the closest place of its base curve: what that place moves and how much the curve
  turns there, fading with the square of the distance.
- The eyelids, lips and brows of the face hang from curves and surfaces: `pointOnCurveInfo`, `follicle` and `uvPin` are read at
  the same places as in Maya, with the same axes.
- A mirrored matrix carries its mirroring on z, and the two shears on z change sign with it.
- Dual quaternion skinning ignores the scale of the joints unless Support Non-Rigid Transformations is on.
- A point without weights stays where it is.

## Adding a node type

1. List its inputs in `mutant_usd/spec.py`.
2. Write what it computes in `mutant_usd/nodes.py`.
3. Add the same operation to `native/mrig.h` and its name to the list in both `program.py` and `mrig.h`, in the same place.
4. Add a small setup with it to `tests/maya_custom.py`, which exports it and compares it with Maya, in Python and C++.
5. When it changes what the bytes of a compiled rig mean, raise the version in `program.py` and `mrig.h`.

## Moving to OpenExec later

`mrig.h` depends on nothing but the C++ standard library, so an OpenExec plugin can include it the way the Unreal plugin
does. Registering one computation that takes the channels and returns the joint matrices would be enough to start;
splitting it into one computation per node can come later, because the graph is already in the file as prims and
connections.

## Sources

- [OpenUSD 26.03](https://aousd.org/blog/openusd-v26-03/) and
  [26.08](https://aousd.org/blog/announcing-openusd-v26-08-key-features-and-improvements/) announcements
- [OpenExec first release, AOUSD forum](https://forum.aousd.org/t/openusd-v25-08-released/2619)
- [Defining computations in OpenExec](https://openusd.org/dev/api/md_pxr_exec_exec_usd_docs_tutorial2_defining_computations.html)
