"""The Pre-Sequel: firing while sprinting."""
from __future__ import annotations

import time

import unrealsdk
from unrealsdk.hooks import Block, Type, Unset

from . import fields, hooks, player, sprint_fire, tps
from .names import IS_TPS, TPS_SKILL_PERMISSION
from .state import S, cfg


def firing(pc, pawn):
    if fields.wants_fire(pc):
        return True
    return any(weapon is not None and fields.is_firing(weapon)()
               for weapon in (fields.get_weapon(pawn), fields.get_offhand(pawn)))


def fire_pose_frame(pc, pi, pawn):
    """Apply the shared first-person firing pose while TPS owns a local sprint."""
    try:
        if not (fields.in_sprint(pc) and tps.ground_context(pc, pi, pawn)):
            S.fire_pose.restore()
            return
        weapon, shooting = fields.get_weapon(pawn), firing(pc, pawn)
        if shooting:
            S.tps_fired_at = time.monotonic()
        elif S.fire_pose.idle(pawn):
            return
        sprint_fire.update_fire_pose(pc, firing=shooting, now=float(fields.world_time(fields.get_world(pc))),
                          interrupted=tps.combat_transition_busy(pc, pawn),
                          zoomed=player.fast_zoomed(pc, weapon))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        S.fire_pose.restore()


def start_fire(obj, args, ret, func):
    """Prepare the shared first-person pose before the native first shot."""
    tps.forget_frame()
    if not (IS_TPS and S.active and cfg.hip_fire):
        return
    try:
        pc = tps.local_player()
        if (pc is None or not player.same(obj, pc)
                or int(args.FireModeNum) not in (0, 1) or not fields.in_sprint(pc)):
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        offhand = int(args.FireModeNum) == 1
        if offhand and (pawn is None or fields.get_offhand(pawn) is None):
            return
        if (pawn is None or pi is None or fields.get_weapon(pawn) is None
                or not tps.ground_context(pc, pi, pawn)
                or tps.combat_transition_busy(pc, pawn)
                or player.fast_zoomed(pc, fields.get_weapon(pawn))):
            return
        sprint_fire.update_fire_pose(pc, firing=True, now=float(fields.world_time(fields.get_world(pc))),
                          interrupted=False, zoomed=False)
        if offhand:
            S.fire_pose.prepare_offhand(pc)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def skill_permission(obj, args, ret, func):
    """Use TPS's native sprint-fire capability query, without granting a skill."""
    if not (IS_TPS and S.active and cfg.hip_fire):
        return
    if ret is not Unset and not isinstance(ret, Unset):
        return
    try:
        pc = tps.local_player()
        if pc is None:
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if pawn is None or pi is None or not player.same(obj, pawn) or not player.same(fields.controller_of(pawn), pc):
            return
        sprinting = bool(fields.in_sprint(pc))
        if not sprinting:
            if not S.requested_fire_entry:
                return
            if not (fields.wants_fire(pc) or fields.fire_delayed(pc) or
                    (fields.get_weapon(pawn) is not None and fields.is_firing(fields.get_weapon(pawn))())):
                return
        if not tps.ground_context(pc, pi, pawn, allow_airborne_continuation=sprinting):
            return
        if int(fields.sprint_disabled(pc)) > 0 or fields.is_deleted(pawn) or fields.get_weapon(pawn) is None:
            return
        if fields.zoom_pending(pc) or player.fast_zoomed(pc, fields.get_weapon(pawn)):
            return
        if tps.combat_transition_busy(pc, pawn):
            return
        # Native CanSprint/CanContinueSprinting still decide every other gate.
        # No skill object, skill points, animation node, or fire state is written.
        return Block, True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def sync_skill_hooks(enabled):
    skill_ok = hooks.set_optional_hook("tps-skill-permission", enabled,
                                  TPS_SKILL_PERMISSION, Type.PRE, skill_permission)
    return bool(enabled and skill_ok)


