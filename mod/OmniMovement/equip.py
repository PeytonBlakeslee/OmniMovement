"""Carrying an active sprint through equipping a weapon."""
from __future__ import annotations

import math
import time

from unrealsdk.hooks import Type

from . import assist, fields, hooks, player, sprint, sprint_fire, travel, zer0
from .names import INPUT_FRAME, PLAYER_TICK, POST_PLAYER_INPUT, WEAPON_DROP
from .state import S, cfg


def equip_sprint_owner(pc, weapon):
    """Match the incoming weapon to the current local pawn and exact hand."""
    if pc is None or weapon is None:
        return None
    pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
    if pawn is None or pi is None or not player.same(fields.controller_of(pawn), pc):
        return None
    if not player.same(fields.get_instigator(weapon), pawn):
        return None
    if player.same(weapon, fields.get_weapon(pawn)):
        hand = 0
    elif player.same(weapon, fields.get_offhand(pawn)):
        hand = 1
    else:
        return None
    return (hand, pc._get_address(), pawn._get_address(), pi._get_address(), weapon._get_address())


def drop_sprint_pre(obj, args, ret, func):
    if not (S.active and cfg.omni and cfg.assist and cfg.baseline and S.armed):
        return
    try:
        pc = player.pc_now()
        owner = equip_sprint_owner(pc, obj)
        if owner is not None and fields.in_sprint(pc):
            now = time.perf_counter()
            if S.drop_sprint_scope is None or now >= S.drop_sprint_scope[1]:
                S.drop_sprint_scope = (owner, now + 0.25)
    except Exception:
        pass


def drop_sprint_post(obj, args, ret, func):
    if S.drop_sprint_scope is not None and obj._get_address() == S.drop_sprint_scope[0][4]:
        S.drop_sprint_scope = None


def sync_drop_sprint_hooks(enabled):
    if enabled and hooks.set_optional_hook("drop-sprint-post", True, WEAPON_DROP,
                                     Type.POST_UNCONDITIONAL, drop_sprint_post):
        if hooks.set_optional_hook("drop-sprint-pre", True, WEAPON_DROP, Type.PRE, drop_sprint_pre):
            return
    S.drop_sprint_scope = None
    hooks.set_hook("drop-sprint-pre", False, WEAPON_DROP, Type.PRE, drop_sprint_pre)
    hooks.set_hook("drop-sprint-post", False, WEAPON_DROP, Type.POST_UNCONDITIONAL, drop_sprint_post)


def equip_sprint_skid(pc):
    try:
        lurch = fields.get_lurch(pc)
        return (float(lurch.StartTime), float(lurch.Duration),
                float(lurch.LocMagnitude), float(lurch.RotMagnitude))
    except Exception:
        return None


def expire_equip_sprint_skid(pc, pending):
    """Expire only a new, still-owned camera skid created by this equip."""
    skid = pending.get("equip_skid")
    if skid is None or skid != equip_sprint_skid(pc):
        return
    try:
        now = float(fields.world_time(fields.get_world(pc)))
        if skid[1] > 0.0 and 0.0 <= now - skid[0] <= 0.10:
            S.action_skid.cancel(pc)
            sprint.schedule_action_skid_tick()
    except Exception:
        pass


def bringup_pre(obj, args, ret, func):
    if not (S.active and cfg.omni and cfg.assist and "equip-sprint-post" in S.hooks):
        return
    try:
        pc = player.pc_now()
        owner = equip_sprint_owner(pc, obj)
        if owner is None:
            return
        hand = owner[0]
        S.equip_sprint_handoffs.pop(hand, None)
        if S.armed and fields.in_sprint(pc):
            activation = (hand == 1
                          and str(fields.get_context(fields.get_input(pc))) != "Gunzerking")
            started = time.perf_counter()
            S.equip_sprint_handoffs[hand] = dict(
                owner=owner, started=started, deadline=started + 0.25,
                phase="bringup", attempts=0, activation=activation, context_before=None,
                last_input=None, context_zero_until=0.0,
                travel_owner=equip_activation_travel_owner(pc, owner) if activation else None,
                old_skid=equip_sprint_skid(pc) if fields.get_offhand(fields.get_pawn(pc)) is not None else None)
    except Exception:
        return


