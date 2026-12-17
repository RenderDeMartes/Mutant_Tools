# USD export

Writes a rig built with Mutant Tools as one USD file that can be animated, with the same controls, in Blender and in
Unreal. The rig keeps working there: IK/FK and space switches, soft IK, stretch, bendys, foot rolls, curls, faces.

Maya stays as it is. The exporter is Python, and the rigs use nothing but the nodes that come with Maya. Blender gets an
add-on and Unreal a plugin. All of it has been tested with Maya 2026 and 2027, Blender 5.2 and Unreal 5.8 on Windows.

USD stores the rig, but no application runs rig logic from a USD file today. What makes this work is a small solver that
reads the graph from the file: one Python package and one C++ header, the same in every application.
[docs/how_it_works.md](docs/how_it_works.md) has the reasons and the format.

## Which blocks work

This tool changes nothing of Mutant Tools: the blocks, their files and the menus are the same with and without it. What is
known about each version of a block and about each template is in `exporter/tested.json`, and the window shows it:

| Color | In the file | What it means |
|---|---|---|
| Green | `Verified` | Templates with this block were built, exported and posed, and moved like in Maya |
| Red | `Unsupported` | It makes something that only works in Maya. A rig with it cannot be exported |
| Yellow | not there | Nobody has tested it. It may work: the check of the rig says |

How the guide templates of this version did:

| Templates | Result |
|---|---|
| `Human_Body_Template`, `HumanGameTemplate` (both also the SN way), `MinotaurTemplate`, `ToonBodyTemplate`, `QuadTemplate`, `BirdTemplate`, `SeagullTemplate`, `ChamaleonTemplate`, `TortoiseTemplate`, `PropTemplate`, `HeroPropTemplate` | Work |
| `Biped180`, `Biped180Game`, `CarTemplate`, `Human_SimpleBody_Template`, `humanBodySimpleTemplate`, `MonkeyTemplate`, `PigTemplate`, `SlothTemplate`, `LowGameFaceTemplate`, `HumanFaceGameReadyTemplate`, `HumanUnrealGameTemplate`, `Human_Face_Template`, `ToonFaceTemplate`, `humanFaceSimpleTemplate` | Work as far as they could be tested. The other blocks did not build in the test: most need the mesh of their character, like eyelids and lips |
| `HairTemplate` | Does not work: its sine deformers exist only in Maya |
| `StellarBiped180` | Not tested: its blocks are not in the repository |

This is a hint for choosing blocks, not what decides. The settings of a block change what it builds, and so does custom code,
so **every rig is checked before it is written**: it is posed 16 times in Maya and in its USD version, with every channel of
every control moving in at least one of them, and all its joints and controls have to end up in the same place. That means
within 0.02 cm in a person.

So custom setups do work when they match: precode, postcode, a Code block, or what was added by hand after the build. When
they do not, nothing is written, and the message names the controls that are off and the block that made them.

## Export

It has no menu for now. In Maya, run this in the Script Editor (Python), or keep it as a shelf button:

```python
from Mutant_Tools.USD import load_usd_export
load_usd_export.show()
```

The window has three buttons.

1. **Blocks** says which blocks of the scene work outside Maya. Guides are enough for this, so it can be asked before
   building. In an empty scene it says it of the templates.
2. **Check the rig** compares the built rig with its USD version and writes nothing.
3. **Export USD** does the same and then writes the file.

The rig has to be in its bind pose, with every control at zero, and not referenced. A biped takes about half a minute, and
one with a face a minute. Esc stops it.

The character goes with it:

- **Meshes:** every visible mesh that is skinned to the rig, or that hangs from something that moves, by parent or by
  constraint, like a prop or an eye. With weights, UVs and normals.
- **Blend shapes** that work before the skin, with their in-betweens and whatever drives them: a channel, driven keys, a
  corrective that reads the pose, a combination shape.
- **Materials**, whole or per face: color, opacity, metalness, roughness and the texture of the color, from Lambert, Blinn,
  Phong, Standard Surface, OpenPBR and USD Preview Surface. Textures are not copied: their paths are relative when they
  are in the folder of the file or below.

The same in Python:

```python
from Mutant_Tools.USD.exporter import export_usd
export_usd.export('C:/path/hero.usd', 'Hero')
export_usd.export('C:/path/hero.usd', 'Hero', meshes=['Body', 'Jacket'])     # only these; [] for none
export_usd.export(None, 'Hero')                                              # only check
```

Or without opening Maya, from the folder that holds `Mutant_Tools`:

