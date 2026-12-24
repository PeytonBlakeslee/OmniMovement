"""Steady sprinting without per-frame callbacks.

Holding a sprint in some direction needs no decisions, so after a moment the game's own
direction check is replaced (native_sprint) and the per-frame hooks are taken off. They
return, and the check is put back, for anything that does need a decision: a centered
stick, crouching, an action, a menu, travel or an option change. In Borderlands 2 also a
partly tilted stick; The Pre-Sequel keeps its input frame, which sets the speed for that.
The changed check must not last through a crouch, because the game also uses it to stand up.
"""
from __future__ import annotations

import math
import time

from unrealsdk import logging
from unrealsdk.hooks import Block, Type

from . import fields, gate, hooks, player, tps, tps_fire, tps_sprint
from .names import CONTINUE, END_SPRINT, INPUT_ALLOWS_SPRINT, IS_TPS, TPS_WEAPON_ALLOWS_SPRINT
from .precision import FULL_TILT
from .reversal import VANILLA
from .state import S, cfg

FRAMES = 20  # Of uninterrupted sprinting first, so quick changes do not swap hooks all the time
MOVING = 0.01  # As in the gate


def per_frame_hooks():
    if not IS_TPS:
        return (("allows-sprint", INPUT_ALLOWS_SPRINT, gate.allows),)
    return (("tps-omni-gate", INPUT_ALLOWS_SPRINT, tps_sprint.allows),
            ("tps-combat-continue", CONTINUE, tps_sprint.combat_continue),
            ("tps-transition-weapon-sprint", TPS_WEAPON_ALLOWS_SPRINT, tps_fire.weapon_transition_permission))


def settled(pi):
    """Count frames with the stick held, and return the least size to allow once there are
    enough. None before that."""
    size = math.hypot(float(fields.stick_right(pi)), float(fields.stick_up(pi)))
    if IS_TPS:
        least = MOVING  # Precision Sprint still runs every frame
    else:
        precise = cfg.precision and cfg.precision_strength > 0.0 and fields.uses_gamepad(pi)
        # A key is always fully pressed; asking for that too notices a change to a tilted stick
        least = FULL_TILT if precise or size >= FULL_TILT else MOVING
    if not size > least:
        S.steady_frames = 0  # Partly tilted: Precision Sprint sets the speed every frame
        return None
    S.steady_frames += 1
    if S.steady_frames < FRAMES:
        return None
    S.steady_frames = 0
    return least


def enter(pi, least):
    if S.any_direction.error is not None:
        return
    if not IS_TPS and not hooks.set_optional_hook("steady-end", True, END_SPRINT, Type.PRE, sprint_ending):
        return
    if not S.any_direction.apply(least):
        logging.warning("omnimovement: sprinting keeps its per-frame check: " + str(S.any_direction.error))
        hooks.set_hook("steady-end", False, END_SPRINT, Type.PRE, sprint_ending)
        return
    pi.bCanSprint = True  # This frame was still judged by the original check
    S.tps_watch = None  # It did not include the game's answer about the stick
    S.steady = tuple(row for row in per_frame_hooks() if row[0] in S.hooks)
    for tag, path, callback in S.steady:
        hooks.set_hook(tag, False, path, Type.PRE, callback)


def leave():
    """Back to deciding every frame. Safe to call at any time."""
    S.tps_watch = None
    S.steady_frames = 0
    if S.steady is None:
        return
    rows, S.steady = S.steady, None
    for tag, path, callback in rows:
        if not hooks.set_hook(tag, True, path, Type.PRE, callback):
            logging.warning("omnimovement: per-frame hook did not return: " + tag)
    if not S.any_direction.restore():
        logging.warning("omnimovement: direction check not restored: " + str(S.any_direction.error))
    hooks.set_hook("steady-end", False, END_SPRINT, Type.PRE, sprint_ending)


def bl2_frame(pc, pi):
    """After a frame in which the BL2 gate allowed a moving sprint."""
    if S.any_direction.error is not None or cfg.direction != VANILLA:
        return
    try:
        least = settled(pi)
        if least is None:
            return
        if (cfg.assist and "assist-duck-pressed" in S.hooks and fields.in_sprint(pc)
                and not S.travel_pending and not S.assist_airborne_hold):
            enter(pi, least)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        S.steady_frames = 0


def sprint_ending(obj, args, ret, func):
    """BL2: the game wants to end a steady sprint. Only a real reason may, as with the gate."""
    pc = player.local_pc(obj)
    if pc is None or S.steady is None:
        return
    try:
        pi, pawn = fields.get_input(pc), fields.get_pawn(pc)
        by_input = pi is not None and pawn is not None and not fields.input_allowed(pi)
        moving = by_input and math.hypot(float(fields.get_forward(pi)), float(fields.get_strafe(pi))) > MOVING
        frame = min(max(float(fields.frame_seconds(fields.get_world(pc))), 0.0), 0.1)
    except Exception:
        by_input, moving, frame = False, False, 0.0
    leave()
    S.gate_last_moving_at = time.perf_counter() - (0.0 if moving else frame)
    # A partly tilted stick goes on, and a centered one gets the usual grace
    if not (by_input and S.active and (moving or cfg.gap > 0.0) and fields.in_sprint(pc)):
        return
    try:
        # The only other reasons the game has here
        if (fields.is_ducking(pc) or fields.get_vehicle(pawn) is not None
                or int(fields.get_physics(pawn)) not in (1, 2) or not fields.can_continue(pawn)()):
            return
        if cfg.precision:
            S.precision.update(pc, pi, enabled=True, strength=cfg.precision_strength)
        return Block
    except Exception:
        return


def tps_frame(pc, pi, pawn):
    """Decide after an input frame, before the game asks whether the sprint may go on.

    True if this is an ordinary sprint, held in some direction."""
    if not steady_tps_sprint(pc, pi, pawn):
        if S.steady is not None:
            leave()
            # Judged by the changed check this frame, so answer it again as the game would
            forward, side = float(fields.game_forward(pi)), float(fields.get_strafe(pi))
            pi.bCanSprint = forward > 0.0 and forward >= 0.7071 * math.hypot(forward, side)
        S.steady_frames = 0
        return False
    hold(pi)
    return True


def hold(pi):
    S.tps_center_moved_at = time.monotonic()
    if S.steady is None and S.any_direction.error is None:
        least = settled(pi)
        if least is not None:
            enter(pi, least)


def tps_same_frame(pc, pi):
    """The same when only the stick may have changed."""
    if tps.motion(pc, pi):
        hold(pi)
    else:
        S.steady_frames = 0


def steady_tps_sprint(pc, pi, pawn):
    try:
        edge = S.tps_action_edge
        if edge is not None and time.monotonic() > edge[2] and int(fields.shared_action(pc)) == 0:
            S.tps_action_edge = None  # The game refused that action, so nothing will complete it
        return bool(
            cfg.omni and cfg.assist and fields.in_sprint(pc)
            and "tps-sprint-fire-continue" not in S.hooks
            and (S.steady is None or fields.input_allowed(pi))
            and int(fields.shared_action(pc)) == 0 and S.tps_action_edge is None and not fields.fire_delayed(pc)
            and not (fields.is_crouched(pawn) or fields.wants_crouch(pawn) or fields.is_ducking(pc))
            and tps.ground_context(pc, pi, pawn, allow_airborne_continuation=True, allow_crouch=True)
            and not tps.menu_or_motion_lock(pc, pawn) and not tps.extra_weapons(pawn) and tps.motion(pc, pi))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False
