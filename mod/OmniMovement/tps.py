"""The Pre-Sequel: owners, action edges and movement rules."""
from __future__ import annotations

import math
import time

import unrealsdk
from mods_base import get_pc

from . import fields, player, steady
from .names import IS_TPS
from .state import S, cfg


PLAYER_CHECK_SECONDS = 0.25


def local_player():
    """The local controller, or None.

    Several callbacks a frame ask this, so the full lookup is repeated four times
    a second. In between a controller that no longer exists reads as None.
    """
    now = time.monotonic()
    if S.tps_pc_ref is not None and now < S.tps_pc_until:
        pc = S.tps_pc_ref()
        if pc is not None:
            return pc
    S.tps_pc_ref = None
    pc = get_pc()
    if pc is None or not fields.is_local(pc)():
        return None
    S.tps_pc_ref, S.tps_pc_until = unrealsdk.unreal.WeakPointer(pc), now + PLAYER_CHECK_SECONDS
    return pc


class Frame:
    """What input_frame found out, kept for the callbacks later in the same frame.

    Only input_frame makes one, for the per-frame permission checks. Everything that
    answers a button or an action calls forget_frame() first and reads live state.
    """
    __slots__ = ("busy", "locked", "new", "ordinary", "pawn", "time")

    def __init__(self, pc, pi, pawn):
        self.time = float(fields.world_time(fields.get_world(pc)))
        self.pawn = pawn._get_address()
        self.ordinary = ordinary_movement(pc, pi, pawn)
        self.locked = self.busy = None
        self.new = True  # Still inside input_frame, so there is nothing to compare


def forget_frame():
    S.tps_frame = None
    steady.leave()


def this_frame(pc, pawn):
    frame = S.tps_frame
    if frame is None:
        return None
    if frame.new or (frame.pawn == pawn._get_address()
                     and frame.time == float(fields.world_time(fields.get_world(pc)))):
        return frame
    S.tps_frame = None
    return None


def local_input(obj):
    """The local player, but only when `obj` is the input it uses right now."""
    try:
        pc = local_player()
        if pc is None:
            return None
        pi, pawn = fields.get_input(pc), fields.get_pawn(pc)
        if pi is None or pawn is None or not player.same(pi, obj):
            return None
        return pc, pi, pawn
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None


def native_aim_skill(pc, pawn):
    """Showdown may transform axes before InputAllowsSprint; never rewrite them."""
    try:
        skill = fields.action_skill(pawn)
        return bool(skill is not None and fields.skill_changes_input(skill) and fields.skill_running(pawn)()
                    and str(skill.Class.Name) in ("LawbringerActionSkill", "OzLawbringerActionSkill")
                    and player.same(fields.skill_controller(skill), pc) and player.same(fields.skill_pawn(skill), pawn))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def action_skill_owns_input(pawn):
    try:
        skill = fields.action_skill(pawn)
        if skill is None or not fields.skill_running(pawn)():
            return False
        return bool(fields.skill_changes_input(skill) and not native_aim_skill(fields.controller_of(pawn), pawn))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True


def owner_key(pc, pi, pawn):
    return (pc._get_address(), pi._get_address(), pawn._get_address(), fields.get_world(pc)._get_address())


def extra_weapons(pawn):
    """Wilhelm's cannon and the like: guns that are not in either hand. Usually none."""
    return tuple(w for w in (fields.extra_weapon(pawn), fields.extra_offhand(pawn)) if w is not None)


