"""Sprinting through melee, shared weapon actions and Gunzerking."""
from __future__ import annotations

import time

import unrealsdk
from unrealsdk.hooks import Block, Type

from . import assist, fields, hooks, player, sprint, sprint_fire, zer0
from .names import CAN_SPRINT, CONTINUE, PLAYER_TICK
from .state import S, cfg


def moving_nonforward_on_foot(pc):
    """Only a local lateral or backward input edge; never infer from camera angle.

    The engine owns melee knockback, lunges and movement root-motion. We only
    expire Omni's own action-exit lurch during sideways or backward movement.
    """
    pawn = None if pc is None else fields.get_pawn(pc)
    pi = None if pawn is None else fields.get_input(pc)
    if pi is None:
        return False
    # A real recent impulse/knockback takes priority over cosmetic lurch
    # cleanup even if the player presses melee during the knockback window.
    if S.knockback_until > time.perf_counter():
        return False
    try:
        # Melee skill input contexts differ by character. Unlike the
        # sprint gate, this cosmetic-only rule needs no context allowlist.
        if (int(fields.get_physics(pawn)) != 1 or fields.is_injured(pawn) or fields.is_dead(pawn)
                or fields.in_cinematic(pc) or fields.ignores_movement(pc)):
            return False
        forward = float(fields.get_forward(pi))
        return ((forward < -0.08 or (forward <= 0.08 and abs(float(fields.get_strafe(pi))) > 0.08))
                and not fields.forces_root_velocity(pawn) and not fields.forces_velocity(pawn)
                and not fields.stops_root_motion(pawn))
    except Exception:
        return False


def melee_dispatch_exit(obj, args, ret, func):
    """Expire a short local melee-exit lurch without touching native melee.

    Shared across ordinary melee and class overrides via Behavior_Melee.
    No velocity/animation/cooldown or character-specific skill is altered.
    """
    pc = player.local_pc(obj)
    if not (S.active and cfg.omni and moving_nonforward_on_foot(pc)):
        return
    try:
        now = time.perf_counter()
        if (S.melee_nonforward_controller == pc._get_address()
                and now - S.melee_nonforward_event_at <= 0.35):
            S.action_skid.cancel(pc)
            sprint.schedule_action_skid_tick()
    except Exception:
        return


def melee_dispatch_enter(obj, args, ret, func):
    """Yield owned sprint/fire posture before any normal or overridden melee.

    Behavior_Melee routes ordinary melee, tracked override skills and running
    action-skill interception. A weapon-action completion hook does not cover
    every branch. This event changes presentation only: no skill is blocked,
    no retry is forced mid-attack and no permanent tick is installed.
    """
    pc = player.local_pc(obj)
    if S.active and cfg.hip_fire and pc is not None:
        S.fire_pose.restore()
    # Capture the incoming sprint/sideways or backward transition BEFORE the native melee
    # route can clear bInSprintState or its action flags. This is a short-lived
    # event marker, never a new movement ticker or forced sprint permission.
    if (S.active and cfg.omni and pc is not None
            and (fields.in_sprint(pc) or S.gate_sprinting)
            and moving_nonforward_on_foot(pc)):
        S.melee_nonforward_controller = pc._get_address()
        S.melee_nonforward_event_at = time.perf_counter()
    else:
        S.melee_nonforward_controller = 0
        S.melee_nonforward_event_at = 0.0


def main_reload_allows_offhand_sprint(pc, pawn, *, release=False):
    """Recognize a main-hand reload while the live offhand still owns fire."""
    try:
        main, offhand = fields.get_weapon(pawn), fields.get_offhand(pawn)
        if main is None or offhand is None or str(fields.get_context(fields.get_input(pc))) != "Gunzerking":
            return False
        offhand_bit = 1 if fields.gunzerk_hands_swapped(pc) else 2
        if not (S.combat_fire_mask & offhand_bit or (release and combat_tail_matches(pc, pawn))):
            return False
        def reloading(weapon):
            return weapon._get_address() in S.pose_reload_addresses
        return reloading(main) and not reloading(offhand)
    except Exception:
        return False


def opposite_hand_fire_during_reload(pc, pawn):
    """Allow the firing stance only when one known reload leaves a firing hand."""
    try:
        main, offhand = fields.get_weapon(pawn), fields.get_offhand(pawn)
        if main is None or offhand is None or str(fields.get_context(fields.get_input(pc))) != "Gunzerking":
            return False
        if not S.combat_fire_mask:
            return False
        def reloading(weapon):
            return weapon._get_address() in S.pose_reload_addresses
        main_reloading, offhand_reloading = reloading(main), reloading(offhand)
        if main_reloading == offhand_reloading:
            return False
        offhand_bit = 1 if fields.gunzerk_hands_swapped(pc) else 2
        return bool(S.combat_fire_mask & (offhand_bit if main_reloading else 3 ^ offhand_bit))
    except Exception:
        return False


