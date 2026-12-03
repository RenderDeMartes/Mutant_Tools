# Quadruped rigs: guide placement, blocks and controllers

Notes from reading two finished hoofed-quadruped Mutant rigs (an animation
rig, ~151 cm tall, and a larger games rig, ~200 cm tall) built with older block
templates. The current templates (`QuadLimb` v002, `Foot` v002, `QuadSpine` v002,
`Neck_Head`, `Tail`) build the same way, so the placement rules below carry over.
Use this with [GUIDE_FITTING.md](GUIDE_FITTING.md) when fitting a new quadruped.

How the data was read: each scene opened headless in `mayapy`, every
`*_Block`, `*_Guide` and shaped `*_Ctrl` dumped (world position/rotation, local
translate/rotate/jointOrient, curve CV count, parent). All numbers are world
space, cm, Y up, character facing **+Z**, floor at Y = 0, midline X = 0. Only
the left side is listed: the right side is a mirror built by the blocks.

## 0. The quad template (start here)

`000_Presets > QuadTemplate` imports `Utils/IO/Guide_Data/QuadTemplate.ma`:
35 blocks, every one on its latest version (checked 2026-12-01 against the
launcher JSONs):

| Group | Blocks (version) |
|---|---|
| Init | `BaseA`, `Root` |
| Spine | `COG` (single_fk), `Spine` (**QuadSpine v002**) |
| Body | `L_Clavicle`, `L_FrHip` (**QuadLimb v002**), `L_FrFoot` (**Foot v002**), `FrSmart_RFL`, `L_Pelvis`, `L_BkHip` (QuadLimb v002), `L_BkFoot` (Foot v002), `BkSmart_RFL`, `Neck_Head` (**Head v003**), `L_Eyes`, `Tail` |
| Attrs | `L/R_Arm_Attrs`, `L/R_Legs_Attrs`, `Head_Attrs` |
| Spaces | Neck, Head, Tail, Fr/Bk PV, Fr/Bk IK leg, Fr/Bk FK leg |
| Data / Extras | `Load_Skin`, `Load_Ctrls`, `Code`, `Unselectable`, `DinamicScale`, `ChangeColors` |

Headless build of the template as shipped: all 35 blocks build (~16 s),
203 controllers, 84 bind joints, L/R bind joints mirror exactly. Pose checks
all restore to rest: Global and COG move the body, IK feet stay planted under
COG, each Ball IK moves only its own foot, PV drags move the knee sideways
with no flip, `Switch_IK_FK` (0 = IK, 1 = FK) on `L_BkHip_Jnt_Switch_Ctrl`
hands the leg to the FK controls. No face blocks: add them per asset.

The numbers in sections 1-4 come from two older finished rigs; the guide
placement rules carry over to this template.

## 1. Scene layout

| | Anim rig | Games rig |
|---|---|---|
| Blocks | 66 | 54 |
| Guides (joint guides) | 79 (69) | 109 (106) |
| Controllers | 442 | 388 |
| Joints | 970 (249 `_Bnd`) | 990 (176 `_Bnd` + 176 `_Skl` game skeleton) |
| Mesh size (W x H x L) | 46 x 151 x 203 | 103 x 201 x 411 (fur 144 x 237 x 433) |

`Mutant_Build` holds the blocks in category groups, built top to bottom:

| Group | Blocks |
|---|---|
| Init | `BaseA` (Global / Mover / Mover_Gimbal + rig groups), `Root` |
| Spine | `COG`, `Spine` |
| Body | `L_Clavicle`, `L_FrHip`, `L_FrFoot`, `FrSmart_RFL`, `L_Pelvis`, `L_BkHip`, `L_BkFoot`, `BkSmart_RFL`, `Neck_Head`, `L_Eyes`, `Tail` (+ `ConvertBody` on the games rig) |
| Face | `VisAttrs`, `L_Brow`, `L_Eyelids`, ears, `Nose`, lips, `Jaw`, cheeks, `Tongue`, `Teeth`, `Skull` (anim rig) |
| ExtraSetups (games rig) | asset-specific prop / cloth FK chain blocks, `ConvertExtra` |
| Games (games rig) | `CustomGameParents` |
| Attrs | `L/R_Arm_Attrs`, `L/R_Legs_Attrs` (IK/FK switch ctrls), `Head_Attrs` |
| Spaces | `NeckSpaces`, `HeadSpaces`, `TailSpaces`, `L_Fr/Bk_Pv_Spaces`, `L_Fr/Bk_Ik_Leg_Spaces`, `L_Fr/Bk_Fk_Leg_Spaces` |
| Data | `Load_Skin`, `Load_Ctrls` |
| Extras | `Code`, `Unselectable`, `DinamicScale`, `ChangeColors` |

