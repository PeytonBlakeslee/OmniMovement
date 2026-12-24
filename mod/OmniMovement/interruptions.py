"""Action-state helpers and conditional ownership of action-exit skid timing."""
import unrealsdk

from . import fields


def action_interrupted(
    pc,
    *,
    weapon_transitioning=False,
    check_equipping_fallback=False,
    check_weapon_transition=True,
):
    """Cheap hot-path guard; only call IsEquipping if state hooks were unavailable."""
    pawn = None if pc is None else fields.get_pawn(pc)
    if pawn is None:
        return True

    if (
        fields.throws_grenade(pc)
        or fields.in_shared_action(pc)
        or fields.in_melee(pc)
    ):
        return True
    if not check_weapon_transition:
        return False
    weapon = fields.get_weapon(pawn)
    if weapon_transitioning or (weapon is not None and fields.put_down(weapon)):
        return True
    if not check_equipping_fallback or weapon is None:
        return False

    try:
        return bool(fields.is_equipping(weapon)())
    except Exception:
        return False


class ActionSkid:
    """Expire only the local action-interruption skid with conditional ownership."""

    def __init__(self):
        self.owner = None
        self.original = self.written = self.expires = None

    def restore(self):
        pc = None if self.owner is None else self.owner()
        if pc is not None and float(fields.get_lurch(pc).StartTime) == self.written:
            fields.get_lurch(pc).StartTime = self.original
        self.owner = None
        self.original = self.written = self.expires = None

    def update(self, pc):
        if self.owner is None:
            return
        owner = self.owner()
        if owner is None:
            self.restore()
        elif (
            pc is None
            or owner._get_address() != pc._get_address()
            or float(fields.get_lurch(owner).StartTime) != self.written
        ):
            self.restore()
        elif float(fields.world_time(fields.get_world(owner))) >= self.expires:
            self.restore()

    def cancel(self, pc):
        self.restore()
        now = float(fields.world_time(fields.get_world(pc)))
        start = float(fields.get_lurch(pc).StartTime)
        duration = float(fields.get_lurch(pc).Duration)
        if duration <= 0.0 or not start <= now < start + duration:
            return
        self.owner = unrealsdk.unreal.WeakPointer(pc)
        self.original = start
        self.expires = start + duration
        self.written = start - duration - 1.0
        try:
            fields.get_lurch(pc).StartTime = self.written
        except Exception:
            # The reflected assignment may have taken effect before raising.
            # restore() compares the current value before writing it back.
            try:
                self.restore()
            except Exception:
                pass  # Retain the receipt if cleanup itself could not finish.
            raise
        self.written = float(fields.get_lurch(pc).StartTime)
