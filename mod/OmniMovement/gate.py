"""The per-frame sprint gate: any direction, center gap and direction changes."""
from __future__ import annotations

import math
import time

from unrealsdk.hooks import Block, Type

from . import assist, fields, hooks, player, steady
from .names import INPUT_ALLOWS_SPRINT, PLAYER_TICK
from .reversal import INSTANT, VANILLA
from .state import S, cfg


def clear_direction():
    S.reversal.reset()
    S.reversal_last_at = None


def reset_gate_grace():
    S.gate_last_moving_at = None


def clear_center_transition(*, remove_hook=True):
    S.center_input_previous = None
    S.center_input_started = None
    S.center_origin_velocity = None
    S.center_transition_origin = None
    S.center_transition_target = None
    S.center_transition_speed = 0.0
    S.center_transition_started = 0.0
    if remove_hook:
        hooks.set_hook(
            "center-transition",
            False,
            PLAYER_TICK,
            Type.POST_UNCONDITIONAL,
            center_transition_tick,
        )


def movement_world_direction(pc, fwd, side, length):
    if length <= 0.01:
        return None

    yaw = float(pc.Rotation.Yaw) * math.tau / 65536.0
    sine = math.sin(yaw)
    cosine = math.cos(yaw)
    return (
        (fwd * cosine - side * sine) / length,
        (fwd * sine + side * cosine) / length,
    )


def center_event(fwd, side, moving, now, enabled):
    """Notice the stick entering its center, or crossing it. Returns (entered, crossed)."""
    if not enabled:
        S.center_input_previous = None
        S.center_input_started = None
        return False, False
    if not moving:
        if S.center_input_started is None and S.center_input_previous is not None:
            S.center_input_started = now
            return True, False
        if (S.center_input_started is not None and
                (now < S.center_input_started or now - S.center_input_started > cfg.gap)):
            S.center_input_started = None
            S.center_input_previous = None
        return False, False
    crossed = False
    if (S.center_input_started is not None and S.center_input_previous is not None
            and S.center_input_started <= now <= S.center_input_started + cfg.gap):
        old_fwd, old_side = S.center_input_previous
        magnitude_sq = fwd * fwd + side * side
        old_sq = old_fwd * old_fwd + old_side * old_side
        dot = fwd * old_fwd + side * old_side
        crossed = dot < 0.0 and dot * dot > 0.01 * magnitude_sq * old_sq
    S.center_input_started = None
    S.center_input_previous = (fwd, side)
    return False, bool(crossed)


def remember_center_origin():
    """Read a single sprint velocity snapshot only when the stick first centers."""
    S.center_origin_velocity = None
    pc = player.pc_now()
    if pc is None or not fields.in_sprint(pc):
        return
    pawn = fields.get_pawn(pc)
    if pawn is None:
        return
    try:
        if int(fields.get_physics(pawn)) != 1:
            return
        velocity = fields.get_velocity(pawn)
        S.center_origin_velocity = (float(velocity.X), float(velocity.Y))
    except Exception:
        S.center_origin_velocity = None


def apply_center_cross(fwd, side, magnitude_sq, now):
    """Use the existing guarded event reversal, not the disabled EndSprint hook."""
    try:
        if S.center_origin_velocity is None or not S.gate_sprinting:
            return
        pc = player.pc_now()
        if pc is None or not fields.in_sprint(pc):
            return
        if begin_event_reversal(pc, fwd, side, magnitude_sq, now):
            # Responsive blend only: one short PlayerTick hook, removed on finish.
            hooks.set_hook("center-transition", True, PLAYER_TICK,
                      Type.POST_UNCONDITIONAL, center_transition_tick)
    finally:
        S.center_origin_velocity = None


def force_end_sprint(pc):
    pc.EndSprint()


