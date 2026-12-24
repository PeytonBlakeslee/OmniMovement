"""Sprint Assist: remembers Sprint or Walk and asks for sprint again after interruptions."""
from __future__ import annotations

import time

import unrealsdk
from unrealsdk.hooks import Block, Type

from . import combat, crosshair, fields, gate, hooks, lifecycle, player, skills, sprint, steady, travel, zer0
from .interruptions import action_interrupted
from .names import INPUT_ALLOWS_SPRINT, PLAYER_TICK
from .state import S, cfg


def crouch_sprint_paused():
    deadline = S.crouch_sprint_pause_until
    return deadline > 0.0 and deadline > time.perf_counter()


def assist_crouching(pc, pawn=None):
    """Requested or actual crouch owns movement until the pawn is standing."""
    if pc is None:
        return True
    pawn = fields.get_pawn(pc) if pawn is None else pawn
    if pawn is None:
        return True
    try:
        return bool(fields.is_ducking(pc) or fields.wants_crouch(pawn) or fields.is_crouched(pawn))
    except Exception:
        return True


def set_try_sprint(pi, value, *, allow_deathtrap=False):
    # While the Digi-Jack cast is interrupting sprint, ordinary event-driven
    # retries stay suppressed. A tiny temporary recovery watcher is the only
    # path allowed to re-arm Sprint Assist during DeathTrap, and only after
    # BL2's own CanContinueSprinting has remained valid.
    value = bool(value)
    if value and S.deathtrap_skill_active and not allow_deathtrap:
        value = False
    if value and cfg.assist:
        # PlayerInput consumes this request by clearing bDuck/bHoldDuck BEFORE
        # CanSprint runs. Permission checks alone cannot protect crouch.
        pc = player.pc_now()
        if pc is None or not player.same(pi, fields.get_input(pc)):
            return
        if (assist_crouching(pc) or crouch_sprint_paused()
                or zer0.execute_waiting()):
            value = False
    try:
        if bool(fields.tries_sprint(pi)) != value:
            pi.bTryToSprint = value
    finally:
        S.try_sprint_written = value


def stop_assist_recovery():
    S.assist_recovery_ready_frames = 0
    hooks.set_hook(
        "assist-recovery",
        False,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        recovery_tick,
    )


def clear_assist():
    S.assist_airborne_hold = False
    S.assist_press_held = False
    hooks.set_hook(
        "assist-airborne-gate",
        False,
        INPUT_ALLOWS_SPRINT,
        Type.PRE,
        airborne_gate,
    )
    stop_assist_recovery()
    pi = None if S.pi_ref is None else S.pi_ref()
    if pi is not None and S.try_sprint_written:
        try:
            if bool(fields.tries_sprint(pi)):
                pi.bTryToSprint = False
        except Exception:
            pass
    S.try_sprint_written = None


def hold_assist_through_airborne(pc):
    """Keep Sprint Assist intent owned by Omni until the pawn is grounded.

    BL2's bTryToSprint is a one-shot. If it is consumed while airborne, DoSprint
    can move that intent into bWantsToSprint, and PlayerWalking.ProcessMove can
    then discard bWantsToSprint again when movement crosses zero before landing.
    Keep bTryToSprint pending instead; the existing InputAllowsSprint callback
    releases this hold as soon as Physics returns to walking.
    """
    if not (
        S.active
        and cfg.assist
        and S.armed
        and not S.deathtrap_skill_active
        and pc is not None
        and fields.get_input(pc) is not None
        and not fields.in_sprint(pc)
        and fields.get_pawn(pc) is not None
        and context(pc)
        and not assist_crouching(pc)
        and not crouch_sprint_paused()
        and not zer0.execute_waiting()
    ):
        return False
    try:
        if int(fields.get_physics(fields.get_pawn(pc))) == 1:
            return False
    except Exception:
        return False

    S.assist_airborne_hold = True
    # Omnidirectional Sprint already owns InputAllowsSprint. If Sprint Assist is used by itself, install the same
    # airborne hold as a temporary hook and remove it on landing/reset.
    hooks.set_hook(
        "assist-airborne-gate",
        not cfg.omni,
        INPUT_ALLOWS_SPRINT,
        Type.PRE,
        airborne_gate,
    )
    stop_assist_recovery()
    # Sprint Assist owns the remembered request. Do not leave BL2's separate
    # airborne bWantsToSprint one-shot armed at the same time.
    try:
        pc.bWantsToSprint = False
    except Exception:
        pass
    set_try_sprint(fields.get_input(pc), True)
    return True