def action_kind(pc, pawn):
    """Only use evidence from live native flags or a recent local action edge."""
    edge = S.tps_action_edge
    if edge is not None and edge[0] == owner_key(pc, fields.get_input(pc), pawn) and time.monotonic() <= edge[2]:
        kind = edge[1]
        if fields.throws_grenade(pc):
            return "grenade-skill" if kind == "grenade-skill" else "grenade"
        if fields.in_melee(pc):
            return "melee-skill" if kind == "melee-skill" else "melee"
        # A dispatch attempt is not proof of an active action. Never borrow a
        # normal melee/grenade lease for a different shared weapon action.
        if kind in ("melee-dispatch", "grenade"):
            return "shared-action" if int(fields.shared_action(pc)) == 2 else None
        if kind == "cannon-exit":
            for w in extra_weapons(pawn):
                if (w is not None and str(w.Class.Name) == "OzWillowVengeanceCannonWeapon"
                        and not player.same(w, fields.get_weapon(pawn)) and not player.same(w, fields.get_offhand(pawn))
                        and fields.is_putting_down(w)()):
                    return kind
            return "shared-action" if int(fields.shared_action(pc)) == 2 else None
        return kind if int(fields.shared_action(pc)) != 0 else None
    if fields.throws_grenade(pc):
        return "grenade"
    if fields.in_melee(pc):
        return "melee"
    if int(fields.shared_action(pc)) == 2:
        return "shared-action"
    return None


def note_action(pc, kind):
    forget_frame()
    try:
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if not (player.same(pc, local_player()) and player.same(fields.controller_of(pawn), pc) and ground_context(pc, pi, pawn)
                and not menu_or_motion_lock(pc, pawn)):
            return
        if not track_owner(pc, pi, pawn):
            return
        if (kind == "skill-cast" and int(fields.shared_action(pc)) != 0
                and action_kind(pc, pawn) != "skill-cast"):
            return
        S.tps_action_edge = (owner_key(pc, pi, pawn), kind, time.monotonic() + 1.5)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def melee_skill_edge(obj, args, ret, func):
    if IS_TPS and S.active and cfg.omni:
        note_action(obj, "melee-skill")


def cast_edge(obj, args, ret, func):
    if IS_TPS and S.active and cfg.omni:
        note_action(obj, "skill-cast")


def grenade_edge(obj, args, ret, func):
    if IS_TPS and S.active and cfg.omni:
        note_action(obj, "grenade-skill")


def grenade_throw_edge(obj, args, ret, func):
    if IS_TPS and S.active and cfg.omni:
        note_action(obj, "grenade")


def cast_callback_edge(obj, args, ret, func):
    # The same engine delegate runs for both activation and deactivation.
    if IS_TPS and S.active and cfg.omni and bool(args.bActivated):
        note_action(obj, "skill-cast")


