"""Zer0's Execute: keep movement and sprint when the dash ends."""
from __future__ import annotations

import math
import time


from . import assist, fields, gate, player
from .state import S, cfg


def execute_waiting():
    return (S.zero_execute_waiting_cleanup is not None
            and not S.zero_execute_early_ready
            and time.perf_counter() - S.zero_execute_waiting_cleanup[3] < 3.0)


def execute_try_early_handoff(pc, pi, pawn):
    """Release Execute's *mod-owned* sprint hold at native eligibility.

    RestorePlayerMovementPostExecute normally precedes Execute cleanup, and the
    controller, weapon and pawn can allow sprint before that cleanup. The game's
    own permissions decide the transition, not an animation timer. Cleanup's
    PRE/POST velocity preservation still owns the later native zero-reset.
    Called only by the already temporary assist-recovery tick.
    """
    stamp = S.zero_execute_waiting_cleanup
    if stamp is None or S.zero_execute_early_ready:
        return False
    try:
        if (time.perf_counter() - stamp[3] > 3.0
                or pawn is None or pi is None or pc is None
                or pc._get_address() != stamp[1]
                or pawn._get_address() != stamp[2]
                or not player.same(fields.get_pawn(pc), pawn)
                or not player.same(fields.get_input(pc), pi)
                or int(fields.get_physics(pawn)) != 1
                or fields.ignores_movement(pc) or fields.in_cinematic(pc)
                or fields.in_melee(pc)
                or fields.in_shared_action(pc)
                or assist.assist_crouching(pc, pawn)
                or assist.crouch_sprint_paused()
                or not assist.raw_moving(pc, pi=pi)
                or not assist.context(pc, pi=pi, pawn=pawn)):
            return False
        # This skips only the mod's pending Execute *wait flag*, not the
        # game's weapon/action checks or CanSprint. Never force DoSprint.
        if not assist.can_retry(pc, pi=pi, pawn=pawn,
                                 context_validated=True):
            return False
        S.zero_execute_early_ready = True
        # Native Execute zeroes the dash at its end. If movement is still
        # nearly stationary at this now-authorized boundary, let the same
        # conservative, bounded walking reseed prevent a second dead stop.
        if execute_restore_momentum(pc, pi, pawn):
            pass
        return True
    except Exception:
        return False


def execute_restore_momentum(pc, pi, pawn):
    """Conservatively reseed local, grounded movement after Execute zeroes it.

    Source evidence: ExecuteActionSkill.RestorePhysicsPostExecute resets every
    component of Velocity to zero on dash end AND during CleanUpExecute.
    The player's movement is already unlocked by the game's own method. After
    native melee/shared-action locks clear, replace only a *near-zero* horizontal
    velocity with a small input-aligned walking velocity. Native movement then
    owns acceleration and collision from the next physics frame onward.
    No dash physics, falling velocity, sprint permission or input flags change.
    """
    try:
        if (int(fields.get_role(pawn)) != 3  # local authority only; no client prediction writes
                or int(fields.get_physics(pawn)) != 1
                or fields.get_vehicle(pawn) is not None
                or fields.ignores_movement(pc) or fields.in_cinematic(pc)
                or fields.in_melee(pc) or fields.in_shared_action(pc)
                or fields.forces_root_velocity(pawn) or fields.forces_velocity(pawn)
                or fields.stops_root_motion(pawn) or fields.is_injured(pawn) or fields.is_dead(pawn)
                or assist.assist_crouching(pc, pawn)
                or not player.basic_context(pc, pi=pi, pawn=pawn, fire_pose_only=True)):
            return False
        forward, side = float(fields.get_forward(pi)), float(fields.get_strafe(pi))
        magnitude = math.hypot(forward, side)
        if not (math.isfinite(magnitude) and magnitude >= 0.25):
            return False
        velocity = fields.get_velocity(pawn)
        vx, vy = float(velocity.X), float(velocity.Y)
        ground = float(fields.ground_speed(pawn))
        desired = float(pawn.MaxDesiredSpeed)
        speed_cap = ground * min(1.0, max(0.0, desired))
        if not (math.isfinite(speed_cap) and speed_cap > 0.0
                and math.isfinite(vx) and math.isfinite(vy)
                and math.hypot(vx, vy) < speed_cap * 0.06):
            return False
        direction = gate.movement_world_direction(pc, forward, side, magnitude)
        if direction is None:
            return False
        # A modest 30% of vanilla walking speed. Replaces an engine-imposed
        # stop, never carries forward Execute's dash speed or camera direction.
        target = speed_cap * 0.30 * min(1.0, magnitude)
        velocity.X = direction[0] * target
        velocity.Y = direction[1] * target
        return True
    except Exception:
        return False


