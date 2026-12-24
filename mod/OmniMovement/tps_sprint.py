"""The Pre-Sequel: sprint gate, Sprint Assist and per-frame work."""
from __future__ import annotations

import math
import time

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Block, Unset

from . import combat, crosshair, fields, player, sprint, steady, tps, tps_fire, watch
from .names import IS_TPS
from .state import S, cfg


def duck_edge(obj, args, ret, func):
    tps.forget_frame()
    if not (IS_TPS and S.active and cfg.assist):
        return
    local = tps.local_input(obj)
    if local is None:
        return
    pc, pi, pawn = local
    if not tps.ground_context(pc, pi, pawn, allow_crouch=True) or not tps.track_owner(pc, pi, pawn):
        return
    if tps.menu_or_motion_lock(pc, pawn):
        return
    try:
        tps.suspend("crouch", 0.22)
        tps.clear_pending(pc, pi)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def ads_edge(obj, args, ret, func):
    tps.forget_frame()
    if not (IS_TPS and S.active and cfg.assist):
        return
    try:
        if int(args.FireModeNum) != 1:
            return
        pc = tps.local_player()
        if pc is None or not player.same(obj, pc):
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if not tps.ground_context(pc, pi, pawn, allow_crouch=True) or not tps.track_owner(pc, pi, pawn):
            return
        # Athena's offhand skill input is not necessarily an ADS request.
        if str(fields.get_context(pi)) != "DefaultOnFoot" or fields.get_offhand(pawn) is not None:
            return
        if tps.menu_or_motion_lock(pc, pawn):
            return
        tps.suspend("ADS", 0.15)
        tps.clear_pending(pc, pi)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def combat_continue(obj, args, ret, func):
    if not (IS_TPS and S.active and cfg.omni):
        return
    if ret is not Unset and not isinstance(ret, Unset):
        return
    try:
        pc = tps.local_player()
        if pc is None or not player.same(fields.get_pawn(pc), obj):
            return
        pawn = fields.get_pawn(pc)
        shared = int(fields.shared_action(pc))
        # Nearly every frame: no action, no delayed shot, no extra gun, so nothing to allow
        if (shared != 2 and S.tps_action_edge is None and not fields.fire_delayed(pc)
                and not tps.extra_weapons(pawn)):
            return
        if not fields.in_sprint(pc) or not player.same(fields.controller_of(pawn), pc):
            return
        kind = tps.action_kind(pc, pawn)
        shield_exit = tps.shield_exit_valid(pc, fields.get_input(pc), pawn)
        transition = tps.transition_fire_veto(pc, pawn)
        # The native shared state persists until WeaponActionComplete.
        if not (shared == 2 or transition or kind == "cannon-exit"
                or (fields.fire_delayed(pc) and (shared == 1 or shield_exit))):
            return
        if not tps.action_can_move(pc, pawn):
            return
        return Block, True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def combat_entry(obj, args, ret, func):
    """Native CanSprint's melee veto, only during an authenticated safe action."""
    if not (IS_TPS and S.active and cfg.omni) or (ret is not Unset and not isinstance(ret, Unset)):
        return
    try:
        pc = tps.local_player()
        if (pc is None or not player.same(fields.get_pawn(pc), obj)
                or not player.same(fields.controller_of(obj), pc) or fields.in_sprint(pc)
                or fields.class_definition(pc) is None or fields.class_definition(pc).SprintSettings is None
                or not (cfg.assist and S.tps_assist_armed or S.requested_fire_entry)
                or not (fields.in_melee(pc) and tps.action_kind(pc, obj) is not None
                        or tps.transition_fire_veto(pc, obj))
                or not tps.action_can_move(pc, obj)):
            return
        return Block, True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def exit_pre(obj, args, ret, func):
    tps.forget_frame()
    if not (IS_TPS and S.active and cfg.omni):
        return
    try:
        pc = tps.local_player()
        if pc is None or not player.same(obj, pc):
            return
        S.tps_exit_owner = None
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if (fields.in_sprint(pc) and tps.ground_context(pc, pi, pawn, allow_crouch=True)
                and not tps.menu_or_motion_lock(pc, pawn)
                and (tps.motion(pc, pi) or (tps.shield_exit_valid(pc, pi, pawn)
                     and cfg.gap > 0.0 and S.tps_center_moved_at is not None
                     and time.monotonic() - S.tps_center_moved_at <= cfg.gap))):
            S.tps_exit_owner = (pc._get_address(), pawn._get_address(), float(fields.world_time(fields.get_world(pc))))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def cancel_exit_skid(pc):
    try:
        if float(fields.get_lurch(pc).StartTime) == float(fields.world_time(fields.get_world(pc))):
            player.cache_local(pc)
            S.action_skid.cancel(pc)
            sprint.schedule_action_skid_tick()
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def exit_post(obj, args, ret, func):
    tps.forget_frame()
    try:
        pc = tps.local_player()
        if pc is None or not player.same(obj, pc):
            return
        edge = S.tps_exit_owner
        S.tps_exit_owner = None
        if edge is not None and not fields.in_sprint(pc) and fields.get_pawn(pc) is not None and edge == (
                pc._get_address(), fields.get_pawn(pc)._get_address(), float(fields.world_time(fields.get_world(pc)))):
            cancel_exit_skid(pc)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def allows(obj, args, ret, func):
    """TPS directional gate with a bounded *ground-only* center transition.

    The normal TPS CanSprint/DoSprint/weapon, boost and slam restrictions still
    decide whether a sprint actually begins. No native script or velocity writes.
    """
    if not (IS_TPS and S.active and cfg.omni):
        return
    local = tps.local_input(obj)
    if local is None:
        return
    pc, pi, pawn = local
    if not tps.ground_context(pc, pi, pawn, allow_airborne_continuation=True, allow_crouch=True):
        S.tps_center_moved_at = None
        return
    if not tps.track_owner(pc, pi, pawn):
        return
    try:
        if fields.is_crouched(pawn) or fields.wants_crouch(pawn) or fields.is_ducking(pc):
            S.tps_center_moved_at = None
            if cfg.assist:
                return Block, False
            return
        if not fields.in_sprint(pc) and cfg.assist and time.monotonic() < S.tps_resume_after:
            return Block, False
        if tps.menu_or_motion_lock(pc, pawn):
            return
        moving = tps.motion(pc, pi)
        if moving:
            S.tps_center_moved_at = time.monotonic()
            return Block, True
        if (cfg.gap > 0.0 and fields.in_sprint(pc)
                and S.tps_center_moved_at is not None
                and time.monotonic() - S.tps_center_moved_at <= cfg.gap):
            return Block, True
        return Block, False
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def precision_frame(pc, pi, pawn):
    """Use the shared speed owner only while TPS permits ordinary walking."""
    if not tps.ground_context(pc, pi, pawn) or tps.native_aim_skill(pc, pawn):
        S.precision.restore()
        return
    try:
        key = (pc._get_address(), pi._get_address(), pawn._get_address(), fields.get_world(pc)._get_address())
        if (fields.in_sprint(pc) and fields.uses_gamepad(pi) and key == S.tps_center_owner and cfg.gap > 0
                and S.tps_center_moved_at is not None
                and 0 <= time.monotonic() - S.tps_center_moved_at <= cfg.gap
                and math.hypot(float(fields.stick_right(pi)), float(fields.stick_up(pi))) < 0.005):
            return  # retain previous precision scale through a transient neutral sample
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    S.precision.update(pc, pi, enabled=True, strength=cfg.precision_strength)


