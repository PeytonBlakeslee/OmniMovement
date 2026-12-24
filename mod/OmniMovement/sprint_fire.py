"""Firing from the hip while sprinting: permission, trigger state and arm pose."""
from __future__ import annotations

import time

from unrealsdk import logging
from unrealsdk.hooks import Block, Type

from . import assist, combat, crosshair, fields, gate, hooks, player, skills, tps, weapon_state
from .fire_pose import DUAL_FIRE_RELEASE_DELAY, firing_pose_context
from .names import (
    CONTINUE, FIRING_STATE, IS_TPS, PLAYER_TICK, START_FIRE, STOP_FIRE, WEAPON_FIRING_END_PATHS
)
from .state import S, cfg


def set_native_hipfire(enabled):
    """Patch sprint continuation and optionally validated sprint initiation.

    Changing between the two restores the owned patch first; if that fails, the
    new one is not applied.
    """
    enabled = bool(enabled and S.active and cfg.hip_fire)
    if not enabled:
        stop_sprint_fire_entry()
        if not S.native_hipfire.restore():
            logging.warning(
                "omnimovement: native hip-fire restore FAILED, restart BL2; "
                + str(S.native_hipfire.last_error)
            )
        S.native_hipfire_active = False
        S.active_fire_entry = False
        return False

    entry_requested = bool(S.requested_fire_entry)
    if S.native_hipfire_active and S.native_hipfire.patched:
        if S.native_hipfire.start_while_firing == entry_requested:
            return True
        if not S.native_hipfire.restore():
            logging.warning("omnimovement: sprint-fire patch could not be changed: "
                            + str(S.native_hipfire.last_error))
            S.native_hipfire_active = False
            S.active_fire_entry = False
            return False

    S.native_hipfire_active = bool(
        S.native_hipfire.apply(start_while_firing=entry_requested)
    )
    S.active_fire_entry = bool(
        S.native_hipfire_active and S.native_hipfire.start_while_firing
    )
    if not S.native_hipfire_active:
        logging.warning(
            "omnimovement: native sprint-fire patch unavailable; using the slower "
            "fallback, and Begin Sprint While Firing is off: "
            + str(S.native_hipfire.last_error)
        )
    return S.native_hipfire_active


def continuation_enter(obj, args, ret, func):
    if S.active and player.is_local_pawn(obj):
        S.continuation_depth += 1


def continuation_leave(obj, args, ret, func):
    if player.is_local_pawn(obj):
        S.continuation_depth = max(0, S.continuation_depth - 1)


def sprint_firing_exclusion(obj, args, ret, func):
    if not (S.active and cfg.hip_fire and S.continuation_depth):
        return
    pc = player.pc_now()
    if pc is None or not fields.in_sprint(pc) or not player.basic_context(pc, fire_pose_only=True):
        return
    pawn = fields.get_pawn(pc)
    weapon = fields.get_weapon(pawn)
    if not player.same(obj, weapon):
        return
    if (
        int(fields.get_physics(pawn)) != 1
        or player.fast_zoomed(pc, weapon)
        or fields.is_ducking(pc)
        or fields.jump_pressed(pc)
        or fields.is_crouched(pawn)
        or fields.wants_crouch(pawn)
        or fields.is_reloading(pawn)
        or fields.forces_root_velocity(pawn)
        or fields.forces_velocity(pawn)
        or fields.stops_root_motion(pawn)
    ):
        return
    return Block, False


def sync_fire_hooks(enable):
    # Native bytecode owns the main-weapon IsFiring exclusion when validated.
    # The sprint-scoped Python hooks are a compatibility fallback.
    enable = bool(
        enable
        and S.active
        and cfg.hip_fire
        and not S.native_hipfire_active
    )
    hooks.set_hook("continue-pre", enable, CONTINUE, Type.PRE, continuation_enter)
    hooks.set_hook("continue-post", enable, CONTINUE, Type.POST_UNCONDITIONAL, continuation_leave)
    hooks.set_hook("firing-exclusion", enable, FIRING_STATE, Type.PRE, sprint_firing_exclusion)
    S.hip_hooks_live = enable
    if not enable:
        # These are temporary sprint-continuation hooks only. Trigger ownership is
        # tracked by the cheap StartFire/StopFire boundary hooks so Sprint Assist
        # can recover correctly even if sprint ends while the trigger is held.
        S.hip_hooks_until = 0.0
        hooks.set_hook("hip-cleanup", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, hip_cleanup_tick)