def bringup_post(obj, args, ret, func):
    if not S.equip_sprint_handoffs:
        return
    try:
        pc = player.pc_now()
        owner = equip_sprint_owner(pc, obj)
        if owner is None:
            return
        pending = S.equip_sprint_handoffs.get(owner[0])
        if pending is None or pending["owner"] != owner or pending["phase"] != "bringup":
            return
        if fields.in_sprint(pc) or time.perf_counter() >= pending["deadline"]:
            S.equip_sprint_handoffs.pop(owner[0], None)
        else:
            pending["phase"] = "ready"
            old_skid = pending["old_skid"]
            if old_skid is not None:
                skid = equip_sprint_skid(pc)
                if skid is not None and skid != old_skid:
                    pending["equip_skid"] = skid
    except Exception:
        return


def equip_activation_travel_owner(pc, owner):
    """Treat already-sprinting, verified spawn settling separately from travel."""
    if not S.travel_pending:
        return None
    try:
        generation = (owner[1], owner[3], owner[2])
        # These bookkeeping flags may still be settling even when BL2 has
        # already admitted a real local sprint in the destination. Verify the
        # actual state, without changing the rest of travel recovery.
        if (S.travel_budget.active and S.travel_generation == generation
                and fields.is_local(pc)() and fields.in_sprint(pc)
                and len(fields.sprint_modifiers(pc)) > 0
                and assist.context(pc) and equip_activation_world_loaded(pc)):
            return (S.travel_epoch, generation)
    except Exception:
        pass
    return None


def equip_activation_world_loaded(pc):
    world = fields.get_world(pc)
    return (fields.get_pauser(world) is None and not world.IsPreparingMapChange()
            and world.Game is not None and not world.Game.bLevelChange)


def equip_activation_world_ready(pc, *, settling=False):
    if (S.travel_modal_open or S.crosshair_modal_open
            or not equip_activation_world_loaded(pc)):
        return False
    if not settling:
        return not S.travel_close_pending
    # During the narrow destination exception, ask the live HUD. A stale
    # close-settling bit is not proof of a modal, and a real blocker still wins.
    pri, ui = fields.get_player_info(pc), fields.get_ui(pc)
    return (pri is not None and not fields.menu_open(pri)
            and ui is not None and not ui.IsBlockingMoviePlaying())


def equip_sprint_veto(pc, pawn, pi, now, pending):
    """Return a specific blocker. Only unstable handoff state merits a retry."""
    if not (S.active and cfg.omni and cfg.assist and S.armed):
        return "disabled-or-walk"
    if S.travel_pending:
        if (not S.travel_budget.active or pending["travel_owner"] != (S.travel_epoch, S.travel_generation)
                or not equip_activation_world_loaded(pc)):
            return "travel"
        if not equip_activation_world_ready(pc, settling=True):
            return "destination-hud"
    if fields.get_pauser(fields.get_world(pc)) is not None:
        return "paused"
    if S.crosshair_modal_open:
        return "modal-hud"
    if fields.get_player_info(pc) is None:
        return "missing-player-info"
    if fields.menu_open(fields.get_player_info(pc)):
        return "gfx-menu"
    if fields.get_vehicle(pawn) is not None or fields.is_deleted(pawn):
        return "not-on-foot"
    physics = int(fields.get_physics(pawn))
    if physics not in (1, 2):
        return "not-on-foot"
    if assist.assist_crouching(pc, pawn) or assist.crouch_sprint_paused():
        return "crouch"
    if (S.deathtrap_skill_active or zer0.execute_waiting() or S.knockback_until > now
            or fields.forces_root_velocity(pawn) or fields.forces_velocity(pawn) or fields.stops_root_motion(pawn)
            or fields.throws_grenade(pc) or fields.in_melee(pc)
            or fields.in_shared_action(pc)):
        return "action"
    if player.fast_zoomed(pc, fields.get_weapon(pawn)):
        return "ads"
    if fields.is_reloading(pawn) or sprint_fire.pose_reload_active(pawn):
        return "reload"
    if not assist.raw_moving(pc, pi=pi):
        return "no-movement"
    if not assist.context(pc, pi=pi, pawn=pawn):
        return "input-context"
    if physics == 2:
        return "airborne"
    if fields.jump_pressed(pc):
        return "jump-input"
    # The native end path must remove the prior sprint's modifiers before
    # DoSprint can safely apply a new set.
    if len(fields.sprint_modifiers(pc)):
        return "sprint-modifiers"
    return None


