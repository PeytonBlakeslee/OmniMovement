"""Precision Sprint: a partly tilted stick sprints more slowly.

Scales the pawn's own sprint speed and puts it back afterwards. Input values and
deadzones are never changed, and it runs inside the existing sprint gate.
"""
from __future__ import annotations

import math

import unrealsdk
from unrealsdk import logging

from . import fields


# A stick at its edge rarely reads exactly 1. From here on it is full speed, where the
# curve would take off at most 2%, so the speed does not flutter with a stick held there.
FULL_TILT = 0.97


def set_scale(pawn, value):
    prop = fields.sprint_scale.found  # Known once it has been read; saves a search by name
    if prop is None:
        pawn.SprintingPct = value
    else:
        pawn._set_field(prop, value)


def speed(radius, strength):
    """The part of full sprint speed for a stick tilted this far."""
    return 1.0 - strength * (1.0 - (0.35 + 0.65 * radius ** 1.5))


class PrecisionSprint:
    def __init__(self):
        self._pawn = None
        self._original = None
        self._last_write = None
        self._pawn_address = 0
        self._blocked_address = 0
        self._warned = False

    def restore(self):
        pawn = None if self._pawn is None else self._pawn()
        if pawn is not None and self._last_write is not None:
            try:
                # Never undo a subsequent change made by the game or another mod.
                if math.isclose(float(fields.sprint_scale(pawn)), self._last_write,
                                rel_tol=0.0, abs_tol=0.0001):
                    set_scale(pawn, self._original)
            except Exception:
                pass
        self._pawn = None
        self._original = None
        self._last_write = None
        self._pawn_address = 0

    def reset(self):
        self.restore()
        self._blocked_address = 0
        self._warned = False

    def follow(self, pc, x, y, pawn_address, strength):
        """update() for when only the stick may have moved since it last ran. False if that is needed."""
        radius = math.hypot(x, y)
        if radius >= FULL_TILT or strength <= 0.0:
            return self._pawn is None
        # A centered stick and a first tilt are left to update(). So is a stick that does not
        # read as a number, for which this comparison is false.
        if not radius >= 0.005 or self._pawn_address != pawn_address or self._last_write is None:
            return False
        target = self._original * speed(radius, strength)
        if abs(target - self._last_write) >= 0.005:
            try:
                self._write(fields.get_pawn(pc), target)
            except Exception:
                self.restore()
        return True

    def _write(self, pawn, target):
        if self._last_write is None or abs(target - self._last_write) >= 0.005:
            # Read the reflected value only when intending to write.
            # Otherwise leave it untouched. Every write remains protected
            # by the ownership check; restore() independently checks the
            # current value and won't overwrite another mod's edit.
            if self._last_write is not None and not math.isclose(
                float(fields.sprint_scale(pawn)), self._last_write,
                rel_tol=0.0, abs_tol=0.0001
            ):
                self.restore()
                self._blocked_address = pawn._get_address()
                if not self._warned:
                    self._warned = True
                    logging.warning('omnimovement: precision suspended: SprintingPct ownership changed')
                return
            try:
                set_scale(pawn, target)
            except Exception:
                # A reflected setter may apply the value and then raise.
                # Record only an observed match so the outer cleanup can
                # restore it without overwriting an unrelated value.
                try:
                    if math.isclose(float(fields.sprint_scale(pawn)), target,
                                    rel_tol=0.0, abs_tol=0.0001):
                        self._last_write = target
                except Exception:
                    pass
                raise
            self._last_write = target

    def update(self, pc, pi, *, enabled: bool, strength: float):
        if not enabled or pc is None or pi is None:
            self.restore()
            return
        try:
            # Check the cheap input/sprint gates before resolving the pawn.
            # In menus, on KBM, and when not sprinting, avoid all pawn reads.
            if not fields.uses_gamepad(pi) or not fields.in_sprint(pc):
                self.restore()
                return
            pawn = fields.get_pawn(pc)
            if (pawn is None or not fields.pawn_sprinting(pawn)
                    or int(fields.get_physics(pawn)) != 1 or fields.is_crouched(pawn)
                    or fields.in_cinematic(pc) or fields.ignores_movement(pc)):
                self.restore()
                return
            addr = pawn._get_address()
            if addr == self._blocked_address:
                return
            # The stick after deadzones, whether from the game or ControllerDeadzone
            x = float(fields.stick_right(pi))
            y = float(fields.stick_up(pi))
            if not (math.isfinite(x) and math.isfinite(y)):
                self.restore()
                return
            radius = min(1.0, math.hypot(x, y))
            if radius >= FULL_TILT or strength <= 0.0:
                self.restore()
                return
            # Do not alternate the native speed scale between 100% and the
            # precision floor when an unfiltered/no-deadzone stick jitters
            # between exactly zero and a tiny nonzero value. While sprint is
            # still active, zero input belongs on the same continuous curve.
            # EndSprint and every context exit still restore the original.
            if radius < 0.005:
                radius = 0.0
            # Pawn ownership is established on transitions, rather than
            # resolving a WeakPointer on every hot input callback. A weak
            # reference remains the only handle used for restoration.
            if self._pawn_address != addr:
                self.restore()
                original = float(fields.sprint_scale(pawn))
                if not 0.05 <= original <= 5.0:
                    return
                self._pawn = unrealsdk.unreal.WeakPointer(pawn)
                self._pawn_address = addr
                self._original = original

            target = self._original * speed(radius, strength)
            self._write(pawn, target)
        except Exception:
            # Fail closed and restore when native state cannot be reflected.
            self.restore()