The anim rig also has a face "locals" setup (`skin`, `bodyLocals`, `corectives`,
`null` groups: one blendshape-local mesh per face region, `Bind*` skin blocks).

Naming: front leg chain `L_FrHip > L_FrKnee > L_FrAnkle > L_FrBall`, back leg
`L_BkHip > L_BkKnee > L_BkAnkle > L_BkBall`, feet `L_FrFoot_*` / `L_BkFoot_*`.
The QuadLimb name prompt is `L_Hip,L_Knee,L_Ankle,L_Ball`; these rigs typed
`L_FrHip,...` and `L_BkHip,...`. Anatomy mapping:

| Guide | Back leg | Front leg |
|---|---|---|
| `Pelvis` / `Clavicle` | pelvis (midline -> hip socket) | scapula (midline -> shoulder) |
| `Hip` | hip joint (femur head) | shoulder joint (top of humerus) |
| `Knee` | stifle (bends **forward**) | elbow (bends **back**) |
| `Ankle` | hock (bends **back**) | carpus / "front knee" (bends forward) |
| `Ball` | fetlock | fetlock |
| `Foot_Ball` | coronet (top of hoof) | coronet |
| `Foot_Toes` | hoof tip, on floor | hoof tip, on floor |

## 2. Guide placement

### Spine (`Spine_Block`, 7 guides `Spine_A..G`)

| | Anim rig | Games rig |
|---|---|---|
| `Spine_A` (root) | (0, 89.8, -60.0) | (0, 131.1, -110.1) |
| `Spine_G` (end) | (0, 89.8, 41.2) | (0, 142.8, 73.6) |
| Child spacing (tz) | 25.4, 17.2, 17.1, 15.9, 11.9, 13.7 | 30.7 each |
| Shape | dead straight, all rotations 0 | gentle arc: each child rx -1.45 deg, rising to the chest |

- Runs along the midline, **child guides move in local Z** (old Spine
  template), root rotation 0.
- Start: anim rig `Spine_A` is 10 cm **behind** the back hip guides (Z -60 vs
  BkHip -50); games rig `Spine_A` is 13 cm **in front** of them (Z -110 vs -123,
  long sloped pelvis). End: base of the neck, just in front of the front hip.
  On the games rig `Spine_G` sits exactly on `Neck_Guide`.
- Height differs: anim rig spine is ~12 cm **below** the hip/pelvis guides
  (centre of the barrel), games rig spine is ~12 cm **above** them (along the back).
  Both are valid; keep the line through the middle of the torso slice.
- COG controller ends up near the middle of the spine (anim rig Z 0.3, games rig Z -49.6).

### Pelvis and clavicle (hind / fore girdle)

| Guide | Anim rig | Games rig |
|---|---|---|
| `L_Pelvis` | (2.0, 104.0, -43.9) | (3.4, 132.4, -120.0) |
| `L_PelvisEnd` | (14.4, 101.3, -45.1) | (23.6, 128.2, -120.5) |
| `L_Clavicle` | (1.5, 104.1, 38.4) | (3.3, 133.3, 25.9) |
| `L_ClavicleEnd` | (13.1, 100.0, 38.6) | (35.2, 128.9, 26.9) |

Root a few cm off the midline at the top of the torso, end guide out over the
hip/shoulder joint (end within ~4 cm of the `Hip` guide in X/Z, a little above
it). Single bone, end is `tx` only, rotation lives in the root jointOrient.

### Back leg (`L_BkHip_Block`)

| Guide | Anim rig (X, Y, Z) | Games rig (X, Y, Z) | Local channels |
|---|---|---|---|
| `L_BkHip` | 11.3, 102.2, -50.1 | 27.3, 119.2, -123.2 | translate + rotate (root) |
| `L_BkKnee` | 11.1, 62.2, -47.6 | 27.6, 69.9, -122.4 | tx 40.1 / 49.4, rz -20.9 / -54.5 |
| `L_BkAnkle` | 11.0, 39.9, -54.6 | 22.6, 53.1, -144.5 | tx 23.3 / 28.2, rz 29.4 / 63.2 |
| `L_BkBall` | 10.9, 14.7, -49.3 | 24.2, 13.4, -137.9 | tx 25.8 / 40.3, no rotate |
| `L_BkHip_PV` | 11.1, 62.2, -109.8 | 26.4, 73.2, -59.4 | world translate only |

