"""Animating the biped in Unreal: key controls and the IK / FK switch in Sequencer, look at the control shapes,
play the shot in a game world, import the rig again, bake the shot to an AnimSequence, and compare it all with the solver. Needs the whole editor (Sequencer is UI), and the
biped already imported (tests/unreal_biped.py does it):

    UnrealEditor-Cmd.exe unreal/MutantPlay/MutantPlay.uproject -ExecCmds="py <repo>/tests/unreal_sequencer.py"
        -RenderOffscreen -unattended

Writes tests/unreal_sequencer.log, and tests/unreal_sequencer.png with the middle pose. Only the biped is saved
in the project.
"""
import os
import sys
import traceback

import unreal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests')]

import mutant_usd_unreal as importer                            # noqa: E402
import recorded                                                 # noqa: E402
from mutant_usd import xmath                                    # noqa: E402
from mutant_usd.host import MutantRig                           # noqa: E402

FOLDER, SCRATCH = '/Game/BipedTest', '/Game/BipedSequencerTest'
KEYS = ((0, 0.0, 0.0), (20, -25.0, 0.0), (30, -25.0, 1.0))        # frame, wrist translateX, IK / FK
SWITCH = ('L_Shoulder_Jnt_Switch_Loc_Data', 'Switch_IK_FK')
LOG = open(recorded.saved('unreal_sequencer.log'), 'w')
controls = unreal.ControlRigSequencerLibrary


def say(*words):
    LOG.write(' '.join(str(w) for w in words) + '\n')
    LOG.flush()


def spawn(kind, at=(0, 0, 0), turn=(0, 0, 0)):
    """turn is roll, pitch, yaw."""
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem).spawn_actor_from_class(
        kind, unreal.Vector(*at), unreal.Rotator(*turn))


def make_camera(world):
    camera = spawn(unreal.SceneCapture2D, (330.0, 420.0, 130.0), (0.0, -6.0, -128.0))
    lens = camera.capture_component2d
    lens.texture_target = unreal.RenderingLibrary.create_render_target2d(
        world, 900, 1100, unreal.TextureRenderTargetFormat.RTF_RGBA8_SRGB)
    lens.fov_angle = 32.0
    lens.capture_source = unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR


def worst_bone(solver, where):
    """where(joint) -> position"""
    found = (0.0, '')
    for joint in solver.joints:
        m, at = solver.joint(joint['name']), where(joint['name'])
        found = max(found, (xmath.length((at.x - m[12], at.y - m[14], at.z - m[13])), joint['name']))
    return found


def pose(solver, x, fk):
    solver.reset()
    solver.solver.set('L_Wrist_Ik_Ctrl', 'translateX', x)
    solver.solver.set(SWITCH[0], SWITCH[1], fk)
    solver.evaluate()


def check_shapes(world, solver, frame):
    """The control shapes in the viewport against the curves of Maya. True if all are in place."""
    actors = unreal.GameplayStatics.get_all_actors_of_class(world, unreal.ControlRigShapeActor)
    worst, seen = (0.0, ''), 0
    for actor in actors:
        name = str(actor.get_actor_label())
        points = [p for curve in solver.controls[name]['curves'] for p in curve['points']]
        # Unreal says the box around the turned box of the mesh, so the same has to be done with the curve
        box = [[f(p[axis] for p in points) for f in (min, max)] for axis in range(3)]
        corners = [xmath.point((x, y, z), solver.control(name)) for x in box[0] for y in box[1] for z in box[2]]
        center, half = actor.get_actor_bounds(False)
        if half.x + half.y + half.z > 0.0:
            seen += 1
        for mine, size, axis in ((center.x, half.x, 0), (center.z, half.z, 1), (center.y, half.y, 2)):
            low, high = (f(p[axis] for p in corners) for f in (min, max))
            worst = max(worst, (abs(mine - size - low), name), (abs(mine + size - high), name))
    say('frame {:2d}: {} of {} control shapes there, worst edge {:.3f} cm ({})'.format(frame, seen, len(solver.controls), *worst))
    return seen == len(solver.controls) and worst[0] < 0.6            # the lines have a thickness


