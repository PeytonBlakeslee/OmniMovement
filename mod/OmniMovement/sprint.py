"""The start and end of a sprint, and walking accuracy while sprinting."""
from __future__ import annotations

import math
import time

import unrealsdk
from unrealsdk.hooks import Block, Type

from . import (
    assist, combat, equip, fields, gate, hooks, lifecycle, player, sprint_fire, weapon_state, zer0,
)
from .names import ATTRIBUTE_MODIFIER, INPUT_ALLOWS_SPRINT, IS_TPS, PLAYER_TICK
from .state import S, cfg


def action_skid_tick(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is None:
        S.action_skid.restore()
    else:
        S.action_skid.update(pc)
    if S.action_skid.owner is None:
        hooks.set_hook("action-skid-tick", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, action_skid_tick)


def schedule_action_skid_tick():
    if S.action_skid.owner is not None:
        hooks.set_hook(
            "action-skid-tick",
            True,
            PLAYER_TICK,
            Type.POST_UNCONDITIONAL,
            action_skid_tick,
        )


def begin_sprint(obj, args, ret, func):
    if not S.active or player.local_pc(obj) is None:
        return
    if cfg.baseline:
        if not obj.bInSprintState:
            S.suppressed.clear()
        S.sprint_depth += 1
        hooks.set_hook(
            "accuracy-scope",
            True,
            ATTRIBUTE_MODIFIER,
            Type.PRE,
            accuracy_modifier,
        )


def close_accuracy_scope():
    S.sprint_depth = max(0, S.sprint_depth - 1)
    if S.sprint_depth == 0:
        hooks.set_hook("accuracy-scope", False, ATTRIBUTE_MODIFIER, Type.PRE, accuracy_modifier)


def began_sprint(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is None:
        return
    S.gate_sprinting = True
    S.assist_airborne_hold = False
    hooks.set_hook(
        "assist-airborne-gate",
        False,
        INPUT_ALLOWS_SPRINT,
        Type.PRE,
        assist.airborne_gate,
    )
    close_accuracy_scope()
    if cfg.assist and fields.get_input(pc) is not None:
        # Pending intent is only needed while waiting to (re)enter sprint.
        assist.stop_assist_recovery()
        assist.set_try_sprint(fields.get_input(pc), False)
    lifecycle.sync_sprint_hooks(pc)
    if S.active_fire_entry and cfg.hip_fire:
        sprint_fire.sprint_fire_entry(pc)


def accuracy_modifier(obj, args, ret, func):
    if (
        not S.active
        or not cfg.baseline
        or S.restoring
        or not S.sprint_depth
    ):
        return

    pc = player.pc_now()
    if pc is None:
        return

    name = str(obj.Name)
    if (
        name not in S.accuracy_rules
        or str(obj._path_name()) != "D_Attributes.AccuracyResourcePool." + name
        or not (player.same(args.Context, fields.accuracy_pool(pc).Data) or
                (IS_TPS and args.Context is not None and player.same(args.Context, getattr(getattr(pc, "OffHandAccuracyPool", None), "Data", None))))
        or int(args.Modifier.Type) != 2
    ):
        return

    # Retain the established BL2 modifier values in both games. Matching
    # the attribute and modifier type alone can also remove a differently
    # sized bonus/penalty. Unknown TPS values remain native until verified.
    modifier_value = float(args.Modifier.Value)
    if not (-0.001 <= modifier_value - S.accuracy_rules[name] <= 0.001):
        return

    if IS_TPS:
        # Earned native sprint-fire skill owns its native accuracy behavior.
        # The Omni permission hook must not be mistaken for an earned skill.
        try:
            with unrealsdk.hooks.prevent_hooking_direct_calls():
                if fields.get_pawn(pc).AbleToFireWhileSprintingSkill is not None and fields.get_pawn(pc).CanFireWhileSprintingSkill():
                    return
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return  # unreadable native skill: preserve engine modifiers
        # Also require the local TPS class to declare the matching sprint effect.
        try:
            if not any(player.same(effect.AttributeToModify, obj)
                       and int(effect.ModifierType) == int(args.Modifier.Type)
                       for effect in fields.class_definition(pc).SprintSettings.AttributeEffects):
                return
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return

    if any(all(player.same(ref(), value) for ref, value in zip(refs,
               (pc, obj, args.Context, args.Modifier))) for refs in S.suppressed):
        return Block, True
    S.suppressed.append(
        tuple(
            unrealsdk.unreal.WeakPointer(x)
            for x in (pc, obj, args.Context, args.Modifier)
        )
    )
    return Block, True


def restore_baseline():
    if not S.suppressed:
        return
    S.restoring = True
    try:
        for refs in S.suppressed:
            owner, attr, context, modifier = (r() for r in refs)
            if owner is None or attr is None or context is None or modifier is None:
                continue
            if owner.bInSprintState and any(
                player.same(entry.Modifier, modifier)
                and player.same(entry.Context, context)
                and player.same(entry.Attribute, attr)
                for entry in owner.SprintModifiers
            ):
                with unrealsdk.hooks.prevent_hooking_direct_calls():
                    attr.AddAttributeModifier(
                        Context=context,
                        Modifier=modifier,
                        bSuppressNotify=False,
                    )
    finally:
        S.restoring = False
        S.suppressed.clear()


def input_sprint_exit_skid(pc, pawn, weapon, now):
    """Recognize ADS or an input stop without changing native movement state."""
    if not (S.active and cfg.omni and cfg.assist and S.armed and pawn is not None):
        return False
    try:
        if (not player.basic_context(pc, pawn=pawn, fire_pose_only=True)
                or int(fields.get_physics(pawn)) != 1 or fields.get_vehicle(pawn) is not None
                or fields.is_ducking(pc) or fields.jump_pressed(pc) or fields.is_crouched(pawn)
                or fields.wants_crouch(pawn) or fields.forces_root_velocity(pawn)
                or fields.forces_velocity(pawn) or fields.stops_root_motion(pawn)
                or S.knockback_until > now or player.interrupted(pc)):
            return False
        pi = fields.get_input(pc)
        if pi is None:
            return False
        fwd, side = float(fields.get_forward(pi)), float(fields.get_strafe(pi))
        if not (math.isfinite(fwd) and math.isfinite(side)):
            return False
        edge = S.ads_sprint_edge
        aiming = bool(player.fast_zoomed(pc, weapon) or (
            edge is not None and edge[0] == pc._get_address() and now <= edge[1]))
        return aiming or fwd * fwd + side * side <= 0.0001
    except Exception:
        return False


def ended_sprint(obj, args, ret, func):
    S.precision.restore()
    pc = player.local_pc(obj)
    if pc is None:
        return

    S.gate_sprinting = False
    if S.sprint_fire_entry_remaining:
        sprint_fire.stop_sprint_fire_entry()
    gate.clear_center_transition()
    pawn = fields.get_pawn(pc)
    weapon = None if pawn is None else fields.get_weapon(pawn)
    transitioning = weapon_state.has_weapon_transition(pc)
    if not transitioning and not S.weapon_state_events_complete and weapon is not None:
        try:
            transitioning = bool(fields.put_down(weapon) or fields.is_equipping(weapon)())
        except Exception:
            transitioning = bool(fields.put_down(weapon))

    # Ordinary and overridden melee can request an EndSprint before the
    # action flag is set (or after it has just been cleared). Include the short
    # local melee-dispatch edge instead of relying on a character-specific flag.
    recent_nonforward_melee = (
        S.melee_nonforward_controller == pc._get_address()
        and 0 <= time.perf_counter() - S.melee_nonforward_event_at <= 0.35
        and combat.moving_nonforward_on_foot(pc)
    )
    # Starting Decepti0n uses the same native EndSprint camera skid as a
    # manual stop. The game continues to own actual velocity and skill cast,
    # but this action-triggered lurch can look like a second movement stall.
    # Only cancel the *current* native lurch during the short, local cast edge.
    cast_edge = S.zero_deception_cast_edge
    if cast_edge is not None:
        S.zero_deception_cast_edge = None
        if (cast_edge[0] == pc._get_address()
                and time.perf_counter() <= cast_edge[1]
                and S.active and cfg.omni and pawn is not None
                and int(fields.get_physics(pawn)) == 1):
            S.action_skid.cancel(pc)
            schedule_action_skid_tick()

    if (
        S.active
        and cfg.omni
        and pawn is not None
        and player.basic_context(pc)
        and int(fields.get_physics(pawn)) == 1
        and (fields.throws_grenade(pc) or transitioning or S.deathtrap_skill_active
             or recent_nonforward_melee or (fields.in_melee(pc) and combat.moving_nonforward_on_foot(pc)))
    ):
        # Deathtrap/Digi-Jack activation is now an intentional one-time sprint
        # drop to walking. Expire that single skid so backward/side movement is
        # never pinned while the skill remains active.
        S.action_skid.cancel(pc)
        schedule_action_skid_tick()

    # Native EndSprint creates a camera skid even when the player only enters
    # ADS or briefly releases movement. Expire that lurch, not velocity or the
    # game's sprint/zoom decision. Other action and movement locks win above.
    if input_sprint_exit_skid(pc, pawn, weapon, time.perf_counter()):
        try:
            S.action_skid.cancel(pc)
            schedule_action_skid_tick()
        except Exception:
            pass

    S.suppressed.clear()
    gate.clear_direction()
    S.fire_pose.restore()
    sprint_fire.sync_fire_hooks(False)
    if S.active and cfg.assist and S.armed and fields.get_input(pc) is not None:
        # If sprint drops while airborne, do not let BL2 consume bTryToSprint
        # into its separate bWantsToSprint one-shot. That native queue can be
        # discarded when movement reaches zero before landing, leaving remembered
        # Sprint armed internally but requiring a double toggle to recover.
        # Hold Omni's pending intent until the pawn is grounded instead.
        if not assist.hold_assist_through_airborne(pc):
            # Grounded/action interruptions keep the established recovery path.
            assist.recover_or_schedule(pc)
    lifecycle.sync_sprint_hooks(pc)


def weapon_accuracy(obj, args, ret, func):
    pc = player.local_pc(obj)
    if not (S.active and pc is not None):
        return

    if fields.in_sprint(pc) and cfg.omni and cfg.assist and S.armed:
        try:
            pawn = fields.get_pawn(pc)
            physics = None if pawn is None else int(fields.get_physics(pawn))
            if physics in (1, 2):
                owner = equip.equip_sprint_owner(pc, args.TheWeapon)
                pending = None if owner is None else S.equip_sprint_handoffs.get(owner[0])
                now = time.perf_counter()
                if (pending is not None and pending["owner"] == owner
                        and pending["phase"] == "bringup" and not pending["activation"]
                        and now < pending["deadline"]
                        and (physics == 2
                             or (S.drop_sprint_scope is not None and now < S.drop_sprint_scope[1]
                                 and owner[1:4] == S.drop_sprint_scope[0][1:4])
                             or skill_swap_keeps_sprint(pc, pawn, args.TheWeapon))
                        and assist.context(pc, pawn=pawn)
                        and (not S.suppressed or (
                            (pool := fields.accuracy_pool(pc).Data) is not None
                            and all(player.same(refs[0](), pc) and player.same(refs[2](), pool)
                                    for refs in S.suppressed)))):
                    # The stock accuracy initializer refills the controller's
                    # pool. During drop, BL2 can re-equip the outgoing weapon
                    # before equipping the replacement or picking it back up.
                    # Each bring-up still uses the same suppression context.
                    # During a live skill a reset can also create a sprint skid.
                    # Let it run without restarting sprint and resetting FOV.
                    gate.clear_direction()
                    return
        except Exception:
            pass  # Unverified equipment or pool ownership takes the reset below.

    restore_baseline()
    gate.clear_direction()
    if fields.in_sprint(pc):
        S.gate_sprinting = False
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            pc.EndSprint()
        if (
            cfg.omni
            and fields.get_pawn(pc) is not None
            and player.basic_context(pc)
            and int(fields.get_physics(fields.get_pawn(pc))) == 1
        ):
            S.action_skid.cancel(pc)
        schedule_action_skid_tick()
        lifecycle.sync_sprint_hooks(pc)


def skill_swap_keeps_sprint(pc, pawn, incoming):
    """An equipped weapon can initialize during a live on-foot skill."""
    # This predicate is reached only during an exact already-sprinting equip.
    # Let a guarded summon use the same preservation path, without changing
    # the summon guard's sprint-entry or recovery policies.
    if not assist.skill_assist_context(pc, pawn=pawn, allow_guarded_swap=True):
        return False
    reload_active = sprint_fire.pose_reload_active(pawn)
    other_reloading = False
    if reload_active and fields.get_offhand(pawn) is not None:
        other = fields.get_weapon(pawn) if player.same(incoming, fields.get_offhand(pawn)) else fields.get_offhand(pawn)
        def reloading(weapon):
            return weapon is not None and weapon._get_address() in S.pose_reload_addresses
        other_reloading = reloading(other) and not reloading(incoming)
    return bool(
        (not reload_active or other_reloading)
        and combat.combat_sprint_safe(pc, pawn, other_weapon_reloading=other_reloading)
        and not S.crosshair_modal_open and not S.travel_modal_open
        and fields.get_pauser(fields.get_world(pc)) is None and fields.get_player_info(pc) is not None
        and not fields.menu_open(fields.get_player_info(pc))
        and not (fields.throws_grenade(pc) or fields.in_melee(pc)
                 or fields.in_shared_action(pc))
        and not zer0.execute_waiting())