def input_frame(obj, args, ret, func):
    """Everything The Pre-Sequel needs after an input frame, for one lookup of the player."""
    if not S.active or S.tps_watch is not None and watch.same_frame(obj, precision_frame):
        return
    local = tps.local_input(obj)
    if local is None:
        S.tps_watch = None
        return
    try:
        S.tps_frame = tps.Frame(*local)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        S.tps_frame = None
    try:
        for enabled, step in ((cfg.crosshair, crosshair_frame), (cfg.precision, precision_frame),
                              (cfg.assist, assist_frame), (cfg.hip_fire, tps_fire.fire_pose_frame)):
            if enabled:
                step(*local)
        if cfg.omni and cfg.assist and steady.tps_frame(*local):
            watch.remember(*local)
        else:
            S.tps_watch = None
    finally:
        if S.tps_frame is not None:
            S.tps_frame.new = False


def crosshair_frame(pc, pi, pawn):
    """Synchronize reticle ownership on sprint, player or weapon replacement."""
    try:
        weapon = fields.get_weapon(pawn)
        owner = (pc._get_address(), pi._get_address(), pawn._get_address(),
                 bool(fields.in_sprint(pc)), 0 if weapon is None else weapon._get_address())
        old = S.tps_crosshair_owner
        if owner != old:
            player.cache_local(pc)
            # A retained sprint no longer traverses native EndSprint/BeginSprint
            # when switching weapons. Invalidate the prior presentation owner.
            swapped = bool(old is not None and old[:3] == owner[:3]
                           and old[3] and owner[3] and old[4] != owner[4])
            if swapped:
                crosshair.release_crosshair_visibility(refresh_native=False)
                crosshair.clear_crosshair_widget()
            crosshair.sync_crosshair_hooks(pc)
            S.tps_crosshair_owner = owner
            if swapped and weapon is not None:
                crosshair.schedule_crosshair_resync(pc, ticks=4, defer_first=True,
                                           force_tick=True, max_attempts=240)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        S.tps_crosshair_owner = None


