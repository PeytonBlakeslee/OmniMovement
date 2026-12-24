"""The engine functions this mod listens to."""
from mods_base import Game

IS_TPS = Game.get_current() == Game.TPS

PRESSED = "WillowGame.WillowPlayerInput:SprintPressed"
RELEASED = "WillowGame.WillowPlayerInput:SprintReleased"
DUCK_PRESSED = "WillowGame.WillowPlayerInput:DuckPressed"
DUCK_RELEASED = "WillowGame.WillowPlayerInput:DuckReleased"
SPAWNED = "WillowGame.WillowPlayerController:SpawningProcessComplete"
PRE_CLIENT_TRAVEL = "WillowGame.WillowPlayerController:PreClientTravel"
NOTIFY_LOADED_WORLD = "Engine.PlayerController:NotifyLoadedWorld"
FAST_TRAVEL_REQUEST = "WillowGame.WillowPlayerController:ServerTeleportPlayerToStation"
FAST_TRAVEL_LOADED = "WillowGame.WillowPlayerController:WillowClientDisableLoadingMovie"
INPUT_ALLOWS_SPRINT = "WillowGame.WillowPlayerInput:InputAllowsSprint"
CONTINUE = "WillowGame.WillowPlayerPawn:CanContinueSprinting"
CAN_SPRINT = "WillowGame.WillowPlayerPawn:CanSprint"
SHARED_WEAPON_ACTION = "WillowGame.WillowPlayerController:PerformSharedWeaponActions"
FIRING_STATE = "Engine.Weapon:WeaponFiring.IsFiring"
START_FIRE = "WillowGame.WillowPlayerController:StartFire"
STOP_FIRE = "WillowGame.WillowPlayerController:StopFire"
WEAPON_FIRING_END_PATHS = (
    "WillowGame.WillowWeapon:WeaponFiring.EndState",
    "Engine.Weapon:WeaponFiring.EndState",
)
ADD_VELOCITY = "Engine.Pawn:AddVelocity"
BEGIN_SPRINT = "WillowGame.WillowPlayerController:BeginSprint"
END_SPRINT = "WillowGame.WillowPlayerController:EndSprint"
DO_SPRINT = "WillowGame.WillowPlayerPawn:DoSprint"
# TPS has one shared per-weapon firing veto for sprint entry and continuation.
# Unlike BL2, this path does not require changing CanSprint bytecode.
TPS_WEAPON_ALLOWS_SPRINT = "WillowGame.WillowPlayerPawn:WeaponAllowsSprinting"
TPS_FIRE_BLEND_READY = "WillowGame.WillowPlayerController:FireWhileSprintingNodeHasBlendedIn"
TPS_SKILL_PERMISSION = "WillowGame.WillowPlayerPawn:CanFireWhileSprintingSkill"
WEAPON_ACTION_COMPLETE = "WillowGame.WillowPlayerController:WeaponActionComplete"
POSE_RELOAD_BEGIN = "WillowGame.WillowWeapon:WeaponReloading.BeginState"
POSE_RELOAD_END = "WillowGame.WillowWeapon:WeaponReloading.EndState"
# Zer0's Execute restores controls at a separate skill boundary, before the
# normal weapon-action-complete cleanup at the end of the melee animation.
ZERO_EXECUTE_CONTROLS_RESTORED = "WillowGame.ExecuteActionSkill:RestorePlayerMovementPostExecute"
ZERO_EXECUTE_CLEANUP = "WillowGame.ExecuteActionSkill:CleanUpExecute"
ZERO_EXECUTE_PHYSICS_RESTORE = "WillowGame.ExecuteActionSkill:RestorePhysicsPostExecute"
MELEE_DISPATCH = "WillowGame.WillowPlayerController:Behavior_Melee"
# All stock character melee inputs are routed through Behavior_Melee; overridden
# attacks may never call the ordinary MeleeAttack function.
INIT_ACCURACY = "WillowGame.WillowPlayerController:InitAccuracyFromWeapon"
ATTRIBUTE_MODIFIER = "Engine.AttributeDefinitionBase:AddAttributeModifier"
PLAYER_TICK = "WillowGame.WillowPlayerController:PlayerTick"
INPUT_FRAME = "WillowGame.WillowPlayerInput:PreProcessInput"
POST_PLAYER_INPUT = "WillowGame.WillowPlayerInput:PlayerInput"
# SDK hook dispatch matches the canonical path, with the state after the colon.
WALKING_PROCESS_MOVE = "WillowGame.WillowPlayerController:PlayerWalking.ProcessMove"
# Called between Engine.PlayerInput.RawJoy snapshot and native PIProcessInput.
# A PRE hook on WillowPlayerInput.PlayerInput is too early (overwritten by super).
CROSSHAIR_UPDATE = "WillowGame.HUDWidget_Crosshairs:Update"
CROSSHAIR_VISIBILITY = "WillowGame.HUDWidget_Crosshairs:SetCrosshairVisibility"
CROSSHAIR_ASSOCIATE = "WillowGame.HUDWidget_Crosshairs:AssociateWeapon"
CROSSHAIR_PAUSE_STATE = "WillowGame.WillowPlayerController:SetGFxPauseMenuOpenState"
CROSSHAIR_MODAL_OPENING = "WillowGame.WillowPlayerController:ModalGameMenuOpening"
CROSSHAIR_CROUCH = "WillowGame.WillowPlayerPawn:StartCrouch"
CROSSHAIR_UNCROUCH = "WillowGame.WillowPlayerController:FinishUncrouch"
CROSSHAIR_FALLING = "WillowGame.WillowPlayerPawn:Falling"
CROSSHAIR_LANDED = "WillowGame.WillowPlayerPawn:Landed"
ACTION_SKILL_STARTED = "WillowGame.ActionSkill:OnActionSkillStarted"
ACTION_SKILL_ENDED = "WillowGame.ActionSkill:OnActionSkillEnded"
SET_INPUT_CONTEXT = "WillowGame.WillowPlayerInput:SetInputContext"
JUMP_INPUT = "WillowGame.WillowPlayerInput:Jump"
DO_JUMP = "WillowGame.WillowPlayerPawn:DoJump"
BASE_CAN_JUMP = "Engine.Pawn:CanJump"
SET_PHYSICS = "Engine.Actor:SetPhysics"

WEAPON_BRINGUP = "WillowGame.WillowWeapon:InitializeWeaponAfterBringUp"
WEAPON_DROP = "WillowGame.WillowWeapon:DropFrom"
WEAPON_STATE_PATHS = (
    (
        "equip-begin",
        (
            "WillowGame.WillowWeapon:WeaponEquipping.BeginState",
            "Engine.Weapon:WeaponEquipping.BeginState",
        ),
        True,
    ),
    (
        "equip-end",
        (
            "WillowGame.WillowWeapon:WeaponEquipping.EndState",
            "Engine.Weapon:WeaponEquipping.EndState",
        ),
        False,
    ),
    (
        "putdown-begin",
        (
            "WillowGame.WillowWeapon:WeaponPuttingDown.BeginState",
            "Engine.Weapon:WeaponPuttingDown.BeginState",
        ),
        True,
    ),
    (
        "putdown-end",
        (
            "WillowGame.WillowWeapon:WeaponPuttingDown.EndState",
            "Engine.Weapon:WeaponPuttingDown.EndState",
        ),
        False,
    ),
)
