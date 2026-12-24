"""Action skills and input contexts, including Jack's Digi-Jack summon."""
from __future__ import annotations

import time

import unrealsdk
from unrealsdk.hooks import Type

from . import assist, coyote_jump, crosshair, equip, fields, gate, hooks, player
from .names import PLAYER_TICK
from .state import S, cfg


def is_doppelganger_pc(pc):
    """Whether the player is Jack, whose skill summons Digi-Jacks."""
    if pc is None:
        return False
    try:
        pri = fields.get_player_info(pc)
        name_def = None if pri is None else pri.CharacterNameIdDef
        return name_def is not None and str(name_def.CharacterName) in {"Jack", "Jack30"}
    except Exception:
        return False


def stop_deathtrap_recovery():
    S.deathtrap_recovery_ready_at = 0.0
    hooks.set_hook(
        "deathtrap-recovery",
        False,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        deathtrap_recovery_tick,
    )


def schedule_deathtrap_recovery(pc=None):
    """Wake only around a Digi-Jack sprint interruption, never for steady movement."""
    S.deathtrap_recovery_ready_at = 0.0
    if pc is None:
        pc = player.pc_now()
    if not (
        S.active
        and S.deathtrap_skill_active
        and cfg.assist
        and S.armed
        and pc is not None
        and fields.get_input(pc) is not None
    ):
        stop_deathtrap_recovery()
        return
    hooks.set_hook(
        "deathtrap-recovery",
        True,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        deathtrap_recovery_tick,
    )


def deathtrap_recovery_tick(obj, args, ret, func):
    """Re-arm remembered Sprint once the summon interruption is genuinely over."""
    pc = player.local_pc(obj)
    if not (
        pc is not None
        and S.active
        and S.deathtrap_skill_active
        and cfg.assist
        and S.armed
    ):
        stop_deathtrap_recovery()
        return

    # If native sprint survived/re-entered already, there is nothing to recover.
    if fields.in_sprint(pc):
        stop_deathtrap_recovery()
        return

    pawn = fields.get_pawn(pc)
    pi = fields.get_input(pc)
    if pawn is None or pi is None or not player.basic_context(pc, pi=pi, pawn=pawn):
        S.deathtrap_recovery_ready_at = 0.0
        return

    # Mirror the old, verified Sprint Assist rule, but only during this short
    # recovery window. Never fight crouch, firing, weapon actions, or another
    # native sprint restriction.
    if (
        int(fields.is_ducking(pc))
        or fields.wants_crouch(pawn)
        or fields.is_crouched(pawn)
        or S.fire_requested
        or player.interrupted(pc)
    ):
        S.deathtrap_recovery_ready_at = 0.0
        return
    try:
        can_continue = bool(fields.can_continue(pawn)())
    except Exception:
        can_continue = False
    if not can_continue:
        S.deathtrap_recovery_ready_at = 0.0
        return

    now = time.perf_counter()
    if S.deathtrap_recovery_ready_at <= 0.0:
        S.deathtrap_recovery_ready_at = now + 0.050
        return
    if now < S.deathtrap_recovery_ready_at:
        return

    assist.set_try_sprint(pi, True, allow_deathtrap=True)
    stop_deathtrap_recovery()


def finish_deathtrap_guard(pc=None):
    """Clear the temporary Digi-Jack retry guard and restore remembered intent."""
    stop_deathtrap_recovery()
    S.deathtrap_skill_active = False
    S.deathtrap_skill_ref = None
    S.deathtrap_context_seen = False
    gate.clear_center_transition()
    if pc is None:
        pc = player.pc_now()
    if coyote_jump.coyote_enabled():
        coyote_jump.seed(pc)
    if (
        S.active
        and cfg.assist
        and S.armed
        and pc is not None
        and fields.get_input(pc) is not None
        and not fields.in_sprint(pc)
    ):
        assist.set_try_sprint(fields.get_input(pc), True)