def sync_fire_input_hooks(enable):
    """Track trigger press/release boundaries without any per-shot callback."""
    enable = bool(enable and S.active)
    hooks.set_hook("start-fire", enable, START_FIRE, Type.PRE, start_fire)
    hooks.set_hook("stop-fire", enable, STOP_FIRE, Type.POST_UNCONDITIONAL, stop_fire)
    if not enable:
        S.fire_requested = False
        S.pose_offhand_requested = False
        S.fire_until = 0.0


def stop_fire_state_recovery():
    hooks.set_hook(
        "fire-state-recovery",
        False,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        fire_state_recovery_tick,
    )


def weapons_still_firing(pc):
    """Use BL2's actual weapon-state functions, not the earlier StopFire input edge."""
    pawn = None if pc is None else fields.get_pawn(pc)
    if pawn is None:
        return False
    for weapon in (fields.get_weapon(pawn), fields.get_offhand(pawn)):
        if weapon is None:
            continue
        try:
            if bool(fields.is_firing(weapon)()):
                return True
        except Exception:
            # If state cannot be resolved, do not consume Sprint Assist's one-shot
            # retry yet. The fallback watcher will try again on the next frame.
            return True
    return False


def rearm_after_fire(pc):
    """Re-arm remembered Sprint only after the weapon truly leaves WeaponFiring."""
    if not (S.active and cfg.assist and S.armed and pc is not None):
        stop_fire_state_recovery()
        return False
    if fields.in_sprint(pc):
        stop_fire_state_recovery()
        return True
    pi = fields.get_input(pc)
    if pi is None:
        stop_fire_state_recovery()
        return False
    if S.fire_requested or weapons_still_firing(pc):
        assist.set_try_sprint(pi, False)
        return False
    if S.deathtrap_skill_active:
        stop_fire_state_recovery()
        skills.schedule_deathtrap_recovery(pc)
        return False
    stop_fire_state_recovery()
    # Action/weapon state may still be blocked (e.g. melee while a deployed
    # skill stays active); never prematurely consume BL2's one-shot request.
    return assist.recover_or_schedule(pc)


def fire_state_recovery_tick(obj, args, ret, func):
    """Fallback only if WeaponFiring.EndState cannot be hooked on this install."""
    pc = player.local_pc(obj)
    if pc is None or not (S.active and cfg.assist and S.armed):
        stop_fire_state_recovery()
        return
    if S.fire_requested:
        stop_fire_state_recovery()
        return
    rearm_after_fire(pc)


def schedule_fire_state_recovery():
    if not (S.active and cfg.assist and S.armed):
        stop_fire_state_recovery()
        return
    hooks.set_hook(
        "fire-state-recovery",
        True,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        fire_state_recovery_tick,
    )


def weapon_firing_ended(obj, args, ret, func):
    """Exact native state boundary: StopFire can precede this on automatic guns."""
    if not (S.active and weapon_state.weapon_belongs_to_local(obj)):
        return
    pc = player.pc_now()
    if pc is None or S.fire_requested:
        return
    rearm_after_fire(pc)


def sync_weapon_firing_end_hook(enable):
    enable = bool(enable and S.active and cfg.assist)
    if not enable:
        current = S.hooks.get("weapon-firing-end")
        if current is not None:
            hooks.set_hook(
                "weapon-firing-end",
                False,
                current[0],
                current[1],
                weapon_firing_ended,
            )
        S.weapon_firing_end_available = False
        stop_fire_state_recovery()
        return

    if "weapon-firing-end" in S.hooks:
        S.weapon_firing_end_available = True
        return

    S.weapon_firing_end_available = False
    for path in WEAPON_FIRING_END_PATHS:
        if hooks.set_optional_hook(
            "weapon-firing-end",
            True,
            path,
            Type.POST,
            weapon_firing_ended,
        ):
            S.weapon_firing_end_available = True
            break


def pose_reload_active(pawn):
    """Check both held weapons at pose boundaries, including mid-reload enable."""
    if fields.is_reloading(pawn):
        return True
    offhand = fields.get_offhand(pawn)
    if offhand is None and not S.pose_reload_addresses:
        return False
    try:
        weapons = tuple(w for w in (fields.get_weapon(pawn), offhand) if w is not None)
        live_addresses = {int(w._get_address()) for w in weapons}
        S.pose_reload_addresses.intersection_update(live_addresses)
        return bool(S.pose_reload_addresses)
    except Exception:
        return True  # Unknown dual-wield reload state cannot justify a pose edit.


