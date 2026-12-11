# Mutant Tools 2.1.1

Mutant Tools 2.1.1 brings the block settings back in the AutoRigger, cleans up the Meta Mutant mouth
and tongue, and lets Meta Mutant rig your own meshes. Rigs from 2.1 build as they did.

## AutoRigger

- **Block settings always show.** Sometimes a block's Toggles section came up empty, and the
  Choices, Values and Help sections below it were missing. Now a setting that can't be drawn as a
  card shows as a classic field, and the rest of the panel still builds. If the whole card view
  fails, the classic view shows instead.
- Errors behind it now print in the Script Editor, including when you pick the block in the
  outliner or viewport.

## Meta Mutant

- **Lips.** The lip corners seal into a soft corner instead of opening as wide as the lips or
  staying as thin wings.
- **Mouth.** When a lip corner pulls, the inside of the mouth moves back behind the skin.
- **Teeth.** Teeth sinking into the lips from inside are fixed too.
- **Tongue.** The tongue takes the MetaHuman tongue's weights. As it comes out, it turns up and
  comes out between the lips instead of through the chin.
- **Face board.** CTRL_C_eye moves both eyes, on top of each eye's own control.
- **Rig selected meshes.** A new button on the finished panel gives the body, brows and lashes the
  rigged head's skin and blendshapes, fading out from 1 to 10 cm off the head. One Ctrl+Z undoes it.

## Menu

- **;) outliner colors** work on every Maya version. With nothing selected, the button colors the
  top nodes, or clears the colors if any are set.
- **DVD screensaver** works on Maya 2024 to 2027 and closes on any key or click.

**Full changelog**: https://github.com/RenderDeMartes/Mutant_Tools/compare/v2.1...v2.1.1
