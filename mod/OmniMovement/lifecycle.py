"""Turning features on and off as the mod and its options change."""
from __future__ import annotations

import unrealsdk
from mods_base import get_ordered_mod_list, get_pc
from unrealsdk import logging
from unrealsdk.hooks import Type

from . import (
    assist, combat, coyote_jump, crosshair, equip, gate, hooks, options, player, skills, sprint,
    sprint_fire, steady, tps, tps_fire, tps_sprint, travel, weapon_state, zer0)
from .names import (
    ACTION_SKILL_ENDED, ACTION_SKILL_STARTED, ADD_VELOCITY, ATTRIBUTE_MODIFIER, BEGIN_SPRINT,
    CAN_SPRINT, CONTINUE, CROSSHAIR_LANDED, CROSSHAIR_UNCROUCH, CROSSHAIR_VISIBILITY, DO_SPRINT,
    DUCK_PRESSED, DUCK_RELEASED, END_SPRINT, FAST_TRAVEL_LOADED, FAST_TRAVEL_REQUEST, INIT_ACCURACY,
    INPUT_ALLOWS_SPRINT, IS_TPS, MELEE_DISPATCH, NOTIFY_LOADED_WORLD, POSE_RELOAD_BEGIN,
    POSE_RELOAD_END, POST_PLAYER_INPUT, PRESSED, PRE_CLIENT_TRAVEL, RELEASED, SET_INPUT_CONTEXT,
    SHARED_WEAPON_ACTION, SPAWNED, START_FIRE, STOP_FIRE, TPS_FIRE_BLEND_READY,
    TPS_WEAPON_ALLOWS_SPRINT, WEAPON_ACTION_COMPLETE, ZERO_EXECUTE_CLEANUP,
    ZERO_EXECUTE_CONTROLS_RESTORED, ZERO_EXECUTE_PHYSICS_RESTORE
)
from .reversal import VANILLA
from .state import S, cfg


mod = None  # Set by the package once it exists


def reset_runtime_motion():
    equip.stop_activation_input_frame()
    equip.clear_equip_sprint_handoffs()
    crosshair.stop_offhand_crosshair_retry()
    crosshair.release_offhand_crosshair(refresh_native=False)
    S.coyote.invalidate()
    S.ads_sprint_edge = None
    S.combat_action_active = False
    S.combat_fire_mask = 0
    combat.stop_combat_fire_tail()
    S.pose_reload_addresses.clear()
    sprint_fire.stop_pose_reload_retry()
    combat.sync_combat_sprint_hooks()
    S.pause_sprint_grace_until = 0.0
    S.zero_final_physics_snapshot = None
    S.zero_deception_cast_edge = None
    S.zero_execute_waiting_cleanup = None
    S.zero_execute_seed_pending = None
    S.zero_execute_early_ready = False
    S.melee_nonforward_event_at = 0.0
    S.melee_nonforward_controller = 0
    S.action_skid.restore()
    S.precision.reset()
    skills.stop_deathtrap_recovery()
    sprint_fire.stop_fire_state_recovery()
    assist.stop_assist_recovery()
    gate.clear_direction()
    gate.clear_center_transition()
    gate.reset_gate_grace()
    S.weapon_address = 0
    S.fire_requested = False
    S.pose_offhand_requested = False
    S.fire_until = 0.0
    S.pose_release_at = 0.0
    S.hip_hooks_until = 0.0
    S.knockback_until = 0.0
    S.continuation_depth = 0
    steady.leave()
    S.gate_sprinting = False
    S.weapon_transition_addresses.clear()
    S.weapon_transition_refs.clear()
    sprint_fire.sync_fire_hooks(False)


def sync_sprint_hooks(pc=None):
    if pc is None:
        pc = player.pc_now()
    sprinting = bool(S.active and pc is not None and pc.bInSprintState)
    steady.leave()

    # Broad AddVelocity interception exists only during a real sprint and only for
    # the two modes that can write reversal velocity.
    hooks.set_hook(
        "impulse",
        sprinting and cfg.omni and cfg.direction != VANILLA,
        ADD_VELOCITY,
        Type.PRE,
        travel.impulse,
    )

    # Start/StopFire are low-frequency input boundaries, not per-frame/per-shot
    # callbacks. Keep them active whenever Sprint Assist or hip-fire needs trigger
    # state so firing can recover remembered Sprint even if sprint is not active.
    sprint_fire.sync_fire_input_hooks(cfg.assist or cfg.hip_fire)

    if not sprinting:
        if S.sprint_fire_entry_remaining:
            sprint_fire.stop_sprint_fire_entry()
        sprint_fire.sync_fire_hooks(False)
        S.fire_pose.restore()

    crosshair.sync_crosshair_hooks(pc)