def fire_pose_eligible(pc, pawn, weapon, *, interrupted, zoomed):
    return bool(
        cfg.hip_fire
        and fields.in_sprint(pc)
        and fields.pawn_sprinting(pawn)
        and int(fields.get_physics(pawn)) in (1, 2)
        and weapon is not None
        and not interrupted
        and not zoomed
        and not fields.zoom_pending(pc)
        and not fields.is_crouched(pawn)
        and not fields.wants_crouch(pawn)
        and (not pose_reload_active(pawn) or combat.opposite_hand_fire_during_reload(pc, pawn))
        and not fields.is_injured(pawn)
        and not fields.is_dead(pawn)
        and not fields.forces_root_velocity(pawn)
        and not fields.forces_velocity(pawn)
        and not fields.stops_root_motion(pawn)
        and not fields.in_cinematic(pc)
        and not fields.ignores_movement(pc)
        and (tps.tps_on_foot(pc, fields.get_input(pc), pawn) if IS_TPS else firing_pose_context(pc, pawn, fields.get_input(pc)))
    )


def ready_gunzerk_hand_can_fire_during_swap(pc, pawn):
    """One hand's equip must not suppress the other hand's firing pose."""
    try:
        main, offhand = fields.get_weapon(pawn), fields.get_offhand(pawn)
        if (main is None or offhand is None or not S.combat_fire_mask
                or str(fields.get_context(fields.get_input(pc))) != "Gunzerking"
                or fields.throws_grenade(pc) or fields.in_melee(pc)
                or fields.in_shared_action(pc)):
            return False
        main_ready = crosshair.weapon_ready(main)
        offhand_ready = crosshair.weapon_ready(offhand)
        if main_ready == offhand_ready:
            return False
        offhand_bit = 1 if fields.gunzerk_hands_swapped(pc) else 2
        return bool(S.combat_fire_mask & (offhand_bit if offhand_ready else 3 ^ offhand_bit))
    except Exception:
        return False


def update_fire_pose(pc, *, firing, now, interrupted=None, zoomed=None):
    pawn = fields.get_pawn(pc)
    weapon = None if pawn is None else fields.get_weapon(pawn)
    if pawn is None:
        S.fire_pose.restore()
        return
    if interrupted is None:
        interrupted = player.interrupted(pc)
    if interrupted and firing and ready_gunzerk_hand_can_fire_during_swap(pc, pawn):
        interrupted = False
    if zoomed is None:
        zoomed = player.fast_zoomed(pc, weapon)
    eligible = fire_pose_eligible(
        pc, pawn, weapon, interrupted=interrupted, zoomed=zoomed
    )
    S.fire_pose.update(pc, eligible=eligible, firing=firing, now=now)


def stop_pose_reload_retry():
    S.pose_reload_retry = 0
    hooks.set_hook("pose-reload-retry", False, PLAYER_TICK, Type.POST_UNCONDITIONAL,
              pose_reload_retry_tick)


def pose_reload_retry_tick(obj, args, ret, func):
    pc = player.local_pc(obj)
    if (pc is None or not S.active or not cfg.hip_fire or not fields.in_sprint(pc)
            or not pose_fire_requested() or S.pose_reload_retry <= 0):
        stop_pose_reload_retry()
        return
    pawn = fields.get_pawn(pc)
    other_hand = pawn is not None and combat.opposite_hand_fire_during_reload(pc, pawn)
    if S.pose_reload_addresses and not other_hand:
        stop_pose_reload_retry()
        return
    S.pose_reload_retry -= 1
    if pawn is not None and (not fields.is_reloading(pawn) or other_hand):
        update_fire_pose(pc, firing=True, now=float(fields.world_time(fields.get_world(pc))))
        if S.fire_pose.aliases_active:
            stop_pose_reload_retry()
    if S.pose_reload_retry <= 0:
        stop_pose_reload_retry()


def pose_reload_begin(obj, args, ret, func):
    if not (S.active and cfg.hip_fire and weapon_state.weapon_belongs_to_local(obj)):
        return
    S.pose_reload_addresses.add(obj._get_address())
    stop_pose_reload_retry()
    pc = player.pc_now()
    if pc is not None and fields.in_sprint(pc) and combat.opposite_hand_fire_during_reload(pc, fields.get_pawn(pc)):
        update_fire_pose(pc, firing=True, now=float(fields.world_time(fields.get_world(pc))))
        return
    S.fire_pose.restore()