As a fraction of hip height: knee 0.61 / 0.59, hock 0.39 / 0.45, fetlock
0.14 / 0.11. All jointOrients are 0 below the root: the bend is only `rz` on
knee and ankle (same channel rule as the biped limb in GUIDE_FITTING.md), so the
leg stays on one plane. The anim rig leg is a vertical column (X constant); the games rig
leg narrows ~5 cm toward the hock.

### Front leg (`L_FrHip_Block`)

| Guide | Anim rig (X, Y, Z) | Games rig (X, Y, Z) | Local channels |
|---|---|---|---|
| `L_FrHip` | 10.8, 97.2, 38.6 | 34.8, 119.1, 26.1 | translate + rotate (root) |
| `L_FrKnee` | 10.8, 66.8, 33.1 | 33.8, 70.6, 4.2 | tx 30.9 / 53.2, rz 15.3 / 42.8 |
| `L_FrAnkle` | 10.8, 39.2, 35.4 | 32.8, 26.5, 18.9 | tx 27.7 / 46.6, rz -7.5 / -30.2 |
| `L_FrBall` | 10.8, 14.2, 34.3 | 33.0, 15.2, 16.6 | tx 25.0 / 11.6 |
| `L_FrHip_PV` | 10.8, 66.8, 88.6 | 33.9, 72.9, -46.7 | world translate only |

The games rig has a short, wide-set front leg (fetlock only 11.6 below the carpus,
legs at X 33 vs back legs at X 22-27); the anim rig has a long cannon bone and both
leg pairs at X ~11 (48 % of the half-width).

**Pole vectors — rule: opposite to where the first guide aims in Z.**
Read the `Hip` guide's aim (hip -> knee) in world Z:

| Hip guide aims | PV guide goes | Typical leg |
|---|---|---|
| **Z+** (knee ahead of the hip) | **Z- (behind)** | back legs (`DogMode` Back) |
| **Z-** (knee behind the hip) | **Z+ (in front)** | front legs (`DogMode` Front) |

PV at knee height, ~1-1.5 leg lengths away. Checked on the quad template and
on finished quad rigs (hip -> knee Z, PV Z relative to the hip):

| Rig | Back leg | Front leg |
|---|---|---|
| Mutant QuadTemplate | +10 -> PV -44 | -4 -> PV +54 |
| Small quad (anim) | +5 -> PV -18 | -2 -> PV +20 |
| Large quad A (2 versions) | +6 -> PV -56 | -5 -> PV +46 |
| Large quad B, final | +17 -> PV -158 | -38 -> PV +73 |
| Large quad B, first guides | +25 -> PV -148 | -46 -> PV **-93** (later fixed to +73) |
| Anim rig from sections 1-4 | +2.5 -> PV -60 | -5.5 -> PV +50 |
| Games rig / `PigTemplate` | +0.8 -> PV **+64** | -22 -> PV **-73** |

The games rig (and `PigTemplate`, built from it) breaks the rule on both legs;
treat it as the exception, not the reference. A biped dinosaur rig that uses a
single QuadLimb leg also has its PV in front (+63) of a Z+ hip, not a quad.

**QuadLimb v002 pole vector.** The PV *control* is matched to the PV guide,
but the pole the IK actually uses (`L_*Knee_Ik_Jnt_Loc`) sits on the side the
knee bends to (`pole_on_leg_plane`) — the opposite side. With `StablePole` on
(default, also for configs saved without the setting) that locator is not
carried by the control: it is computed from the hip -> foot line and the
sideways axis of the control. Foot pitch leaves the knee plane alone, foot yaw
turns it, dragging the control sideways aims the knee, dragging it forward /
back or up / down does nothing. With `StablePole` off the locator follows the
control rigidly, and a PV that follows the foot flips the knee at around 30
degrees of foot pitch.

### Feet (`L_FrFoot_Block`, `L_BkFoot_Block`)

`*_Foot_Ankle_Guide` is placed **exactly** on the leg's `*_Ball_Guide`
(fetlock). The rest are reverse-foot-lock pivots:

| Guide | Where | Anim rig back (Y, Z) | Games rig back (Y, Z) |
|---|---|---|---|
| `Foot_Ankle` | on the leg Ball guide | 14.7, -49.3 | 13.4, -137.9 |
| `Foot_Ball` | coronet, top of the hoof | 5.4, -45.0 | 10.5, -132.1 |
| `Foot_Toes` | hoof tip on floor | 0, -38.9 | 0, -122.8 |
| `Foot_BallFloor` | floor under the Ball guide | 0, -43.9 | 0.4, -130.5 |
| `Foot_Heel` | back of the hoof on floor | 0, -50.0 | 0.3, -134.9 |
| `Foot_HeelMid` | between heel and ball, on floor | 0, -46.9 | 0.3, -132.9 |
| `Foot_In` / `Foot_Out` | inner / outer hoof edge on floor | X 6.1 / 14.9 | X 20.4 / 33.4 |

