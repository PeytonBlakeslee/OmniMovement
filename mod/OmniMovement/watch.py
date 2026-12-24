"""The Pre-Sequel: skip the work of a sprinting frame in which nothing changed.

After a complete input frame that found an ordinary sprint, every stored value it was
based on is remembered. The next frames only compare those values in memory. Any
difference and any button or action (they all call tps.forget_frame) leads to a complete
frame again. What has no stored value to compare, such as an answer from the game's own
functions, is asked for ten times a second, and once a second everything is looked at.
"""
from __future__ import annotations

import time

import unrealsdk

from . import fields, steady, tps, tps_fire
from .state import S, cfg

ASK_EVERY = 0.1  # Seconds
COMPLETE_EVERY = 1.0

# The player and pawn come first: the values after them may only be read while those are the same
CONTROLLER = (fields.get_input, fields.get_pawn, fields.get_world, fields.get_player_info)
FLAGS = (fields.in_sprint, fields.shared_action, fields.fire_delayed, fields.is_ducking, fields.in_cinematic,
         fields.ignores_movement, fields.blood_rush, fields.blood_rush_locks, fields.in_air_boost,
         fields.wants_fire, fields.status_menu_open, fields.defers_movies, fields.zoom_pending, fields.in_melee)
PAWN = (fields.get_weapon, fields.get_offhand, fields.action_skill, fields.controller_of, fields.get_vehicle,
        fields.extra_weapon, fields.extra_offhand, fields.get_physics, fields.is_crouched, fields.wants_crouch,
        fields.is_injured, fields.is_dead, fields.is_deleted, fields.wants_slam, fields.forces_root_velocity,
        fields.forces_velocity, fields.stops_root_motion, fields.pawn_sprinting)
INPUT = (fields.get_context, fields.uses_gamepad)


class Watch:
    __slots__ = ("ask_at", "complete_at", "frame", "firing_pose", "gamepad", "pawn_address", "pc", "pi_address",
                 "stick", "values")

    def __init__(self, pc, pi, pawn, values, stick):
        self.pc, self.pi_address = unrealsdk.unreal.WeakPointer(pc), pi._get_address()
        self.pawn_address, self.gamepad = pawn._get_address(), fields.uses_gamepad(pi)
        self.values, self.stick = values, stick

    def completed(self, frame, firing_pose, now):
        self.firing_pose = firing_pose
        self.frame, self.ask_at, self.complete_at = frame, now + ASK_EVERY, now + COMPLETE_EVERY

    def unchanged(self):
        for value, bits, expected in self.values:
            if value.value & bits != expected:
                return False
        return True


def stored(field, obj):
    where = field.stored(obj)
    if where is None:
        S.watch_unreadable = True  # The SDK has to be asked for it, so every frame stays complete
    return where


def stick_position(pi):
    """The two numbers with the raw stick position, or None."""
    places = stored(fields.stick_right, pi), stored(fields.stick_up, pi)
    return None if None in places else tuple(number.from_address(address) for number, address, _ in places)


def stored_values(pc, pi, pawn):
    """What to compare, in a safe order, or None if one of the fields is not readable in memory."""
    rows = [(field, pc) for field in CONTROLLER + FLAGS] + [(field, pi) for field in INPUT]
    rows += [(field, pawn) for field in PAWN]
    rows += [(fields.get_pauser, fields.get_world(pc)), (fields.menu_open, fields.get_player_info(pc))]
    if S.steady is not None:
        rows.append((fields.input_allowed, pi))  # The game's answer about the stick
    for obj, field in ((fields.get_weapon(pawn), fields.zoom_state),
                       (fields.action_skill(pawn), fields.skill_changes_input)):
        if obj is not None:
            rows.append((field, obj))
    places = {}  # Many flags share one number
    for field, obj in rows:
        where = stored(field, obj)
        if where is None:
            return None
        number, address, bits = where
        places[number, address] = places.get((number, address), 0) | bits
    values = []
    for (number, address), bits in places.items():
        value = number.from_address(address)
        values.append((value, bits, value.value & bits))
    return tuple(values)


def repeatable(pi, pawn):
    """Whether this frame may be repeated."""
    if S.watch_unreadable or S.tps_frame is None or S.tps_crosshair_owner is None and cfg.crosshair:
        return False
    # Skills with their own timing or input stay with complete frames
    skill = fields.action_skill(pawn)
    return str(fields.get_context(pi)) == "DefaultOnFoot" and (skill is None or not fields.skill_changes_input(skill))


def has_firing_pose(pc, pawn, now):
    """Whether the gun is up, or still on its way down, and needs its step in every frame."""
    return bool(cfg.hip_fire and (tps_fire.firing(pc, pawn) or not S.fire_pose.resting(pawn, now - S.tps_fired_at)))


def same_answers(watch, pi, now):
    """Whether what a complete frame asks, and finds no stored value for, is still as it was."""
    try:
        local = tps.local_input(pi)
        return (local is not None and has_firing_pose(local[0], local[2], now) == watch.firing_pose
                and getattr(fields.get_lunge(local[0]), "Target", None) is None)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def remember(pc, pi, pawn):
    """After a complete frame that found an ordinary sprint."""
    watch, now = S.tps_watch, time.monotonic()
    S.tps_watch = None
    if not repeatable(pi, pawn):
        return
    firing_pose = has_firing_pose(pc, pawn, now)
    if watch is not None and watch.pi_address == pi._get_address() and watch.unchanged():
        watch.completed(S.tps_frame, firing_pose, now)
        S.tps_watch = watch
        return
    values = stored_values(pc, pi, pawn)
    stick = stick_position(pi)
    if values is not None and stick is not None:
        watch = Watch(pc, pi, pawn, values, stick)
        watch.completed(S.tps_frame, firing_pose, now)
        S.tps_watch = watch


def same_frame(pi, precision_frame):
    """Do the little a frame needs if nothing changed. False asks for a complete one."""
    watch, now = S.tps_watch, time.monotonic()
    if watch is None or now >= watch.complete_at or watch.pi_address != pi._get_address():
        return False
    pc = watch.pc()
    if pc is None or not watch.unchanged():
        return False
    if now >= watch.ask_at:
        if not same_answers(watch, pi, now):
            return False
        watch.ask_at = now + ASK_EVERY
    pawn = None
    if S.steady is None or watch.firing_pose:  # The game still asks this frame's callbacks
        pawn, frame = fields.get_pawn(pc), watch.frame
        frame.time, frame.busy, frame.new = float(fields.world_time(fields.get_world(pc))), None, False
        S.tps_frame = frame
    else:
        S.tps_frame = None
    if cfg.precision and watch.gamepad:
        x, y = watch.stick
        if not S.precision.follow(pc, x.value, y.value, watch.pawn_address, cfg.precision_strength):
            precision_frame(pc, pi, pawn or fields.get_pawn(pc))
    if watch.firing_pose:
        tps_fire.fire_pose_frame(pc, pi, pawn)
    if S.steady is not None:
        S.tps_center_moved_at = now
    else:
        steady.tps_same_frame(pc, pi)
    return True