def write_reversal_velocity(pawn, vx, vy):
    """The only place a direction change writes velocity, after rechecking the state."""
    pc = player.pc_now()
    pi = None if pc is None else fields.get_input(pc)
    # All callers also check weapon/skill/knockback state before calculating a
    # correction. Revalidate this shared output boundary as well.
    if (pc is None or pi is None or not player.same(fields.get_pawn(pc), pawn)
            or not player.same(fields.controller_of(pawn), pc)
            or not fields.in_sprint(pc) or not player.basic_context(pc, pi, pawn)
            or int(fields.get_physics(pawn)) != 1 or not math.isfinite(vx) or not math.isfinite(vy)):
        return False
    fields.get_velocity(pawn).X = vx
    fields.get_velocity(pawn).Y = vy
    return True


def begin_event_reversal(pc, fwd, side, magnitude_sq, now):
    """Start Responsive/Near-instant correction only after a real center crossing."""
    if cfg.direction == VANILLA or S.center_origin_velocity is None:
        return False
    pawn = fields.get_pawn(pc)
    if pawn is None or not magnitude_sq > 0.0001:
        return False
    if foreign_action_skill(pawn) or reversal_blocked(pc, pawn, now):
        return False

    length = math.sqrt(magnitude_sq)
    direction = movement_world_direction(pc, fwd, side, length)
    if direction is None:
        return False
    ox, oy = S.center_origin_velocity
    try:
        cap = float(fields.ground_speed(pawn)) * min(1.0, float(pawn.MaxDesiredSpeed))
    except Exception:
        return False
    speed = math.hypot(ox, oy)
    if speed <= 1.0 or direction[0] * ox + direction[1] * oy >= -speed * 0.1:
        return False
    if cap <= 0.0 or speed > cap * 1.01:
        return False
    speed = min(speed, cap)
    instant_vx, instant_vy = direction[0] * speed, direction[1] * speed

    if cfg.direction == INSTANT:
        write_reversal_velocity(pawn, instant_vx, instant_vy)
        return False

    S.center_transition_origin = (ox, oy)
    S.center_transition_target = direction
    S.center_transition_speed = speed
    S.center_transition_started = now
    return True


def update_event_reversal(pc, now, fwd, side, magnitude_sq):
    """One frame of the 120 ms center-crossing blend. False means it is over."""
    if S.center_transition_origin is None or S.center_transition_target is None:
        return False
    if step_event_reversal(pc, now, fwd, side, magnitude_sq):
        return True
    S.center_transition_origin = S.center_transition_target = None
    return False


def reversal_blocked(pc, pawn, now):
    """Knockback, firing, actions and any other owner of movement cancel a direction change."""
    return bool(
        (S.knockback_until > 0.0 and now < S.knockback_until)
        or S.fire_requested
        or (S.fire_until > 0.0 and float(fields.world_time(fields.get_world(pc))) < S.fire_until)
        or player.interrupted(pc) or player.fast_zoomed(pc, fields.get_weapon(pawn))
        or int(fields.get_physics(pawn)) != 1 or fields.is_crouched(pawn) or fields.wants_crouch(pawn)
        or fields.is_reloading(pawn) or fields.is_ducking(pc) or fields.jump_pressed(pc) or fields.zoom_pending(pc)
        or fields.forces_root_velocity(pawn) or fields.forces_velocity(pawn) or fields.stops_root_motion(pawn))


def foreign_action_skill(pawn):
    # Digi-Jack keeps its skill for the whole deployment, so it is not an interruption.
    skill = fields.action_skill(pawn)
    return skill is not None and str(skill.Class.Name) != "DeathtrapActionSkill"


