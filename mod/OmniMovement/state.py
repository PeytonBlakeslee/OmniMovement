"""Everything the mod remembers while it runs, in one place."""
from __future__ import annotations

import secrets

from .coyote import CoyoteTime
from .fire_pose import AdaptiveFirePose
from .interruptions import ActionSkid
from .names import IS_TPS
from .native_hipfire import NativeHipFirePatch
from .native_sprint import AnyDirectionPatch
from .precision import PrecisionSprint
from .recovery_budget import RecoveryBudget
from .reversal import VANILLA, Reversal
from .travel_input import HeldInputHandoff

if IS_TPS:
    from .tps_fire_pose import TPSGroundFirePose


class Config:
    """The current option values, converted once when an option changes."""

    def __init__(self):
        self.omni = True
        self.assist = True
        self.starting = True
        self.direction = VANILLA
        self.gap = 0.100
        self.hip_fire = True
        self.begin_fire_sprint = True
        self.crosshair = True
        self.baseline = True
        self.precision = True
        self.precision_strength = 0.70
        self.coyote = True
        self.coyote_window = 0.200


class State:
    """Runtime state. Reset by lifecycle.reset_runtime_motion and each feature's own cleanup."""

    def __init__(self):
        self.hooks = {}
        self.known_functions = set()
        # The SDK can report False after inserting a hook, and only exposes identifier
        # presence, not callback identity. Isolate this module instance's identifiers
        # from predictable collisions while retaining the SDK's compatibility fallback.
        self.hook_instance_nonce = secrets.token_hex(16)
        self.hook_sequence = 0
        self.active = False

        self.pc_ref = None
        self.pi_ref = None
        self.pc_address = 0
        self.pi_address = 0
        self.local_pawn_address = 0
        self.weapon_address = 0

        self.armed = True
        self.assist_press_held = False
        self.zero_execute_waiting_cleanup = None
        self.zero_execute_seed_pending = None
        self.zero_execute_early_ready = False  # Execute control restored and native sprint permits
        self.zero_final_physics_snapshot = None  # (skill, pc, pawn, horizontal, tick)
        self.zero_deception_cast_edge = None      # (pc address, real-time expiry)
        self.crouch_sprint_pause_until = 0.0
        self.pause_sprint_grace_until = 0.0
        self.ads_sprint_edge = None
        self.combat_action_active = False
        self.combat_fire_mask = 0
        self.combat_fire_tail = None  # (controller, pawn, offhand addresses, grace end, deadline)
        self.try_sprint_written = None
        self.assist_recovery_ready_frames = 0
        self.assist_airborne_hold = False
        self.gate_last_moving_at = None
        self.gate_sprinting = False
        self.any_direction = AnyDirectionPatch()
        self.steady = None  # The per-frame hooks taken off during a steady sprint
        self.steady_frames = 0
        self.tps_watch = None  # Stored values that allow short frames in The Pre-Sequel
        self.watch_unreadable = False
        self.tps_fired_at = 0.0
        self.reversal_last_at = None

        self.reversal = Reversal()
        self.native_hipfire = NativeHipFirePatch()
        self.native_hipfire_active = False
        self.requested_fire_entry = False
        self.active_fire_entry = False
        self.sprint_fire_entry_remaining = 0
        self.fire_pose = TPSGroundFirePose() if IS_TPS else AdaptiveFirePose()
        self.action_skid = ActionSkid()
        self.travel_input = HeldInputHandoff()
        self.activation_input_frame = None  # same-pawn, one native input frame after Gunzerk context entry
        self.precision = PrecisionSprint()

        # Kept separately from airborne/action interruption handling. A map transition
        # can clear native pending sprint after Omni has already remembered Sprint.
        self.travel_pending = False
        self.travel_mode = None
        self.travel_budget = RecoveryBudget()
        self.travel_ready_ticks = 0
        self.travel_initial_rearm_at = 0.0
        self.travel_modal_open = False
        self.travel_close_pending = False
        self.travel_close_ready_ticks = 0
        self.travel_generation = None
        self.travel_epoch = 0
        self.travel_ready_validated = False
        self.travel_verified_sprint = False
        self.travel_last_rearm_at = 0.0
        self.travel_walk_hook_live = False
        self.travel_walk_last_attempt = 0.0
        self.melee_nonforward_event_at = 0.0
        self.melee_nonforward_controller = 0

        self.deathtrap_skill_active = False
        self.deathtrap_skill_ref = None
        self.deathtrap_context_seen = False
        self.deathtrap_recovery_ready_at = 0.0
        self.center_origin_velocity = None
        self.center_transition_origin = None
        self.center_transition_target = None
        self.center_transition_speed = 0.0
        self.center_transition_started = 0.0
        # Last moving input before the stick passed through its center
        self.center_input_previous = None
        self.center_input_started = None

        self.fire_requested = False
        self.pose_offhand_requested = False
        self.pose_reload_addresses = set()
        self.pose_reload_retry = 0
        self.fire_until = 0.0
        self.pose_release_at = 0.0
        self.hip_hooks_until = 0.0
        self.hip_hooks_live = False
        self.weapon_firing_end_available = False

        self.knockback_until = 0.0
        self.continuation_depth = 0

        self.weapon_transition_addresses = set()
        self.equip_sprint_handoffs = {}  # hand -> exact equip record, valid only for a bounded local handoff
        self.drop_sprint_scope = None  # exact local equip owner and deadline for a synchronous DropFrom
        self.weapon_transition_refs = {}
        self.weapon_state_events_complete = False

        self.sprint_depth = 0
        self.suppressed = []
        self.restoring = False
        self.accuracy_rules = {
            "AccuracyMinValue": 15.0,
            "AccuracyMaxValue": 15.0,
            "AccuracyOnIdleRegenerationRate": 3.0,
        }

        self.crosshair_widget = None
        self.crosshair_forced_widget = None
        self.offhand_crosshair = None  # weak widget and original inner clip visibility
        self.offhand_crosshair_retry = None  # pawn identity, deadline, next sample
        self.offhand_associated_widget = None  # exact widget from native AssociateWeapon
        self.offhand_native_updates = {}  # exact widgets updated since the last retry sample
        self.crosshair_inner_visible = None
        self.crosshair_movie_address = 0
        self.crosshair_retry_at = 0.0
        self.crosshair_failure_logged = False
        self.crosshair_visibility_available = False
        self.crosshair_resync_ticks = 0
        self.crosshair_resync_attempts = 0
        self.crosshair_resync_truthful_cache = False
        self.crosshair_resync_force_tick = False
        self.crosshair_resync_missed_updates = 0
        self.crosshair_resync_last_request = None
        self.crosshair_resync_native_widget_address = 0
        self.crosshair_modal_open = False

        self.coyote = CoyoteTime()
        self.coyote_ready = False
        self.coyote_attempt = None
        self.coyote_failure_logged = False
        self.coyote_traveling = False

        # The Pre-Sequel
        self.tps_assist_armed = False
        self.tps_assist_press_held = False
        self.tps_assist_owner = None
        self.tps_center_moved_at = None
        self.tps_center_owner = None
        self.tps_rearm_warned = False
        self.tps_crosshair_owner = None
        self.tps_resume_after = 0.0
        self.tps_exit_owner = None
        self.tps_resume_reason = None
        self.tps_pc_ref = None  # local controller, looked up again after tps_pc_until
        self.tps_pc_until = 0.0
        self.tps_frame = None  # answers that hold for the rest of the current frame
        self.tps_bloodrush_started = None
        self.tps_bloodrush_exit = None
        self.tps_shield_exit = None  # (local owner, skill address, real-time expiry)
        self.tps_action_edge = None  # (owner, kind, expiry); evidence only, never a synthetic action
        self.tps_skill_context_seen = None  # (owner, context, skill address, last active time)


cfg = Config()
S = State()