def airborne_gate(obj, args, ret, func):
    """Temporary vanilla-gate companion when Sprint Assist is used alone."""
    if not (S.active and cfg.assist and S.armed and S.assist_airborne_hold):
        S.assist_airborne_hold = False
        hooks.set_hook(
            "assist-airborne-gate",
            False,
            INPUT_ALLOWS_SPRINT,
            Type.PRE,
            airborne_gate,
        )
        return

    pc = player.pc_now()
    grounded = assist_grounded(pc)
    if grounded:
        S.assist_airborne_hold = False
        hooks.set_hook(
            "assist-airborne-gate",
            False,
            INPUT_ALLOWS_SPRINT,
            Type.PRE,
            airborne_gate,
        )
        return
    return Block, False


def assist_grounded(pc):
    """Observe landing only at the existing temporary input-gate boundary."""
    pawn = None if pc is None else fields.get_pawn(pc)
    try:
        grounded = pawn is not None and int(fields.get_physics(pawn)) == 1
    except Exception:
        return False
    return grounded


def raw_moving(pc, *, pi=None):
    if pi is None:
        pi = None if pc is None else fields.get_input(pc)
    if pi is None:
        return False
    try:
        fwd = float(fields.get_forward(pi))
        side = float(fields.get_strafe(pi))
    except Exception:
        return False
    return fwd * fwd + side * side > 0.0001


def can_retry(pc, *, pi=None, pawn=None,
                      context_validated=False, allow_weapon_swap=False):
    """Every reason not to request sprint, ending with the game's own CanSprint."""
    if not (
        S.active
        and cfg.assist
        and S.armed
        and pc is not None
        and not fields.in_sprint(pc)
        and not S.deathtrap_skill_active
    ):
        return False
    pawn = fields.get_pawn(pc) if pawn is None else pawn
    pi = fields.get_input(pc) if pi is None else pi
    if pawn is None or pi is None:
        return False
    # This hint is callback-local, supplied only before any engine function.
    # The permission call below can dispatch hooks, so a successful result is
    # revalidated at that boundary before it can produce a pending request.
    if not context_validated and (
            not context(pc, pi=pi, pawn=pawn)
             or assist_crouching(pc, pawn)
             or crouch_sprint_paused() or zer0.execute_waiting()):
        return False

    # The engine owns character, firing (including off-hand) and animation
    # restrictions.
    interrupted = (action_interrupted(pc, check_weapon_transition=False)
                   if allow_weapon_swap else player.interrupted(pc))
    if interrupted or player.fast_zoomed(pc, fields.get_weapon(pawn)):
        return False
    try:
        allowed = bool(fields.can_sprint(pawn)())
        if allowed and context_validated:
            return bool(
                player.same(pi, fields.get_input(pc)) and player.same(pawn, fields.get_pawn(pc))
                and not S.deathtrap_skill_active
                and context(pc, pi=pi, pawn=pawn)
                and not assist_crouching(pc, pawn))
        return allowed
    except Exception:
        return False


def schedule_assist_recovery(pc=None):
    """Temporarily preserve remembered Sprint through any native blocker.

    BL2 consumes bTryToSprint before DoSprint checks CanSprint(). If CanSprint
    later rejects ADS, melee, firing or another action, the one-shot retry is
    otherwise lost. This watcher exists only while such a restriction is active.
    """
    if pc is None:
        pc = player.pc_now()
    if not (
        S.active
        and cfg.assist
        and S.armed
        and pc is not None
        and fields.get_input(pc) is not None
        and not fields.in_sprint(pc)
    ):
        stop_assist_recovery()
        return
    if S.assist_airborne_hold:
        stop_assist_recovery()
        set_try_sprint(fields.get_input(pc), True)
        return
    if S.deathtrap_skill_active:
        stop_assist_recovery()
        set_try_sprint(fields.get_input(pc), False)
        skills.schedule_deathtrap_recovery(pc)
        return
    if "assist-recovery" in S.hooks:
        # Already watching this interruption; do not restart its retry window.
        return
    if hooks.set_hook(
        "assist-recovery",
        True,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        recovery_tick,
    ):
        # An unowned/rejected registration cannot service a retry window.
        # Do not repeatedly discard recovery state or clear sprint intent.
        S.assist_recovery_ready_frames = 0
        set_try_sprint(fields.get_input(pc), False)