def action_complete(obj, args, ret, func):
    forget_frame()
    if not (IS_TPS and S.active and cfg.omni) or S.tps_action_edge is None:
        return
    try:
        pc = local_player()
        if (pc is not None and player.same(obj, pc)
                and S.tps_action_edge[0] == owner_key(pc, fields.get_input(pc), fields.get_pawn(pc))
                and int(fields.shared_action(pc)) == 0
                and S.tps_action_edge[1] != "cannon-exit"):
            S.tps_action_edge = None
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def cannon_exit_edge(obj, args, ret, func):
    if not (IS_TPS and S.active and cfg.omni):
        return
    try:
        pc = local_player()
        if (pc is not None
                and str(obj.Class.Name) == "OzWillowVengeanceCannonWeapon"
                and any(player.same(obj, w) for w in extra_weapons(fields.get_pawn(pc)))
                and not player.same(obj, fields.get_weapon(fields.get_pawn(pc)))
                and not player.same(obj, fields.get_offhand(fields.get_pawn(pc)))):
            note_action(pc, "cannon-exit")
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def shield_exit_valid(pc, pi, pawn):
    """Only bridge a recently ended, exact local Gladiator skill instance."""
    if S.tps_shield_exit is None:
        return False
    try:
        owner, skill_address, expires = S.tps_shield_exit
        skill = fields.action_skill(pawn)
        return bool(time.monotonic() <= expires
                    and owner == (pc._get_address(), pi._get_address(), pawn._get_address(), fields.get_world(pc)._get_address())
                    and (skill is None or (skill._get_address() == skill_address
                                          and not fields.skill_changes_input(skill))))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def shield_ending(obj, args, ret, func):
    forget_frame()
    if not (IS_TPS and S.active and cfg.omni):
        return
    try:
        pc = local_player()
        if pc is None:
            return
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if (pawn is None or pi is None or not player.same(obj, fields.action_skill(pawn))
                or str(obj.Class.Name) != "GladiatorActionSkill" or obj.bModifiesInput
                or not fields.in_sprint(pc) or str(fields.get_context(pi)) != "Gladiator"
                or not player.same(obj.MyWillowPC, pc) or not player.same(obj.MyWillowPlayerPawn, pawn)):
            return
        if not motion(pc, pi) and not (cfg.gap > 0.0 and S.tps_center_moved_at is not None
                and 0 <= time.monotonic() - S.tps_center_moved_at <= cfg.gap):
            return
        # Native skill-active status may already be false when OnActionSkillEnded
        # begins. The exact callback owner proves the transition, not that flag.
        S.tps_shield_exit = ((pc._get_address(), pi._get_address(), pawn._get_address(), fields.get_world(pc)._get_address()),
                            obj._get_address(), time.monotonic() + 0.75)
        if not ground_context(pc, pi, pawn) or menu_or_motion_lock(pc, pawn):
            S.tps_shield_exit = None
            return
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def bloodrush_start(obj, args, ret, func):
    """Capture an already-moving sprint before native dash takes input ownership."""
    forget_frame()
    if not (IS_TPS and S.active and cfg.omni):
        return
    try:
        pc = local_player()
        if pc is None or not player.same(obj, pc):
            return
        S.tps_bloodrush_started = S.tps_bloodrush_exit = None
        pi, pawn = fields.get_input(pc), fields.get_pawn(pc)
        if not (fields.in_sprint(pc) and ground_context(pc, pi, pawn)
                and not menu_or_motion_lock(pc, pawn)
                and motion(pc, pi) and track_owner(pc, pi, pawn)):
            return
        S.tps_bloodrush_started = (owner_key(pc, pi, pawn), time.monotonic())
        S.tps_bloodrush_exit = None
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def bloodrush_exit_valid(pc, pi, pawn):
    try:
        return bool(S.tps_bloodrush_exit is not None
                    and S.tps_bloodrush_exit[0] == owner_key(pc, pi, pawn)
                    and time.monotonic() <= S.tps_bloodrush_exit[1]
                    and int(fields.blood_rush(pc)) == 0
                    and not fields.blood_rush_locks(pc)
                    and not fields.ignores_movement(pc))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def bloodrush_ended(obj, args, ret, func):
    """Bridge only the native completion edge, not the dash/attack itself."""
    forget_frame()
    if not (IS_TPS and S.active and cfg.omni):
        return
    try:
        pc = local_player()
        if pc is None or not player.same(obj, pc):
            return
        edge, S.tps_bloodrush_started = S.tps_bloodrush_started, None
        pi, pawn = fields.get_input(pc), fields.get_pawn(pc)
        now = time.monotonic()
        if (edge is None or edge[0] != owner_key(pc, pi, pawn)
                or not 0 <= now-edge[1] <= 5.0
                or int(fields.blood_rush(pc)) != 0 or fields.blood_rush_locks(pc)
                or fields.ignores_movement(pc)):
            return
        S.tps_bloodrush_exit = (edge[0], now + .15)
        if (not ground_context(pc, pi, pawn, allow_airborne_continuation=True)
                or menu_or_motion_lock(pc, pawn)):
            S.tps_bloodrush_exit = None
            return
        # The native input sample may still be zero for the just-ended dash.
        # Retain an existing sprint for the user's existing center-gap duration.
        # If sprint already ended, the regular assist path waits for real input.
        if fields.in_sprint(pc) and cfg.gap > 0.0:
            S.tps_center_moved_at = now
    except (AttributeError, RuntimeError, TypeError, ValueError):
        S.tps_bloodrush_exit = None