Front feet follow the same pattern. Every floor guide is at Y ≈ 0 (within
0.6 cm). In/Out sit level with BallFloor, either side of the hoof width.

### Neck and head (`Neck_Head_Block`)

| Guide | Anim rig | Games rig |
|---|---|---|
| `Neck` | (0, 96.0, 48.9), aims 43 deg up-forward | (0, 142.8, 73.6), aims 72 deg (almost flat forward) |
| `Head` | (0, 121.5, 73.1), `tx` 35.1 | (0, 148.7, 91.6), `ty` 19.0 |
| `HeadEnd` | (0, 137.1, 84.5), `tx` 19.3 (forward along the skull) | (0, 194.6, 90.4), `ty` 45.9 (straight up to the top of the head) |

Note the template change: the anim rig's old Neck_Head aims down **X**, the
games rig's newer one translates the head guides along **Y**, and HeadEnd marks the
top of the head instead of the snout direction. Neck guide = base of the neck
(top front of the spine), Head guide = skull base / atlas joint.

### Face and extras (joint guides)

| Guide | Anim rig | Games rig | Notes |
|---|---|---|---|
| `L_Eyes` | (6.6, 124.2, 91.5) | (10.3, 150.8, 128.5) | eyeball centre, jointOrient Y -90 |
| `L_Eyes_Aim` | +65 forward | +55 forward | straight +Z from the eye |
| `Jaw` | (0, 124.9, 80.4), rx 18.6 | (0, 144.8, 105.3), rx 53.1 | jaw hinge behind/below the eye |
| Ears | `L_Ear_A_01..03`, 6.36 apart, all rotations 0 (colinear) | `L_Ear_A..C`, 11.9 / 8.8 apart, one rz -13 bend at B | FK chain from the ear root |
| `Tongue_A..E` | — | 10.15 apart along tz, rx bends -3 / -18 / -19 | follows the tongue curve |
| `Nose_*` | Origin > Bridge > Base > Tip / Top / Nostrils | `Nose` + `L/R_Nose` | |
| Asset props | — | several FK chain blocks | root rotated, children mostly `tx`; asset-specific, not part of the template |

Transform guides (no jointOrient) store their data in their shapes, so their
pivot position is meaningless: `Tail_Guide` and `L_Brow_Guide` are NURBS
surfaces; cheeks, commissures and orbicularis guides are curves; `Vis_Guide` is
the vis icon. The tail controllers start at the back of the spine (anim rig tail
root (0, 102.2, -61.2), games rig (0, 122.8, -147.2)), not at the `Tail_Guide` pivot.

## 3. Controllers

Shapes identified by CV count against `Config/curves.json`. Rotate order is
`xyz` on every controller. Every controller sits under `_Offset_Grp` /
`_Auto_Grp` / `_Auto_SpSw_Grp` (space switch) / `_ForwardAim_Grp` groups —
animators get clean zero values.

| Controller(s) | Shape | Placement / notes |
|---|---|---|
| `Global_Ctrl` | `root` | world origin; ~ body length wide |
| `Mover_Ctrl`, `Mover_Gimbal_Ctrl` | `mover` | origin |
| `COG_Ctrl`, `COG_Gimbal_Ctrl` | `cog` | flat, middle of the spine, ~1.5-2x body width |
| `Spine_0_Ik_Ctrl`, `Spine_3_Ik_Ctrl` | `cube` | hip and chest ends of the spine |
| `Spine_1/2_Ik_Ctrl` | `sphere` | mid IK, stretched tall and thin |
| `Spine_0..2_Frw/Bkw_Ctrl` | `cylinder` | FK forward / backward chains wrapping the torso |
| `Spine_A..G_Tweak_Ctrl` (games rig) | circle | one per joint, small |
| `L_Clavicle_Ctrl` | `square` | flat |
| `L_Pelvis_Ctrl` | `hexagon` | small |
| `L_*Hip/Knee/Ankle/Ball_Fk_Ctrl` | `cube` | one box per leg bone |
| `L_*Ball_Ik_Ctrl` / `_Ik_Sub_Ctrl` | `cube` | at the fetlock (leg Ball guide) |
| `L_*Ball_Ik_Ball_Ctrl` | `sphere` | fetlock pivot |
| `L_*Ball_Ik_RFL_Ctrl` | `cubePlus` | smart reverse-foot-lock driver |
| `L_*Hip_Ik_Ctrl` | `cubePlus` | top IK at the hip |
| `L_*Knee_IkPV_Ctrl` | `sphere` | on the PV guide |
| `L_*Hip_Jnt_Switch_Ctrl` | `cross` | IK/FK switch at the hip (Attrs blocks) |
| `L_*Foot_Toes_Ctrl` | circle | at the coronet (`Foot_Ball` guide) |
| `L_*Leg_GlobalScale_Ctrl` (games rig) | circle | QuadLimb v002 leg scale, at the hip |
| Bendy (`*Start/Mid/End_Bendy`, `*Top/Bottom_Handle`, `*_Ctrl_0..3`) | `sphere` / `cubePlus` / `square` | ribbon controls along each segment (`CreateRibbons`) |
| `Neck_Ctrl` | `octagon`/`squareSmooth` | large, neck base |
| `Neck_1..3_Ctrl` | circle | along the neck |
| `Head_Ctrl` | `octagon`/`squareSmooth` | at the Head guide |
| `Neck_Attrs_Ctrl` | `cross` | attribute holder |
| Ears | circle per joint + `sphere` rotator (anim rig); `hexagon` (games rig) | |
| Tail | `Main` circle, `Rotator` mover, `fk_NN` circles, `NN` small cubes | |
| Asset prop / cloth FK chains (games rig) | `square` / circle + cross | asset-specific |
| `Vis_Ctrl` | `vis` | above the head |

