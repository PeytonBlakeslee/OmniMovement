"""Coyote Time: one normal jump shortly after walking off a ledge."""
from __future__ import annotations

import math
import time

from unrealsdk import logging
from unrealsdk.hooks import Block, Type, Unset

from . import fields, hooks, player
from .names import (
    ACTION_SKILL_ENDED, ADD_VELOCITY, BASE_CAN_JUMP, CROSSHAIR_FALLING, CROSSHAIR_LANDED,
    CROSSHAIR_MODAL_OPENING, CROSSHAIR_PAUSE_STATE, DO_JUMP, FAST_TRAVEL_LOADED, FAST_TRAVEL_REQUEST,
    JUMP_INPUT, NOTIFY_LOADED_WORLD, PRE_CLIENT_TRAVEL, SET_INPUT_CONTEXT, SET_PHYSICS
)
from .state import S, cfg


def coyote_enabled():
    return S.active and cfg.coyote and cfg.coyote_window > 0.0


def coyote_owner(pc):
    return (pc._get_address(), fields.get_input(pc)._get_address(),
            fields.get_pawn(pc)._get_address(), fields.get_world(pc)._get_address())


def context(pc, *, closing_pause=False):
    """Fail closed outside the game's ordinary local on-foot jump path."""
    if not (coyote_enabled() and S.coyote_ready and pc is not None):
        return False
    try:
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        return bool(
            pawn is not None and pi is not None
            and player.same(fields.controller_of(pawn), pc) and fields.is_local(pc)()
            and int(fields.get_role(pawn)) == 3  # Local authority; do not predict an unapproved client jump.
            and not pc.bUpdating
            and player.basic_context(pc, pi=pi, pawn=pawn)
            and str(fields.get_context(pi)) == 'DefaultOnFoot'
            and not S.travel_pending and not S.coyote_traveling
            and (closing_pause or not S.crosshair_modal_open)
            and not S.deathtrap_skill_active
            and not fields.is_deleted(pawn) and not pawn.bIsLeaping and fields.get_vehicle(pawn) is None
            # SDK returns (bool, RemainingTime) for the optional out parameter.
            and not pc.IsInTransitionalVehicleState()[0]
            and not fields.defers_movies(pc)
            and fields.get_player_info(pc) is not None
            and not fields.menu_open(fields.get_player_info(pc))
            and fields.get_pauser(fields.get_world(pc)) is None
            and not fields.get_world(pc).IsPreparingMapChange()
            and not fields.get_world(pc).Game.bLevelChange
            and int(fields.get_physics(pawn)) in (1, 2)
            and pawn.bJumpCapable and pawn.bCanJump
            and not fields.is_crouched(pawn) and not fields.wants_crouch(pawn)
        )
    except Exception:
        return False


def seed(pc, *, closing_pause=False):
    S.coyote.invalidate()
    if context(pc, closing_pause=closing_pause) and int(fields.get_physics(fields.get_pawn(pc))) == 1:
        S.coyote.ground(coyote_owner(pc))


def local_pawn(obj):
    if not player.is_local_pawn(obj):
        return None
    pc = player.pc_now()
    return pc if pc is not None and player.same(obj, fields.get_pawn(pc)) else None


def falling(obj, args, ret, func):
    pc = local_pawn(obj)
    if pc is None:
        return
    if not context(pc):
        S.coyote.invalidate()
        return
    # Rising velocity is an intentional jump or launch, never a ledge grace.
    # AddVelocity/scripted SetPhysics also invalidate before their native body.
    vz = float(obj.Velocity.Z)
    if not math.isfinite(vz) or vz > 0.0:
        S.coyote.invalidate()
        return
    S.coyote.leave(coyote_owner(pc), time.monotonic())


def landed(obj, args, ret, func):
    pc = local_pawn(obj)
    if pc is None:
        return
    S.coyote.invalidate()
    if (context(pc) and args.FloorActor is not None
            and float(args.HitNormal.Z) >= float(obj.WalkableFloorZ)):
        # The native collision's Landed event is ground evidence even when the
        # physics integrator changes PHYS_Falling to PHYS_Walking afterward.
        S.coyote.ground(coyote_owner(pc))


def do_jump_pre(obj, args, ret, func):
    pc = local_pawn(obj)
    if pc is not None:
        S.coyote.begin_jump(coyote_owner(pc))


def do_jump_post(obj, args, ret, func):
    pc = local_pawn(obj)
    if pc is not None:
        S.coyote.end_jump(coyote_owner(pc), bool(ret),
                         context(pc) and int(obj.Physics) == 1)


def can_jump(obj, args, ret, func):
    if S.coyote_attempt is None:
        return
    pc = local_pawn(obj)
    if not context(pc):
        return
    owner, deadline = S.coyote_attempt
    # Respect a previous hook's explicit veto. Only the Engine base physics
    # test is relaxed; WillowPlayerPawn.CanJump still runs its native body.
    if (ret is not Unset and not isinstance(ret, Unset)):
        return
    if (coyote_owner(pc) == owner and time.monotonic() < deadline
            and int(obj.Physics) == 2 and fields.jump_pressed(pc)):
        return Block, True