```
mayapy -m Mutant_Tools.USD.exporter.export_usd hero_rig.ma hero.usd --name Hero
```

The exporter stops, and says why, when the result would be wrong:

- a block known as unsupported, a node type the solver does not know, an expression, an animated channel
- a rig that does not pass the check
- a mesh that is not in the pose it was bound in, or was moved after binding
- a mesh inside a group that also moves with the rig
- a mesh with two skinClusters, or with holes in its faces

It warns, and carries on, about what stays behind: joints whose names do not end in `_Bnd` or `_Skl`, controls that do not
end in `_Ctrl`, skinned meshes whose joints are not in the file, other deformers on a mesh (delta mush, a lattice: their
shape stays as it is at that moment), blend shapes it cannot drive or that work after the skin, weight blended skinning, and
weights that do not add up to 1.

To change something later, change it in Maya, build and export again, and import it again in Blender or Unreal.

## Open it

The two installers come out of `package.py`, in `dist`. They are not in the repository.

### Blender

1. Install `dist/mutant_usd_blender-<version>.zip` from Preferences > Add-ons > Install from Disk. Blender 5.2.
2. In the 3D view open the sidebar (N), tab Mutant, and press Import Mutant Rig. It is also in File > Import.
3. Move the controls in pose mode. The switches are in that same tab, and the channels of the selected control under
   Channels, in the sections they have in Maya.

The controls keep the colors they have in Maya. An add-on that draws the bones itself can hide them; importing turns
Blender's own bones on, and if they go off again the Mutant tab shows a Control Colors box to bring them back.

Blend shapes arrive as shape keys that the rig moves, and what moves by itself, like a breath, follows the frame of the
scene. Undo, keyframes, rendering, copies of the character and linking it into a shot (library override) all work. The rig
is stored in the .blend, so the USD file is not needed afterwards. Restart Blender before installing a newer
version: Windows does not let go of the solver library while Blender is open.

### Unreal

1. Unzip `dist/MutantUSD-<version>.zip` into `<your project>/Plugins`. The zip has the plugin compiled on Windows for the
   Unreal that `package.py` was given; another version has to compile it, which needs Visual Studio.
2. Tools > Import Mutant Rig, or in Python:
   `import mutant_usd_unreal; mutant_usd_unreal.import_rig('C:/path/hero.usd', '/Game/Hero')`
3. Put the skeletal mesh in a Level Sequence and add `CR_Hero` as its Control Rig.

Importing again into the same folder updates the assets, and the sequences that use them keep their animation. A material of
your own in a slot of the mesh stays there; the slots have the names of the materials in Maya. After updating the plugin,
import the rigs again.

Blend shapes arrive as morph targets, with one curve each that the Control Rig moves. What moves by itself, like a breath,
follows the time of the shot.

### Without any application

```python
from mutant_usd.host import MutantRig        # needs pxr: pip install usd-core
rig = MutantRig.open('hero.usd')
rig.set('L_Wrist_Ik_Ctrl', 'translateX', 10.0)
rig.evaluate()
rig.joint('L_Hand_Palm_Bnd')                 # world matrix
```

## How close it is

Distances to what Maya gives, over 90 poses of the biped template, 50 of the same one built the SN way and 56 of
`HumanGameTemplate` with its face. Most are random poses.

|                        | Worst, biped | Worst, SN | Worst, game | Speed                                              |
|------------------------|--------------|-----------|-------------|----------------------------------------------------|
| Solver alone, no app   | 0.012 cm     | 0.014 cm  | 0.014 cm    | 2 ms when the COG moves, 5 ms with the face        |
| Blender 5.2            | 0.012 cm     | 0.014 cm  | 0.014 cm    | 20 ms a frame; with the face 50 to 130 ms a pose   |
| Unreal 5.8 Control Rig | 0.012 cm     | 0.014 cm  | 0.014 cm    | under 1 ms when nothing moves                      |

Two SN poses are left out of the table: they are off by 0.03 and 0.07 cm. Their leg is almost perfectly straight, where
Maya's IK stops a little before its goal and that moves the knee this much. The check of the rig knows about this: it
compares the IK by itself, with a tenth of a degree, and the rest of the rig with the bend Maya has.

## Known limits

- **Materials are a starting point.** Only what is listed under Export leaves Maya: no bump, no layers, no networks.
  When more than one image goes into the color, none is taken, and the color is the one Maya has at that moment.
