"""Tracking weapon swaps and holding fire through them."""
from __future__ import annotations

import unrealsdk
from unrealsdk.hooks import Type

from . import assist, crosshair, equip, fields, gate, hooks, player, skills, sprint_fire
from .names import SET_INPUT_CONTEXT, WEAPON_BRINGUP, WEAPON_STATE_PATHS
from .state import S, cfg


def has_weapon_transition(pc):
    """Discard only proven orphaned entries; unknown state remains a blocker."""
    if not S.weapon_transition_addresses or pc is None:
        return bool(S.weapon_transition_addresses)
    pawn = fields.get_pawn(pc)
    if pawn is None:
        return True
    for address in tuple(S.weapon_transition_addresses):
        reference = S.weapon_transition_refs.get(address)
        if reference is None:
            continue
        try:
            weapon = reference()
            orphaned = weapon is None
            if weapon is not None:
                orphaned = bool(fields.is_deleted(weapon))
                if not orphaned:
                    held = player.same(weapon, fields.get_weapon(pawn)) or player.same(weapon, fields.get_offhand(pawn))
                    orphaned = not held and not player.same(fields.get_instigator(weapon), pawn)
        except Exception:
            continue  # Unavailable reflection must not grant sprint permission.
        if orphaned:
            S.weapon_transition_addresses.discard(address)
            S.weapon_transition_refs.pop(address, None)
    return bool(S.weapon_transition_addresses)


def weapon_belongs_to_local(obj):
    if obj is None:
        return False
    try:
        if S.weapon_address and obj._get_address() == S.weapon_address:
            return True
    except Exception:
        return False
    try:
        instigator = obj.Instigator
        return (
            instigator is not None
            and S.local_pawn_address
            and instigator._get_address() == S.local_pawn_address
        )
    except Exception:
        return False


def weapon_transition_begin(obj, args, ret, func):
    if not S.active or not weapon_belongs_to_local(obj):
        return
    S.weapon_transition_addresses.add(obj._get_address())
    S.weapon_transition_refs[obj._get_address()] = unrealsdk.unreal.WeakPointer(obj)
    gate.clear_direction()
    if cfg.crosshair:
        crosshair.release_swapping_reticle(obj)
    pi = None if S.pi_ref is None else S.pi_ref()
    if pi is not None and cfg.assist:
        if not (cfg.omni and S.armed) or S.fire_requested:
            assist.set_try_sprint(pi, False)
        elif not fields.tries_sprint(pi):
            # Keep a stationary request queued across swaps. If BL2 already
            # consumed it, the ordinary recovery tick can retry mid-swap.
            pc = player.pc_now()
            if pc is not None and not fields.in_sprint(pc):
                assist.schedule_assist_recovery(pc)


def weapon_equip_begin(obj, args, ret, func):
    weapon_transition_begin(obj, args, ret, func)
    equip.resume_equip_sprint(obj)


def weapon_equip_end(obj, args, ret, func):
    weapon_transition_end(obj, args, ret, func)
    if not (S.active and cfg.hip_fire):
        return
    pc = player.pc_now()
    if pc is not None and fields.in_sprint(pc) and equip.equip_sprint_owner(pc, obj) is not None:
        sprint_fire.sprint_fire_entry(pc, after_equip=True)


def offhand_equip_pending_fire(obj, args, ret, func):
    """Reconcile only the incoming offhand queue before Active consumes it."""
    mainhand_equip_pending_fire(obj, args)
    if not (S.active and cfg.hip_fire and not S.crosshair_modal_open and not S.travel_modal_open):
        return
    try:
        if str(args.NextStateName) != "Active":
            return
        pc = player.pc_now()
        owner = equip.equip_sprint_owner(pc, obj)
        if owner is None or owner[0] != 1 or not obj.bOffHand:
            return
        pawn = fields.get_pawn(pc)
        if (str(fields.get_context(fields.get_input(pc))) != "Gunzerking"
                or not player.basic_context(pc, pawn=pawn, fire_pose_only=True)
                or int(obj.Role) != 3 or fields.get_pauser(fields.get_world(pc)) is not None
                or fields.get_player_info(pc) is None or fields.menu_open(fields.get_player_info(pc))
                or obj.GetPendingFireLength() <= 0):
            return
        held = (S.fire_requested and not pc.bStartFireZeroBeforeGunzerking
                if fields.gunzerk_hands_swapped(pc) else S.pose_offhand_requested)
        pending = bool(obj.PendingFire(0))
        if not held and pending:
            obj.ClearPendingFire(0)
        elif held and not pending and not pawn.bNoWeaponFiring and not obj.bWeaponPutDown:
            obj.SetPendingFire(0)
    except Exception:
        return


def mainhand_equip_pending_fire(obj, args):
    """Queue a held main-hand trigger on its locally owned incoming weapon."""
    if not (S.active and cfg.hip_fire and not S.crosshair_modal_open and not S.travel_modal_open):
        return
    try:
        if str(args.NextStateName) != "Active":
            return
        pc = player.pc_now()
        owner = equip.equip_sprint_owner(pc, obj)
        if owner is None or owner[0] != 0 or obj.bOffHand:
            return
        pawn = fields.get_pawn(pc)
        if (not player.basic_context(pc, pawn=pawn, fire_pose_only=True)
                or int(obj.Role) != 3 or fields.get_pauser(fields.get_world(pc)) is not None
                or fields.get_player_info(pc) is None or fields.menu_open(fields.get_player_info(pc))
                or obj.GetPendingFireLength() <= 0):
            return
        dual = fields.get_offhand(pawn) is not None and str(fields.get_context(fields.get_input(pc))) == "Gunzerking"
        held = S.pose_offhand_requested if dual and fields.gunzerk_hands_swapped(pc) else S.fire_requested
        if held and not obj.PendingFire(0) and not pawn.bNoWeaponFiring and not obj.bWeaponPutDown:
            obj.SetPendingFire(0)
    except Exception:
        return