def sync_feature_hooks():
    steady.leave()
    if IS_TPS:
        sync_tps_hooks()
    else:
        sync_bl2_hooks()


def sync_tps_hooks():
    PRE, POST = Type.PRE, Type.POST_UNCONDITIONAL
    omni, assisted, hip = (S.active and on for on in (cfg.omni, cfg.assist, cfg.hip_fire))
    reticle = S.active and cfg.crosshair
    accuracy = S.active and cfg.baseline
    controller = "WillowGame.WillowPlayerController:"
    hooks.sync((
        ("tps-omni-gate", omni, INPUT_ALLOWS_SPRINT, PRE, tps_sprint.allows),
        ("tps-input-frame", reticle or S.active and cfg.precision or assisted or hip,
         POST_PLAYER_INPUT, POST, tps_sprint.input_frame),
        ("tps-combat-continue", omni, CONTINUE, PRE, tps_sprint.combat_continue),
        ("tps-exit-pre", omni, END_SPRINT, PRE, tps_sprint.exit_pre),
        ("tps-exit-post", omni, END_SPRINT, POST, tps_sprint.exit_post),
        ("tps-duck-press", assisted, DUCK_PRESSED, POST, tps_sprint.duck_edge),
        ("tps-duck-release", assisted, DUCK_RELEASED, POST, tps_sprint.duck_edge),
        ("tps-ads-start", assisted, START_FIRE, POST, tps_sprint.ads_edge),
        ("tps-ads-stop", assisted, STOP_FIRE, POST, tps_sprint.ads_edge),
        ("tps-assist-press", assisted, PRESSED, PRE, tps_sprint.assist_pressed),
        ("tps-assist-release", assisted, RELEASED, PRE, tps_sprint.assist_released),
    ), required=True)
    shield = hooks.set_optional_hook("tps-shield-ending", omni, "WillowGame.GladiatorActionSkill:OnActionSkillEnded",
                                     PRE, tps.shield_ending)
    hooks.sync((
        ("tps-shield-ending-base", omni and not shield, ACTION_SKILL_ENDED, PRE, tps.shield_ending),
        ("tps-reticle-status-menu", reticle, controller + "SetStatusMenuOpen", POST,
         crosshair.tps_reticle_status_post),
        ("tps-reticle-hud-created", reticle, "WillowGame.WillowHUD:CreateHUDMovie", POST,
         crosshair.tps_reticle_hud_created),
        ("tps-melee-pre", omni, MELEE_DISPATCH, PRE, tps_sprint.melee_pre),
        ("tps-melee-post", omni, MELEE_DISPATCH, POST, tps_sprint.melee_post),
        ("tps-special-melee", omni, controller + "StartMeleeSkill", PRE, tps.melee_skill_edge),
        ("tps-grenade-skill", omni, controller + "StartThrowGrenadeSkill", PRE, tps.grenade_edge),
        ("tps-grenade-throw", omni, controller + "ThrowGrenade", PRE, tps.grenade_throw_edge),
        ("tps-skill-cast", omni, controller + "StartActionSkill", PRE, tps.cast_edge),
        ("tps-skill-cast-server", omni, controller + "ServerStartActionSkill", PRE, tps.cast_edge),
        ("tps-skill-callback", omni, controller + "ActionSkillCallback", PRE, tps.cast_callback_edge),
        ("tps-cannon-exit", omni, "WillowGame.OzWillowVengeanceCannonWeapon:PlayWeaponPutDown", PRE,
         tps.cannon_exit_edge),
        ("tps-action-entry", omni, CAN_SPRINT, PRE, tps_sprint.combat_entry),
        ("tps-bloodrush-start", omni, controller + "StartBloodRushAttack", PRE, tps.bloodrush_start),
        ("tps-bloodrush-ended", omni, controller + "EndBloodRushInternal", POST, tps.bloodrush_ended),
        ("tps-action-complete", omni, WEAPON_ACTION_COMPLETE, POST, tps.action_complete),
    ))

    # The game's own sprint-and-fire skill query is the narrowest place to allow
    # firing. Without it, fall back to the per-weapon sprint veto.
    skill = tps_fire.sync_skill_hooks(hip)
    fallback = hip and not skill
    hooks.set_optional_hook("tps-transition-weapon-sprint", hip and skill and omni, TPS_WEAPON_ALLOWS_SPRINT,
                            PRE, tps_fire.weapon_transition_permission)
    hooks.sync((
        ("tps-weapon-sprint", fallback, TPS_WEAPON_ALLOWS_SPRINT, PRE, tps_fire.weapon_allows_sprint),
        ("tps-fire-blend-ready", hip, TPS_FIRE_BLEND_READY, PRE, tps_fire.fire_blend_ready),
        ("tps-sprint-fire-continue", fallback, CONTINUE, PRE, tps_fire.continue_sprint_fire),
        ("tps-sprint-fire-entry", fallback, CAN_SPRINT, PRE, tps_fire.enter_sprint_fire),
        ("tps-start-fire", hip, START_FIRE, PRE, tps_fire.start_fire),
        ("tps-accuracy-begin", accuracy, BEGIN_SPRINT, PRE, tps_sprint.accuracy_begin),
        ("tps-accuracy-began", accuracy, BEGIN_SPRINT, POST, tps_sprint.accuracy_began),
        ("tps-accuracy-ended", accuracy, END_SPRINT, POST, tps_sprint.accuracy_ended),
    ), required=True)