def pose_reload_end_retry():
    S.pose_reload_retry = 60
    hooks.set_hook("pose-reload-retry", True, PLAYER_TICK, Type.POST_UNCONDITIONAL,
              pose_reload_retry_tick)


def pose_reload_end(obj, args, ret, func):
    try:
        address = obj._get_address()
    except Exception:
        return
    if address not in S.pose_reload_addresses:
        return
    S.pose_reload_addresses.discard(address)
    pc = player.pc_now()
    if not (S.active and cfg.hip_fire and pose_fire_requested()
            and (not S.pose_reload_addresses or (pc is not None and fields.get_pawn(pc) is not None
                 and combat.opposite_hand_fire_during_reload(pc, fields.get_pawn(pc))))):
        return
    pose_reload_end_retry()


def pose_fire_requested():
    """A dual-wield pose remains active until both fire inputs are released."""
    if S.fire_requested:
        return True
    if not S.pose_offhand_requested:
        return False
    pc = player.pc_now()
    pawn = None if pc is None else fields.get_pawn(pc)
    if pawn is None or fields.get_offhand(pawn) is None:
        S.pose_offhand_requested = False
        return False
    return True


def hip_cleanup_tick(obj, args, ret, func):
    """Short-lived cleanup tick used only after hip-fire release."""
    pc = player.local_pc(obj)
    if pc is None:
        return
    if not (S.active and cfg.hip_fire and fields.in_sprint(pc)):
        S.fire_pose.restore()
        sync_fire_hooks(False)
        return

    # If another fire press happened before the release blend completed, the
    # StartFire event owns the pose again and no cleanup tick is needed.
    if pose_fire_requested():
        hooks.set_hook("hip-cleanup", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, hip_cleanup_tick)
        return

    now = float(fields.world_time(fields.get_world(pc)))
    if S.pose_release_at and now >= S.pose_release_at:
        update_fire_pose(pc, firing=False, now=now)
        S.pose_release_at = 0.0

    if S.hip_hooks_live and now >= S.hip_hooks_until:
        sync_fire_hooks(False)
        return

    if not S.pose_release_at and not S.hip_hooks_live:
        hooks.set_hook("hip-cleanup", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, hip_cleanup_tick)


def schedule_hip_cleanup():
    hooks.set_hook(
        "hip-cleanup",
        True,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        hip_cleanup_tick,
    )


def stop_sprint_fire_entry():
    S.sprint_fire_entry_remaining = 0
    hooks.set_hook("sprint-fire-entry", False, PLAYER_TICK,
              Type.POST_UNCONDITIONAL, sprint_fire_entry_tick)


def sprint_fire_entry_tick(obj, args, ret, func):
    """Raise the pose for a sprint that starts while firing. Stops after a few ticks."""
    pc = player.local_pc(obj)
    if pc is None:
        return
    if not (
        S.active and cfg.hip_fire and fields.in_sprint(pc) and pose_fire_requested()
        and S.sprint_fire_entry_remaining > 0
    ):
        stop_sprint_fire_entry()
        return
    S.sprint_fire_entry_remaining -= 1
    update_fire_pose(pc, firing=True, now=float(fields.world_time(fields.get_world(pc))))
    if S.fire_pose.aliases_active:
        stop_sprint_fire_entry()
    elif S.sprint_fire_entry_remaining <= 0:
        stop_sprint_fire_entry()


def sprint_fire_entry(pc, *, after_equip=False):
    """Event-only transition coordination; retain native BL2 arms animation."""
    if not (
        S.active and (S.active_fire_entry or after_equip)
        and cfg.hip_fire and (pose_fire_requested() or weapons_still_firing(pc))
    ):
        return
    gate.clear_direction()
    now = float(fields.world_time(fields.get_world(pc)))
    sync_fire_hooks(True)
    update_fire_pose(pc, firing=True, now=now)
    if not S.fire_pose.aliases_active and pose_fire_requested():
        S.sprint_fire_entry_remaining = 6
        hooks.set_hook("sprint-fire-entry", True, PLAYER_TICK,
                  Type.POST_UNCONDITIONAL, sprint_fire_entry_tick)


