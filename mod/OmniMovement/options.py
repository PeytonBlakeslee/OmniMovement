"""The options shown in the menu and the settings they turn into."""
from __future__ import annotations

from mods_base import BoolOption, GroupedOption, SliderOption, SpinnerOption

from .names import IS_TPS
from .reversal import INSTANT, RESPONSIVE, VANILLA
from .state import cfg


class DirectionOption(SpinnerOption):
    """Direction selector with compatibility for an older Vanilla label."""

    def _from_json(self, value):
        if isinstance(value, str) and value.startswith("Vanilla"):
            value = VANILLA
        super()._from_json(value)


omni = BoolOption(
    identifier="omni",
    value=True,
    display_name="Omnidirectional Sprint",
    description="Allow sprinting in any horizontal direction.",
)
assist = BoolOption(
    identifier="assist",
    value=True,
    display_name="Sprint Assist",
    description="Toggle remembered Sprint and Walk modes with your normal Sprint action.",
)
starting = BoolOption(
    identifier="starting",
    value=True,
    display_name="Starting Mode",
    true_text="Sprint",
    false_text="Walk",
    description="Choose the starting Sprint Assist mode on enable or a new character.",
)
direction = DirectionOption(
    identifier="direction",
    value=VANILLA,
    choices=[VANILLA, RESPONSIVE, INSTANT],
    wrap_enabled=True,
    display_name="Direction Changes",
    description="Sprint direction changes: native momentum, faster turns, or near-instant reversal.",
    is_hidden=IS_TPS,
)
gap_window = SliderOption(
    identifier="gap_window",
    value=50,
    min_value=0,
    max_value=250,
    step=10,
    is_integer=True,
    display_name="Center Gap Window (ms)",
    description="Keep sprint briefly through neutral input, including gaps between key presses.",
)
coyote_time = BoolOption(
    identifier="coyote_time",
    value=True,
    display_name="Coyote Time",
    description="Allow one normal jump shortly after walking off a ledge.",
    is_hidden=IS_TPS,
)
coyote_window = SliderOption(
    identifier="coyote_window",
    value=200,
    min_value=0,
    max_value=1000,
    step=10,
    is_integer=True,
    display_name="Coyote Time Window (ms)",
    description="Time after leaving a ledge to jump; 0 ms disables the window.",
    is_hidden=IS_TPS,
)
hip_fire = BoolOption(
    identifier="hip_fire",
    value=True,
    display_name="Sprint While Hip-Firing",
    true_text="On",
    false_text="Off",
    description="Continue an existing sprint while firing from the hip.",
)
begin_fire_sprint = BoolOption(
    identifier="begin_fire_sprint",
    value=True,
    display_name="Begin Sprint While Firing",
    true_text="On",
    false_text="Off",
    description="Start sprinting while hip-firing. Requires Sprint While Hip-Firing.",
)
crosshair = BoolOption(
    identifier="crosshair",
    value=True,
    display_name="Crosshair While Sprinting",
    true_text="On",
    false_text="Off",
    description="Show the normal weapon crosshair while sprinting.",
)
baseline = BoolOption(
    identifier="baseline",
    value=True,
    display_name="Walking Accuracy While Sprinting",
    description=("Use your weapon's walking accuracy while sprinting. Enable before the next sprint."
                 if IS_TPS else "Use your weapon's walking accuracy while sprinting."),
)
precision = BoolOption(
    identifier="precision",
    value=True,
    display_name="Precision Sprint",
    description="Scale sprint speed with partial controller-stick input. Full stick stays unchanged.",
)
precision_strength = SliderOption(
    identifier="precision_strength",
    value=70,
    min_value=0,
    max_value=100,
    step=5,
    is_integer=True,
    display_name="Precision Strength (%)",
    description="Set partial-stick sprint slowdown. Requires Precision Sprint; full stick stays unchanged.",
)


def sync_config(overrides=None):
    if overrides is None:
        overrides = {}

    def value(option):
        return overrides.get(option.identifier, option.value)

    cfg.omni = bool(value(omni))
    cfg.assist = bool(value(assist))
    cfg.starting = bool(value(starting))
    cfg.direction = str(value(direction))
    cfg.gap = max(0.0, float(value(gap_window)) / 1000.0)
    cfg.hip_fire = bool(value(hip_fire))
    cfg.begin_fire_sprint = bool(value(begin_fire_sprint))
    cfg.crosshair = bool(value(crosshair))
    cfg.baseline = bool(value(baseline))
    cfg.precision = bool(value(precision))
    cfg.precision_strength = max(0.0, min(1.0, float(value(precision_strength)) / 100.0))
    cfg.coyote = bool(value(coyote_time))
    cfg.coyote_window = max(0.0, min(1.000, float(value(coyote_window)) / 1000.0))

    # Hidden BL2 settings may remain persisted in the shared settings file;
    # they must not turn anything on here. The saved options themselves are
    # left alone, so Borderlands 2 keeps its values.
    if IS_TPS:
        cfg.direction = VANILLA
        cfg.coyote = False
        cfg.coyote_window = 0.0


# Kept flat and in this order, so saved settings stay where they are
ALL = [omni, assist, starting, direction, gap_window, coyote_time, coyote_window, hip_fire,
       begin_fire_sprint, crosshair, baseline, precision, precision_strength]


def groups():
    """How the menu shows them. Saved settings do not depend on this."""
    movement = [omni, assist, starting, gap_window] if IS_TPS else [omni, assist, starting, direction, gap_window]
    yield GroupedOption("Sprint & Movement", movement)
    if not IS_TPS:
        yield GroupedOption("Jumping", [coyote_time, coyote_window])
    yield GroupedOption("Combat", [hip_fire, begin_fire_sprint, baseline, crosshair])
    yield GroupedOption("Controller", [precision, precision_strength])