def sync_bl2_hooks():
    PRE, POST = Type.PRE, Type.POST_UNCONDITIONAL
    omni, assisted, hip = (S.active and on for on in (cfg.omni, cfg.assist, cfg.hip_fire))
    travels = S.active and (cfg.assist or coyote_jump.coyote_enabled())
    hooks.sync((
        ("allows-sprint", omni, INPUT_ALLOWS_SPRINT, PRE, gate.allows),
        ("sprint-pressed", omni or assisted, PRESSED, PRE, assist.pressed),
    ), required=True)
    coyote_jump.sync_coyote_hooks()
    hooks.sync((
        ("assist-released", assisted, RELEASED, PRE, assist.released),
        ("assist-duck-pressed", assisted, DUCK_PRESSED, POST, assist.duck_input),
        ("assist-duck-released", assisted, DUCK_RELEASED, POST, assist.duck_input),
        ("assist-uncrouched", assisted, CROSSHAIR_UNCROUCH, POST, assist.uncrouched),
        ("assist-do-sprint", assisted, DO_SPRINT, POST, assist.do_sprint_attempt),
        ("assist-landed", assisted, CROSSHAIR_LANDED, POST, assist.landed),
    ))
    # Track reloads only when their end is visible too, or the pose could stay off for good
    ends = hooks.set_optional_hook("pose-reload-end", hip, POSE_RELOAD_END, POST, sprint_fire.pose_reload_end)
    if not hooks.set_optional_hook("pose-reload-begin", hip and ends, POSE_RELOAD_BEGIN, POST,
                                   sprint_fire.pose_reload_begin):
        hooks.set_optional_hook("pose-reload-end", False, POSE_RELOAD_END, POST, sprint_fire.pose_reload_end)
        S.pose_reload_addresses.clear()
        sprint_fire.stop_pose_reload_retry()
    hooks.sync((
        ("combat-action-begin", omni and assisted, SHARED_WEAPON_ACTION, POST, combat.combat_action_begin),
        ("weapon-action-complete", assisted or hip, WEAPON_ACTION_COMPLETE, POST,
         combat.weapon_action_completed_dispatch),
        ("zero-execute-control-return", assisted, ZERO_EXECUTE_CONTROLS_RESTORED, POST,
         zer0.execute_controls_restored),
        ("zero-execute-final-cleanup", assisted, ZERO_EXECUTE_CLEANUP, POST, zer0.execute_cleanup_completed),
        ("zero-execute-physics-pre", assisted, ZERO_EXECUTE_PHYSICS_RESTORE, PRE, zer0.final_restore_pre),
        ("zero-execute-physics-post", assisted, ZERO_EXECUTE_PHYSICS_RESTORE, POST, zer0.final_restore_post),
        ("melee-pose-release", hip or omni, MELEE_DISPATCH, PRE, combat.melee_dispatch_enter),
        ("melee-locomotion-exit", omni, MELEE_DISPATCH, POST, combat.melee_dispatch_exit),
        ("spawned", S.active, SPAWNED, POST, travel.spawned),
        ("travel-depart", travels, PRE_CLIENT_TRAVEL, PRE, travel.pre_client_travel),
        ("travel-loaded", travels, NOTIFY_LOADED_WORLD, PRE, travel.world_loaded),
        ("fast-travel-depart", travels, FAST_TRAVEL_REQUEST, PRE, travel.pre_client_travel),
        ("fast-travel-loaded", travels, FAST_TRAVEL_LOADED, POST, travel.fast_travel_loaded),
        ("action-skill-start", omni or travels, ACTION_SKILL_STARTED, PRE, skills.action_skill_started),
        ("action-skill-end", omni or assisted, ACTION_SKILL_ENDED, POST, skills.action_skill_ended),
        ("input-context", omni or travels or S.active and cfg.crosshair, SET_INPUT_CONTEXT, POST,
         skills.input_context_changed),
    ))
    if assisted:
        missing = [tag for tag in ("travel-depart", "travel-loaded", "fast-travel-depart", "fast-travel-loaded")
                   if tag not in S.hooks]
        if missing:
            logging.warning("omnimovement: missing travel hooks: " + ", ".join(missing))
    # Sprint is asked for again when the weapon stops firing, not on the trigger
    # release, which comes too early for automatic weapons.
    sprint_fire.sync_weapon_firing_end_hook(assisted)
    hooks.sync((
        ("begin-sprint-pre", S.active and cfg.baseline or omni or assisted, BEGIN_SPRINT, PRE, sprint.begin_sprint),
        ("begin-sprint-post", S.active and (cfg.omni or cfg.baseline or cfg.crosshair), BEGIN_SPRINT, POST,
         sprint.began_sprint),
        ("end-sprint", omni or assisted or hip or S.active and (cfg.baseline or cfg.crosshair), END_SPRINT,
         Type.POST, sprint.ended_sprint),
        ("weapon-accuracy", S.active and cfg.baseline, INIT_ACCURACY, PRE, sprint.weapon_accuracy),
    ))
    if omni or assisted or hip or S.active and cfg.crosshair:
        weapon_state.install_weapon_state_hooks()
    else:
        weapon_state.remove_weapon_state_hooks()
    if not cfg.assist:
        assist.clear_assist()
    if not cfg.baseline:
        hooks.set_hook("accuracy-scope", False, ATTRIBUTE_MODIFIER, PRE, sprint.accuracy_modifier)
        sprint.restore_baseline()
    sync_sprint_hooks()


