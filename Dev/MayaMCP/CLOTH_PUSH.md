# Clothes that get out of the way

A skirt, apron, coat or prop on a belt that swings clear when a leg lifts, and hair or a beard that clears the chest
when the head turns. No simulation and no plugin: plain Maya nodes on a group above each control, so the animator keeps
a clean control, an amount per garment and one per control.

Two modules, next to the listener:

- `cloth_fit.py`: the whole job in three calls. Start here.
- `cloth_push.py`: the pieces (`Drape`, `fit_push`, `build`), for anything the three calls do not cover.

## 1. What the rig needs first

- FK chains down the cloth, three or four controls each. A skirt around the hips works well with eight or nine chains,
  an apron with three. A stiff prop needs one control at the point it hangs from.
- Every chain follows the hips (or whatever carries the garment), never the legs.
- The skin already good. The tool moves the skin you have: if a fold pinches when you turn a control by hand, it will
  pinch here too.
- One axis of each control swings it outward. The tool finds which one, and its sign.

## 2. Export, in Maya, rig at rest

```python
from Mutant_Tools.Dev.MayaMCP import cloth_fit

chains = [[name + '_%s_Ctrl' % k for k in 'ABCD'] for name in ('L_SkirtFr', 'L_SkirtSide', 'L_SkirtBk', 'SkirtBk', ...)]
cloth_fit.export('C:/temp/skirt.json', space='Spine_Root_Bnd', bodies=['body_geo'],
                 limbs={'L': ['thigh_l', 'calf_l', 'foot_l'], 'R': ['thigh_r', 'calf_r', 'foot_r']},
                 readers={'L': ['L_Hip_Jnt', 'L_Knee_Jnt', 'L_Ankle_Jnt'], 'R': ['R_Hip_Jnt', 'R_Knee_Jnt', 'R_Ankle_Jnt']},
                 layers=[dict(mesh='skirt_geo', chains=chains, main='Skirt_Ctrl'),
                         dict(mesh='apron_geo', chains=apron_chains, main='Apron_Ctrl'),
                         dict(mesh='lantern_geo', chains=[['Lantern_Ctrl']], only={'Follow': 0},
                              rides=dict(main='Apron_Ctrl', amount=.85), settings=dict(thick=.5))])
```

- **`limbs`** are joints of the skin of the bodies. **`readers`** are the rig joints the setup will read, when the skin
  is on a separate game skeleton.
- **`layers` go from the inside out**: each one is pushed by the legs and by every layer before it. List the chains of
  a garment in order around the body, so neighbours move alike. `closed=True` when the last chain is next to the first.
- **`main`** is the control that gets the attributes of the garment.
- **`only`**: a prop with space switches must not be pushed while it follows the hand.
- **`rides`**: something that hangs over a garment also swings out when the animator flares that garment.
- Something tied to a leg pushes too: `bodies=['body_geo', dict(mesh='pouch_geo', rides=['L', 'lower'])]`.

Hair and beards, where the cloth moves and the body stands still:

```python
cloth_fit.export('C:/temp/beard.json', name='BeardPush', space='Spine_Chest_Bnd', bodies=['shirt_geo'],
                 turn={'Head': dict(joint='jaw_skin', pivots=[['neck_01', .35], ['head', .65]], open=20)},
                 readers={'Head': 'Mouth_Jaw_Bnd'}, layers=[dict(mesh='hair_geo', name='beard', chains=beard_chains)])
```

`joint` is what carries the hair (the head, or the jaw for a beard), `pivots` how neck and head share a turn.

## 3. Solve, outside Maya

```
python Dev/MayaMCP/cloth_fit.py C:/temp/skirt.json
```

Any Python with numpy, and scipy for speed. It uses all cores: with 14, a skirt, an apron and four things on the belt
took 7 minutes, a beard 40 seconds. It writes `skirt_push.json` and prints what it reached, for example:

```
1056 poses, 166 s
round 0, 234 s: skirt_geo 2.0 deep, 0.6% over 1, apron_geo 1.5 deep, 1.0% over 1, lantern_geo 0.3 deep, 0.5% over 1
...
round 4, 442 s: skirt_geo 1.7 deep, 0.5% over 1, apron_geo 0.9 deep, 0.4% over 1, lantern_geo 0.5 deep, 1.0% over 1
skirt_geo: without push 4.5 deep and 1.6% of it over 1, with push 1.7 and 0.5%
apron_geo: without push 2.8 deep and 2.1% of it over 1, with push 0.9 and 0.4%
lantern_geo: without push 4.8 deep and 29.3% of it over 1, with push 0.5 and 1.0%
112 curves in C:/temp/skirt_push.json
```