def stop_equip_sprint_frames():
    hooks.set_hook("equip-sprint-input", False, POST_PLAYER_INPUT, Type.POST, input_post)
    hooks.set_hook("equip-sprint-tick", False, PLAYER_TICK, Type.POST_UNCONDITIONAL, tick)


def clear_equip_sprint_handoffs():
    S.drop_sprint_scope = None
    S.equip_sprint_handoffs.clear()
    stop_equip_sprint_frames()


def watch_equip_sprint_frames():
    input_hook = hooks.set_optional_hook("equip-sprint-input", True, POST_PLAYER_INPUT, Type.POST,
                                   input_post)
    # A reflected input hook can register without being dispatched by the live
    # game. PlayerTick also owns the deadline and provides a bounded fallback.
    tick_hook = hooks.set_hook("equip-sprint-tick", True, PLAYER_TICK, Type.POST_UNCONDITIONAL,
                          tick)
    return bool(input_hook or tick_hook)


def try_equip_sprint(pc, weapon, *, input_ready):
    owner = equip_sprint_owner(pc, weapon)
    if owner is None:
        return "owner"
    hand = owner[0]
    pending = S.equip_sprint_handoffs.get(hand)
    if pending is None or pending["owner"] != owner:
        return "owner"
    now = time.perf_counter()
    if now >= pending["deadline"] or pending["attempts"] >= 3:
        S.equip_sprint_handoffs.pop(hand, None)
        return "expired"
    if pending["phase"] != "ready":
        return pending["phase"]
    if fields.in_sprint(pc):
        S.equip_sprint_handoffs.pop(hand, None)
        return "already-sprinting"

    pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
    veto = equip_sprint_veto(pc, pawn, pi, now, pending)
    if veto is not None:
        if veto == "destination-hud" and pending["activation"]:
            # A HUD veto at equip entry can clear after the native menu
            # handoff. Keep the exact destination retry and let the live
            # HUD continue to veto it until it is actually ready.
            pending["deadline"] = max(pending["deadline"], pending["started"] + 0.75)
            return veto
        if veto == "airborne" and pending["activation"]:
            # Keep this exact activation intent until landing, without
            # starting airborne sprint or replacing the velocity.
            pending["deadline"] = pending["started"] + 1.25
            return veto
        if (veto not in ("sprint-modifiers", "input-context", "modal-hud", "jump-input",
                         "missing-player-info", "gfx-menu")
                and not (veto == "no-movement" and not input_ready)):
            S.equip_sprint_handoffs.pop(hand, None)
        return veto
    if equip_sprint_owner(pc, weapon) != owner:
        S.equip_sprint_handoffs.pop(hand, None)
        return "owner"
    pending["attempts"] += 1
    pending["phase"] = "calling"
    pawn.DoSprint(False)
    if S.equip_sprint_handoffs.get(hand) is not pending:
        return "superseded"
    if fields.in_sprint(pc):
        expire_equip_sprint_skid(pc, pending)
        if pending["activation"] and pending["attempts"] < 3:
            pending["phase"] = "resumed"
        else:
            S.equip_sprint_handoffs.pop(hand, None)
        return "resumed"
    if pending["attempts"] >= 3:
        S.equip_sprint_handoffs.pop(hand, None)
    else:
        pending["phase"] = "ready"
    return "native-denied"


def resume_equip_sprint(weapon):
    if not S.equip_sprint_handoffs:
        return False
    try:
        result = try_equip_sprint(player.pc_now(), weapon, input_ready=False)
        if S.equip_sprint_handoffs and not watch_equip_sprint_frames():
            S.equip_sprint_handoffs.clear()
        return result == "resumed"
    except Exception:
        clear_equip_sprint_handoffs()
        return False