def step_event_reversal(pc, now, fwd, side, magnitude_sq):
    pawn = fields.get_pawn(pc)
    if pawn is None or not magnitude_sq > 0.0001:
        return False
    ox, oy = S.center_transition_origin
    tx, ty = S.center_transition_target
    direction = movement_world_direction(pc, fwd, side, math.sqrt(magnitude_sq))
    if direction is None or direction[0] * tx + direction[1] * ty < 0.8:
        return False
    if reversal_blocked(pc, pawn, now):
        return False
    try:
        cap = float(fields.ground_speed(pawn)) * min(1.0, float(pawn.MaxDesiredSpeed))
    except Exception:
        return False
    if cap <= 0.0:
        return False

    blend = min(1.0, max(0.0, now - S.center_transition_started) / 0.120)
    speed = min(S.center_transition_speed, cap)
    rx = (1.0 - blend) * ox + blend * tx * speed
    ry = (1.0 - blend) * oy + blend * ty * speed
    magnitude = math.hypot(rx, ry)
    if magnitude > cap:
        rx, ry = rx * cap / magnitude, ry * cap / magnitude
    write_reversal_velocity(pawn, rx, ry)
    return blend < 1.0


def center_transition_tick(obj, args, ret, func):
    """Temporary tick during the 120 ms center-crossing reversal blend."""
    pc = player.local_pc(obj)
    if pc is None or not S.active or S.deathtrap_skill_active or not fields.in_sprint(pc):
        clear_center_transition(remove_hook=False)
        hooks.set_hook("center-transition", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, center_transition_tick)
        return
    pawn = fields.get_pawn(pc)
    pi = fields.get_input(pc)
    if pawn is None or pi is None:
        clear_center_transition(remove_hook=False)
        hooks.set_hook("center-transition", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, center_transition_tick)
        return

    now = time.perf_counter()
    try:
        fwd = float(fields.get_forward(pi))
        side = float(fields.get_strafe(pi))
    except Exception:
        fwd = side = 0.0
    magnitude_sq = fwd * fwd + side * side
    if S.center_transition_origin is not None:
        if not update_event_reversal(pc, now, fwd, side, magnitude_sq):
            hooks.set_hook("center-transition", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, center_transition_tick)


def reversal_from_gate(fwd, side, magnitude_sq, now):
    """Watch raw input cheaply and touch the game only on a real direction reversal."""
    if cfg.direction == VANILLA or not S.gate_sprinting:
        S.reversal.reset()
        S.reversal_last_at = now
        return
    previous_at, S.reversal_last_at = S.reversal_last_at, now
    if previous_at is None:
        S.reversal.observe_raw(fwd, side, magnitude_sq, cfg.direction)
        return
    dt = now - previous_at
    if dt <= 0.0 or dt > 0.1:
        S.reversal.reset()
        S.reversal.observe_raw(fwd, side, magnitude_sq, cfg.direction)
        return
    # The steady state ends here without reading any controller or pawn property
    if not S.reversal.observe_raw(fwd, side, magnitude_sq, cfg.direction):
        return

    pc = player.pc_now()
    if pc is None or not fields.in_sprint(pc):
        S.gate_sprinting = False
        S.reversal.reset()
        return
    pawn = fields.get_pawn(pc)
    if pawn is None or foreign_action_skill(pawn) or reversal_blocked(pc, pawn, now):
        S.reversal.reset()
        return
    unit = movement_world_direction(pc, fwd, side, math.sqrt(magnitude_sq))
    if unit is None:
        S.reversal.reset()
        return
    velocity = fields.get_velocity(pawn)
    cap = float(fields.ground_speed(pawn)) * min(1.0, float(pawn.MaxDesiredSpeed))
    correction = S.reversal.apply(
        unit, (float(velocity.X), float(velocity.Y)), cap, dt, cfg.direction)
    if correction is not None:
        write_reversal_velocity(pawn, *correction)


