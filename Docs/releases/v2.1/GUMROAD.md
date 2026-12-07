<!-- Gumroad post / customer update. Gumroad's editor is rich text: paste the text, then bold the headings. -->

# Mutant Tools 2.1 is out

Mutant Tools 2.1 runs in Maya 2027 and brings fixes for quadruped rigs, lips and rebuilds.

**What's new**

- **Maya 2027 support.** Block buttons and builds work in Maya 2027. If you saw
  `NameError: name 'exec_..._v001' is not defined`, this update fixes it.
- **Steadier quadruped legs.** The knee no longer flips when the pole vector follows the foot, and
  the tongue follows the rig's scale.
- **Smoother lips.** The lip curve stays smooth when you move a corner, with new DepthWrap, Pinch
  and AutoRotate settings on the corners. Auto Skin Lips works with every lip block.
- **Cleaner rebuilds.** Delete and Rebuild no longer leaves unused nodes or extra materials in the
  scene.

**How to update:** download the new zip from your Gumroad library, or use the update check in the
Mutant-Tools menu. Then drag `easy_install.py` into Maya.

Full release notes:
https://github.com/RenderDeMartes/Mutant_Tools/releases/tag/v2.1