def combat_sprint_safe(pc, pawn, *, allow_offhand_reload=False, release=False,
                        other_weapon_reloading=False, airborne_offhand=False):
    """Fail closed when native locomotion or another action owns movement."""
    try:
        return bool(pc is not None and pawn is not None and player.same(fields.get_pawn(pc), pawn)
            and player.basic_context(pc, pawn=pawn, fire_pose_only=True)
            and (int(fields.get_physics(pawn)) == 1 or airborne_offhand) and not fields.is_deleted(pawn)
            and not fields.is_ducking(pc) and (not fields.jump_pressed(pc) or airborne_offhand)
            and not fields.is_crouched(pawn) and not fields.wants_crouch(pawn)
            and (not fields.is_reloading(pawn) or other_weapon_reloading or (allow_offhand_reload
                 and main_reload_allows_offhand_sprint(pc, pawn, release=release)))
            and not fields.forces_root_velocity(pawn)
            and not fields.forces_velocity(pawn) and not fields.stops_root_motion(pawn)
            and not player.fast_zoomed(pc, fields.get_weapon(pawn)))
    except Exception:
        return False


def combat_release_safe(pc, pawn):
    """Only continue an already held, ordinary sprint through fire release."""
    pri = fields.get_player_info(pc)
    return bool(
        not S.crosshair_modal_open and not S.travel_modal_open
        and fields.get_pauser(fields.get_world(pc)) is None and pri is not None and not fields.menu_open(pri)
        and assist.raw_moving(pc) and time.perf_counter() >= S.knockback_until
        and not assist.crouch_sprint_paused() and not zer0.execute_waiting()
        and not player.interrupted(pc) and (not sprint_fire.pose_reload_active(pawn)
            or main_reload_allows_offhand_sprint(pc, pawn, release=True)))


def airborne_offhand_continuation(pc, pawn):
    try:
        return bool(
            cfg.hip_fire and int(fields.get_physics(pawn)) == 2 and fields.get_offhand(pawn) is not None
            and str(fields.get_context(fields.get_input(pc))) == "Gunzerking"
            and not fields.in_shared_action(pc) and not fields.in_melee(pc)
            and not fields.throws_grenade(pc)
            and (S.combat_fire_mask & (1 if fields.gunzerk_hands_swapped(pc) else 2)
                 or combat_tail_matches(pc, pawn)))
    except Exception:
        return False


def combat_continue_override(obj, args, ret, func):
    """Replace native continuation only for guarded local combat cases.

    A successful PRE override skips the full native eligibility result, not
    just its shared-action or offhand-firing condition.
    """
    if not (S.active and cfg.omni and player.is_local_pawn(obj)):
        return
    pc = player.pc_now()
    if pc is None or not fields.in_sprint(pc) or not combat_sprint_safe(
            pc, obj, allow_offhand_reload=cfg.hip_fire, release=True,
            airborne_offhand=airborne_offhand_continuation(pc, obj)):
        return
    try:
        action = bool(S.combat_action_active and cfg.assist and S.armed
                      and fields.in_shared_action(pc))
        offhand = False
        if cfg.hip_fire and fields.get_offhand(obj) is not None:
            offhand = bool(S.combat_fire_mask)
            if not offhand and combat_tail_matches(pc, obj):
                offhand = (not (cfg.assist and S.armed)
                           or time.perf_counter() < S.combat_fire_tail[3]
                           or combat_release_safe(pc, obj))
        if not (action or offhand) or (fields.in_shared_action(pc) and not action):
            return
        weapon = fields.get_weapon(obj)
        if weapon is not None and fields.is_firing(weapon)() and not cfg.hip_fire:
            return
        if fields.get_offhand(obj) is not None and fields.is_firing(fields.get_offhand(obj))() and not offhand:
            return
        return Block, True
    except Exception:
        return


def combat_entry_override(obj, args, ret, func):
    """Override native sprint entry only for guarded local offhand firing.

    A successful PRE override replaces the full native CanSprint result.
    """
    if not (S.active and cfg.omni and cfg.hip_fire and S.active_fire_entry
            and (S.combat_fire_mask or S.combat_fire_tail) and player.is_local_pawn(obj)):
        return
    pc = player.pc_now()
    if pc is None or fields.in_sprint(pc) or not combat_sprint_safe(pc, obj, allow_offhand_reload=True):
        return
    try:
        if (fields.get_offhand(obj) is None or fields.class_definition(pc) is None
                or fields.class_definition(pc).SprintSettings is None
                or fields.in_melee(pc) or fields.in_shared_action(pc)):
            return
        if not S.combat_fire_mask and not (
                combat_tail_matches(pc, obj) and fields.is_firing(fields.get_offhand(obj))()):
            return
        return Block, True
    except Exception:
        return


def sync_combat_sprint_hooks():
    firing = bool(S.combat_fire_mask or S.combat_fire_tail)
    enabled = bool(S.active and cfg.omni and (S.combat_action_active or firing))
    hooks.set_hook("combat-continue", enabled, CONTINUE, Type.PRE, combat_continue_override)
    hooks.set_hook("combat-entry", bool(enabled and firing and S.active_fire_entry),
              CAN_SPRINT, Type.PRE, combat_entry_override)