def option_changed(option, value):
    overrides = {option.identifier: value}
    previous_crosshair = cfg.crosshair
    previous_hip = cfg.hip_fire
    previous_baseline = cfg.baseline

    if IS_TPS:
        tps.forget_frame()
        options.sync_config(overrides)
        if option.identifier in {"precision", "precision_strength"}:
            S.precision.reset()
        if option.identifier == "crosshair":
            S.tps_crosshair_owner = None
            if not cfg.crosshair:
                crosshair.sync_crosshair_hooks()
        if option.identifier == "hip_fire" and not cfg.hip_fire:
            S.fire_pose.restore()
        if previous_baseline and not cfg.baseline:
            sprint.close_accuracy_scope()
            sprint.restore_baseline()
        if option.identifier == "assist":
            tps_sprint.assist_reset()
        elif option.identifier in {"omni", "gap_window"}:
            S.tps_center_moved_at = None
        S.requested_fire_entry = cfg.begin_fire_sprint
        if S.active:
            try:
                sync_feature_hooks()
            except RuntimeError as exc:
                logging.warning("omnimovement: TPS gate update failed: " + str(exc))
                mod.disable(dont_update_setting=True)
        return

    options.sync_config(overrides)
    if option.identifier in {"coyote_time", "coyote_window"}:
        S.coyote.invalidate()
    if option.identifier == "direction":
        logging.info("omnimovement: Direction Handling set to " + cfg.direction)

    if option.identifier in {"precision", "precision_strength"}:
        S.precision.reset()
        S.assist_recovery_ready_frames = 0
    if option.identifier in {"direction", "gap_window", "omni", "precision", "precision_strength"}:
        gate.clear_direction()
        gate.clear_center_transition()
    if option.identifier in {"gap_window", "omni", "precision"}:
        gate.reset_gate_grace()
    if option.identifier == "assist":
        travel.stop_travel_recovery()
        assist.clear_assist()
        S.armed = cfg.starting
        if S.active and cfg.assist and S.armed:
            pc = player.pc_now()
            if pc is not None and pc.PlayerInput is not None and not pc.bInSprintState:
                assist.recover_or_schedule(pc)

    S.requested_fire_entry = cfg.begin_fire_sprint
    if option.identifier == "begin_fire_sprint" and S.active and cfg.hip_fire:
        # Puts the original instructions back before choosing the other patch
        sprint_fire.set_native_hipfire(True)

    if option.identifier == "hip_fire" and S.active:
        if cfg.hip_fire:
            sprint_fire.set_native_hipfire(True)
        else:
            sprint_fire.sync_fire_hooks(False)
            sprint_fire.set_native_hipfire(False)
            S.fire_pose.restore()
    elif previous_hip and not cfg.hip_fire:
        sprint_fire.sync_fire_hooks(False)
        S.fire_pose.restore()

    if previous_crosshair and not cfg.crosshair:
        crosshair.release_crosshair_visibility()
        crosshair.clear_crosshair_widget()

    if previous_baseline != cfg.baseline:
        sprint.restore_baseline()
        pc = player.pc_now()
        if cfg.baseline and pc is not None and pc.Pawn is not None and pc.bInSprintState:
            S.gate_sprinting = False
            with unrealsdk.hooks.prevent_hooking_direct_calls():
                pc.EndSprint()
            # Nothing saw that sprint end, so ask for the next one here
            assist.recover_or_schedule(pc)

    if S.active:
        try:
            sync_feature_hooks()
        except RuntimeError as exc:
            logging.warning("omnimovement: " + str(exc) + "; disabling incomplete sprint features")
            # A menu change can request Omni/Assist while already enabled.
            # Roll back the whole runtime without rewriting the saved choice.
            mod.disable(dont_update_setting=True)
            return
        if option.identifier in {"coyote_time", "coyote_window"}:
            coyote_jump.seed(player.pc_now())