def allows(obj, args, ret, func):
    """Decide whether the current input may sprint. The only hook BL2 runs every frame, and not in a steady sprint."""
    if not (S.active and cfg.omni):
        return

    pc = player.pc_now()
    pi = None if pc is None else fields.get_input(pc)
    if pi is None:
        return
    input_address = obj._get_address()
    if input_address != pi._get_address():
        return
    if input_address != S.pi_address:
        player.cache_local(pc)

    # BL2 WillowPlayerInput.PlayerInput clears bDuck/bHoldDuck whenever
    # bTryToSprint is consumed and InputAllowsSprint returns True. Omni's
    # omnidirectional gate can otherwise make that true on side/backward
    # input during rapid crouch toggles. Crouch must win over remembered
    # auto-Sprint until the pawn has actually stood up. Only the sprint
    # permission result is blocked; regular crouched movement is untouched.
    pawn = None
    if cfg.assist and S.armed:
        pawn = fields.get_pawn(pc)
        if pawn is None or assist.assist_crouching(pc, pawn) or assist.crouch_sprint_paused():
            return Block, False

    if cfg.precision:
        S.precision.update(pc, obj, enabled=True, strength=cfg.precision_strength)

    # Sprint Assist's pending bTryToSprint must not be consumed while airborne.
    # BL2 otherwise converts it to bWantsToSprint, which can be cleared again if
    # the stick crosses/reaches center before landing. The guard is normally
    # false, so the steady-state hot path pays only this boolean check. While it
    # is true, one cheap Physics read releases it on the first grounded input
    # frame; no permanent PlayerTick or landing watcher is needed.
    if cfg.assist and S.armed and S.assist_airborne_hold and not S.gate_sprinting:
        pc = player.pc_now()
        grounded = assist.assist_grounded(pc)
        if grounded:
            S.assist_airborne_hold = False
            hooks.set_hook(
                "assist-airborne-gate",
                False,
                INPUT_ALLOWS_SPRINT,
                Type.PRE,
                assist.airborne_gate,
            )
        else:
            return Block, False
    # Use the raw movement axis that BL2 snapshots before its later input-context
    # processing. aBaseY can remain non-zero while aForward is
    # temporarily zero during state transitions, so aForward is not a safe gate.
    try:
        fwd = float(fields.get_forward(obj))
        side = float(fields.get_strafe(obj))
    except Exception:
        return Block, False

    magnitude_sq = fwd * fwd + side * side
    moving = magnitude_sq > 0.0001  # equivalent to the established 0.01 input magnitude
    reversal_live = S.gate_sprinting and cfg.direction != VANILLA

    if moving:
        # Avoid even the clock call when both center grace and reversal timing are
        # disabled. With defaults one timestamp services both features.
        if cfg.gap > 0.0 or reversal_live:
            now = time.perf_counter()
        else:
            now = 0.0
        if cfg.gap > 0.0:
            S.gate_last_moving_at = now
        _, crossed = center_event(
            fwd, side, True, now, reversal_live and cfg.gap > 0.0)
        if crossed:
            S.reversal.reset()
            S.reversal_last_at = None
            apply_center_cross(fwd, side, magnitude_sq, now)
        elif reversal_live and S.center_transition_origin is None:
            reversal_from_gate(fwd, side, magnitude_sq, now)
        if S.gate_sprinting:
            steady.bl2_frame(pc, obj)
        return Block, True

    S.steady_frames = 0

    if reversal_live and cfg.gap > 0.0:
        entered, _ = center_event(
            fwd, side, False, time.perf_counter(), True)
        if entered:
            remember_center_origin()
    else:
        center_event(fwd, side, False, 0.0, False)
    # Paused time can outlast the center gap. Give a sprint that was active when
    # the menu opened a bounded grace instead, never a new sprint.
    if assist.pause_sprint_grace(pc):
        return Block, True
    # Preserve reversal history only through the configured center gap. A real
    # stop expires both sprint grace and reversal state.
    if cfg.gap <= 0.0 or S.gate_last_moving_at is None:
        # Sprint Assist can leave bTryToSprint pending while stationary, which
        # makes InputAllowsSprint execute every input frame. Once reversal state
        # has already been cleared, avoid rewriting all of its fields again on
        # every stationary frame.
        if S.reversal_last_at is not None:
            S.reversal.reset()
            S.reversal_last_at = None
        return Block, False

    now = time.perf_counter()
    grace = 0.0 <= now - S.gate_last_moving_at <= cfg.gap
    if not grace:
        S.gate_last_moving_at = None
        S.center_origin_velocity = None
        S.reversal.reset()
        S.reversal_last_at = None
    return Block, grace
