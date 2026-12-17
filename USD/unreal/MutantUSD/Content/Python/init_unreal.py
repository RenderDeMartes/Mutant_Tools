"""Adds Tools > Import Mutant Rig to the editor."""
import unreal

if unreal.is_editor() and not unreal.SystemLibrary.is_unattended():
    menu = unreal.ToolMenus.get().find_menu('LevelEditor.MainMenu.Tools')
    if menu:
        entry = unreal.ToolMenuEntry(name='ImportMutantRig', type=unreal.MultiBlockType.MENU_ENTRY)
        entry.set_label('Import Mutant Rig...')
        entry.set_tool_tip('Build a Control Rig from a rig exported from Mutant Tools as USD')
        entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, '',
                                 'import mutant_usd_unreal; mutant_usd_unreal.import_with_dialog()')
        menu.add_menu_entry('Mutant', entry)