def warn_sprint_conflict():
    if cfg.assist and any(other.name == "Sprint Set-and-Forget" and other.is_enabled
                           for other in get_ordered_mod_list()):
        logging.warning("omnimovement: disable Sprint Set-and-Forget or turn Sprint Assist off; "
                        "both control sprint intent.")


def log_enabled(sprint_fire_method):
    """One line that says what is running, for bug reports."""
    values = ", ".join(option.identifier + "=" + str(option.value) for option in options.ALL)
    logging.info("omnimovement " + str(mod.version) + " enabled; sprint-fire " + sprint_fire_method + "; " + values)


def on_enable():
    if S.active:
        return

    if IS_TPS:
        options.sync_config()
        S.tps_crosshair_owner = None
        S.crosshair_modal_open = False
        S.crosshair_visibility_available = hooks.function_exists(CROSSHAIR_VISIBILITY)
        S.requested_fire_entry = bool(cfg.begin_fire_sprint)
        tps_sprint.assist_reset()
        S.active = True
        try:
            sync_feature_hooks()
        except Exception:
            S.active = False
            hooks.remove_all_hooks()
            raise
        warn_sprint_conflict()
        log_enabled("game skill query" if "tps-skill-permission" in S.hooks else "compatibility fallback")
        return

    options.sync_config()
    S.requested_fire_entry = bool(cfg.begin_fire_sprint)
    S.coyote_traveling = False
    S.coyote_failure_logged = False
    travel.stop_travel_recovery()
    S.armed = cfg.starting
    S.sprint_depth = 0
    S.crosshair_failure_logged = False
    S.crosshair_visibility_available = hooks.function_exists(CROSSHAIR_VISIBILITY)

    crosshair.clear_crosshair_widget()
    crosshair.release_crosshair_visibility()
    reset_runtime_motion()

    try:
        player.cache_local(get_pc(possibly_loading=True))
    except Exception:
        player.cache_local(None)

    pc = player.pc_now()
    S.gate_sprinting = bool(pc is not None and pc.bInSprintState)
    S.weapon_address = (
        0
        if pc is None or pc.Pawn is None or pc.Pawn.Weapon is None
        else pc.Pawn.Weapon._get_address()
    )

    S.active = True
    # PlayerInput.bCanSprint is shared with crouch logic, so the narrow InputAllowsSprint
    # hook decides about directions. Only an uninterrupted sprint uses the field (steady).
    sprint_fire.set_native_hipfire(cfg.hip_fire)
    if (
        cfg.assist
        and S.armed
        and pc is not None
        and pc.PlayerInput is not None
        and not pc.bInSprintState
    ):
        assist.recover_or_schedule(pc)
    sync_feature_hooks()
    coyote_jump.seed(pc)

    warn_sprint_conflict()

    log_enabled("native" if S.native_hipfire_active else "compatibility fallback")