def steps():
    """The test, one editor tick between yields: Sequencer binds the rig to its actor on ticks."""
    worlds = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
    yield from range(5)
    world = worlds.get_editor_world()
    assets = map(unreal.load_asset, unreal.EditorAssetLibrary.list_assets(FOLDER, recursive=True))
    mesh = next(a for a in assets if isinstance(a, unreal.SkeletalMesh))
    actor = spawn(unreal.SkeletalMeshActor)
    actor.skeletal_mesh_component.set_skinned_asset_and_update(mesh)
    spawn(unreal.DirectionalLight, turn=(0.0, -40.0, -100.0))
    spawn(unreal.DirectionalLight, turn=(0.0, -10.0, -170.0)).light_component.set_intensity(2.0)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    shot = tools.create_asset('Shot', SCRATCH, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    shot.set_display_rate(unreal.FrameRate(30, 1))
    shot.set_playback_start(0)
    shot.set_playback_end(KEYS[-1][0] + 1)
    binding = shot.add_possessable(actor)
    unreal.LevelSequenceEditorBlueprintLibrary.open_level_sequence(shot)
    yield from range(10)
    blueprint = unreal.load_asset(FOLDER + '/CR_Biped')
    controls.find_or_create_control_rig_track(world, shot, blueprint.get_control_rig_class(), binding)
    yield from range(10)
    rig = controls.get_control_rigs(shot)[0].control_rig
    switch = next(str(c.channel) for c in unreal.load_asset(FOLDER + '/Rig_Biped').channels
                  if str(c.input) == '.'.join(SWITCH))
    for frame, x, fk in KEYS:
        value = unreal.EulerTransform()
        value.location, value.scale = [x, 0.0, 0.0], [1.0, 1.0, 1.0]
        controls.set_local_control_rig_euler_transform(shot, rig, 'L_Wrist_Ik_Ctrl', unreal.FrameNumber(frame), value)
        controls.set_local_control_rig_float(shot, rig, switch, unreal.FrameNumber(frame), fk)
        yield
    half = controls.get_local_control_rig_euler_transform(shot, rig, 'L_Wrist_Ik_Ctrl', unreal.FrameNumber(10))
    say('in-between value', half.location.x, '(half of', KEYS[1][1], ')')
    solver = MutantRig.open(recorded.example('biped.usd'))
    failed = abs(half.location.x - KEYS[1][1] / 2.0) > 1e-3

    for frame, x, fk in KEYS:
        unreal.LevelSequenceEditorBlueprintLibrary.set_current_time(frame)
        yield from range(3)
        rig.execute_event('Forwards Solve')             # an editor that nobody looks at does not animate
        yield from range(3)
        pose(solver, x, fk)
        failed = not check_shapes(world, solver, frame) or failed

    make_camera(world)
    spawn(unreal.LevelSequenceActor).set_sequence(shot)
    level = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    level.editor_play_simulate()
    while not worlds.get_game_world():
        yield
    yield from range(20)
    game = worlds.get_game_world()
    player, live, camera = (unreal.GameplayStatics.get_all_actors_of_class(game, kind)[0] for kind in (
        unreal.LevelSequenceActor, unreal.SkeletalMeshActor, unreal.SceneCapture2D))
    for frame, x, fk in KEYS:
        player.sequence_player.set_playback_position(unreal.MovieSceneSequencePlaybackParams(
            frame=unreal.FrameTime(unreal.FrameNumber(frame)), position_type=unreal.MovieScenePositionType.FRAME,
            update_method=unreal.UpdatePositionMethod.SCRUB))
        yield from range(5)
        pose(solver, x, fk)
        worst = worst_bone(solver, live.skeletal_mesh_component.get_socket_location)
        say('frame {:2d}: playing in a game, worst bone {:.5f} cm ({})'.format(frame, *worst))
        failed = failed or worst[0] > 0.01
        if frame == KEYS[1][0]:
            lens = camera.capture_component2d
            lens.capture_scene()
            unreal.RenderingLibrary.export_render_target(
                game, lens.texture_target, os.path.dirname(recorded.saved('')), 'unreal_sequencer.png')
    level.editor_request_end_play()
    while worlds.get_game_world():
        yield
    yield from range(10)

    importer.import_rig(recorded.example('biped_body.usd'), FOLDER)   # the shot has to survive this
    yield from range(10)
    left = [c for c in controls.get_control_rigs(shot) if c.control_rig]
    say('after importing the rig again the shot has', len(left), 'rig,', len(left[0].track.get_sections()), 'section')
    factory = unreal.AnimSequenceFactory()
    factory.set_editor_property('target_skeleton', mesh.skeleton)
    baked = tools.create_asset('Baked', SCRATCH, unreal.AnimSequence, factory)
    if not unreal.SequencerTools.export_anim_sequence(world, shot, baked, unreal.AnimSeqExportOption(), binding, False):
        raise RuntimeError('the shot did not bake')
    yield from range(5)
    poses, rest = unreal.AnimPoseExtensions, None
    for frame, x, fk in KEYS:
        pose(solver, x, fk)
        shown = poses.get_anim_pose_at_frame(baked, frame, unreal.AnimPoseEvaluationOptions())
        worst = worst_bone(solver, lambda j: poses.get_bone_pose(shown, j, unreal.AnimPoseSpaces.WORLD).translation)
        at = poses.get_bone_pose(shown, 'L_Hand_Palm_Bnd', unreal.AnimPoseSpaces.WORLD).translation
        rest = rest or at
        moved = xmath.length((at.x - rest.x, at.y - rest.y, at.z - rest.z))
        say('frame {:2d}: baked, hand moved {:.3f} cm, worst bone {:.5f} cm ({})'.format(frame, moved, *worst))
        failed = failed or worst[0] > 0.01 or (moved > 10.0) != (x != 0.0 and not fk)
    moved = yield from morphs(worlds, tools)
    say('FAILED' if failed or not moved else 'all good')


def morphs(worlds, tools):
    """Does the head move a blend shape of the Chin while a shot plays in a game? True if it does."""
    unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
    yield from range(5)
    world, folder = worlds.get_editor_world(), FOLDER + '/Character'
    actor = spawn(unreal.SkeletalMeshActor)
    actor.skeletal_mesh_component.set_skinned_asset_and_update(
        unreal.load_asset(folder + '/SK_Biped/SkeletalMeshes/SK_Biped'))
    spawn(unreal.DirectionalLight, turn=(0.0, -40.0, -100.0))
    shot = tools.create_asset('Morphs', SCRATCH, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    shot.set_display_rate(unreal.FrameRate(30, 1))
    shot.set_playback_start(0)
    shot.set_playback_end(21)
    binding = shot.add_possessable(actor)
    unreal.LevelSequenceEditorBlueprintLibrary.open_level_sequence(shot)
    yield from range(10)
    controls.find_or_create_control_rig_track(
        world, shot, unreal.load_asset(folder + '/CR_Biped').get_control_rig_class(), binding)
    yield from range(10)
    rig = controls.get_control_rigs(shot)[0].control_rig
    for frame, x in ((0, 0.0), (20, 4.0)):
        value = unreal.EulerTransform()
        value.location, value.scale = [x, 0.0, 0.0], [1.0, 1.0, 1.0]
        controls.set_local_control_rig_euler_transform(shot, rig, 'Head_Ctrl', unreal.FrameNumber(frame), value)
        yield
    make_camera(world)
    spawn(unreal.LevelSequenceActor).set_sequence(shot)
    unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).editor_play_simulate()
    while not worlds.get_game_world():
        yield
    yield from range(20)
    game, solver, worst, strongest = worlds.get_game_world(), MutantRig.open(recorded.saved('character.usd')), 0.0, 0.0
    player, live, camera = (unreal.GameplayStatics.get_all_actors_of_class(game, kind)[0] for kind in (
        unreal.LevelSequenceActor, unreal.SkeletalMeshActor, unreal.SceneCapture2D))
    rest = solver.joint('Head_Bnd')[12]
    for frame in (20, 5, 0):
        player.sequence_player.set_playback_position(unreal.MovieSceneSequencePlaybackParams(
            frame=unreal.FrameTime(unreal.FrameNumber(frame)), position_type=unreal.MovieScenePositionType.FRAME,
            update_method=unreal.UpdatePositionMethod.SCRUB))
        yield from range(5)
        x = live.skeletal_mesh_component.get_socket_location('Head_Bnd').x - rest
        for _ in range(2000):                       # a mesh that was just imported does not move until it is compiled
            if frame != 20 or x > 3.9:
                break
            yield
            x = live.skeletal_mesh_component.get_socket_location('Head_Bnd').x - rest
        solver.reset()
        solver.solver.set('Head_Ctrl', 'translateX', x)
        solver.evaluate()
        playing = live.skeletal_mesh_component.get_anim_instance()
        active = {str(n) for n in playing.get_active_curve_names(unreal.AnimCurveType.MORPH_TARGET_CURVE)}
        mine = {name: playing.get_curve_value(name) if name in active else 0.0 for name in solver.shapes}
        say('frame {:2d}: head moved {:.2f} cm, morph targets in a game {}'.format(frame, x, {name: round(value, 3) for name, value in mine.items()}))
        worst = max([worst] + [abs(mine[name] - solver.shape(name)) for name in mine])
        strongest = max([strongest] + list(mine.values()))
        lens = camera.capture_component2d
        lens.capture_scene()
        unreal.RenderingLibrary.export_render_target(
            game, lens.texture_target, os.path.dirname(recorded.saved('')), 'unreal_morphs_{}.png'.format(frame))
    unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).editor_request_end_play()
    while worlds.get_game_world():
        yield
    say('morph targets in a game: {:.5f} away from the solver'.format(worst))
    return worst < 1e-3 and strongest > 0.9


def tick(_):
    if run.gi_running:                                  # the progress bar of an import ticks the editor
        return
    try:
        next(run)
    except StopIteration:
        close()
    except Exception:
        say(traceback.format_exc())
        close()


def close():
    unreal.unregister_slate_post_tick_callback(handle)
    unreal.SystemLibrary.quit_editor()


run = steps()
handle = unreal.register_slate_post_tick_callback(tick)