def tps_on_foot(pc, pi, pawn):
    """Shared stock on-foot context admission and bounded teardown handoff."""
    try:
        context = str(fields.get_context(pi))
        if context == "DefaultOnFoot":
            S.tps_skill_context_seen = None
            return True
        if context == "BloodRush":
            return bloodrush_exit_valid(pc, pi, pawn)
        if context not in ("Gladiator", "Doppelganger", "DronesActive", "Prototype"):
            return False
        skill = fields.action_skill(pawn)
        if not fields.declares_context(fields.class_definition(pc), context):
            return False
        owner = owner_key(pc, pi, pawn)
        if (skill is None and context != "Gladiator"
                and player.same(fields.get_pawn(pc), pawn) and player.same(fields.controller_of(pawn), pc) and player.same(fields.get_input(pc), pi)):
            # Native selectors prove these are on-foot variants, not a movement
            # owner. Prototype and DronesActive can stay set without an active
            # skill, even after bUpdateInputContext has cleared.
            # This grants only the directional gate; physics/locks remain native.
            if fields.skill_running(pawn)():
                S.tps_skill_context_seen = (owner, context, None, time.monotonic())
            return True
        if (skill is not None and fields.skill_running(pawn)()
                and not fields.skill_changes_input(skill) and player.same(fields.skill_controller(skill), pc)
                and player.same(fields.skill_pawn(skill), pawn)
                and (context != "Gladiator" or str(skill.Class.Name) == "GladiatorActionSkill")):
            S.tps_skill_context_seen = (owner, context, skill._get_address(), time.monotonic())
            return True
        if context == "Gladiator" and shield_exit_valid(pc, pi, pawn):
            return True
        old = S.tps_skill_context_seen
        # Input-context selector has not yet consumed a native update. Do not
        # accept a new skill or extend the stale context lease on repeated reads.
        return bool(old is not None and old[:2] == (owner, context)
                    and 0 <= time.monotonic() - old[3] <= 0.75
                    and (skill is None or (skill._get_address() == old[2] and not fields.skill_changes_input(skill))))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def ground_context(pc, pi, pawn, *, allow_airborne_continuation=False, allow_crouch=False):
    """Normal movement context; optionally retain an existing airborne sprint."""
    try:
        frame = this_frame(pc, pawn)
        if not (ordinary_movement(pc, pi, pawn) if frame is None else frame.ordinary):
            return False
        physics = int(fields.get_physics(pawn))
        return bool(
            (physics == 1 or (allow_airborne_continuation and physics == 2 and fields.in_sprint(pc)))
            and (allow_crouch or not (fields.is_crouched(pawn) or fields.wants_crouch(pawn)
                                      or fields.is_ducking(pc)))
        )
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def ordinary_movement(pc, pi, pawn):
    """The part of ground_context that does not depend on what the caller allows."""
    try:
        return bool(
            tps_on_foot(pc, pi, pawn)
            and not (fields.is_injured(pawn) or fields.is_dead(pawn) or fields.is_deleted(pawn)
                     or fields.in_cinematic(pc) or fields.ignores_movement(pc))
            # Athena Blood Rush is a native melee dash, not the ordinary
            # bModifiesInput action-skill contract. It can own movement even
            # while the controller still reports PlayerWalking/grounded.
            # EBRS_None=0; EBRS_Dashing=1; EBRS_Attacking=2.
            and int(fields.blood_rush(pc)) == 0
            and not fields.blood_rush_locks(pc)
            and not action_skill_owns_input(pawn)
            and fields.get_vehicle(pawn) is None
            and not (fields.wants_slam(pawn) or fields.in_air_boost(pc))
        )
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def track_owner(pc, pi, pawn):
    """A new pawn/input is a new character context, not a replayed press."""
    try:
        key = (pc._get_address(), pi._get_address(), pawn._get_address(), fields.get_world(pc)._get_address())
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False
    if key != S.tps_assist_owner:
        S.tps_bloodrush_started = S.tps_bloodrush_exit = None
        S.tps_action_edge = None
        if S.tps_skill_context_seen is not None and S.tps_skill_context_seen[0] != key:
            S.tps_skill_context_seen = None
        S.tps_shield_exit = None
        S.tps_assist_owner = key
        S.tps_assist_armed = bool(cfg.starting)
        S.tps_assist_press_held = False
        S.tps_center_moved_at = None
        S.tps_center_owner = key
        S.tps_rearm_warned = False
        S.tps_resume_after = 0.0
        S.tps_exit_owner = None
        S.tps_resume_reason = None
    return True


