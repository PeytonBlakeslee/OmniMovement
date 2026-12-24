"""The local player: cached identity and the basic questions about its state."""
from __future__ import annotations

import unrealsdk
from mods_base import get_pc

from . import fields, tps, weapon_state
from .fire_pose import firing_pose_context, on_foot
from .interruptions import action_interrupted
from .names import IS_TPS
from .state import S


def same(a, b):
    return a is not None and b is not None and a._get_address() == b._get_address()


def cache_local(pc):
    if pc is None:
        S.coyote.invalidate()
        S.pc_ref = S.pi_ref = None
        S.pc_address = S.pi_address = S.local_pawn_address = 0
        return None

    pi = fields.get_input(pc)
    pawn = fields.get_pawn(pc)
    pc_address = pc._get_address()
    pi_address = 0 if pi is None else pi._get_address()
    pawn_address = 0 if pawn is None else pawn._get_address()
    if (pc_address, pi_address, pawn_address) != (
            S.pc_address, S.pi_address, S.local_pawn_address):
        S.coyote.invalidate()
    S.pc_ref = unrealsdk.unreal.WeakPointer(pc)
    S.pi_ref = None if pi is None else unrealsdk.unreal.WeakPointer(pi)
    S.pc_address, S.pi_address, S.local_pawn_address = pc_address, pi_address, pawn_address
    return pc


def pc_now(*, refresh=False):
    pc = None if S.pc_ref is None else S.pc_ref()
    if not refresh and pc is not None:
        return pc
    try:
        return cache_local(get_pc(possibly_loading=True))
    except Exception:
        return pc


def local_pc(obj):
    if obj is None:
        return None
    if S.pc_address and obj._get_address() == S.pc_address:
        return pc_now()
    pc = pc_now(refresh=not S.pc_address)
    return pc if pc is not None and same(obj, pc) else None


def local_input(obj):
    if obj is None:
        return None
    if S.pi_address and obj._get_address() == S.pi_address:
        return None if S.pi_ref is None else S.pi_ref()
    pc = pc_now(refresh=not S.pc_address)
    if pc is not None and fields.get_input(pc) is not None and same(obj, fields.get_input(pc)):
        cache_local(pc)
        return fields.get_input(pc)
    # The last level's PlayerInput may remain alive after travel even when the
    # destination is running a new one. Reacquire ONLY during bounded travel.
    if S.travel_pending:
        fresh = pc_now(refresh=True)
        if fresh is not None and fields.get_input(fresh) is not None and same(obj, fields.get_input(fresh)):
            cache_local(fresh)
            return fields.get_input(fresh)
    return None


def is_local_pawn(obj):
    return (
        obj is not None
        and bool(S.local_pawn_address)
        and obj._get_address() == S.local_pawn_address
    )


def basic_context(pc, pi=None, pawn=None, *, fire_pose_only=False):
    if pc is None:
        return False
    pi = fields.get_input(pc) if pi is None else pi
    pawn = fields.get_pawn(pc) if pawn is None else pawn
    if pi is None or pawn is None:
        return False
    # Presentation-only callers (sprint-fire pose and sprint crosshair) may use
    # stock character skill contexts. Movement, sprint-gate, and recovery
    # predicates retain the narrow on_foot() requirement.
    if not ((tps.tps_on_foot(pc, pi, pawn) if IS_TPS else firing_pose_context(pc, pawn, pi)) if fire_pose_only else on_foot(pawn, pi)):
        return False
    return not (
        fields.is_injured(pawn)
        or fields.is_dead(pawn)
        or fields.in_cinematic(pc)
        or fields.ignores_movement(pc)
    )


def fast_zoomed(pc, weapon):
    if fields.zoom_pending(pc):
        return True
    if weapon is not None:
        try:
            return int(fields.zoom_state(weapon)) != 0
        except Exception:
            pass
    try:
        return bool(fields.is_zoomed(pc)())
    except Exception:
        return False


def interrupted(pc):
    return action_interrupted(
        pc,
        weapon_transitioning=weapon_state.has_weapon_transition(pc),
        check_equipping_fallback=not S.weapon_state_events_complete,
    )