def recover_or_schedule(pc):
    """Re-arm immediately when safe; otherwise wait for the blocker to clear."""
    if not (
        S.active
        and cfg.assist
        and S.armed
        and pc is not None
        and fields.get_input(pc) is not None
        and not fields.in_sprint(pc)
    ):
        stop_assist_recovery()
        return False
    if (assist_crouching(pc) or crouch_sprint_paused()
            or zer0.execute_waiting()):
        set_try_sprint(fields.get_input(pc), False)
        schedule_assist_recovery(pc)
        return False
    if S.assist_airborne_hold:
        stop_assist_recovery()
        set_try_sprint(fields.get_input(pc), True)
        return True
    if S.deathtrap_skill_active:
        schedule_assist_recovery(pc)
        return False
    if not raw_moving(pc):
        # Stationary Sprint mode is just a pending intent. Keep bTryToSprint set
        # and let InputAllowsSprint consume it only when real movement begins.
        stop_assist_recovery()
        set_try_sprint(fields.get_input(pc), True)
        return True
    # Even if native CanSprint is currently true, the EndSprint/animation
    # boundary may still consume a one-shot request before BeginSprint runs.
    # Let the existing two-frame recovery watcher rearm it and remain alive
    # until native sprint has been confirmed.
    schedule_assist_recovery(pc)
    return False


def recovery_tick(obj, args, ret, func):
    pc = player.local_pc(obj)
    if not (
        pc is not None
        and S.active
        and cfg.assist
        and S.armed
    ):
        stop_assist_recovery()
        return
    pi = fields.get_input(pc)
    if pi is None:
        stop_assist_recovery()
        return
    pawn = fields.get_pawn(pc)
    pending = S.zero_execute_seed_pending
    if pending is not None:
        try:
            now = time.perf_counter()
            if (now <= pending[2] and pawn is not None
                    and pc._get_address() == pending[0]
                    and pawn._get_address() == pending[1]):
                if zer0.execute_restore_momentum(pc, pi, pawn):
                    S.zero_execute_seed_pending = None
            else:
                S.zero_execute_seed_pending = None
        except Exception:
            S.zero_execute_seed_pending = None
    if S.zero_execute_waiting_cleanup is not None and not S.zero_execute_early_ready:
        zer0.execute_try_early_handoff(pc, pi, pawn)
        pi = fields.get_input(pc)
        if pi is None:
            stop_assist_recovery()
            return
        pawn = fields.get_pawn(pc)
    if zer0.execute_waiting() or crouch_sprint_paused():
        S.assist_recovery_ready_frames = 0
        set_try_sprint(pi, False)
        return
    # A remembered mode survives menus/vehicles/death, but its pending request
    # cannot. Apply this guard before stationary/native observations as well as
    # the moving retry predicate; both then resume from two ready frames.
    if (pawn is None or not context(pc, pi=pi, pawn=pawn)
            or assist_crouching(pc, pawn)):
        S.assist_recovery_ready_frames = 0
        set_try_sprint(pi, False)
        return
    if S.deathtrap_skill_active:
        stop_assist_recovery()
        set_try_sprint(pi, False)
        skills.schedule_deathtrap_recovery(pc)
        return
    if fields.in_sprint(pc):
        stop_assist_recovery()
        return
    if not raw_moving(pc, pi=pi):
        stop_assist_recovery()
        set_try_sprint(pi, True)
        return
    if not can_retry(pc, allow_weapon_swap=cfg.omni):
        S.assist_recovery_ready_frames = 0
        set_try_sprint(pi, False)
        return

    S.assist_recovery_ready_frames += 1
    if S.assist_recovery_ready_frames < 2:
        return
    set_try_sprint(fields.get_input(pc), True)


