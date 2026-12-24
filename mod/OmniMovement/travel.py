"""Restoring the selected mode after map changes."""
from __future__ import annotations

import time

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Type

from . import (
    assist, coyote_jump, crosshair, fields, gate, hooks, lifecycle, player, sprint, sprint_fire,
    steady,
)
from .names import INPUT_FRAME, PLAYER_TICK, WALKING_PROCESS_MOVE
from .state import S, cfg


def impulse(obj, args, ret, func):
    if not (S.active and player.is_local_pawn(obj)):
        return
    pc = player.pc_now()
    if pc is not None:
        S.knockback_until = time.perf_counter() + 0.6
        gate.clear_direction()
        gate.clear_center_transition()


def spawned(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is None and S.active:
        # The local controller may have been replaced by the map load.
        fresh = player.pc_now(refresh=True)
        if fresh is not None and player.same(fresh, obj):
            pc = fresh
    if not (S.active and pc is not None):
        return

    sprint.restore_baseline()
    assist.clear_assist()
    lifecycle.reset_runtime_motion()
    crosshair.release_crosshair_visibility()
    crosshair.clear_crosshair_widget()
    player.cache_local(pc)
    S.armed = S.travel_mode if S.travel_pending and S.travel_mode is not None else cfg.starting
    S.deathtrap_skill_active = False
    S.deathtrap_skill_ref = None
    S.deathtrap_context_seen = False
    coyote_jump.seed(pc)
    S.gate_sprinting = bool(fields.in_sprint(pc))
    pawn = fields.get_pawn(pc)
    weapon = None if pawn is None else fields.get_weapon(pawn)
    S.weapon_address = 0 if weapon is None else weapon._get_address()
    # During travel this is too early: the destination can replace PlayerInput
    # and discard bTryToSprint after this spawn callback. The travel watcher
    # will rearm on a stable, genuinely ready destination generation instead.
    if cfg.assist and S.armed and fields.get_input(pc) is not None and not S.travel_pending:
        assist.recover_or_schedule(pc)
    lifecycle.sync_sprint_hooks(pc)
    if S.travel_pending:
        start_travel_recovery()


def stop_travel_input_handoff():
    # A two-field synthetic write may still be owned when input recovery ends.
    # Release against the exact current PlayerInput before retiring the hook.
    # Do not follow an old input pointer across a travel generation.
    if S.travel_input.synthetic:
        try:
            pc = player.pc_now()
            pi = None if pc is None else fields.get_input(pc)
            if pi is not None and pi._get_address() == S.travel_input.pi_address:
                S.travel_input.apply_pre(pi, False)
        except Exception as exc:
            logging.warning("omnimovement: travel input release failed: " + repr(exc))
    hooks.set_hook("travel-input-handoff", False, INPUT_FRAME,
              Type.POST_UNCONDITIONAL, input_frame)
    if S.travel_input.synthetic:
        # Keep only the numeric owner/generation ledger. Do not resume writes
        # to an uncertain or retired PlayerInput during module shutdown.
        logging.warning(
            "omnimovement: travel input remains unverified after hook stop; "
            "restart BL2 if forward movement is affected"
        )
    else:
        S.travel_input.reset()


def input_frame(obj, args, ret, func):
    """Bridge physically held input just BEFORE native PIProcessInput.

    Engine.PlayerInput copies RawJoyUp then calls Willow.PreProcessInput, followed by
    native PIProcessInput and input matching. The POST of that *base helper*
    lands at the safe handoff; WillowPlayerInput.PlayerInput PRE did not.
    """
    if not (S.active and cfg.assist
            and (S.travel_pending or S.travel_input.synthetic)):
        stop_travel_input_handoff()
        return
    pi = player.local_input(obj)
    if pi is None:
        return
    pc = player.pc_now()
    current_pi = None if pc is None else fields.get_input(pc)
    if current_pi is None or not player.same(current_pi, pi):
        return
    try:
        modal = (S.travel_modal_open or S.crosshair_modal_open or
                 bool(fields.get_ui(pc).IsBlockingMoviePlaying()))
    except Exception:
        modal = S.travel_modal_open or S.crosshair_modal_open
    # A W press from the loading screen may exist only in our established
    # travel ledger. Changing to Gunzerking must not discard that exact press.
    # Do not start a new keyboard injection or take over a controller here.
    carry_key = bool(not modal and S.travel_input.synthetic_kind == "keyboard"
                     and S.travel_input.pi_address == pi._get_address()
                     and str(fields.get_context(pi)) == "Gunzerking"
                     and assist.skill_assist_context(pc, pi=pi))
    S.travel_input.apply_pre(pi, not modal and (player.basic_context(pc, pi=pi) or carry_key),
                            keyboard_only=carry_key)
    # A key held through loading may have no native press event in the new
    # world. Keep its per-frame repair until release/native input takes over,
    # even after sprint recovery succeeds or its deadline expires.
    if not S.travel_pending and not S.travel_input.synthetic:
        stop_travel_input_handoff()


def walking_process_move(obj, args, ret, func):
    """Grounded travel-only reconciliation AFTER vanilla walking ProcessMove.

    WillowPlayerInput and super.ProcessMove have processed current analog input
    here; unlike PlayerTick, both the pawn physics and normalized aForward are
    synchronized. Normal DoSprint owns the native sprint flags and attribute
    effects. Never write bInSprintState, speed, velocity or input here.
    """
    if not (S.active and cfg.assist and S.travel_pending and S.travel_mode):
        return
    pc = local_travel_controller(obj)
    if pc is None:
        return
    pawn = fields.get_pawn(pc)
    if pawn is None:
        return
    pi = fields.get_input(pc)
    if pi is None:
        return
    wall_now = time.monotonic()
    context_ready = (not S.travel_modal_open and not S.crosshair_modal_open
                     and player.basic_context(pc, pi=pi, pawn=pawn))
    now = S.travel_budget.sample(wall_now, context_ready)
    if S.travel_budget.expired(wall_now):
        stop_travel_recovery()
        return
    if not context_ready:
        return
    if bool(fields.in_sprint(pc)):
        return
    # Only repair a genuinely held physical forward input recorded recently by
    # the post-PreProcessInput hook. A stale input-generation sample is invalid.
    held = (S.travel_input.pi_address == pi._get_address()
            and wall_now - S.travel_input.last_sample_at <= 0.30
            and S.travel_input.last_source in ('controller', 'keyboard')
            and S.travel_input.last_physical >= 0.40)
    if not held:
        return
    # Only pure budget arithmetic and property reads separate this from the
    # context check above. The engine calls below retain their fresh guards.
    if now - S.travel_walk_last_attempt < 0.30:
        return
    # Input must be native-processed and pointing forward. This avoids making
    # sprint active when the game has lost movement or a menu owns the sticks.
    try:
        if (float(pi.aForward) <= 0.10 or not bool(pi.bCanSprint)
                or not bool(pawn.IsOnGroundOrShortFall())
                or not assist.can_retry(pc)):
            return
    except Exception:
        return
    S.travel_walk_last_attempt = now
    try:
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            accepted = bool(pawn.DoSprint(False))
        native_sprint = bool(fields.in_sprint(pc))
        if accepted and native_sprint:
            assist.set_try_sprint(pi, False)
    except Exception:
        pass


def normal_sprint_retry(pc, pi):
    """Retry native guarded DoSprint; never force BeginSprint or velocity."""
    if not assist.can_retry(pc) or not assist.raw_moving(pc):
        return False
    try:
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            accepted = bool(fields.get_pawn(pc).DoSprint(False))
        if accepted and bool(fields.in_sprint(pc)):
            assist.set_try_sprint(pi, False)
        return accepted
    except Exception:
        return False


def begin_travel_operation():
    """Save one selected mode; arrival duplicates keep it."""
    if not S.travel_pending:
        S.travel_pending = True
        S.travel_mode = S.armed


def reset_travel_readiness():
    """Invalidate transient readiness without restarting the eligible clock."""
    S.travel_ready_ticks = S.travel_close_ready_ticks = 0
    S.travel_ready_validated = False


def readiness(now):
    """None means wait for a stable destination, otherwise whether a retry is due."""
    S.travel_ready_ticks = min(3, S.travel_ready_ticks + 1)
    if S.travel_ready_ticks < 3:
        return None
    if S.travel_close_pending:
        S.travel_close_ready_ticks += 1
        if S.travel_close_ready_ticks < 6:
            return None
        S.travel_close_pending = False
        S.travel_last_rearm_at = 0.0
    return (S.travel_last_rearm_at == 0.0 or now - S.travel_last_rearm_at >= 0.25)


def start_travel_recovery():
    # Allow for a late GFx teardown and streaming load. The watcher exits as
    # soon as confirmed, but never survives an unrelated session forever.
    if S.travel_budget.active:
        # Arrival notifications belong to the same operation, not a new budget.
        S.travel_budget.sample(time.monotonic(), False)
        S.travel_modal_open = bool(S.crosshair_modal_open)
        reset_travel_readiness()
        return
    S.travel_epoch += 1
    reset_travel_readiness()
    S.travel_budget.start(time.monotonic())
    S.travel_generation = None
    S.travel_ready_validated = False
    S.travel_verified_sprint = False
    S.travel_last_rearm_at = 0.0
    S.travel_input.reset()
    S.travel_walk_last_attempt = -1.0
    S.travel_ready_ticks = 0
    S.travel_initial_rearm_at = 0.0
    # If the travel UI opened before NotifyLoadedWorld, its pause-open event
    # may already have fired. Carry that modal state into destination recovery.
    S.travel_modal_open = bool(S.crosshair_modal_open)
    S.travel_close_pending = False
    S.travel_close_ready_ticks = 0
    if not hooks.set_optional_hook("travel-input-handoff", True, INPUT_FRAME,
                              Type.POST_UNCONDITIONAL, input_frame):
        logging.warning("omnimovement: destination input-handoff hook unavailable; "
                        "falling back to normal guarded sprint retry")
    S.travel_walk_hook_live = hooks.set_optional_hook(
        "travel-walking-state", True, WALKING_PROCESS_MOVE,
        Type.POST_UNCONDITIONAL, walking_process_move)
    if not S.travel_walk_hook_live:
        logging.warning("omnimovement: grounded ProcessMove travel hook unavailable; "
                        "using conservative PlayerTick fallback")
    hooks.set_hook("travel-recovery", True, PLAYER_TICK,
              Type.POST_UNCONDITIONAL, recovery_tick)


def stop_travel_recovery():
    S.travel_budget.finish()
    reset_travel_readiness()
    S.travel_pending = False
    S.travel_generation = None
    S.travel_ready_validated = False
    S.travel_verified_sprint = False
    S.travel_last_rearm_at = 0.0
    S.travel_mode = None
    S.travel_ready_ticks = 0
    S.travel_initial_rearm_at = 0.0
    S.travel_modal_open = False
    S.travel_close_pending = False
    S.travel_close_ready_ticks = 0
    hooks.set_hook("travel-walking-state", False, WALKING_PROCESS_MOVE,
              Type.POST_UNCONDITIONAL, walking_process_move)
    S.travel_walk_hook_live = False
    if not (S.active and cfg.assist and S.travel_input.synthetic):
        stop_travel_input_handoff()
    hooks.set_hook("travel-recovery", False, PLAYER_TICK,
              Type.POST_UNCONDITIONAL, recovery_tick)


def local_travel_controller(obj):
    """Recognize a genuinely local event even if get_pc still points at old world.

    Native IsLocalPlayerController comes from the exported Controller contract;
    it is not a cached weak-pointer test. Never accept a remote client's event.
    """
    if obj is None:
        return None
    existing = player.local_pc(obj)
    if existing is not None:
        return existing
    try:
        if bool(obj.IsLocalPlayerController()):
            player.cache_local(obj)
            return obj
    except Exception:
        pass
    return None


def pre_client_travel(obj, args, ret, func):
    steady.leave()
    if S.sprint_fire_entry_remaining:
        sprint_fire.stop_sprint_fire_entry()
    if S.active and coyote_jump.coyote_enabled() and local_travel_controller(obj) is not None:
        S.coyote_traveling = True
        S.coyote.invalidate()
    if not (S.active and cfg.assist and local_travel_controller(obj) is not None):
        return
    # PRE runs before the old world and its input hooks disappear. A POST
    # callback is not guaranteed to return on level transitions.
    if S.travel_pending:
        if not S.travel_budget.active:
            return  # Duplicate departure before destination recovery starts.
        stop_travel_recovery()
    begin_travel_operation()
    S.precision.restore()
    assist.clear_assist()


def world_loaded(obj, args, ret, func):
    if S.active and coyote_jump.coyote_enabled() and local_travel_controller(obj) is not None:
        S.coyote_traveling = False
        S.coyote.invalidate()
    if not (S.active and cfg.assist):
        return
    local = local_travel_controller(obj)
    if local is None:
        return
    # NotifyLoadedWorld fires for intermediate travel too; arm for the actual
    # destination only. The engine passes bFinalDest to the script event.
    try:
        if not bool(args.bFinalDest):
            return
    except AttributeError:
        pass
    # Some fast travel paths do not pass through PreClientTravel. Reconcile the
    # already selected intent after NotifyLoadedWorld on those paths as well.
    begin_travel_operation()
    start_travel_recovery()


def fast_travel_loaded(obj, args, ret, func):
    """BL2 streaming fast travel bypasses PreClientTravel/NotifyLoadedWorld."""
    if S.active and coyote_jump.coyote_enabled() and local_travel_controller(obj) is not None:
        S.coyote_traveling = False
        coyote_jump.seed(player.pc_now())
    if not (S.active and cfg.assist):
        return
    if local_travel_controller(obj) is None:
        return
    begin_travel_operation()
    start_travel_recovery()


def recovery_tick(obj, args, ret, func):
    """Repair held-stick sprint across stable input generations and late GFx.

    Travel may deliver SpawningProcessComplete before PlayerInput/HUD teardown
    finishes. Re-arm on stable readiness and retry at bounded intervals until
    the *game's* bInSprintState confirms success. Never force BeginSprint.
    """
    if not (S.active and cfg.assist and S.travel_pending):
        stop_travel_recovery()
        return
    wall_now = time.monotonic()
    if S.travel_budget.expired(wall_now):
        stop_travel_recovery()
        return
    # Never stop a "previously successful" recovery until this CURRENT game
    # frame has confirmed native bInSprintState. Late UI/input replacement can
    # revoke an earlier success right at the three-second settle boundary.
    # Don't resolve old controller from a stale local weak ref during travel.
    pc = player.local_pc(obj)
    if pc is None:
        fresh = player.pc_now(refresh=True)
        if fresh is None or not player.same(obj, fresh):
            S.travel_budget.sample(wall_now, False)
            if S.travel_ready_validated:
                reset_travel_readiness()
            return
        pc = fresh
    pi = fields.get_input(pc)
    pawn = fields.get_pawn(pc)
    if pi is None or pawn is None:
        S.travel_budget.sample(wall_now, False)
        if S.travel_ready_validated:
            reset_travel_readiness()
        return
    try:
        generation = (pc._get_address(), pi._get_address(), pawn._get_address())
    except Exception:
        S.travel_budget.sample(wall_now, False)
        if S.travel_ready_validated:
            reset_travel_readiness()
        return
    if generation != S.travel_generation:
        S.travel_budget.sample(wall_now, False)
        S.travel_generation = generation
        S.travel_epoch += 1
        S.travel_verified_sprint = False
        reset_travel_readiness()
        S.travel_initial_rearm_at = 0.0
        S.travel_last_rearm_at = 0.0
        # A stale prior input generation's pending request is not an indication
        # that the freshly initialized destination input has been rearmed.
    if (S.travel_modal_open or S.crosshair_modal_open
            or not player.basic_context(pc, pi=pi, pawn=pawn)):
        S.travel_budget.sample(wall_now, False)
        if S.travel_ready_validated:
            # Native gate must not retain three "good" destination frames
            # across a later invalid context on the SAME input generation.
            reset_travel_readiness()
        return
    now = S.travel_budget.sample(wall_now, True)
    if S.travel_budget.expired(wall_now):
        stop_travel_recovery()
        return
    S.travel_ready_validated = True

    retry_due = readiness(now)
    if retry_due is None:
        return

    # Hold the selected mode across map handoff; incidental native input
    # reinitialization must not flip Omni's own remembered toggle.
    if S.armed != bool(S.travel_mode):
        S.armed = bool(S.travel_mode)
    is_sprinting = bool(fields.in_sprint(pc))
    if S.armed and is_sprinting:
        S.travel_verified_sprint = True
    elif not S.armed:
        S.travel_verified_sprint = True
        assist.stop_assist_recovery()
        assist.set_try_sprint(pi, False)
    else:
        S.travel_verified_sprint = False
        # Two separate events can consume bTryToSprint while held: the
        # destination's one-shot DoSprint and a subsequent HUD/input rebuild.
        # Repeat only during this bounded transition, not during normal play.
        if retry_due:
            # Do not clear bWantsToSprint here. Native DoSprint
            # can queue it during other maps' extended falling/spawn handoff.
            # The grounded walking-state POST hook owns direct retries after
            # native input processing; only use the tick retry if this
            # state-specific hook could not be installed.
            if not S.travel_walk_hook_live:
                normal_sprint_retry(pc, pi)
            if not bool(fields.in_sprint(pc)):
                assist.recover_or_schedule(pc)
            S.travel_last_rearm_at = now
    if S.travel_initial_rearm_at == 0.0:
        S.travel_initial_rearm_at = now
    # On a second UI close or a replaced PlayerInput, the state-generation and
    # six-frame settle logic above automatically restarts the recovery gate.
    if (S.travel_verified_sprint and not S.travel_modal_open
            and not S.travel_close_pending and S.travel_initial_rearm_at > 0
            and now - S.travel_initial_rearm_at >= 3.0):
        stop_travel_recovery()