def combat_tail_matches(pc, pawn):
    """A released trigger may leave its exact offhand weapon firing briefly."""
    try:
        tail = S.combat_fire_tail
        return bool(tail and pc is not None and pawn is not None
                    and fields.get_offhand(pawn) is not None
                    and (pc._get_address(), pawn._get_address(),
                         fields.get_offhand(pawn)._get_address()) == tail[:3]
                    and time.perf_counter() < tail[4])
    except Exception:
        return False


def stop_combat_fire_tail():
    S.combat_fire_tail = None
    hooks.set_hook("combat-fire-tail", False, PLAYER_TICK, Type.POST_UNCONDITIONAL,
              combat_fire_tail_tick)


def combat_fire_tail_tick(obj, args, ret, func):
    """Retire the release override once native sprint continuation accepts."""
    pc = player.local_pc(obj)
    if pc is None:
        return  # A foreign controller tick cannot retire the local release.
    pawn = fields.get_pawn(pc)
    try:
        pending = bool(S.active and cfg.omni and cfg.hip_fire
                       and combat_tail_matches(pc, pawn))
        if pending and time.perf_counter() >= S.combat_fire_tail[3]:
            if fields.in_sprint(pc) and cfg.assist and S.armed:
                pending = (combat_sprint_safe(pc, pawn, allow_offhand_reload=True, release=True,
                            airborne_offhand=airborne_offhand_continuation(pc, pawn))
                           and combat_release_safe(pc, pawn))
                if pending:
                    # Reflected IsFiring can report false before the native
                    # gate clears. Ask the gate without our override.
                    with unrealsdk.hooks.prevent_hooking_direct_calls():
                        pending = not fields.can_continue(pawn)()
            else:
                pending = bool(fields.is_firing(fields.get_offhand(pawn))())
    except Exception:
        pending = False
    if not pending:
        stop_combat_fire_tail()
        sync_combat_sprint_hooks()


def retain_combat_fire_tail(pc):
    try:
        pawn = fields.get_pawn(pc)
        offhand = None if pawn is None else fields.get_offhand(pawn)
        if not (S.active and cfg.omni and cfg.hip_fire and offhand is not None
                and (fields.in_sprint(pc) or fields.is_firing(offhand)())):
            return
        # Live dual wield can reject the first continuation check after
        # StopFire even when the exposed IsFiring() already reports false.
        now = time.perf_counter()
        S.combat_fire_tail = (pc._get_address(), pawn._get_address(),
                             offhand._get_address(), now + 0.10, now + 5.0)
        if not hooks.set_hook("combat-fire-tail", True, PLAYER_TICK,
                         Type.POST_UNCONDITIONAL, combat_fire_tail_tick):
            S.combat_fire_tail = None
    except Exception:
        S.combat_fire_tail = None


def combat_action_begin(obj, args, ret, func):
    pc = player.local_pc(obj)
    if S.active and cfg.omni and cfg.assist and S.armed and pc is not None and fields.in_sprint(pc):
        S.combat_action_active = True
        sync_combat_sprint_hooks()


def combat_fire_edge(pc, mode, pressed):
    if mode not in (0, 1):
        return
    bit = 1 << mode
    if pressed:
        if not (S.active and cfg.omni and cfg.hip_fire and fields.get_pawn(pc) is not None
                and fields.get_offhand(fields.get_pawn(pc)) is not None):
            return
        stop_combat_fire_tail()
        S.combat_fire_mask |= bit
    else:
        was_held = bool(S.combat_fire_mask & bit)
        S.combat_fire_mask &= ~bit
        if was_held and not S.combat_fire_mask:
            retain_combat_fire_tail(pc)
    sync_combat_sprint_hooks()
    if pressed and S.active_fire_entry and cfg.assist and S.armed and not fields.in_sprint(pc):
        assist.recover_or_schedule(pc)


def weapon_action_completed(obj, args, ret, func):
    """Recover remembered Sprint after any completed shared weapon action.

    Native MeleeAttackComplete and GrenadeThrowComplete both call this event
    after clearing their respective blockers. Using the shared boundary also
    supports non-character-specific actions without another per-frame hook.
    """
    pc = player.local_pc(obj)
    if pc is None:
        return
    S.combat_action_active = False
    sync_combat_sprint_hooks()
    if S.active and cfg.assist and S.armed and not fields.in_sprint(pc):
        assist.recover_or_schedule(pc)


def weapon_action_pose_completed(obj, args, ret, func):
    """Reacquire the firing pose after native melee/shared action cleanup."""
    pc = player.local_pc(obj)
    if S.active and cfg.hip_fire and pc is not None and fields.in_sprint(pc):
        sprint_fire.sprint_fire_entry(pc, after_equip=True)


def weapon_action_completed_dispatch(obj, args, ret, func):
    """Handle shared weapon-action completion with a single hook."""
    if cfg.assist:
        weapon_action_completed(obj, args, ret, func)
    if cfg.hip_fire:
        weapon_action_pose_completed(obj, args, ret, func)