- "deep": how far the deepest point of the garment is inside what is below it, compared with the rest pose, on average
  over all poses, the extreme ones too. "over 1": the share of its points that are more than 1 cm in (on a character of
  normal size, others are scaled). "Without push": only this garment stands still, those below it move.
- A leg that sticks out through a skirt has only a thin ring of cloth inside it, so the share is small even when it looks
  terrible. Read it against the number without push, and look at the poses.
- What is left of a skirt that worked sits in the hand's width under the belt, where a level thigh meets the belly.

## 4. Build, in Maya, rig at rest

```python
from Mutant_Tools.Dev.MayaMCP import cloth_push
cloth_push.build_file('C:/temp/skirt_push.json')      # cloth_push.remove('LegPush') takes it off again
```

To have it survive a rebuild, keep the json and a copy of `cloth_push.py` next to the scene, and call `build_file` from
a Code block below the blocks whose controls and joints it uses. It reads no skin, so it can run before skins are loaded.

| Attribute | On | Does |
|---|---|---|
| `LegPush` 0..1 | the main control | the whole garment |
| `AutoPush` 0..1 | every control | that control alone |
| `Flare` | the main control | opens the garment all around |
| `SwingFront`, `SwingSide` | the main control | the garment swings as one, like a bell |
| `Swirl` | the main control | twists around the body |

The push sits on `<control>_Push_Grp`. It reads two directions per leg, hip to knee and knee to ankle, seen from the
hips. So it works the same in IK, in FK and with stretchy limbs, and nothing reacts when the whole body turns.

## 5. How it works, and what was learned making it

1. **Drape.** For every pose of a grid (thigh forward, thigh out, knee bend, twist) it solves the angles of all chains
   together: every point outside the body, edges keep their length, the lower parts hang, neighbours stay alike.
2. **Curves.** Each control gets one rising curve per leg of one reading of the two directions. The bigger leg wins.
3. **Agree.** One curve cannot please every pose, so the poses are solved again close to what the curves say, and the
   curves made again. Four rounds. This is what makes a smooth curve that also clears.

- **Small steps between poses (5 degrees).** The solver starts from the pose before. When the leg moves further than its
  own radius in one step, the cloth ends up on its wrong side and stays there. If a thin limb goes through, lower `STEP`.
- **A solver step that clears everything has nothing left to hold the cloth**, so the next one drops it back in. The
  solver only takes a step that makes the whole pose better. Without that, soft settings flickered between in and out.
- **Angles are totals down the chain** (how far each piece leans out), not the turn of each control. Neighbouring
  pieces then have simple curves, and the turn of a control is its lean minus the lean of the one above.
- **Only the outside of a garment pushes the next one.** Cloth with thickness has an inner layer facing the body. If it
  pushes too, a thin prop ends up between the two.
- **Rest is not perfect either.** A garment usually touches the body at rest. Everything is measured against that, so
  the rest pose stays exactly as modelled.
- **Do not chase the last centimetre with more push.** The ends of the grid (straight leg up, 60 degrees out) cost
  the everyday poses. `natural()` says how much each pose counts.

`settings` of a layer, all from `Drape.solve`:

| Setting | Legs | Head | |
|---|---|---|---|
| `thick` | 1 | .8 | gap to keep, in cm on a normal character (bigger and smaller ones are scaled) |
| `most` | 88 | 70 | furthest a piece leans out |
| `stretch` | 2.5 | .4 | how much the garment resists growing. High for cloth, low for hair in separate tufts |
| `hang` | .03 | .05 | how much it wants to be back at rest |
| `side` | .05 | .3 | how little it likes to go sideways |
| `spread` | .02 | .05 | how alike neighbour chains are |

## 6. Check

- Lift each leg 30, 60 and 90 degrees, out, back, sit, crouch, and look from three sides. `rig_sweep` finds dead
  controls, not cloth inside a leg.
- Turn the whole character with `Global_Ctrl`: nothing may move against the body.
- Hands do not push. A hand on the hip is the animator's job, that is what the controls are for.

## 7. Limits

- Two legs that both push the middle chain far: the bigger one wins, they do not add up.
- Thin things on a limb (a fin, the end of a strap) can still poke through the cloth over it.
- A tight skirt cannot clear a wide step without stretching. A plain cone skirt grows 1.4 times at 60 degrees, and
  1.8 at 90.
- The curves are for the proportions they were made with. New legs or a new skirt: export and solve again.
