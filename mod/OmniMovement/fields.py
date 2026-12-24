"""Fast reads for the fields the mod needs often.

Reading `pc.Pawn` makes the SDK search the class for the name, and a player
controller has about three thousand names. `_find_prop` and `_get_field` do that
search once, but still work out the type of the field on every read, and for
objects the type of the object too. The SDK also tells where a field is stored,
so plain values are read from there directly, exactly as the SDK itself would.

Nothing checks that a field belongs to the object, so each one is looked up on the
class that declares it, and must only be used on objects of that class. The first
direct read of each field is compared with the SDK's answer; if they differ, or the
SDK does not say where the field is, that field keeps using the SDK.
"""
import ctypes

import unrealsdk

POINTER = ctypes.c_size_t
NUMBERS = {"ByteProperty": ctypes.c_uint8, "IntProperty": ctypes.c_int32, "FloatProperty": ctypes.c_float,
           "ByteAttributeProperty": ctypes.c_uint8, "IntAttributeProperty": ctypes.c_int32,
           "FloatAttributeProperty": ctypes.c_float}
REMEMBERED = 16


def direct_reader(prop):
    """A function that reads this property from memory, or None if only the SDK can."""
    kind, offset = prop.Class.Name, prop.Offset_Internal
    if prop.ArrayDim != 1 or offset <= 0:
        return None
    if kind == "BoolProperty":
        mask = prop.FieldMask
        flags = ctypes.c_uint32.from_address
        return (lambda obj: flags(obj._get_address() + offset).value & mask != 0) if mask else None
    if kind in NUMBERS:
        number = NUMBERS[kind].from_address
        return lambda obj: number(obj._get_address() + offset).value
    if kind in ("ObjectProperty", "ComponentProperty"):
        stored = POINTER.from_address
    elif kind == "NameProperty":
        stored = ctypes.c_uint64.from_address
    else:
        return None
    # The memory is read every time; only the Python object for the same pointer or name is reused
    known = {}

    def read(obj):
        raw = stored(obj._get_address() + offset).value
        if raw in known:
            return known[raw]
        if len(known) >= REMEMBERED:
            known.clear()
        value = known[raw] = obj._get_field(prop)
        return value
    return read


def place(prop):
    """Where a value that direct_reader reads is stored: number type, offset and the bits that count."""
    kind = prop.Class.Name
    if kind == "BoolProperty":
        return ctypes.c_uint32, prop.Offset_Internal, prop.FieldMask
    if kind in ("ObjectProperty", "ComponentProperty"):
        return POINTER, prop.Offset_Internal, -1
    if kind == "NameProperty":
        return ctypes.c_uint64, prop.Offset_Internal, -1
    return NUMBERS[kind], prop.Offset_Internal, -1


def same_value(a, b):
    if a is None or b is None:
        return a is b
    if hasattr(a, "_get_address"):
        return a._get_address() == b._get_address()
    return a == b or a != a and b != b


class Field:
    __slots__ = ("found", "name", "owner", "read")
    search = "_find_prop"

    def __init__(self, owner, name):
        self.owner, self.name = owner, name
        self.found, self.read = None, self.first_read

    def __call__(self, obj):
        return self.read(obj)

    def by_name(self, obj):
        return getattr(obj, self.name)

    def by_field(self, obj):
        return obj._get_field(self.found)

    def fits_object(self, obj):
        return True

    def stored(self, obj):
        """(number type, address, bits) of this field in `obj`, or None if only the SDK can read it."""
        if self.read == self.first_read:
            self.read(obj)
        if self.read in (self.first_read, self.by_name, self.by_field) or not self.fits_object(obj):
            return None
        number, offset, bits = place(self.found)
        return number, obj._get_address() + offset, bits

    def first_read(self, obj):
        if obj is None:
            return getattr(obj, self.name)  # The usual error, without giving up on the field
        try:
            self.found = getattr(unrealsdk.find_class(self.owner), self.search)(self.name)
            value = obj._get_field(self.found)
        except Exception:
            self.found, self.read = None, self.by_name
            return getattr(obj, self.name)
        self.read = self.by_field
        if self.search == "_find_prop":
            try:
                direct = direct_reader(self.found)
                if direct is not None and same_value(direct(obj), value):
                    self.read = direct
            except Exception:
                pass
        return value


class Method(Field):
    """The same for a function; calling it with an object gives the bound function."""
    __slots__ = ()
    search = "_find"


class_pointer = Field("Core.Object", "Class")


def class_address(obj):
    return class_pointer(obj)._get_address()