def weapon_allows_sprint(obj, args, ret, func):
    """Fallback without the skill query: relax only the native hip-fire sprint veto.

    TPS's exported WeaponAllowsSprinting body returns false for main-weapon
    zoom or firing/fire-delay without the corresponding native skill. This
    handler can grant permission for the latter case only after authenticating
    the *exact* local pawn and equipped weapon. Never patch executable script,
    interfere with native StartFire/StopFire, or bypass CanSprint's other gates.

    Another hook's explicit return override is not ours to replace.
    """
    if not (IS_TPS and S.active and cfg.hip_fire):
        return
    if ret is not Unset and not isinstance(ret, Unset):
        return
    try:
        pc = tps.local_player()
        if pc is None:
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if pawn is None or pi is None or not player.same(obj, pawn):
            return
        if not tps.ground_context(pc, pi, pawn):
            return
        if not (bool(fields.in_sprint(pc)) or bool(S.requested_fire_entry) or (cfg.assist and S.tps_assist_armed)):
            return
        weapon = args.TheWeapon
        if weapon is None or not any(
            held is not None and player.same(weapon, held)
            for held in (fields.get_weapon(pawn), fields.get_offhand(pawn), *tps.extra_weapons(pawn))
        ):
            return
        # The native helper refuses sprint for zoom or the active firing gate.
        # Never permit ADS, including zoomed offhand or held ADS state.
        if bool(fields.is_zoomed(pc)()) or bool(fields.weapon_zoomed(weapon)()):
            return
        # TPS WeaponAllowsSprinting vetoes on bFireDelay independently of
        # bWantsToFire. A delayed shot can outlive its trigger edge; retain
        # sprint permission through that native delay as well.
        if not (bool(fields.is_firing(weapon)()) or bool(fields.fire_delayed(pc))):
            return
        if tps.combat_transition_busy(pc, pawn):
            if not tps.weapon_movement_exception(pc, pawn, weapon):
                return
        # Other native gates remain evaluated by CanSprint/CanContinueSprinting.
        # If this callback cannot establish every prerequisite, it passes through.
        return Block, True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def weapon_transition_permission(obj, args, ret, func):
    """Only movement permission, not the CanFireWhileSprintingSkill query."""
    if not (IS_TPS and S.active and cfg.hip_fire and cfg.omni):
        return
    if ret is not Unset and not isinstance(ret, Unset):
        return
    try:
        pc = tps.local_player()
        if pc is None or not player.same(obj, fields.get_pawn(pc)):
            return
        pawn = fields.get_pawn(pc)
        # weapon_movement_exception can only say yes to a delayed shot or an extra gun
        if not fields.fire_delayed(pc) and not tps.extra_weapons(pawn):
            return
        w = args.TheWeapon
        if w is None or not any(player.same(w, v) for v in (fields.get_weapon(pawn), fields.get_offhand(pawn), *tps.extra_weapons(pawn))):
            return
        if (not tps.ground_context(pc, fields.get_input(pc), pawn) or tps.menu_or_motion_lock(pc, pawn)
                or int(fields.sprint_disabled(pc)) > 0 or fields.zoom_pending(pc) or fields.is_zoomed(pc)()):
            return
        if tps.weapon_movement_exception(pc, pawn, w):
            return Block, True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def sprint_fire_gate(obj, args, ret, func, *, entry):
    """TPS outer-gate fallback when the nested final weapon check is insufficient.

    CanSprint/CanContinueSprinting have different script bodies from BL2.
    Preserve their non-fire predicates and the existing mod context guards;
    override only a live, locally held weapon firing/fire-delay exclusion.
    No script-memory, velocity, weapon, or sprint-state writes.
    """
    if not (IS_TPS and S.active and cfg.hip_fire):
        return
    if ret is not Unset and not isinstance(ret, Unset):
        return
    try:
        pc = tps.local_player()
        if pc is None:
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if pawn is None or pi is None or not player.same(obj, pawn) or not player.same(fields.controller_of(pawn), pc):
            return
        if entry:
            if fields.in_sprint(pc) or not S.requested_fire_entry:
                return
            if fields.class_definition(pc) is None or fields.class_definition(pc).SprintSettings is None or fields.in_melee(pc):
                return
        elif not fields.in_sprint(pc):
            return
        weapons = tuple(w for w in (fields.get_weapon(pawn), fields.get_offhand(pawn),
                                    *tps.extra_weapons(pawn)) if w is not None)
        if not weapons or not (fields.fire_delayed(pc) or any(bool(fields.is_firing(w)()) for w in weapons)):
            return
        if (not tps.ground_context(pc, pi, pawn, allow_airborne_continuation=not entry)
                or int(fields.sprint_disabled(pc)) > 0 or fields.is_deleted(pawn) or fields.is_dead(pawn)
                or (fields.is_injured(pawn) and not pawn.bCanSprintWhileInjured)
                or fields.is_ducking(pc) or int(fields.get_physics(pawn)) == 3
                or tps.combat_transition_busy(pc, pawn)
                or fields.zoom_pending(pc)):
            return
        if any(bool(fields.weapon_zoomed(w)()) for w in weapons):
            return
        return Block, True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def continue_sprint_fire(obj, args, ret, func):
    return sprint_fire_gate(obj, args, ret, func, entry=False)


def enter_sprint_fire(obj, args, ret, func):
    return sprint_fire_gate(obj, args, ret, func, entry=True)


def fire_blend_ready(obj, args, ret, func):
    """Work around a sprint-fire blend that never becomes ready.

    Native StartFire defers repeated shots until this *presentation* predicate
    becomes true. TPS can indefinitely defer a held shot while the mod keeps
    sprint permission open. Grant readiness only for genuine local grounded
    sprint hip-fire. Native StartFire, weapon permission/reload and fire delay
    are left in control. No animation nodes, velocity or fire state are written.
    """
    if not (IS_TPS and S.active and cfg.hip_fire):
        return
    if ret is not Unset and not isinstance(ret, Unset):
        return
    try:
        pc = tps.local_player()
        if pc is None or not player.same(obj, pc):
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if pawn is None or pi is None or not tps.ground_context(pc, pi, pawn):
            return
        if not (bool(fields.in_sprint(pc)) and bool(fields.wants_fire(pc))):
            return
        weapon = fields.get_weapon(pawn)
        if weapon is None or bool(fields.is_zoomed(pc)()) or bool(fields.weapon_zoomed(weapon)()):
            return
        if tps.combat_transition_busy(pc, pawn):
            return
        # The redirected firing pose needs native animation evaluation
        # before the first shot. Bounded readiness preserves native fire dispatch.
        if fields.sprint_fire_nodes(pawn) and pawn.AbleToFireWhileSprintingSkill is not None:
            with unrealsdk.hooks.prevent_hooking_direct_calls():
                if pawn.CanFireWhileSprintingSkill():
                    return  # learned native skill owns its native readiness
        return Block, S.fire_pose.ready_for_shot(pc)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return