def cleanup(label, operation, *args):
    try:
        operation(*args)
        return True
    except Exception as exc:
        try:
            logging.warning("omnimovement: disable cleanup " + label
                            + " failed: " + repr(exc))
        except Exception:
            pass
        return False


def on_disable():
    """Retire runtime work even if one engine-facing cleanup operation fails."""
    if IS_TPS:
        S.active = False
        S.requested_fire_entry = False
        # Vanilla sprint state is left as it is; only what the mod owns is undone
        cleanup("steady", steady.leave)
        cleanup("hooks", hooks.remove_all_hooks)
        cleanup("crosshair-resync", crosshair.stop_crosshair_resync)
        S.sprint_depth = 0
        cleanup("baseline", sprint.restore_baseline)
        cleanup("precision", S.precision.reset)
        cleanup("crosshair-visibility", crosshair.release_crosshair_visibility)
        cleanup("crosshair-widget", crosshair.clear_crosshair_widget)
        cleanup("fire-pose", S.fire_pose.restore)
        cleanup("action-skid", S.action_skid.restore)
        cleanup("sprint-assist", tps_sprint.assist_reset)
        cleanup("local-cache", player.cache_local, None)
        return

    # Inactivate callbacks first. A remaining SDK hook from a failed removal
    # must not continue processing player input while teardown proceeds.
    S.active = False
    S.crosshair_modal_open = False
    S.coyote_ready = False
    S.coyote_attempt = None
    S.coyote_traveling = False
    S.deathtrap_skill_active = False
    S.deathtrap_skill_ref = None
    S.deathtrap_context_seen = False
    S.gate_sprinting = False

    pc = None
    try:
        pc = player.pc_now()
    except Exception as exc:
        try:
            logging.warning("omnimovement: disable controller lookup failed: " + repr(exc))
        except Exception:
            pass

    try:
        # Independent cleanup boundaries: a stale first-person animation tree
        # cannot skip native sprint restoration, motion state or SDK hook removal.
        cleanup("sprint-fire-entry", sprint_fire.stop_sprint_fire_entry)
        cleanup("crosshair-resync", crosshair.stop_crosshair_resync)
        cleanup("crosshair-visibility", crosshair.release_crosshair_visibility)
        cleanup("native-hipfire", sprint_fire.set_native_hipfire, False)
        cleanup("fire-hooks", sprint_fire.sync_fire_hooks, False)
        cleanup("weapon-firing-end", sprint_fire.sync_weapon_firing_end_hook, False)
        cleanup("fire-pose", S.fire_pose.restore)
        cleanup("baseline", sprint.restore_baseline)
        cleanup("travel-recovery", travel.stop_travel_recovery)
        cleanup("sprint-assist", assist.clear_assist)
        if not cleanup("runtime-motion", reset_runtime_motion):
            # reset_runtime_motion normally resets this native speed owner;
            # preserve that safety step if another part of the reset failed.
            cleanup("precision", S.precision.reset)
        cleanup("crosshair-widget", crosshair.clear_crosshair_widget)
        cleanup("weapon-state-hooks", weapon_state.remove_weapon_state_hooks)
        cleanup("remaining-hooks", hooks.remove_all_hooks)

        def finish_local_sprint():
            if pc is not None and pc.Pawn is not None and pc.bInSprintState:
                with unrealsdk.hooks.prevent_hooking_direct_calls():
                    pc.EndSprint()

        cleanup("local-sprint", finish_local_sprint)
    finally:
        # Keep final state normalization independent even if logging or engine
        # cleanup reports an unexpected exception.
        S.sprint_depth = 0
        S.requested_fire_entry = False
        cleanup("local-cache", player.cache_local, None)


for _option in options.ALL:
    _option.on_change_while_enabled = option_changed
del _option