def jump_input(obj, args, ret, func):
    """Execute at the existing Jump action, never save an input for landing."""
    if not (coyote_enabled() and S.coyote_ready and player.local_input(obj) is not None):
        return
    pc = player.pc_now()
    if not context(pc):
        S.coyote.invalidate()
        return
    pawn = fields.get_pawn(pc)
    if int(fields.get_physics(pawn)) != 2 or not fields.jump_pressed(pc) or S.coyote_attempt is not None:
        return
    owner = coyote_owner(pc)
    now = time.monotonic()
    if not S.coyote.eligible(owner, now, cfg.coyote_window):
        return
    try:
        # The regular PlayerMove path consults CannotJumpNow before DoJump.
        # Do not bypass custom game/mod restrictions on this immediate attempt.
        if pawn.CannotJumpNow():
            S.coyote.invalidate()
            return
        deadline = S.coyote.take(owner, time.monotonic(), cfg.coyote_window)
        if deadline is None:
            return
        if not hooks.set_hook('coyote-can-jump', True, BASE_CAN_JUMP, Type.PRE, can_jump):
            return
        S.coyote_attempt = (owner, deadline)
        try:
            pawn.DoJump(bool(pc.bUpdating))
        finally:
            S.coyote_attempt = None
            hooks.remove('coyote-can-jump')
            S.coyote.invalidate()
    except Exception:
        S.coyote.invalidate()
        if not S.coyote_failure_logged:
            logging.warning('omnimovement: coyote attempt failed; vanilla jumping retained')
            S.coyote_failure_logged = True


def forced_physics(obj, args, ret, func):
    if local_pawn(obj) is not None and int(args.newPhysics) != 1:
        S.coyote.invalidate()


def impulse(obj, args, ret, func):
    if local_pawn(obj) is not None:
        velocity = args.NewVelocity
        if not obj.bIgnoreForces and any(float(v) != 0.0 for v in (velocity.X, velocity.Y, velocity.Z)):
            S.coyote.invalidate()


def invalid_pawn(obj, args, ret, func):
    if local_pawn(obj) is not None:
        S.coyote.invalidate()


def invalid_controller(obj, args, ret, func):
    if player.local_pc(obj) is not None:
        S.coyote.invalidate()


def pause_changed(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is None:
        return
    if args.bIsOpen:
        S.coyote.invalidate()
    else:
        # The separate reticle callback may still have the previous menu state.
        seed(pc, closing_pause=True)


def possessed(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is not None:
        player.cache_local(pc)
        seed(pc)


def skill_ending(obj, args, ret, func):
    # OnActionSkillEnded clears MyController in its body; use the real PRE
    # owner, rather than guessing an argument which this function does not have.
    pc = player.local_pc(obj.MyController)
    if pc is not None:
        seed(pc)


def sync_coyote_hooks():
    enabled = coyote_enabled()
    specs = (
        ('coyote-input', JUMP_INPUT, Type.POST, jump_input),
        ('coyote-jump-pre', DO_JUMP, Type.PRE, do_jump_pre),
        ('coyote-jump-post', DO_JUMP, Type.POST_UNCONDITIONAL, do_jump_post),
        ('coyote-falling', CROSSHAIR_FALLING, Type.PRE, falling),
        ('coyote-landed', CROSSHAIR_LANDED, Type.POST, landed),
        ('coyote-physics', SET_PHYSICS, Type.PRE, forced_physics),
        ('coyote-impulse', ADD_VELOCITY, Type.PRE, impulse),
        ('coyote-died', 'WillowGame.WillowPlayerPawn:Died', Type.PRE, invalid_pawn),
        ('coyote-injured', 'WillowGame.WillowPlayerPawn:injured.BeginState', Type.PRE, invalid_pawn),
        ('coyote-unpossess', 'WillowGame.WillowPlayerController:UnPossess', Type.PRE, invalid_controller),
        ('coyote-possess', 'WillowGame.WillowPlayerController:Possess', Type.POST, possessed),
        ('coyote-modal', CROSSHAIR_MODAL_OPENING, Type.PRE, invalid_controller),
        ('coyote-pause', CROSSHAIR_PAUSE_STATE, Type.POST_UNCONDITIONAL, pause_changed),
        ('coyote-skill-ended', ACTION_SKILL_ENDED, Type.PRE, skill_ending),
    )
    S.coyote_ready = enabled and all(hooks.function_exists(p) for p in (
        BASE_CAN_JUMP, SET_INPUT_CONTEXT, PRE_CLIENT_TRAVEL, NOTIFY_LOADED_WORLD,
        FAST_TRAVEL_REQUEST, FAST_TRAVEL_LOADED, *(row[1] for row in specs)))
    for tag, path, kind, callback in specs:
        installed = hooks.set_hook(tag, S.coyote_ready, path, kind, callback)
        if S.coyote_ready and not installed:
            S.coyote_ready = False
    if not S.coyote_ready:
        S.coyote.invalidate()
        for tag, *_ in specs:
            hooks.remove(tag)
        if enabled and not S.coyote_failure_logged:
            logging.warning('omnimovement: required coyote hooks unavailable; vanilla jumping retained')
            S.coyote_failure_logged = True
