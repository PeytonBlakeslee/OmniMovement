"""Lets the game itself allow sprinting in any direction, for as long as that is switched on.

Once per frame WillowPlayerInput.PlayerInput decides whether the input may sprint:

    bCanSprint = (vect(0,1,0) dot Normal(InputDirection)) >= 0.7071

and InputAllowsSprint only returns that. While switched on the line reads

    bCanSprint = Square(RawJoyUp) + Square(RawJoyRight) >= least

in the same number of bytes, the rest filled with the engine's "do nothing" instruction.
The left side is copied as it is from PreProcessInput, where the game measures the stick
the same way. Nothing is written unless both live scripts hold exactly the expected
instructions once. Both games compile these lines to the same bytes.
"""
from __future__ import annotations

import re
import struct

import unrealsdk

from .native_hipfire import BL2_SCRIPT_TARRAY_OFFSET, NativeHipFirePatch

PLAYER_INPUT = "WillowGame.WillowPlayerInput:PlayerInput"
PREPARE_INPUT = "WillowGame.WillowPlayerInput:PreProcessInput"

GREATER, GREATER_EQUAL = b"\xB1", b"\xB3"  # native(177) and native(179), both (float, float)
ADD, SQUARE_OF_FIELD = b"\xAE", b"\xC2\x01"  # native(174) and native(194)
DOT, VECTOR, NORMAL_OF_LOCAL = b"\xDB", b"\x23", b"\xE2\x00"
NOTHING = b"\x0B"
END, FLOAT = b"\x16", b"\x1E"
REFERENCE = rb"(?:.{8}|.{4})"  # Live scripts hold object references in eight bytes, files in four

ORIGINAL = re.compile(
    rb"\x14\x2D\x01" + REFERENCE + b"("
    + re.escape(GREATER_EQUAL + DOT + VECTOR + struct.pack("<3f", 0.0, 1.0, 0.0) + NORMAL_OF_LOCAL)
    + REFERENCE + re.escape(END + END + FLOAT + struct.pack("<f", 0.7071) + END) + b")", re.DOTALL)


STICK_SIZE = re.compile(
    re.escape(GREATER) + b"(" + re.escape(ADD + SQUARE_OF_FIELD) + REFERENCE + re.escape(END + SQUARE_OF_FIELD)
    + REFERENCE + re.escape(END + END) + b")" + re.escape(SQUARE_OF_FIELD), re.DOTALL)


def any_direction(size, least, length):
    """`least` is a stick size, compared squared like the game's own expression."""
    line = GREATER_EQUAL + size + FLOAT + struct.pack("<f", least * least) + END
    if len(line) > length:
        raise RuntimeError("no room for the replacement")
    return line + NOTHING * (length - len(line))


class AnyDirectionPatch:
    """Changes the comparison and puts it back, checking the bytes before and after every write."""

    def __init__(self):
        self.written = None  # The bytes in place of the original ones, while switched on
        self.error = None  # Once set, the script is never changed again
        self.found = None  # (script address, script size, offset, original bytes, stick size expression)
        self.memory = NativeHipFirePatch()

    def script(self, path=PLAYER_INPUT):
        function = unrealsdk.find_object("Function", path)
        header = self.memory._read(int(function._get_address()) + BL2_SCRIPT_TARRAY_OFFSET, 12)
        if header is None:
            raise RuntimeError("script array not readable")
        address, size, space = struct.unpack("<III", header)
        if address < 0x10000 or not 64 <= size <= space <= 0x10000:
            raise RuntimeError("unexpected script array")
        return address, size

    def find(self):
        self.memory._init_winapi()
        address, size = self.script()
        matches = list(ORIGINAL.finditer(self.memory._read(address, size) or b""))
        stick = list(STICK_SIZE.finditer(self.memory._read(*self.script(PREPARE_INPUT)) or b""))
        if len(matches) != 1 or len(stick) != 1:
            raise RuntimeError("sprint direction check found %d times, stick size %d" % (len(matches), len(stick)))
        self.found = address, size, matches[0].start(1), matches[0][1], stick[0][1]

    def replace(self, before, after):
        address, size, offset, _, _ = self.found
        if self.script() != (address, size):
            raise RuntimeError("the script moved")
        if self.memory._read(address + offset, len(before)) != before:
            raise RuntimeError("the script was changed by something else")
        self.memory._write(address + offset, after)
        if self.memory._read(address + offset, len(after)) != after:
            raise RuntimeError("write not confirmed")

    def apply(self, least):
        """Allow any input of at least this size. True when that is now in place."""
        if self.error is not None or self.written is not None:
            return False
        try:
            if self.found is None:
                self.find()
            _, _, _, original, stick = self.found
            patched = any_direction(stick, least, len(original))
            self.written = patched  # Before writing, so a failure is still put right by restore
            self.replace(original, patched)
            return True
        except Exception as exc:
            self.error = repr(exc)
            self.restore()
            return False

    def restore(self):
        if self.written is None:
            return True
        try:
            address, _, offset, original, _ = self.found
            if self.memory._read(address + offset, len(original)) != original:
                self.replace(self.written, original)
            self.written = None
            return True
        except Exception as exc:
            self.error = self.error or repr(exc)
            return False