def crouch_changed(pc, pi):
    """Let native crouch win without changing remembered Sprint mode."""
    if not (S.active and cfg.assist and S.armed and pc is not None
            and pi is not None and player.same(pi, fields.get_input(pc))):
        return
    # Explicit duck input must exit active sprint, not merely veto the
    # next pending sprint. Hold off re-entry while duck events are rapid.
    S.crouch_sprint_pause_until = time.perf_counter() + 0.22
    # A duck event suspends any earlier airborne request. Keep recovery watching
    # until the same crouch pause that blocks the request has elapsed.
    S.assist_airborne_hold = False
    hooks.set_hook("assist-airborne-gate", False, INPUT_ALLOWS_SPRINT,
              Type.PRE, airborne_gate)
    crouching = assist_crouching(pc)
    if fields.in_sprint(pc):
        # EndSprint creates a native skid camera lurch. On a local crouch
        # transition it can look like a movement stop, especially sideways or
        # backward. Capture eligibility before EndSprint clears sprint state;
        # never alter velocity, crouch permission, or an airborne/root-motion edge.
        cancel_crouch_skid = bool(crouching and cfg.omni
                                  and combat.moving_nonforward_on_foot(pc))
        gate.force_end_sprint(pc)
        if cancel_crouch_skid and not fields.in_sprint(pc):
            try:
                S.action_skid.cancel(pc)
                sprint.schedule_action_skid_tick()
            except Exception:
                pass  # Crouch and sprint intent must still be processed.
    if crouching:
        # Native input can otherwise accept an old queued Sprint request and
        # clear bDuck during rapid crouch toggles. Discard the old movement
        # gate and reversal state at the actual crouch input boundary.
        gate.reset_gate_grace()
        gate.clear_direction()
        gate.clear_center_transition()
        set_try_sprint(pi, False)
        # A queued airborne or already-processed request can bypass the next
        # bTryToSprint check. The user's explicit crouch cancels those intents.
        pc.bWantsToSprint = False
        pc.bPressedSprint = False
        schedule_assist_recovery(pc)
    elif not context(pc, pi=pi):
        set_try_sprint(pi, False)
        schedule_assist_recovery(pc)
    else:
        recover_or_schedule(pc)


def duck_input(obj, args, ret, func):
    steady.leave()
    if not (S.active and cfg.assist and S.armed):
        return
    pi = player.local_input(obj)
    if pi is not None:
        crouch_changed(player.pc_now(), pi)


def uncrouched(obj, args, ret, func):
    steady.leave()
    if not (S.active and cfg.assist and S.armed):
        return
    pc = player.local_pc(obj)
    if pc is not None:
        crouch_changed(pc, fields.get_input(pc))


def do_sprint_attempt(obj, args, ret, func):
    """Observe actual sprint after native DoSprint consumes its one-shot."""
    if not (S.active and cfg.assist and S.armed and player.is_local_pawn(obj)):
        return
    pc = player.pc_now()
    if pc is None or fields.in_sprint(pc):
        return
    # CanSprint and DoSprint's return value can both be true while falling:
    # DoSprint only sets bWantsToSprint in that case. ProcessMove discards that
    # queue when movement reaches zero. Observe AFTER the engine call and move
    # the remembered request back into our airborne hold before that can happen.
    if not hold_assist_through_airborne(pc):
        schedule_assist_recovery(pc)


def landed(obj, args, ret, func):
    """Re-arm remembered Sprint after native landing/state cleanup."""
    if not (S.active and cfg.assist and S.armed and player.is_local_pawn(obj)):
        return
    pc = player.pc_now()
    if (pc is None or fields.get_input(pc) is None or fields.in_sprint(pc)
            or not context(pc)):
        return
    # This rare event also covers a landing that clears the native pending
    # flags without another EndSprint/DoSprint call. A zero input remains a
    # pending request; normal movement and CanSprint still own actual sprint.
    if not hold_assist_through_airborne(pc):
        recover_or_schedule(pc)


def pause_sprint_grace(pc):
    """Bridge native and Python input gates across a brief unpause input gap."""
    return bool(S.pause_sprint_grace_until and fields.in_sprint(pc)
                and time.perf_counter() <= S.pause_sprint_grace_until)