def accuracy_begin(obj, args, ret, func):
    if not (S.active and cfg.baseline):
        return
    pc = tps.local_player()
    if pc is not None and player.same(obj, pc):
        player.cache_local(pc)
        sprint.begin_sprint(obj, args, ret, func)


def accuracy_began(obj, args, ret, func):
    if S.sprint_depth and player.local_pc(obj) is not None:
        sprint.close_accuracy_scope()


def accuracy_ended(obj, args, ret, func):
    pc = tps.local_player()
    if pc is not None and player.same(obj, pc) and not fields.in_sprint(pc):
        # Native EndSprint has removed its SprintModifiers. Never add them back.
        S.suppressed.clear()


def melee_transition(obj, args, ret, func, *, entering):
    """Reuse the shared melee lurch owner for a local ordinary TPS context."""
    tps.forget_frame()
    if not (IS_TPS and S.active and cfg.omni):
        return
    try:
        pc = tps.local_player()
        if pc is None or not player.same(obj, pc):
            return
        pi, pawn = fields.get_input(pc), fields.get_pawn(pc)
        if pi is None or pawn is None or not tps.ground_context(pc, pi, pawn):
            return
        player.cache_local(pc)
        if entering:
            tps.note_action(pc, "melee-dispatch")
            combat.melee_dispatch_enter(obj, args, ret, func)
        else:
            combat.melee_dispatch_exit(obj, args, ret, func)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def melee_pre(obj, args, ret, func):
    melee_transition(obj, args, ret, func, entering=True)


def melee_post(obj, args, ret, func):
    melee_transition(obj, args, ret, func, entering=False)


