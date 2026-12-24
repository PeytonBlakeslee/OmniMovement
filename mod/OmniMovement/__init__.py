"""Omnidirectional sprinting for Borderlands 2 and The Pre-Sequel."""
from __future__ import annotations

from mods_base import SETTINGS_DIR, Mod, build_mod
from unrealsdk import logging

from . import lifecycle, options
from ._settings_migration import migrate_settings


class OmniMovementMod(Mod):
    def enable(self):
        """Do not stay marked as enabled when a required hook could not be installed."""
        try:
            super().enable()
        except Exception as exc:
            logging.warning("omnimovement: enable failed; restoring SDK Disabled state: " + repr(exc))
            if self.is_enabled:
                # mods_base sets is_enabled before calling on_enable, so its own
                # disable path is what releases the hooks that did go in.
                try:
                    self.disable(dont_update_setting=True)
                except Exception as cleanup_exc:
                    logging.warning("omnimovement: activation cleanup failed: " + repr(cleanup_exc))


migrate_settings(SETTINGS_DIR)
mod = build_mod(
    cls=OmniMovementMod,
    settings_file=SETTINGS_DIR / "OmniMovement.json",
    options=options.ALL,
    hooks=[],
    on_enable=lifecycle.on_enable,
    on_disable=lifecycle.on_disable,
)
mod.iter_display_options = options.groups
lifecycle.mod = mod