- **Blend shapes after the skin** stay as they are at the moment of the export.
- **Some settings do nothing outside Maya:** `CtrlVis`, `CtrlPlayback`, `Geo` and `GeoVis` of the global control, and
  `Transparency`, act on the display of Maya and are only kept as channels.
- **Exact half turns.** Where two turns end in the same place, rounding decides which one Maya shows. When the check finds
  one it lists the controls, and exports.
- **Dual quaternion skinning:** Blender matches Maya while joints only turn; where they stretch it was up to 1.7 cm off.
  Unreal skins those meshes linearly, and says so. For a stretchy rig, turn on Support Non-Rigid Transformations in the
  skinCluster, or Maya itself loses the mesh.
- **A Channel Box that assumes metres shows translate values 100 times too big in Blender**, because the bones are in
  centimetres under an armature scaled to 0.01. The pose is right; typed values have to be multiplied by 100 as well.
- **Unreal uses the 8 biggest weights of a point** unless Unlimited Bone Influences is on in the project. The importer
  warns about it.
- **Unreal has no shear.** Scaling one control unevenly shears what hangs from it at an angle; skin around those joints
  was up to 2.6 cm off. With uniform scale there is no difference.
- **Unreal shows rotate X and Y with the opposite sign**, because its axes are left handed. The pose is the same.
- **Rotate order is a setting of the control in Unreal**, not a channel that can be keyed.
- **Channels with three or more named options are whole numbers in Unreal.** Blender shows the names.
- **The solver library and the plugin are only built for Windows.** Elsewhere Blender falls back to Python, about ten
  times slower; `python native/build.py` builds the library with any C++17 compiler, not tried yet.
- **Not tried by hand:** dragging controls in a live Unreal viewport. The tests set and key the controls, play the shot
  in a game world and bake it, but nobody has sat in front of it yet.

## Testing blocks and templates

```
mayapy USD/tests/templates.py run <folder>                 builds, exports and checks every template of Guide_Data
mayapy USD/tests/templates.py run <folder> Biped180        or only these
python USD/tests/templates.py show <folder>                the results again
python USD/tests/templates.py record <folder>              writes exporter/tested.json
mayapy USD/tests/diverge.py <folder> <template>            the first nodes that differ, when a template is off
```

`run` without names also builds the human body and the human game templates the SN way, with soft IK. It takes half an hour.

A block version is Verified when it was built in a template that moved like in Maya and was not to blame in any
other. It is Unsupported when the exporter refused what it makes, and it worked nowhere. The rest is not in the file, also the
blocks that need a character from a production that is not in the repository. Run this again after changing a block: the file says
how the block was on the day it was tested.

## Build and test the tool

```
python native/build.py                       the solver library, into mutant_usd/bin (needs Visual Studio)
python package.py "C:/Program Files/Epic Games/UE_5.8"      the two zips, into dist, with the plugin compiled
mayapy tests/maya_custom.py                  small custom setups: the ones that have to pass, and the ones it has to refuse
python -m unittest discover tests            solver against recorded poses, and C++ against Python (needs usd-core)
mayapy tests/maya_mesh.py <biped rig.ma>     skins a character in Maya, exports it and compares every point
blender -b --factory-startup --python-exit-code 1 --python tests/blender_biped.py
UnrealEditor-Cmd <project> -run=pythonscript -script=<USD>/tests/unreal_biped.py -unattended -nullrhi
UnrealEditor-Cmd <project> -ExecCmds="py <USD>/tests/unreal_sequencer.py" -RenderOffscreen -unattended
```

The recorded poses, the example rigs and the Unreal project are too big for this repository. The last five look for them in
the folder `MUTANT_USD_DATA` points to, or in a folder `Mutant_USD` next to `Mutant_Tools`.

Trust the last line of the Unreal logs: the editor can end with exit code 3 because of an Unreal check that fails while it
closes, which happens with Epic's own FK Control Rig too. The project finds the plugin here, with this folder in the
`AdditionalPluginDirectories` of its `.uproject`.

## Where things are

| Folder | What |
|---|---|
| `load_usd_export.py` | The window |
| `exporter/` | Reads the rig and the meshes in Maya, knows which blocks were tested, and checks the rig |
| `mutant_usd/` | Reads and writes the USD file, compiles the graph and solves it. No application needed |
| `native/` | `mrig.h`, the solver in C++, shared by the Python library and the Unreal plugin |
| `blender/` | The add-on |
| `unreal/` | The plugin |
| `tests/` | The tests, a way to build a template without the Auto Rigger, and what writes down how they did |