def assist_pressed(obj, args, ret, func):
    """Toggle the remembered mode on a real grounded local Sprint press only."""
    tps.forget_frame()
    if not (IS_TPS and S.active and cfg.assist):
        return
    local = tps.local_input(obj)
    if local is None:
        return
    pc, pi, pawn = local
    if not tps.ground_context(pc, pi, pawn, allow_crouch=True):
        return  # Air boost, slam, vehicles and skill contexts stay native.
    if tps.menu_or_motion_lock(pc, pawn):
        return
    if not tps.track_owner(pc, pi, pawn):
        return
    if S.tps_assist_press_held:
        return Block  # Repeated binding dispatch is not another toggle.
    S.tps_assist_press_held = True
    S.tps_assist_armed = not S.tps_assist_armed
    if not S.tps_assist_armed:
        S.tps_bloodrush_started = S.tps_bloodrush_exit = None
        S.tps_action_edge = None
        S.tps_center_moved_at = None
        tps.suspend("walk", 0.12)
        try:
            # Explicit Walk cancels native pending input from an earlier sprint.
            tps.clear_pending(pc, pi)
            if fields.in_sprint(pc):
                cancel_skid = cfg.omni and tps.motion(pc, pi)
                with unrealsdk.hooks.prevent_hooking_direct_calls():
                    pc.EndSprint()
                if not fields.in_sprint(pc):
                    S.suppressed.clear()  # native EndSprint removed these effects
                    S.precision.restore()
                    S.fire_pose.restore()
                    if cancel_skid:
                        cancel_exit_skid(pc)
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logging.warning("omnimovement: TPS Walk transition incomplete: " + repr(exc))
    return Block


def assist_released(obj, args, ret, func):
    if not (IS_TPS and S.active and cfg.assist):
        return
    local = tps.local_input(obj)
    if local is None:
        return
    was_owned_press = S.tps_assist_press_held
    S.tps_assist_press_held = False
    if was_owned_press:
        return Block  # Do not suppress TPS's native release of a native press.


def assist_frame(pc, pi, pawn):
    """Remember mode, but request entry via the native PlayerMove input edge.

    Never call DoSprint directly before the engine processes crouch/ADS/movement.
    Rapid conflicting actions suspend re-entry, not ordinary movement axes.
    """
    if not tps.track_owner(pc, pi, pawn):
        return
    if not tps.ground_context(pc, pi, pawn, allow_crouch=True):
        return
    try:
        if tps.menu_or_motion_lock(pc, pawn):
            S.tps_assist_press_held = False
            return
        if not S.tps_assist_armed:
            return
        if fields.is_crouched(pawn) or fields.wants_crouch(pawn) or fields.is_ducking(pc):
            tps.suspend("crouch", 0.22)
            tps.clear_pending(pc, pi)
            return
        if player.fast_zoomed(pc, fields.get_weapon(pawn)):
            tps.suspend("ADS", 0.15)
            tps.clear_pending(pc, pi)
            return
        if fields.in_sprint(pc):
            return
        if int(fields.shared_action(pc)) != 0 or fields.in_melee(pc) or fields.weapons_restricted(pc):
            if not cfg.omni or not tps.action_can_move(pc, pawn):
                tps.suspend("combat", 0.08)
                return
        # Equip, putdown and reload alone are not CanSprint vetoes in TPS.
        # Leave native fire/reload state untouched and request normal entry.
        if time.monotonic() < S.tps_resume_after or not tps.motion(pc, pi):
            return
        if not cfg.omni and not bool(pi.InputAllowsSprint()):
            return
        if not fields.can_sprint(pawn)():
            return
        # Native CheckJumpOrDuck consumes bPressedSprint, calls DoSprint and
        # PlayerWalking.PlayerMove clears the one-shot. No velocity writes.
        if not fields.pressed_sprint(pc):
            pc.bPressedSprint = True
        S.tps_resume_reason = None
        S.tps_rearm_warned = False
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        if not S.tps_rearm_warned:
            S.tps_rearm_warned = True
            logging.warning("omnimovement: TPS sprint re-arm skipped: " + repr(exc))


def assist_reset():
    S.tps_pc_ref = None
    tps.forget_frame()
    S.tps_bloodrush_started = S.tps_bloodrush_exit = None
    S.tps_shield_exit = None
    S.tps_action_edge = None
    S.tps_skill_context_seen = None
    S.tps_resume_after = 0.0
    S.tps_exit_owner = None
    S.tps_resume_reason = None
    S.tps_rearm_warned = False
    S.tps_assist_armed = bool(cfg.starting)
    S.tps_assist_press_held = False
    S.tps_assist_owner = None
    S.tps_center_moved_at = None
    S.tps_center_owner = None