Colours come from the `ChangeColors` block, not from the shape overrides.

## 4. Differences between the two builds

The two rigs are built for different targets, which explains most
differences: the **anim rig** is built for animation (face locals per region,
correctives, `Bind*` skin blocks, bendy ribbon strips on every segment), the
**games rig** is built for a game engine (`Convert*` blocks and `CustomGameParents` producing
a `_Skl` game skeleton, fewer bind joints: 176 vs 249).

- **Limb version:** games rig uses QuadLimb v002 features (per-leg `GlobalScale_Ctrl`,
  no `*_Ctrl_N` aim strips); anim rig is the older version with `_ForwardAim_Grp`
  bendy strips.
- **Spine:** games rig has tweak controllers and an arched guide line; anim rig is a
  straight line with tighter spacing toward the chest.
- **Neck_Head:** X-aim (anim rig) vs Y-aim with HeadEnd on top of the head (games rig).
- **Games:** games rig has `ConvertBody/Face/Extra` + `CustomGameParents` making a
  `_Skl` game skeleton mirroring the `_Bnd` joints.
- **Games rig guides vs built rig:** in the games rig file read, the back half matches
  (e.g. `L_BkHip_Fk_Ctrl` on `L_BkHip_Guide`), but the front half doesn't:
  `Neck_Ctrl` Z 96.5 vs `Neck_Guide` 73.6, `L_FrHip_Fk_Ctrl` Z 43.6 vs
  `L_FrHip_Guide` 26.1, spine tweaks spaced 34.4 vs guide spacing 30.7, eye
  mesh centre Z ~140 vs `L_Eyes_Guide` 128.5. Either the guides were edited
  after the last build or the rig wasn't at rest. Treat the games rig's front-half
  guide numbers as approximate; the anim rig's guides match its controllers.

## 5. Checklist for a new hoofed quadruped

1. Facing +Z, Y up, cm, floor at 0. Fit only the left side.
2. Spine: 7 guides on the midline through the middle of the torso, from just
   behind the hip sockets to the neck base; root rotation only, children
   translate on one axis (see "FK chains: colinear" in GUIDE_FITTING.md).
3. Pelvis / clavicle: root near the midline at the top of the torso, end over
   the hip / shoulder joint.
4. Legs: Hip at the joint, Knee (stifle / elbow), Ankle (hock / carpus), Ball
   at the fetlock. Root rotation + `tx` and one `rz` bend per joint, all on one
   plane (`gf.project_chain_to_plane`). Use `gf.limb_joints` to find the bends
   on thick legs.
5. PV guide at knee height, 1-1.5 leg lengths away, opposite to the hip
   guide's aim in Z (hip aims Z+ -> PV behind, Z- -> PV in front).
6. Decide games vs animation first: games adds the `Convert*` /
   `CustomGameParents` blocks and keeps bind joints lean; animation adds
   ribbons, face locals and correctives.
7. Foot: Ankle guide on the leg Ball, Ball at the coronet, every other guide on
   the floor around the hoof (Toes front, Heel back, In/Out sides).
8. Neck at the neck base, Head at the skull base, HeadEnd per the template's
   aim axis. Eyes at the eyeball centre, aim straight forward.
9. Ears and other FK chains colinear unless the shape clearly bends.