def weapon_transition_end(obj, args, ret, func):
    if not S.active or obj is None:
        return
    try:
        address = obj._get_address()
        S.weapon_transition_addresses.discard(address)
        reference = S.weapon_transition_refs.pop(address, None)
        # A tracked local put-down can finish after the pawn changes weapons.
        if reference is None or not player.same(reference(), obj):
            instigator = obj.Instigator
            if not player.is_local_pawn(instigator):
                pc = player.pc_now()
                pawn = None if pc is None else fields.get_pawn(pc)
                if pawn is None or not (player.same(obj, fields.get_weapon(pawn))
                                        or player.same(obj, fields.get_offhand(pawn))):
                    return
    except Exception:
        # Unreadable ownership cannot justify local recovery or HUD work.
        return

    # Sprint Assist now uses BL2's native pending-sprint flag instead of a
    # permanent movement callback. Re-arm when a weapon transition finishes.
    if S.active and cfg.assist and S.armed:
        pi = None if S.pi_ref is None else S.pi_ref()
        if pi is not None:
            if S.deathtrap_skill_active:
                skills.schedule_deathtrap_recovery(player.pc_now())
            elif S.fire_requested:
                assist.set_try_sprint(pi, False)
            else:
                assist.recover_or_schedule(player.pc_now())

    # Reacquire the native reticle once after a weapon transition if sprint is
    # still active. This is event-driven and replaces per-frame HUD polling.
    if S.active and cfg.crosshair:
        pc = player.pc_now()
        if pc is not None and fields.in_sprint(pc):
            crosshair.schedule_crosshair_resync(pc, ticks=24, preserve_widget=True)
            crosshair.schedule_offhand_crosshair(pc)


def install_weapon_state_hooks():
    begin_count = 0
    end_count = 0
    for tag, candidates, is_begin in WEAPON_STATE_PATHS:
        hook_tag = "weapon-" + tag
        if hook_tag in S.hooks:
            if is_begin:
                begin_count += 1
            else:
                end_count += 1
            continue

        callback = (weapon_equip_begin if tag == "equip-begin" else
                    weapon_equip_end if tag == "equip-end" else
                    weapon_transition_begin if is_begin else weapon_transition_end)
        installed = False
        for path in candidates:
            if hooks.set_optional_hook(
                hook_tag,
                True,
                path,
                Type.POST_UNCONDITIONAL,
                callback,
            ):
                installed = True
                break

        if installed:
            if is_begin:
                begin_count += 1
            else:
                end_count += 1

    equip_end = S.hooks.get("weapon-equip-end")
    if equip_end is not None and cfg.hip_fire:
        hooks.set_optional_hook("offhand-equip-fire", True, equip_end[0], Type.PRE,
                           offhand_equip_pending_fire)
    else:
        hooks.set_hook("offhand-equip-fire", False, "", Type.PRE, offhand_equip_pending_fire)
    if "weapon-equip-begin" in S.hooks:
        post = hooks.set_optional_hook("equip-sprint-post", True, WEAPON_BRINGUP,
                                  Type.POST, equip.bringup_post)
        if post:
            hooks.set_optional_hook("equip-sprint-pre", True, WEAPON_BRINGUP,
                               Type.PRE, equip.bringup_pre)
            hooks.set_optional_hook("equip-sprint-context-pre", True, SET_INPUT_CONTEXT,
                               Type.PRE, equip.context_pre)
    equip.sync_drop_sprint_hooks(cfg.omni and cfg.assist and "weapon-accuracy" in S.hooks
                            and "equip-sprint-pre" in S.hooks and "equip-sprint-post" in S.hooks)
    S.weapon_state_events_complete = begin_count == 2 and end_count == 2


def remove_weapon_state_hooks():
    equip.clear_equip_sprint_handoffs()
    hooks.set_hook("offhand-equip-fire", False, "", Type.PRE, offhand_equip_pending_fire)
    equip.sync_drop_sprint_hooks(False)
    hooks.set_hook("equip-sprint-context-pre", False, SET_INPUT_CONTEXT,
              Type.PRE, equip.context_pre)
    hooks.set_hook("equip-sprint-pre", False, WEAPON_BRINGUP, Type.PRE, equip.bringup_pre)
    hooks.set_hook("equip-sprint-post", False, WEAPON_BRINGUP, Type.POST, equip.bringup_post)
    for tag, candidates, is_begin in WEAPON_STATE_PATHS:
        callback = (weapon_equip_begin if tag == "equip-begin" else
                    weapon_equip_end if tag == "equip-end" else
                    weapon_transition_begin if is_begin else weapon_transition_end)
        current = S.hooks.get("weapon-" + tag)
        if current is not None:
            hooks.set_hook(
                "weapon-" + tag,
                False,
                current[0],
                current[1],
                callback,
            )
    S.weapon_state_events_complete = False
    S.weapon_transition_addresses.clear()
    S.weapon_transition_refs.clear()