def skill_assist_context(pc, pi=None, pawn=None, *, allow_guarded_swap=False):
    """Admit a live, class-declared action-skill input context for Sprint Assist.

    Each BL2 class uses its own selector (e.g. Scorpio, Phaselock, VisionMode,
    Gunzerking, Buzzaxe). The context can remain active after the skill's
    brief casting animation even when ordinary on-foot actions are allowed.
    Only Sprint Assist's remembered input and retry paths use this exception.
    CanSprint, weapon/animation vetoes, collision and general movement gates
    stay native/unchanged. The guarded-swap exception is exclusively for
    preserving an existing sprint through a verified equip handoff.
    """
    if not (cfg.assist and pc is not None):
        return False
    pi = fields.get_input(pc) if pi is None else pi
    pawn = fields.get_pawn(pc) if pawn is None else pawn
    if pi is None or pawn is None:
        return False
    try:
        return bool(
            player.same(pi, fields.get_input(pc))
            and player.same(pawn, fields.get_pawn(pc))
            and player.same(fields.controller_of(pawn), pc)
            and fields.get_vehicle(pawn) is None
            and int(fields.get_physics(pawn)) in (1, 2)
            and (allow_guarded_swap or not S.deathtrap_skill_active)
            and fields.action_skill(pawn) is not None
            and bool(fields.skill_running(pawn)())
            # Reuses the existing PlayerClass.InputContexts ownership check.
            # Unknown, unrelated, vehicle and modal contexts remain denied.
            and player.basic_context(pc, pi=pi, pawn=pawn, fire_pose_only=True)
        )
    except Exception:
        return False


def context(pc, pi=None, pawn=None):
    """Ordinary on-foot or verified live skill context, for Sprint Assist only."""
    if player.basic_context(pc, pi=pi, pawn=pawn):
        return True
    return skill_assist_context(pc, pi=pi, pawn=pawn)


def pressed(obj, args, ret, func):
    if not (S.active and (cfg.omni or cfg.assist)):
        return
    pi = player.local_input(obj)
    if pi is None:
        return
    pc = player.pc_now()
    if pc is None:
        return
    if not context(pc, pi=pi):
        return
    # A held button can be replayed by destination input initialization. Do
    # not turn remembered Sprint into Walk before first travel rearm. Genuine
    # presses after the first ready destination boundary remain interactive.
    if S.travel_pending and S.travel_initial_rearm_at == 0.0:
        return

    if not cfg.assist:
        # Native SprintPressed uses either the native bytecode gate or fallback.
        # Action-skill restrictions remain native; Omni does not globally block
        # the Sprint action while Digi-Jacks are active.
        return

    if S.assist_press_held:
        return Block
    S.assist_press_held = True
    S.armed = not S.armed
    if S.travel_pending:
        S.travel_mode = S.armed
    set_try_sprint(pi, S.armed)
    if S.armed and S.deathtrap_skill_active:
        skills.schedule_deathtrap_recovery(pc)
    elif S.armed:
        # Selecting remembered Sprint in mid-air should remain pending until
        # landing; do not hand the request to BL2's lossy bWantsToSprint queue.
        hold_assist_through_airborne(pc)
        if skill_assist_context(pc, pi) and not fields.in_sprint(pc):
            # Native SprintPressed is still allowed to run below. Re-arm via
            # the existing bounded retry if its one-shot is consumed by
            # a class-defined skill's input/animation context.
            recover_or_schedule(pc)

    if not S.armed:
        if S.travel_pending:
            travel.stop_travel_recovery()
        S.assist_airborne_hold = False
        hooks.set_hook(
            "assist-airborne-gate",
            False,
            INPUT_ALLOWS_SPRINT,
            Type.PRE,
            airborne_gate,
        )
        # Explicit Walk is authoritative over every native pending sprint flag,
        # including bWantsToSprint created by an earlier airborne DoSprint.
        try:
            pc.bWantsToSprint = False
            pc.bPressedSprint = False
        except Exception:
            pass
        # Explicit Walk selection is authoritative. Do not leave a bounded pause
        # repair alive after the user intentionally leaves Sprint mode.
        crosshair.stop_crosshair_resync()
        stop_assist_recovery()
        gate.clear_direction()
        S.gate_sprinting = False
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            pc.EndSprint()
        lifecycle.sync_sprint_hooks(pc)
        return Block


def released(obj, args, ret, func):
    if not (S.active and cfg.assist):
        return
    pi = player.local_input(obj)
    if pi is None:
        return
    S.assist_press_held = False
    pc = player.pc_now()
    if pc is not None:
        if S.armed and not fields.in_sprint(pc):
            recover_or_schedule(pc)
        else:
            stop_assist_recovery()
            set_try_sprint(pi, False)
        return Block