def motion(pc, pi):
    # Use post-skill axes for native aim owners, raw axes otherwise.
    fwd = float(pi.aForward) if native_aim_skill(pc, fields.get_pawn(pc)) else float(fields.get_forward(pi))
    side = float(fields.get_strafe(pi))
    return math.isfinite(fwd) and math.isfinite(side) and fwd*fwd + side*side > 0.0001


def menu_or_motion_lock(pc, pawn):
    try:
        frame = this_frame(pc, pawn)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True
    if frame is None:
        return read_menu_or_motion_lock(pc, pawn)
    if frame.locked is None:
        frame.locked = read_menu_or_motion_lock(pc, pawn)
    return frame.locked


def read_menu_or_motion_lock(pc, pawn):
    try:
        pri = fields.get_player_info(pc)
        return bool(pri is None or fields.menu_open(pri) or fields.status_menu_open(pc)
                    or fields.defers_movies(pc) or fields.get_pauser(fields.get_world(pc)) is not None
                    or fields.forces_root_velocity(pawn) or fields.forces_velocity(pawn) or fields.stops_root_motion(pawn)
                    or getattr(fields.get_lunge(pc), "Target", None) is not None)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True


def suspend(reason, seconds):
    S.tps_resume_after = max(S.tps_resume_after, time.monotonic() + seconds)
    if S.tps_resume_reason != reason:
        S.tps_resume_reason = reason
        return True
    return False


def clear_pending(pc, pi):
    # Same native pending sprint flags as the BL2 crouch recovery path.
    pi.bTryToSprint = False
    pc.bWantsToSprint = False
    pc.bPressedSprint = False


def additional_cannon(pawn, weapon):
    return bool(weapon is not None and str(weapon.Class.Name) == "OzWillowVengeanceCannonWeapon"
                and not player.same(weapon, fields.get_weapon(pawn)) and not player.same(weapon, fields.get_offhand(pawn))
                and any(player.same(weapon, w) for w in extra_weapons(pawn)))


def cannon_reload(pawn):
    """A real main-hand reload while an independent cannon remains equipped."""
    try:
        if not any(additional_cannon(pawn, w) for w in extra_weapons(pawn)):
            return False
        return bool(fields.get_weapon(pawn) is not None and fields.is_reloading(pawn))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def transition_fire_veto(pc, pawn):
    if not cfg.hip_fire:
        return False
    # Additional cannon shoots independently of the held weapon's reload.
    # A queued StartFire retry during equip is not an actual fired shot.
    if any(additional_cannon(pawn, w) and fields.is_firing(w)() for w in extra_weapons(pawn)):
        return True
    return bool(fields.fire_delayed(pc) or cannon_reload(pawn))


def weapon_movement_exception(pc, pawn, weapon):
    if not cfg.hip_fire or (not fields.in_sprint(pc) and not S.requested_fire_entry and not S.tps_assist_armed):
        return False
    if player.same(weapon, fields.get_weapon(pawn)) and fields.weapon_zoomed(weapon)():
        return False
    if additional_cannon(pawn, weapon) and (fields.is_firing(weapon)() or fields.is_putting_down(weapon)()):
        return True
    if cannon_reload(pawn) and (player.same(weapon, fields.get_weapon(pawn))
                                    or additional_cannon(pawn, weapon)):
        # WeaponReloading.BeginState sets bReloading on the main-hand owner.
        # A cannon fire/putdown overlapping that state must not gate movement.
        # WeaponAllowsSprinting is movement-only; StartFire remains native.
        return True
    return bool(fields.fire_delayed(pc) and not fields.is_firing(weapon)())