def frame(pc, *, input_hook=True):
    if not (S.active and cfg.omni and cfg.assist and S.armed and pc is not None):
        clear_equip_sprint_handoffs()
        return
    try:
        pawn, pi = fields.get_pawn(pc), fields.get_input(pc)
        if pawn is None or pi is None:
            clear_equip_sprint_handoffs()
            return
        now = time.perf_counter()
        if not assist.raw_moving(pc, pi=pi):
            # Never retry on neutral input. A verified context change can
            # clear one native sample before the held input is read again.
            if input_hook:
                for hand, pending in tuple(S.equip_sprint_handoffs.items()):
                    weapon = fields.get_offhand(pawn) if hand == 1 else fields.get_weapon(pawn)
                    if (now < min(pending["context_zero_until"], pending["deadline"])
                            and equip_sprint_owner(pc, weapon) == pending["owner"]):
                        pending["context_zero_until"] = -1.0
                    else:
                        S.equip_sprint_handoffs.pop(hand, None)
                if not S.equip_sprint_handoffs:
                    stop_equip_sprint_frames()
            elif not any(now < max(pending["started"] + 0.03, pending["context_zero_until"])
                         for pending in S.equip_sprint_handoffs.values()):
                clear_equip_sprint_handoffs()
            return
        for hand, pending in tuple(S.equip_sprint_handoffs.items()):
            weapon = fields.get_weapon(pawn) if hand == 0 else fields.get_offhand(pawn)
            if (now >= pending["deadline"]
                    or equip_sprint_owner(pc, weapon) != pending["owner"]
                    or (pending["phase"] == "resumed" and not fields.in_sprint(pc))):
                S.equip_sprint_handoffs.pop(hand, None)
            elif pending["phase"] == "ready":
                if input_hook:
                    pending["last_input"] = now
                    if pending["context_zero_until"] > 0.0:
                        pending["context_zero_until"] = -1.0
                elif ("equip-sprint-input" in S.hooks
                      and now - (pending["last_input"] or pending["started"]) < 0.03):
                    continue
                try_equip_sprint(pc, weapon, input_ready=True)
        if not S.equip_sprint_handoffs:
            stop_equip_sprint_frames()
    except Exception:
        clear_equip_sprint_handoffs()


def input_post(obj, args, ret, func):
    if player.local_input(obj) is not None:
        frame(player.pc_now())