def action_skill_started(obj, args, ret, func):
    """Track Zer0's native cast transition; keep Doppelganger policy unchanged."""
    if S.active and cfg.crosshair:
        try:
            if str(obj.Class.Name) == "DualWieldActionSkill":
                crosshair.schedule_offhand_crosshair(player.local_pc(args.TheController), pending_draw=True)
        except Exception:
            pass
    if S.active and cfg.omni:
        try:
            if str(obj.Class.Name) == "ExecuteActionSkill":
                pc = player.local_pc(args.TheController)
                if (pc is not None and fields.get_pawn(pc) is not None
                        and player.same(obj.MyWillowPawn, fields.get_pawn(pc))):
                    S.zero_deception_cast_edge = (
                        pc._get_address(), time.perf_counter() + 0.75)
        except Exception:
            pass
    if coyote_jump.coyote_enabled():
        try:
            if player.local_pc(args.TheController) is not None:
                S.coyote.invalidate()
        except AttributeError:
            pass
    if not (S.active and str(obj.Class.Name) == "DeathtrapActionSkill"):
        return
    try:
        pc = player.local_pc(args.TheController)
    except Exception:
        pc = None
    if pc is None or not is_doppelganger_pc(pc):
        return

    S.deathtrap_skill_active = True
    S.deathtrap_skill_ref = unrealsdk.unreal.WeakPointer(obj)
    try:
        S.deathtrap_context_seen = str(fields.get_context(fields.get_input(pc))) == "DeathTrap"
    except Exception:
        S.deathtrap_context_seen = False
    gate.clear_center_transition()
    gate.clear_direction()
    if fields.get_input(pc) is not None:
        assist.set_try_sprint(fields.get_input(pc), False)
    schedule_deathtrap_recovery(pc)


def action_skill_ended(obj, args, ret, func):
    if not S.deathtrap_skill_active:
        return
    owned = None if S.deathtrap_skill_ref is None else S.deathtrap_skill_ref()
    if owned is not None and not player.same(owned, obj):
        return

    pc = player.pc_now()
    # The input context is a more reliable lifetime boundary than the action
    # skill UObject itself. If DeathTrap is still active here, wait for
    # SetInputContext to leave it; otherwise clear immediately.
    try:
        context = str(fields.get_context(fields.get_input(pc))) if pc is not None and fields.get_input(pc) is not None else ""
    except Exception:
        context = ""
    if context != "DeathTrap":
        finish_deathtrap_guard(pc)


def input_context_changed(obj, args, ret, func):
    """Refresh presentation after skill-context changes and guard Digi-Jack."""
    if not S.active:
        return
    pi = player.local_input(obj)
    if pi is None:
        return
    pc = player.pc_now()
    if S.equip_sprint_handoffs:
        equip.context_post(pc, pi)
    if coyote_jump.coyote_enabled():
        coyote_jump.seed(pc)
    # Skill activation can hide/rebuild the native GFx reticle without ending
    # sprint. Reacquire only on this context boundary, with a short bounded
    # follow-up to survive native HUD updates later in the transition.
    # Never change sprint eligibility or weapon/action-skill input contexts.
    if cfg.crosshair and pc is not None and fields.in_sprint(pc):
        if crosshair.crosshair_eligible(pc):
            crosshair.schedule_crosshair_resync(
                pc, ticks=3, force_tick=True, max_attempts=60,
            )
    try:
        if str(fields.get_context(pi)) == "Gunzerking":
            crosshair.schedule_offhand_crosshair(pc, pending_draw=True)
        elif S.offhand_crosshair is not None or S.offhand_crosshair_retry is not None:
            crosshair.release_offhand_crosshair()
            crosshair.stop_offhand_crosshair_retry()
    except Exception:
        pass
    if not S.deathtrap_skill_active:
        return
    try:
        context = str(fields.get_context(pi))
    except Exception:
        return
    if context == "DeathTrap":
        S.deathtrap_context_seen = True
        return
    if S.deathtrap_context_seen:
        finish_deathtrap_guard(pc)