def final_restore_pre(obj, args, ret, func):
    """Remember *walking* momentum just before Execute cleanup's last reset.

    In the exported ExecuteActionSkill.CleanUpExecute, WeaponActionComplete
    runs BEFORE RestorePhysicsPostExecute sets X/Y to zero. The first dash-end
    reset must stay native. Capture only the cleanup-time, local, grounded
    movement which the player actually regained after the dash.
    """
    S.zero_final_physics_snapshot = None
    if not (S.active and cfg.assist and S.armed):
        return
    try:
        if not obj.bCleaningUpExecute or not obj.bMovementHasBeenRestored:
            return
        pc = player.pc_now()
        if (pc is None or fields.get_pawn(pc) is None or fields.get_input(pc) is None
                or not player.same(obj.MyWillowPC, pc)
                or not player.same(obj.MyWillowPawn, fields.get_pawn(pc))
                or fields.ignores_movement(pc) or fields.in_cinematic(pc)):
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if (int(fields.get_role(pawn)) != 3 or int(fields.get_physics(pawn)) != 1
                or fields.get_vehicle(pawn) is not None
                or assist.assist_crouching(pc, pawn)
                or not assist.raw_moving(pc, pi=pi)
                or not player.basic_context(pc, pi=pi, pawn=pawn, fire_pose_only=True)):
            return
        velocity = fields.get_velocity(pawn)
        vx, vy = float(velocity.X), float(velocity.Y)
        speed = math.hypot(vx, vy)
        ground = float(fields.ground_speed(pawn))
        if (not math.isfinite(speed) or not math.isfinite(ground)
                or ground <= 0.0 or not 0.02 * ground <= speed <= 1.5 * ground):
            return
        S.zero_final_physics_snapshot = (
            obj._get_address(), pc._get_address(), pawn._get_address(),
            vx, vy, time.perf_counter())
    except Exception:
        S.zero_final_physics_snapshot = None


def final_restore_post(obj, args, ret, func):
    """Retain pre-existing on-foot movement after native cleanup zeroed X/Y."""
    saved = S.zero_final_physics_snapshot
    S.zero_final_physics_snapshot = None
    if saved is None:
        return
    try:
        pc = player.pc_now()
        if (pc is None or fields.get_pawn(pc) is None or fields.get_input(pc) is None
                or obj._get_address() != saved[0]
                or pc._get_address() != saved[1]
                or fields.get_pawn(pc)._get_address() != saved[2]
                or time.perf_counter() - saved[5] > 0.15
                or not obj.bCleaningUpExecute
                or fields.ignores_movement(pc) or fields.in_cinematic(pc)):
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if (int(fields.get_role(pawn)) != 3 or int(fields.get_physics(pawn)) != 1
                or fields.get_vehicle(pawn) is not None
                or assist.assist_crouching(pc, pawn)
                or not assist.raw_moving(pc, pi=pi)):
            return
        velocity = fields.get_velocity(pawn)
        vx, vy = float(velocity.X), float(velocity.Y)
        if math.isfinite(vx) and math.isfinite(vy):
            # A nonzero native result must always win. The source-proven
            # cleanup reset writes X/Y=0, but physics is engine-owned.
            if math.hypot(vx, vy) < float(fields.ground_speed(pawn)) * 0.02:
                fields.get_velocity(pawn).X = saved[3]
                fields.get_velocity(pawn).Y = saved[4]
    except Exception:
        pass


def execute_controls_restored(obj, args, ret, func):
    """Mark Execute's initial control return, NOT its last velocity reset."""
    if not (S.active and cfg.assist and S.armed):
        return
    try:
        pc = player.pc_now()
        if (pc is None or fields.get_pawn(pc) is None or fields.get_input(pc) is None
                or not player.same(obj.MyWillowPC, pc)
                or not player.same(obj.MyWillowPawn, fields.get_pawn(pc))
                or not obj.bMovementHasBeenRestored
                or not obj.bAttemptedExecute):
            return
        # Native CleanUpExecute calls this function once more, but the
        # game immediately returns because controls were already restored.
        # Keep the original marker until the final Cleanup POST callback.
        if (S.zero_execute_waiting_cleanup is None
                or time.perf_counter() - S.zero_execute_waiting_cleanup[3] > 3.0):
            S.zero_execute_early_ready = False
            S.zero_execute_waiting_cleanup = (
                obj._get_address(), pc._get_address(),
                fields.get_pawn(pc)._get_address(), time.perf_counter())
        assist.set_try_sprint(fields.get_input(pc), False)
        assist.schedule_assist_recovery(pc)
    except Exception:
        pass


def execute_cleanup_completed(obj, args, ret, func):
    """Restore movement only after final native RestorePhysicsPostExecute."""
    stamp = S.zero_execute_waiting_cleanup
    S.zero_execute_waiting_cleanup = None
    S.zero_execute_early_ready = False
    if not (S.active and cfg.assist and S.armed and stamp is not None):
        return
    try:
        pc = player.pc_now()
        if (pc is None or fields.get_pawn(pc) is None or fields.get_input(pc) is None
                or obj._get_address() != stamp[0]
                or pc._get_address() != stamp[1]
                or fields.get_pawn(pc)._get_address() != stamp[2]
                or not player.same(obj.MyWillowPC, pc)
                or not player.same(obj.MyWillowPawn, fields.get_pawn(pc))
                or time.perf_counter() - stamp[3] > 3.0):
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if not execute_restore_momentum(pc, pi, pawn):
            # Retry from the running recovery tick once the melee guards clear
            S.zero_execute_seed_pending = (
                pc._get_address(), pawn._get_address(),
                time.perf_counter() + 0.24)
        assist.recover_or_schedule(pc)
    except Exception:
        pass