def tick(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is not None:
        frame(pc, input_hook=False)


def stop_activation_input_frame():
    S.activation_input_frame = None
    hooks.set_hook("activation-input-frame", False, INPUT_FRAME, Type.POST_UNCONDITIONAL,
              activation_gamepad_frame)


def activation_stick_aligned(native, physical):
    if physical is None or len(physical) != 2:
        return False
    x, y = native
    px, py = physical
    n, p = math.hypot(x, y), math.hypot(px, py)
    return (0.25 <= n <= 1.5 and 0.30 <= p <= 1.45
            and x * px + y * py >= 0.92 * n * p)


def capture_activation_input(obj, args):
    if not (S.active and cfg.omni and cfg.assist and S.armed):
        return
    try:
        if str(args.NewContextName) != "Gunzerking" or str(obj.CurrentInputContextName) == "Gunzerking":
            return
        pi = player.local_input(obj)
        pc = None if pi is None else player.pc_now()
        if pc is None or fields.get_pawn(pc) is None or fields.get_offhand(fields.get_pawn(pc)) is None or S.travel_input.synthetic:
            return
        pending = S.equip_sprint_handoffs.get(1)
        if not (fields.in_sprint(pc) or (pending is not None and pending["activation"])):
            return
        settling = bool(S.travel_pending and S.travel_budget.active and pending is not None
                        and pending["travel_owner"] == (S.travel_epoch, S.travel_generation))
        if ((S.travel_pending and not settling)
                or not equip_activation_world_ready(pc, settling=settling)
                or not assist.context(pc, pi=pi)):
            return
        owner = (pc._get_address(), fields.get_pawn(pc)._get_address(), pi._get_address())
        native = (float(fields.get_forward(pi)), float(fields.get_strafe(pi)))
        physical = S.travel_input.activation_stick_sample(pi)
        if physical is None:
            # Steam Input or ambiguous XInput slots can leave the independent
            # sample unavailable even while the local engine sees a gamepad.
            # Require both live native axes and the preceding native snapshot
            # to agree before borrowing the snapshot for the context-drop frame.
            # Capturing an engine sample does not write input. The writer
            # still requires current focus and local gamepad mode, so a
            # transient focus read at capture cannot discard a valid frame.
            if not fields.uses_gamepad(pi):
                return
            raw = (float(fields.stick_up(pi)), float(fields.stick_right(pi)))
            if (not activation_stick_aligned(native, raw)
                    or abs(math.hypot(*native) - math.hypot(*raw)) > 0.25):
                return
            native = raw
        else:
            if math.hypot(*native) <= 0.015:
                native = (float(fields.stick_up(pi)), float(fields.stick_right(pi)))
                if abs(math.hypot(*native) - math.hypot(*physical)) > 0.25:
                    return
            if not activation_stick_aligned(native, physical):
                return
        if hooks.set_optional_hook("activation-input-frame", True, INPUT_FRAME,
                              Type.POST_UNCONDITIONAL, activation_gamepad_frame):
            S.activation_input_frame = (owner, time.perf_counter() + 0.08, native, physical,
                                       S.travel_epoch if settling else None)
    except Exception:
        return


def activation_gamepad_frame(obj, args, ret, func):
    pi = player.local_input(obj)
    if pi is None:
        return
    pending = S.activation_input_frame
    stop_activation_input_frame()
    if pending is None:
        return
    try:
        pc = player.pc_now()
        if (not (S.active and cfg.omni and cfg.assist and S.armed) or pc is None
                or fields.get_pawn(pc) is None or time.perf_counter() >= pending[1]
                or not player.same(fields.get_input(pc), pi)
                or (pc._get_address(), fields.get_pawn(pc)._get_address(), pi._get_address()) != pending[0]
                or str(fields.get_context(pi)) != "Gunzerking"
                or (S.travel_pending and (pending[4] != S.travel_epoch or not S.travel_budget.active))
                or not equip_activation_world_ready(pc, settling=S.travel_pending)
                or not assist.skill_assist_context(pc, pi=pi)):
            return
        physical = S.travel_input.activation_stick_sample(pi)
        if pending[3] is None:
            # Recheck native gamepad ownership. A recovered independent
            # sample can veto the fallback on a release or direction change.
            allowed = (S.travel_input.activation_gamepad_active(pi)
                       and (physical is None or (
                           activation_stick_aligned(pending[2], physical)
                           and abs(math.hypot(*pending[2]) - math.hypot(*physical)) <= 0.25)))
        else:
            allowed = (activation_stick_aligned(pending[2], physical)
                       and math.dist(pending[3], physical) <= 0.18)
        if allowed:
            S.travel_input.bridge_activation_frame(pi, pending[2])
            if S.travel_input.synthetic:  # failed rollback, retry only cleanup
                travel.stop_travel_input_handoff()
    except Exception:
        return


def context_pre(obj, args, ret, func):
    capture_activation_input(obj, args)
    pending = S.equip_sprint_handoffs.get(1)
    if pending is None or not pending["activation"]:
        return
    try:
        pi = player.local_input(obj)
        pc = None if pi is None else player.pc_now()
        pending["context_before"] = None
        if (pc is not None and (pending["phase"] == "ready"
                                or (pending["phase"] == "resumed" and fields.in_sprint(pc)))
                and equip_sprint_owner(pc, fields.get_offhand(fields.get_pawn(pc))) == pending["owner"]
                and assist.raw_moving(pc, pi=pi)):
            pending["context_before"] = str(fields.get_context(pi))
    except Exception:
        pass


def context_post(pc, pi):
    pending = S.equip_sprint_handoffs.get(1)
    if pending is None:
        return
    try:
        before = pending["context_before"]
        pending["context_before"] = None
        if (before is None or before == "Gunzerking"
                or str(fields.get_context(pi)) != "Gunzerking"
                or pc is None
                or equip_sprint_owner(pc, fields.get_offhand(fields.get_pawn(pc))) != pending["owner"]):
            return
        if pending["context_zero_until"] == 0.0:
            # SetInputContext can clear one native input frame. Never resume on zero input, but don't discard
            # this verified retry until the next actual input sample.
            pending["context_zero_until"] = time.perf_counter() + 0.04
        if pending["phase"] != "resumed":
            return
        if fields.in_sprint(pc):
            S.equip_sprint_handoffs.pop(1, None)
            return
        # Verified second interruption, bracketed by the exact local context call.
        pending["activation"] = False
        pending["phase"] = "ready"
        try_equip_sprint(pc, fields.get_offhand(fields.get_pawn(pc)), input_ready=False)
    except Exception:
        S.equip_sprint_handoffs.pop(1, None)