class Checked(Field):
    """For objects that may be of another class, like a vehicle where a player pawn is usual.

    Each class is compared once and remembered; other classes get the ordinary lookup.
    """
    __slots__ = ("fits",)

    def __init__(self, owner, name):
        super().__init__(owner, name)
        self.fits = {}

    def fits_object(self, obj):
        self(obj)
        return self.fits.get(class_address(obj), False)

    def __call__(self, obj):
        if obj is None:
            return getattr(obj, self.name)
        fits = self.fits.get(class_address(obj))
        if fits is None:
            kind = obj.Class
            try:
                fits = bool(kind._inherits(unrealsdk.find_class(self.owner)))
            except Exception:
                fits = False
            self.fits[kind._get_address()] = fits
        return self.read(obj) if fits else getattr(obj, self.name)


class CheckedMethod(Checked):
    __slots__ = ()
    search = "_find"


contexts = {}


def declares_context(player_class, context):
    """Whether a character class lists this input context. The lists are fixed game data."""
    key = player_class._get_address(), context
    if key not in contexts:
        if len(contexts) >= REMEMBERED:
            contexts.clear()
        contexts[key] = any(str(item.ContextName) == context for item in player_class.InputContexts)
    return contexts[key]


# Any controller, and any pawn including vehicles
get_pawn = Field("Engine.Controller", "Pawn")
get_input = Field("Engine.PlayerController", "PlayerInput")
get_world = Field("Engine.Actor", "WorldInfo")
get_hud = Field("Engine.PlayerController", "myHUD")
jump_pressed = Field("Engine.PlayerController", "bPressedJump")
is_ducking = Field("Engine.PlayerController", "bDuck")
in_cinematic = Field("Engine.PlayerController", "bCinematicMode")
ignores_movement = Field("Engine.PlayerController", "bIgnoreMoveInput")
get_physics = Field("Engine.Actor", "Physics")
is_crouched = Field("Engine.Pawn", "bIsCrouched")
wants_crouch = Field("Engine.Pawn", "bWantsToCrouch")
is_injured = Field("Engine.Pawn", "bIsInjured")
is_dead = Field("Engine.Pawn", "bIsDead")
pawn_sprinting = Field("Engine.Pawn", "bIsSprinting")
get_weapon = Field("Engine.Pawn", "Weapon")
get_offhand = Field("Engine.Pawn", "OffHandWeapon")
get_vehicle = Field("Engine.Pawn", "DrivenVehicle")
forces_root_velocity = Field("Engine.Pawn", "bForceRMVelocity")
forces_velocity = Field("Engine.Pawn", "bForceRegularVelocity")
is_deleted = Field("Engine.Actor", "bDeleteMe")
get_player_info = Field("Engine.Controller", "PlayerReplicationInfo")
is_local = Method("Engine.PlayerController", "IsLocalPlayerController")
status_menu_open = Field("Engine.PlayerController", "bStatusMenuOpen")
get_pauser = Field("Engine.WorldInfo", "Pauser")
frame_seconds = Field("Engine.WorldInfo", "DeltaSeconds")
world_time = Field("Engine.WorldInfo", "TimeSeconds")
controller_of = Field("Engine.Pawn", "Controller")
extra_weapon = Field("Engine.Pawn", "AdditionalMainWeapon")
extra_offhand = Field("Engine.Pawn", "AdditionalOffhandWeapon")

get_role = Field("Engine.Actor", "Role")
get_velocity = Field("Engine.Actor", "Velocity")
get_instigator = Field("Engine.Actor", "Instigator")
ground_speed = Field("Engine.Pawn", "GroundSpeed")

# Player pawns, unless the player drives something
action_skill = Checked("WillowGame.WillowPawn", "MyActionSkill")
is_reloading = Checked("WillowGame.WillowPawn", "bReloading")
pawn_reloading = CheckedMethod("WillowGame.WillowPawn", "IsReloading")
stops_root_motion = Checked("WillowGame.WillowPawn", "bRMForceStop")
can_sprint = CheckedMethod("WillowGame.WillowPlayerPawn", "CanSprint")
sprint_fire_nodes = Checked("WillowGame.WillowPlayerPawn", "FireWhileSprintingAnimNodes")
wants_slam = Checked("WillowGame.WillowPlayerPawn", "bWantsToSlam")
can_continue = CheckedMethod("WillowGame.WillowPlayerPawn", "CanContinueSprinting")
skill_running = CheckedMethod("WillowGame.WillowPawn", "IsActionSkillRunning")
sprint_scale = Field("Engine.Pawn", "SprintingPct")
skill_changes_input = Checked("WillowGame.ActionSkill", "bModifiesInput")
skill_controller = Checked("WillowGame.ActionSkill", "MyWillowPC")
skill_pawn = Checked("WillowGame.ActionSkill", "MyWillowPlayerPawn")