def start_fire(obj, args, ret, func):
    pc = player.local_pc(obj)
    if not (S.active and pc is not None):
        return
    mode = int(args.FireModeNum)
    combat.combat_fire_edge(pc, mode, True)
    if mode == 1:
        pawn = fields.get_pawn(pc)
        if pawn is None or fields.get_offhand(pawn) is None:
            # Native zoom state may not be set yet when StartFire synchronously
            # ends sprint. Remember only the local ADS-entry edge briefly.
            if pawn is not None and fields.in_sprint(pc) and cfg.assist and S.armed:
                try:
                    if not player.fast_zoomed(pc, fields.get_weapon(pawn)):
                        S.ads_sprint_edge = (pc._get_address(), time.perf_counter() + 0.25)
                except Exception:
                    pass
            return  # Normal alternate fire is ADS, not a second firing hand.
        S.pose_offhand_requested = True
        S.pose_release_at = 0.0
        if cfg.hip_fire and fields.in_sprint(pc):
            now = float(fields.world_time(fields.get_world(pc)))
            S.hip_hooks_until = now + 0.20
            sync_fire_hooks(True)
            update_fire_pose(pc, firing=True, now=now)
            if (not S.fire_pose.aliases_active
                    and combat.opposite_hand_fire_during_reload(pc, pawn)):
                pose_reload_end_retry()
        return
    if mode != 0:
        return

    S.fire_requested = True
    S.pose_release_at = 0.0
    stop_fire_state_recovery()
    if cfg.assist and fields.get_input(pc) is not None and not fields.in_sprint(pc):
        if S.active_fire_entry and S.armed:
            # Preserve the remembered request while the trigger remains held.
            # Existing native CanSprint and bounded assist retry still own admission.
            assist.recover_or_schedule(pc)
        else:
            assist.set_try_sprint(fields.get_input(pc), False)

    if cfg.hip_fire and fields.in_sprint(pc):
        gate.clear_direction()
        now = float(fields.world_time(fields.get_world(pc)))
        S.hip_hooks_until = now + 0.20
        sync_fire_hooks(True)
        update_fire_pose(pc, firing=True, now=now)
        if (fields.get_pawn(pc) is not None and not S.fire_pose.aliases_active
                and combat.opposite_hand_fire_during_reload(pc, fields.get_pawn(pc))):
            pose_reload_end_retry()


def stop_fire(obj, args, ret, func):
    pc = player.local_pc(obj)
    if not (S.active and pc is not None):
        return
    mode = int(args.FireModeNum)
    combat.combat_fire_edge(pc, mode, False)
    if S.pose_reload_addresses and S.fire_pose.aliases_active:
        update_fire_pose(pc, firing=bool(S.combat_fire_mask), now=float(fields.world_time(fields.get_world(pc))))
    if mode == 1:
        was_requested = S.pose_offhand_requested
        S.pose_offhand_requested = False
        if not was_requested or pose_fire_requested():
            return
        if S.sprint_fire_entry_remaining:
            stop_sprint_fire_entry()
        if cfg.hip_fire and fields.in_sprint(pc):
            now = float(fields.world_time(fields.get_world(pc)))
            S.pose_release_at = now + DUAL_FIRE_RELEASE_DELAY
            S.hip_hooks_until = max(S.hip_hooks_until, S.pose_release_at)
            schedule_hip_cleanup()
        return
    if mode != 0:
        return

    S.fire_requested = False
    if S.sprint_fire_entry_remaining and not pose_fire_requested():
        stop_sprint_fire_entry()
    now = float(fields.world_time(fields.get_world(pc)))
    # Keep a short post-shot reversal guard without paying a Python
    # callback for every AddWeaponKick on automatic weapons.
    S.fire_until = now + 0.15

    if cfg.hip_fire and (S.hip_hooks_live or fields.in_sprint(pc)) and not pose_fire_requested():
        delay = DUAL_FIRE_RELEASE_DELAY if fields.get_pawn(pc) is not None and fields.get_offhand(fields.get_pawn(pc)) is not None else 0.18
        S.pose_release_at = now + delay
        S.hip_hooks_until = max(S.hip_hooks_until, S.pose_release_at)
        schedule_hip_cleanup()
    else:
        S.pose_release_at = 0.0

    if cfg.assist and S.armed and not fields.in_sprint(pc) and fields.get_input(pc) is not None:
        # StopFire is an input-release edge, not the end of WeaponFiring.
        # CanSprint may also be patched for sprint entry; wait for the actual
        # weapon-state boundary rather than assuming sprint is eligible.
        if S.deathtrap_skill_active:
            skills.schedule_deathtrap_recovery(pc)
        elif weapons_still_firing(pc):
            assist.set_try_sprint(fields.get_input(pc), False)
            if not S.weapon_firing_end_available:
                schedule_fire_state_recovery()
        else:
            rearm_after_fire(pc)