def action_can_move(pc, pawn):
    """Shared animation-only action gate. Never bypass movement locks."""
    if not ground_context(pc, fields.get_input(pc), pawn) or menu_or_motion_lock(pc, pawn):
        return False
    # Preserve native DisableSprinting <= 0 (opcode 152).
    if int(fields.sprint_disabled(pc)) > 0 or player.fast_zoomed(pc, fields.get_weapon(pawn)) or fields.zoom_pending(pc):
        return False
    # A recent input edge does not authorize bypassing an explicit weapon
    # restriction. Only an active melee with the engine's own override does.
    if fields.weapons_restricted(pc) and not (fields.in_melee(pc) and pc.bWeaponsRestrictedMeleeOverride):
        if str(fields.get_context(fields.get_input(pc))) not in ("Prototype", "Doppelganger", "DronesActive", "Gladiator"):
            return False
    if not motion(pc, fields.get_input(pc)):
        if not (fields.in_sprint(pc) and cfg.gap > 0.0 and S.tps_center_moved_at is not None
                and 0 <= time.monotonic() - S.tps_center_moved_at <= cfg.gap):
            return False
    weapons = (fields.get_weapon(pawn), fields.get_offhand(pawn), *extra_weapons(pawn))
    for i, weapon in enumerate(weapons):
        if weapon is None:
            continue
        if not pawn.WeaponAllowsSprinting(weapon, i == 0):
            # TPS treats a queued, not-yet-fired StartFire like actual firing.
            # During an authenticated action this can interrupt movement even
            # though the native action still owns firing. Relax only the delay
            # veto, not actual fire permission or zoom.
            if not weapon_movement_exception(pc, pawn, weapon):
                return False
    return True


def optional_call(method, obj):
    try:
        check = method(obj)
    except AttributeError:
        return False
    return check is not None and bool(check())


def combat_transition_busy(pc, pawn, *, movement_only=False):
    """Read-only TPS combat boundaries for new sprint requests/overrides.

    Do not force a new sprint during reload, weapon bring-up/putdown, ADS,
    shared melee/grenade actions, or explicit weapon restrictions. The native
    StartFire/PostFireDelay and first-person animation code remain untouched.
    Missing optional weapon transition APIs defer to TPS's native CanSprint,
    while a failed *present* native check is treated conservatively as busy.
    """
    if movement_only:
        return read_transition_busy(pc, pawn, movement_only=True)
    try:
        frame = this_frame(pc, pawn)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True
    if frame is None:
        return read_transition_busy(pc, pawn)
    if frame.busy is None:
        frame.busy = read_transition_busy(pc, pawn)
    return frame.busy


def read_transition_busy(pc, pawn, *, movement_only=False):
    try:
        if (bool(fields.is_zoomed(pc)())
                or (not movement_only and (int(fields.shared_action(pc)) != 0
                or bool(fields.throws_grenade(pc))
                or bool(fields.weapons_restricted(pc))))):
            return True
        if optional_call(fields.pawn_reloading, pawn):
            return True
        main, offhand = fields.get_weapon(pawn), fields.get_offhand(pawn)
        for weapon in (main, offhand, *extra_weapons(pawn)):
            if weapon is None:
                continue
            if (movement_only and action_kind(pc, pawn) == "cannon-exit"
                    and not player.same(weapon, main) and not player.same(weapon, offhand)
                    and str(weapon.Class.Name) == "OzWillowVengeanceCannonWeapon"):
                continue
            # Read native weapon state, never mutate it. Some weapon variants
            # may omit an accessor; absence alone is not an active transition.
            if optional_call(fields.is_equipping, weapon) or optional_call(fields.is_putting_down, weapon):
                return True
        return False
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True
