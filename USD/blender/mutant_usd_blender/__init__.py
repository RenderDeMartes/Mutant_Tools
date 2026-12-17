"""Blender host for Mutant USD rigs.

File > Import > Mutant Rig (.usd) builds an armature whose control bones carry
the same channels as in Maya (centimetres and the same angles, the armature
object converts to Blender's metres and Z up). While anything moves, the solver
of the `mutant_usd` package runs the rig graph and places the bones.
"""
import os
import sys

try:
    from . import mutant_usd            # inside the zip made by package.py
    sys.modules.setdefault('mutant_usd', mutant_usd)
except ImportError:                     # running from the repository
    _ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)

import bpy                                                      # noqa: E402
from bpy_extras.io_utils import ImportHelper                    # noqa: E402

from mutant_usd.solver import RigError                          # noqa: E402

from . import build, live                                       # noqa: E402

bl_info = {
    'name': 'Mutant USD Rig',
    'author': 'Blue Tape Rigging',
    'version': (0, 1, 0),
    'blender': (5, 0, 0),
    'location': 'File > Import, 3D View > Sidebar > Mutant',
    'description': 'Import rigs exported from Mutant Tools as USD and animate them live',
    'category': 'Rigging',
}


class MUTANT_OT_import_rig(bpy.types.Operator, ImportHelper):
    """Import a rig exported from Mutant Tools, with its controls working"""
    bl_idname = 'mutant.import_usd_rig'
    bl_label = 'Import Mutant Rig'
    bl_options = {'REGISTER', 'UNDO'}
    filter_glob: bpy.props.StringProperty(default='*.usd;*.usda;*.usdc', options={'HIDDEN'})

    def execute(self, context):
        try:
            build.import_rig(self.filepath)
        except (ValueError, RuntimeError, NotImplementedError, RigError) as error:     # USD raises RuntimeError
            self.report({'ERROR'}, 'Could not import the rig: {}'.format(error))
            return {'CANCELLED'}
        for area in context.screen.areas if context.screen else ():
            if area.type == 'VIEW_3D' and area.spaces.active.overlay.show_overlays:
                area.spaces.active.overlay.show_bones = True       # see MUTANT_PT_import
        return {'FINISHED'}


class MUTANT_OT_reset_pose(bpy.types.Operator):
    """Put every channel of the rig back to its default"""
    bl_idname = 'mutant.reset_pose'
    bl_label = 'Reset Pose'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return live.is_rig(context.object)

    def execute(self, context):
        live.reset(context.object)
        return {'FINISHED'}


class MUTANT_PT_import(bpy.types.Panel):
    """Always there: add-ons that replace the File menu leave no other way to the importer"""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Mutant'
    bl_label = 'Rig'

    def draw(self, context):
        self.layout.operator(MUTANT_OT_import_rig.bl_idname, text='Import Mutant Rig...', icon='IMPORT')
        overlay = context.space_data.overlay
        if live.is_rig(context.object) and not overlay.show_bones:
            # Add-ons that draw the bones themselves turn this off, and draw all of them in one color
            self.layout.prop(overlay, 'show_bones', text='Control Colors')


class MUTANT_PT_channels(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Mutant'
    bl_label = 'Channels'

    @classmethod
    def poll(cls, context):
        return live.is_rig(context.object)

    def draw(self, context):
        layout = self.layout
        rig = context.object
        layout.prop(rig, '["mutant_live"]', text='Solve live')
        layout.operator('mutant.reset_pose')
        bone = context.active_pose_bone
        if not bone:
            layout.label(text='Select a control')
            return
        layout.label(text=bone.name, icon='BONE_DATA')
        column = layout.column(align=True)
        column.use_property_split = True
        last = ''
        for label, owner, path, section in live.shown_properties(rig, bone):
            if section != last:
                column.separator()
                column.label(text=section.replace('_', ' '))
                last = section
            column.prop(owner, path, text=label)


class MUTANT_PT_switches(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Mutant'
    bl_label = 'IK / FK'

    @classmethod
    def poll(cls, context):
        return live.is_rig(context.object)

    def draw(self, context):
        column = self.layout.column()
        for key in context.object.keys():
            if key.endswith('.Switch_IK_FK'):
                column.prop(context.object, '["{}"]'.format(key), text=key.split('.')[0], slider=True)


CLASSES = (MUTANT_OT_import_rig, MUTANT_OT_reset_pose, MUTANT_PT_import, MUTANT_PT_switches, MUTANT_PT_channels)


def _menu(self, context):
    self.layout.operator(MUTANT_OT_import_rig.bl_idname, text='Mutant Rig (.usd)')


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(_menu)
    live.register()


def unregister():
    live.unregister()
    bpy.types.TOPBAR_MT_file_import.remove(_menu)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