# Weapons
is_firing = Method("Engine.Weapon", "IsFiring")
put_down = Field("Engine.Weapon", "bWeaponPutDown")
zoom_state = Checked("WillowGame.WillowWeapon", "ZoomState")
weapon_zoomed = CheckedMethod("WillowGame.WillowWeapon", "bZoomed")
is_equipping = CheckedMethod("WillowGame.WillowWeapon", "IsEquipping")
is_putting_down = CheckedMethod("WillowGame.WillowWeapon", "IsPuttingDown")
shows_crosshair = Checked("WillowGame.WillowWeapon", "bCrosshairEnabled")

# HUD
hud_movie = Checked("WillowGame.WillowHUD", "HUDMovie")
status_movie = Checked("WillowGame.WillowHUD", "StatusMenuExMovie")
hud_shown = Field("Engine.HUD", "bShowHUD")
movie_crosshair = Checked("WillowGame.WillowHUDGFxMovie", "CrosshairWidget")
widget_movie = Checked("WillowGame.HUDWidget_Base", "MyHUDMovie")
widget_weapon = Checked("WillowGame.HUDWidget_Crosshairs", "WWeap")
outer_clip = Checked("WillowGame.HUDWidget_Crosshairs", "OuterClip")
inner_clip = Checked("WillowGame.HUDWidget_Crosshairs", "InnerClip")
is_scope_crosshair = Checked("WillowGame.HUDWidget_Crosshairs", "bScopeCrosshair")
is_dual_crosshair = Checked("WillowGame.HUDWidget_Crosshairs", "bDualWieldCrosshair")
clip_flag = Method("GFxUI.GFxObject", "GetBool")
show_clip = Method("GFxUI.GFxObject", "SetVisible")
crosshair_shown = Checked("WillowGame.HUDWidget_Crosshairs", "CrosshairVisibility")

# The controller that owns a WillowPlayerInput
in_sprint = Field("WillowGame.WillowPlayerController", "bInSprintState")
zoom_pending = Field("WillowGame.WillowPlayerController", "bPendingZoom")
in_air_boost = Field("WillowGame.WillowPlayerController", "bInAirBoostState")
defers_movies = Field("WillowGame.WillowPlayerController", "bStopgapBlockForDeferredMovies")
get_lunge = Field("WillowGame.WillowPlayerController", "CurrentLunge")
blood_rush = Field("WillowGame.WillowPlayerController", "BloodRushState")
blood_rush_locks = Field("WillowGame.WillowPlayerController", "bBloodRushIsDisablingMovement")
shared_action = Field("WillowGame.WillowPlayerController", "PerformingSharedWeaponAction")
throws_grenade = Field("WillowGame.WillowPlayerController", "bThrowingGrenade")
in_shared_action = Field("WillowGame.WillowPlayerController", "bPerformingSharedWeaponAction")
in_melee = Field("WillowGame.WillowPlayerController", "bPerformingMeleeAttack")
weapons_restricted = Field("WillowGame.WillowPlayerController", "bWeaponsRestricted")
wants_fire = Field("WillowGame.WillowPlayerController", "bWantsToFire")
pressed_sprint = Field("WillowGame.WillowPlayerController", "bPressedSprint")
sprint_disabled = Field("WillowGame.WillowPlayerController", "DisableSprinting")
is_zoomed = Method("WillowGame.WillowPlayerController", "IsZoomed")
menu_open = Checked("WillowGame.WillowPlayerReplicationInfo", "bGFxMenuOpen")
class_definition = Field("WillowGame.WillowPlayerController", "PlayerClass")
get_ui = Field("WillowGame.WillowPlayerController", "GFxUIManager")
get_lurch = Field("WillowGame.WillowPlayerController", "CurrentLurch")
accuracy_pool = Field("Engine.Controller", "AccuracyPool")
sprint_modifiers = Field("WillowGame.WillowPlayerController", "SprintModifiers")
gunzerk_hands_swapped = Field("WillowGame.WillowPlayerController", "bGunzerkingAutoSwitch")
fire_delayed = Field("WillowGame.WillowPlayerController", "bFireDelay")

# Player input
get_context = Field("WillowGame.WillowPlayerInput", "CurrentInputContextName")
game_forward = Field("Engine.PlayerInput", "aForward")
input_allowed = Field("WillowGame.WillowPlayerInput", "bCanSprint")
tries_sprint = Field("WillowGame.WillowPlayerInput", "bTryToSprint")
get_forward = Field("Engine.PlayerInput", "aBaseY")
get_strafe = Field("Engine.PlayerInput", "aStrafe")
uses_gamepad = Field("Engine.PlayerInput", "bUsingGamepad")
stick_right = Field("Engine.PlayerInput", "RawJoyRight")
stick_up = Field("Engine.PlayerInput", "RawJoyUp")
