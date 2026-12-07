# Mutant Tools 2.1

Mutant Tools 2.1 runs in Maya 2027, steadies the quadruped legs, keeps the lip curve smooth, and
cleans up after rebuilds. Rigs from 2.0 build as they did.

## Maya 2027

- **Blocks work in Maya 2027.** Maya 2027 uses Python 3.13, and every block button stopped with
  `NameError: name 'exec_..._v001' is not defined`. Block buttons, drag and drop, and builds now
  work in 2027, and Maya 2024 to 2026 behave as before.

## Quadruped rigs

- **QuadLimb v002: StablePole** (on by default). The pole is taken from the hip to foot line, so a
  pole vector controller that follows the foot no longer flips the knee.
- **QuadSpine v002.** Segment Scale Compensate is off on the driven joints, and the hip and chest
  bend are measured against the block's parent.
- **QuadTemplate.** The pole vector guides sit on the side the knee bends to: behind the front
  legs, in front of the back legs.
- **Tongue.** The tongue controls follow the parent's scale and the rig's global scale. The rest
  pose is unchanged.
- **Single FK v001: SetBindJointParent.** Pick a parent for the block's bind joint.
- **PigTemplate.** The eyelid edge selections start empty, so you pick them on your own mesh.

## Face

- **Lips v003 / MouthGames v003: smoother lips.** Moving a corner no longer leaves a flat step at
  each mid control, and the corner falloff eases out with no crease at the middle of the lip.
- **New corner settings** on each side's Main control: **DepthWrap** (the corner goes back as it
  widens), **Pinch** (closes the lips next to the corner) and **AutoRotate** (the corner turns as
  it goes up or down, for a smile or frown arc).
- **Auto Skin Lips** works with every lip block: local Lips, MouthGames and GameMode. It uses only
  the block's lip joints, adds any that are missing, keeps the head and jaw weights, and tells you
  why when it can't skin.

## Rebuilds

- **No leftover nodes.** Delete and Rebuild removes utility nodes of the old rig that are left
  connected to nothing.
- **FootBox** reuses its materials on rebuild instead of adding new ones every time. A texture
  plugged into the colour is kept.

## Tools

- **Zombinator.** Without Wrap 3D installed, **Open Wrap 3D** wraps the mesh with TopoTransfer
  instead, and the rest of the steps work unchanged.

<details>
<summary><b>For TDs and block authors</b></summary>

- **MayaMCP** (`Dev/MayaMCP`): create blocks, change their settings and build the rig from a
  script, with no dialogs (`block_build.py`). Also tools that place joints from the mesh, fit
  controller shapes, and check poses and skin weights.

</details>

**Full changelog**: https://github.com/RenderDeMartes/Mutant_Tools/compare/v2.0...v2.1
