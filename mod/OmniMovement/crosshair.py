"""Showing the normal crosshair while sprinting."""
from __future__ import annotations

import time

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Block, Type

from . import fields, hooks, player, steady, travel
from .names import (
    CROSSHAIR_ASSOCIATE, CROSSHAIR_CROUCH, CROSSHAIR_FALLING, CROSSHAIR_LANDED, CROSSHAIR_PAUSE_STATE,
    CROSSHAIR_UNCROUCH, CROSSHAIR_UPDATE, CROSSHAIR_VISIBILITY, IS_TPS, PLAYER_TICK
)
from .state import S, cfg


def clear_crosshair_widget():
    S.crosshair_widget = None
    S.crosshair_movie_address = 0
    S.crosshair_retry_at = 0.0


def get_crosshair_widget(pc, *, retry_interval=0.5):
    hud = fields.get_hud(pc)
    movie = None if hud is None else fields.hud_movie(hud)
    if movie is None:
        clear_crosshair_widget()
        return None

    movie_address = movie._get_address()
    widget = None if S.crosshair_widget is None else S.crosshair_widget()
    if (
        S.crosshair_movie_address == movie_address
        and widget is not None
        and player.same(fields.widget_movie(widget), movie)
    ):
        primary = getattr(movie, "CrosshairWidget", None)
        if primary is None or player.same(primary, widget):
            return widget
        S.crosshair_widget = None
        S.crosshair_retry_at = 0.0

    if movie_address != S.crosshair_movie_address:
        S.crosshair_widget = None
        S.crosshair_movie_address = movie_address
        S.crosshair_retry_at = 0.0

    # The direct widget can become usable between global search attempts.
    widget = owned_crosshair_widget(movie)
    if widget is None:
        now = float(fields.world_time(fields.get_world(pc)))
        if now < S.crosshair_retry_at:
            return None
        S.crosshair_retry_at = now + max(0.0, float(retry_interval))
        widget = find_crosshair_widget(movie)
    if widget is not None:
        S.crosshair_widget = unrealsdk.unreal.WeakPointer(widget)
    return widget


def owned_crosshair_widget(movie):
    """Read the current HUD's native normal reticle without a global search.

    The BL2 movie owns CrosshairWidget. Re-read it after cache invalidation;
    neither pause nor a replacement movie can reuse an older widget pointer.
    Readiness and weapon association remain the resync supervisor's checks.
    """
    try:
        widget = fields.movie_crosshair(movie)
        if (widget is not None
                and widget.Class._inherits(unrealsdk.find_class(
                    "WillowGame.HUDWidget_Crosshairs"))
                and player.same(fields.widget_movie(widget), movie)
                and not fields.is_scope_crosshair(widget) and not fields.is_dual_crosshair(widget)):
            return widget
    except Exception:
        pass
    return None  # The caller then searches for it


def find_crosshair_widget(movie):
    """Slow fallback that searches every widget."""
    for candidate in unrealsdk.find_all("WillowGame.HUDWidget_Crosshairs"):
        if (player.same(fields.widget_movie(candidate), movie)
                and not fields.is_scope_crosshair(candidate) and not fields.is_dual_crosshair(candidate)):
            return candidate
    return None


def crosshair_eligible(pc, weapon=None, *, hud=None):
    # While a modal game menu owns the HUD, do not lie about crosshair visibility.
    # BL2 temporarily removes/restores the weapon during this lifecycle, and native
    # GFx code must be allowed to complete that transition without Omni blocking it.
    if S.crosshair_modal_open:
        return False
    if IS_TPS and pc is not None and tps_reticle_menu_blocked(pc):
        return False
    if not (S.active and cfg.crosshair and pc is not None and fields.in_sprint(pc)):
        return False
    pawn = fields.get_pawn(pc)
    # Reticle visibility is presentation, like the already-fixed sprint-fire
    # arms pose. A deployed ability may keep a valid class-declared input
    # context (e.g. Scorpio) while ordinary firing and sprint stay active.
    # Require the same owned action skill + registered PlayerClass context
    # guard; do not widen the movement or sprint predicates.
    if pawn is None or not player.basic_context(pc, pawn=pawn, fire_pose_only=True):
        return False
    if weapon is None:
        weapon = fields.get_weapon(pawn)
    hud = fields.get_hud(pc) if hud is None else hud
    return bool(
        weapon is not None
        and hud is not None
        and fields.hud_shown(hud)
        and bool(fields.shows_crosshair(weapon))
        # Crosshair While Sprinting deliberately owns the normal hip-fire
        # reticle through temporary crouch/reload/melee/weapon-state changes.
        # Native suppression flags are therefore not treated as permanent loss
        # of ownership. ADS/scope remains the hard exclusion.
        and not player.fast_zoomed(pc, weapon)
    )


def weapon_ready(weapon):
    try:
        # HUD readiness follows native per-weapon state. A missed EndState
        # must not leave a reticle permanently hidden behind the assist ledger.
        return (weapon is not None and not fields.put_down(weapon)
                and not fields.is_equipping(weapon)() and not fields.is_putting_down(weapon)())
    except Exception:
        return False


def right_crosshair_ready(pc, widget):
    if not widget_ready(pc, widget) or not weapon_ready(fields.get_weapon(fields.get_pawn(pc))):
        return False
    try:
        primary = fields.movie_crosshair(fields.hud_movie(fields.get_hud(pc)))
    except AttributeError:
        primary = None
    return primary is None or player.same(primary, widget)


def hide_weapon_crosshair(widget):
    with unrealsdk.hooks.prevent_hooking_direct_calls():
        if int(fields.crosshair_shown(widget)) != 0:
            widget.SetCrosshairVisibility(bVisible=False)
        fields.show_clip(fields.outer_clip(widget))(False)
    widget.CrosshairVisibility = 0


def offhand_crosshair_matches(pc, widget, *, require_clips=True):
    try:
        pawn, hud = fields.get_pawn(pc), fields.get_hud(pc)
        weapon = fields.get_offhand(pawn)
        return bool(weapon is not None and hud is not None and fields.hud_movie(hud) is not None
                    and fields.is_dual_crosshair(widget) and not fields.is_scope_crosshair(widget)
                    and player.same(fields.widget_movie(widget), fields.hud_movie(hud))
                    and player.same(fields.widget_weapon(widget), weapon)
                    and (not require_clips
                         or (fields.outer_clip(widget) is not None and fields.inner_clip(widget) is not None)))
    except Exception:
        return False


def offhand_crosshair_eligible(pc, widget):
    return (offhand_crosshair_matches(pc, widget)
            and crosshair_eligible(pc, fields.get_offhand(fields.get_pawn(pc)))
            and weapon_ready(fields.get_offhand(fields.get_pawn(pc)))
            and not player.fast_zoomed(pc, fields.get_weapon(fields.get_pawn(pc))))


def release_offhand_crosshair(*, refresh_native=True):
    owned, S.offhand_crosshair = S.offhand_crosshair, None
    if owned is None:
        return
    try:
        widget = owned[0]()
        if widget is None:
            return
        hide_weapon_crosshair(widget)
        fields.show_clip(fields.inner_clip(widget))(owned[1])
        pc = player.pc_now()
        if refresh_native and pc is not None and offhand_crosshair_matches(pc, widget):
            with unrealsdk.hooks.prevent_hooking_direct_calls():
                widget.Update(0.0)
    except Exception:
        pass


def release_swapping_reticle(weapon):
    """Hide only the reticle owned for the weapon entering a transition."""
    try:
        right = None if S.crosshair_forced_widget is None else S.crosshair_forced_widget()
        if right is not None and player.same(right.WWeap, weapon):
            release_crosshair_visibility(refresh_native=False, include_offhand=False)
        left = None if S.offhand_crosshair is None else S.offhand_crosshair[0]()
        if left is not None and player.same(left.WWeap, weapon):
            release_offhand_crosshair(refresh_native=False)
    except Exception:
        pass


def select_offhand_crosshair(pc, widgets, updated=()):
    matches = [widget for widget in widgets if offhand_crosshair_matches(pc, widget)]
    if len(matches) == 1:
        return matches[0]
    # A visible native widget, or equivalent wrappers for the same visible
    # clip, distinguishes the live presentation from a stale association.
    visible = [widget for widget in matches if int(fields.crosshair_shown(widget)) == 1
               and bool(fields.clip_flag(fields.outer_clip(widget))("_visible"))]
    if len(visible) == 1:
        return visible[0]
    live = [widget for widget in matches if widget._get_address() in updated]
    if len(live) == 1:
        return live[0]
    if matches and all(player.same(matches[0].OuterClip, fields.outer_clip(widget)) for widget in matches[1:]):
        return matches[0]
    return None


def show_offhand_crosshair(pc, widget):
    if not offhand_crosshair_eligible(pc, widget):
        return False
    owned = None if S.offhand_crosshair is None else S.offhand_crosshair[0]()
    if owned is not None and player.same(owned, widget):
        return True
    release_offhand_crosshair(refresh_native=False)
    try:
        S.offhand_crosshair = (unrealsdk.unreal.WeakPointer(widget),
                              bool(fields.clip_flag(fields.inner_clip(widget))("_visible")))
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            widget.UpdateCrosshairFrame()
            widget.SetCrosshairVisibility(bVisible=True)
            fields.show_clip(fields.outer_clip(widget))(True)
            fields.show_clip(fields.inner_clip(widget))(True)
        widget.CrosshairVisibility = 0
        return True
    except Exception:
        release_offhand_crosshair(refresh_native=False)
        return False


def offhand_crosshair_visibility(pc, widget, args):
    owned = None if S.offhand_crosshair is None else S.offhand_crosshair[0]()
    try:
        if not offhand_crosshair_eligible(pc, widget):
            if owned is not None and player.same(owned, widget):
                release_offhand_crosshair(refresh_native=False)
            if (offhand_crosshair_matches(pc, widget)
                    and crosshair_eligible(pc, fields.get_offhand(fields.get_pawn(pc)))
                    and not player.fast_zoomed(pc, fields.get_weapon(fields.get_pawn(pc)))
                    and not weapon_ready(fields.get_offhand(fields.get_pawn(pc)))):
                hide_weapon_crosshair(widget)
                return Block
            return
        if owned is not None and player.same(owned, widget):
            widget.CrosshairVisibility = 0
            return Block
        # A real native show, or a hide of a visible widget, identifies the
        # live widget when more than one cached association matches the gun.
        if owned is None and (bool(args.bVisible) or int(fields.crosshair_shown(widget)) == 1):
            if show_offhand_crosshair(pc, widget):
                return Block
    except Exception:
        return


def offhand_crosshair_update(obj, args, ret, func):
    # Only installed during a bounded retry. Association alone is ambiguous
    # when a stale copy of the same weapon's widget is also in this movie.
    if S.offhand_crosshair_retry is None or S.offhand_crosshair is not None:
        return
    try:
        pc = player.pc_now()
        if offhand_crosshair_matches(pc, obj):
            S.offhand_native_updates[obj._get_address()] = unrealsdk.unreal.WeakPointer(obj)
    except Exception:
        pass


def stop_offhand_crosshair_retry():
    S.offhand_crosshair_retry = None
    S.offhand_associated_widget = None
    S.offhand_native_updates.clear()
    hooks.set_hook("offhand-crosshair-update", False, CROSSHAIR_UPDATE, Type.POST,
              offhand_crosshair_update)
    hooks.set_hook("offhand-crosshair-retry", False, PLAYER_TICK, Type.POST_UNCONDITIONAL,
              offhand_crosshair_tick)


def schedule_offhand_crosshair(pc, *, pending_draw=False):
    if not (S.active and cfg.crosshair and pc is not None and fields.get_pawn(pc) is not None
            and (pending_draw or fields.get_offhand(fields.get_pawn(pc)) is not None)):
        return
    now = time.perf_counter()
    owner = pc._get_address(), fields.get_pawn(pc)._get_address()
    pending = S.offhand_crosshair_retry
    if pending is not None and pending[0] == owner and now < pending[1]:
        return
    S.offhand_native_updates.clear()
    S.offhand_crosshair_retry = (owner, now + 3.0, now)
    if not hooks.set_hook("offhand-crosshair-retry", True, PLAYER_TICK, Type.POST_UNCONDITIONAL,
                     offhand_crosshair_tick):
        S.offhand_crosshair_retry = None
        return
    hooks.set_optional_hook("offhand-crosshair-update", True, CROSSHAIR_UPDATE, Type.POST,
                       offhand_crosshair_update)


def offhand_crosshair_tick(obj, args, ret, func):
    pc = player.local_pc(obj)
    if pc is None:
        return
    try:
        pending = S.offhand_crosshair_retry
        now = time.perf_counter()
        if (pending is None or not (S.active and cfg.crosshair) or fields.get_pawn(pc) is None
                or pending[0] != (pc._get_address(), fields.get_pawn(pc)._get_address())
                or now >= pending[1] or S.crosshair_modal_open):
            stop_offhand_crosshair_retry()
            return
        if now < pending[2]:
            return
        S.offhand_crosshair_retry = (pending[0], pending[1], now + 0.10)
        owned = None if S.offhand_crosshair is None else S.offhand_crosshair[0]()
        associated = None if S.offhand_associated_widget is None else S.offhand_associated_widget()
        if (associated is not None and not player.same(owned, associated)
                and offhand_crosshair_matches(pc, associated, require_clips=False)):
            show_offhand_crosshair(pc, associated)
            return
        if owned is not None and offhand_crosshair_eligible(pc, owned):
            # A native HUD rebuild can hide the clip without changing WWeap.
            if not (fields.clip_flag(fields.outer_clip(owned))("_visible") and fields.clip_flag(fields.inner_clip(owned))("_visible")):
                with unrealsdk.hooks.prevent_hooking_direct_calls():
                    fields.show_clip(fields.outer_clip(owned))(True)
                    fields.show_clip(fields.inner_clip(owned))(True)
                owned.CrosshairVisibility = 0
            return
        release_offhand_crosshair()
        weapon = fields.get_offhand(fields.get_pawn(pc))
        if (not fields.in_sprint(pc) or not weapon_ready(weapon)
                or not crosshair_eligible(pc, weapon)):
            return
        updated = {address for address, ref in S.offhand_native_updates.items()
                   if offhand_crosshair_matches(pc, ref())}
        S.offhand_native_updates.clear()
        widget = select_offhand_crosshair(
            pc, unrealsdk.find_all("WillowGame.HUDWidget_Crosshairs"), updated)
        if widget is not None:
            show_offhand_crosshair(pc, widget)
    except Exception:
        stop_offhand_crosshair_retry()


def take_crosshair_ownership(widget, *, keep_cache_hidden=True):
    owned = None if S.crosshair_forced_widget is None else S.crosshair_forced_widget()
    if owned is not None and not player.same(owned, widget):
        release_crosshair_visibility(include_offhand=False)
        owned = None

    if owned is None:
        try:
            S.crosshair_inner_visible = bool(fields.clip_flag(fields.inner_clip(widget))("_visible"))
        except Exception:
            S.crosshair_inner_visible = None
        S.crosshair_forced_widget = unrealsdk.unreal.WeakPointer(widget)
        try:
            with unrealsdk.hooks.prevent_hooking_direct_calls():
                widget.UpdateCrosshairFrame()
                widget.SetCrosshairVisibility(bVisible=True)
            fields.show_clip(fields.outer_clip(widget))(True)
            fields.show_clip(fields.inner_clip(widget))(True)
            # Steady state keeps the native cache at Hidden so repeated native hide
            # requests become no-ops while the real clips remain visible. During a
            # pause/HUD lifecycle repair we deliberately keep this cache truthful
            # until the restored widget has settled for a few HUD updates.
            if keep_cache_hidden:
                widget.CrosshairVisibility = 0
        except Exception:
            release_crosshair_visibility(include_offhand=False)
            raise
        return True
    return False


def ensure_crosshair_visible(pc, widget=None, *, force_clips=False):
    if not crosshair_eligible(pc):
        release_crosshair_visibility(include_offhand=False)
        return False

    if widget is None:
        widget = get_crosshair_widget(pc)
    if widget is None or bool(fields.is_scope_crosshair(widget)) or bool(fields.is_dual_crosshair(widget)):
        release_crosshair_visibility(include_offhand=False)
        return False

    if not right_crosshair_ready(pc, widget):
        release_crosshair_visibility(refresh_native=False, include_offhand=False)
        return False
    try:
        take_crosshair_ownership(widget)
        if force_clips:
            fields.show_clip(fields.outer_clip(widget))(True)
            fields.show_clip(fields.inner_clip(widget))(True)
            widget.CrosshairVisibility = 0
        return True
    except Exception as exc:
        release_crosshair_visibility(include_offhand=False)
        clear_crosshair_widget()
        if not S.crosshair_failure_logged:
            logging.warning("omnimovement: sprint reticle update failed: " + repr(exc))
            S.crosshair_failure_logged = True
        return False


def release_crosshair_visibility(*, refresh_native=True, include_offhand=True):
    if include_offhand:
        release_offhand_crosshair(refresh_native=refresh_native)
    widget = None if S.crosshair_forced_widget is None else S.crosshair_forced_widget()
    inner_visible = S.crosshair_inner_visible
    S.crosshair_forced_widget = None
    S.crosshair_inner_visible = None
    if widget is None:
        return

    pc = player.pc_now()
    try:
        if int(fields.crosshair_shown(widget)) == 0:
            widget.CrosshairVisibility = 1
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            widget.SetCrosshairVisibility(bVisible=False)
        if inner_visible is not None:
            fields.show_clip(fields.inner_clip(widget))(inner_visible)
        if (
            refresh_native and pc is not None
            and right_crosshair_ready(pc, widget)
            and fields.get_hud(pc) is not None
            and player.same(fields.widget_movie(widget), fields.hud_movie(fields.get_hud(pc)))
        ):
            with unrealsdk.hooks.prevent_hooking_direct_calls():
                widget.Update(0.0)
    except Exception:
        pass


def visibility_pre(obj, args, ret, func):
    """Own sprint reticle visibility only when native code tries to change it."""
    pc = player.pc_now()
    if pc is None:
        return
    hud = fields.get_hud(pc)
    if hud is None or not player.same(obj.MyHUDMovie, fields.hud_movie(hud)):
        return

    if bool(obj.bDualWieldCrosshair):
        return offhand_crosshair_visibility(pc, obj, args)

    # While eligible, the real clips are already visible but the native cache is
    # intentionally kept at Hidden. This prevents HUD Update from repeatedly
    # requesting the same sprint-hide transition. Block both True and False
    # setter calls so the cache cannot be flipped back to Visible behind us.
    eligible = crosshair_eligible(pc, hud=hud)
    if eligible:
        try:
            eligible = not bool(obj.bScopeCrosshair) and right_crosshair_ready(pc, obj)
        except Exception:
            eligible = False

    if eligible:
        try:
            # During the short post-unpause settling window, keep the native cache
            # truthful (Visible) while still blocking BL2 from hiding the rebuilt
            # GFx clips. Once the new HUD generation is stable, steady-state goes
            # back to the Hidden-cache optimization.
            truthful = bool(S.crosshair_resync_truthful_cache)
            take_crosshair_ownership(obj, keep_cache_hidden=not truthful)
            obj.CrosshairVisibility = 1 if truthful else 0
            return Block
        except Exception as exc:
            release_crosshair_visibility(include_offhand=False)
            clear_crosshair_widget()
            if not S.crosshair_failure_logged:
                logging.warning("omnimovement: sprint reticle event failed: " + repr(exc))
                S.crosshair_failure_logged = True
            return

    if (crosshair_eligible(pc, hud=hud) and not obj.bScopeCrosshair
            and player.same(obj, fields.movie_crosshair(fields.hud_movie(hud)))
            and not right_crosshair_ready(pc, obj)):
        try:
            hide_weapon_crosshair(obj)
            return Block
        except Exception:
            return

    # ADS/scope or loss of sprint legitimately returns visibility ownership to
    # native BL2. Reload/crouch/equip suppression is intentionally ignored while
    # sprint remains active and is repaired by transition events.
    owned = None if S.crosshair_forced_widget is None else S.crosshair_forced_widget()
    if owned is not None and player.same(owned, obj):
        release_crosshair_visibility(include_offhand=False)


def tick_fallback(obj, args, ret, func):
    """Compatibility fallback only when SetCrosshairVisibility is unavailable."""
    pc = player.local_pc(obj)
    if pc is None or not fields.in_sprint(pc):
        return
    ensure_crosshair_visible(pc, force_clips=True)


def widget_ready(pc, widget):
    """Return True only for the active HUD widget after weapon association settles."""
    if pc is None or widget is None:
        return False
    hud = fields.get_hud(pc)
    pawn = fields.get_pawn(pc)
    weapon = None if pawn is None else fields.get_weapon(pawn)
    movie = None if hud is None else fields.hud_movie(hud)
    if movie is None or weapon is None:
        return False
    try:
        if not player.same(fields.widget_movie(widget), movie):
            return False
        if not player.same(fields.widget_weapon(widget), weapon):
            return False
        if fields.outer_clip(widget) is None or fields.inner_clip(widget) is None:
            return False
    except Exception:
        return False
    return True


def refresh_crosshair_native_presentation(pc, widget):
    """Rebuild the replacement widget's native weapon/frame presentation once.

    Pause recreates the HUD movie and crosshair widget while the same sprint may
    remain active. Visibility alone can leave the replacement widget with stale
    or uninitialized native crosshair presentation. Re-run the native association
    and frame/color/update path only during this bounded pause recovery.
    """
    if pc is None or widget is None or not widget_ready(pc, widget):
        return False
    pawn = fields.get_pawn(pc)
    weapon = None if pawn is None else fields.get_weapon(pawn)
    if weapon is None:
        return False
    try:
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            widget.AssociateWeapon(InWeap=weapon)
            widget.UpdateCrosshairFrame()
            widget.UpdateCrosshairColor()
            widget.Update(0.0)
        return True
    except Exception as exc:
        logging.warning("omnimovement: pause crosshair native refresh failed: " + repr(exc))
        return False


def reassert_crosshair_visible(pc, widget=None, *, finalize_cache=True, retry_interval=0.5):
    """Rare transition repair which re-runs BL2's native visibility setter.

    During pause restoration the visibility cache stays truthful for several HUD
    updates. Only the final successful repair reinstates Omni's hidden-cache trick.
    This lets native GFx/weapon restoration finish before steady-state ownership.
    """
    if not crosshair_eligible(pc):
        return False
    if widget is None:
        widget = get_crosshair_widget(pc, retry_interval=retry_interval)
    if widget is None or bool(fields.is_scope_crosshair(widget)) or bool(fields.is_dual_crosshair(widget)):
        return False
    if not right_crosshair_ready(pc, widget):
        return False
    try:
        if take_crosshair_ownership(widget, keep_cache_hidden=finalize_cache):
            return True
        with unrealsdk.hooks.prevent_hooking_direct_calls():
            widget.SetCrosshairVisibility(bVisible=True)
        fields.show_clip(fields.outer_clip(widget))(True)
        fields.show_clip(fields.inner_clip(widget))(True)
        if finalize_cache:
            # Re-enable the steady-state optimization only after the lifecycle repair
            # has survived several post-HUD updates with the real native cache visible.
            widget.CrosshairVisibility = 0
        return True
    except Exception as exc:
        clear_crosshair_widget()
        if not S.crosshair_failure_logged:
            logging.warning("omnimovement: sprint reticle resync failed: " + repr(exc))
            S.crosshair_failure_logged = True
        return False


def stop_crosshair_resync():
    S.crosshair_resync_last_request = None
    S.crosshair_resync_missed_updates = 0
    S.crosshair_resync_ticks = 0
    S.crosshair_resync_attempts = 0
    S.crosshair_resync_truthful_cache = False
    S.crosshair_resync_force_tick = False
    S.crosshair_resync_native_widget_address = 0
    hooks.set_hook(
        "crosshair-resync-update",
        False,
        CROSSHAIR_UPDATE,
        Type.POST_UNCONDITIONAL,
        resync_update,
    )
    hooks.set_hook(
        "crosshair-resync-tick",
        False,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        resync_tick,
    )


def schedule_crosshair_resync(
    pc,
    ticks=4,
    *,
    defer_first=False,
    truthful_cache=False,
    force_tick=False,
    max_attempts=None,
    preserve_widget=False,
    widget=None,
):
    """Bounded repair after rare HUD/weapon lifecycle transitions.

    Normal transitions may still use a reflected HUD Update callback when it is
    genuinely useful. Pause/unpause explicitly uses PlayerTick because
    BL2 replaces HUDMovie after unpause while the reflected
    HUDWidget_Crosshairs.Update hook can register successfully without ever
    executing. The tick watcher exists only until the new HUD movie/widget is
    ready, performs a handful of successful repairs, then removes itself.
    """
    if pc is None or not (S.active and cfg.crosshair):
        return
    # A deferred pause repair may need to wait for sprint to begin after the
    # menu closes, when movement was first pressed while the game was paused.
    if not fields.in_sprint(pc) and not (force_tick and defer_first):
        return
    S.crosshair_resync_ticks = max(S.crosshair_resync_ticks, int(ticks))
    attempts = max(60, int(ticks) * 30) if max_attempts is None else int(max_attempts)
    S.crosshair_resync_attempts = max(S.crosshair_resync_attempts, attempts)
    S.crosshair_resync_truthful_cache = bool(
        S.crosshair_resync_truthful_cache or truthful_cache
    )
    S.crosshair_resync_force_tick = bool(S.crosshair_resync_force_tick or force_tick)
    if force_tick:
        S.crosshair_resync_native_widget_address = 0
    request = None
    # Ordinary swaps may reuse a live, already-associated widget. Menu/HUD
    # lifecycle callers retain the original unconditional invalidation default.
    if preserve_widget:
        if widget is None:
            widget = None if S.crosshair_widget is None else S.crosshair_widget()
        if (widget_ready(pc, widget)
                and not bool(fields.is_scope_crosshair(widget))
                and not bool(fields.is_dual_crosshair(widget))):
            S.crosshair_widget = unrealsdk.unreal.WeakPointer(widget)
            S.crosshair_movie_address = fields.widget_movie(widget)._get_address()
            S.crosshair_retry_at = 0.0
            if not (defer_first or S.crosshair_resync_force_tick
                    or S.crosshair_resync_truthful_cache):
                try:
                    request = (pc._get_address(), S.crosshair_movie_address,
                               widget._get_address(), fields.widget_weapon(widget)._get_address(),
                               float(fields.world_time(fields.get_world(pc))))
                except Exception:
                    pass
        else:
            clear_crosshair_widget()
    else:
        clear_crosshair_widget()
    if (request is not None and request == S.crosshair_resync_last_request
            and S.crosshair_forced_widget is not None
            and ("crosshair-resync-update" in S.hooks or "crosshair-resync-tick" in S.hooks)
            and player.same(S.crosshair_forced_widget(), widget)):
        return
    S.crosshair_resync_last_request = None
    if not defer_first and reassert_crosshair_visible(
        pc, widget if request is not None else None,
        finalize_cache=not S.crosshair_resync_truthful_cache,
        retry_interval=0.05 if S.crosshair_resync_force_tick else 0.5,
    ):
        S.crosshair_resync_last_request = request

    if S.crosshair_resync_force_tick:
        hooks.set_hook(
            "crosshair-resync-update",
            False,
            CROSSHAIR_UPDATE,
            Type.POST_UNCONDITIONAL,
            resync_update,
        )
        hooks.set_hook(
            "crosshair-resync-tick",
            True,
            PLAYER_TICK,
            Type.POST_UNCONDITIONAL,
            resync_tick,
        )
        return

    hooks.set_optional_hook(
        "crosshair-resync-update",
        True,
        CROSSHAIR_UPDATE,
        Type.POST_UNCONDITIONAL,
        resync_update,
    )
    # Registration alone does not prove that the live HUD invokes this hook.
    hooks.set_hook("crosshair-resync-tick", True, PLAYER_TICK,
              Type.POST_UNCONDITIONAL, resync_tick)


def resync_update(obj, args, ret, func):
    """Temporary post-HUD repair used only after rare lifecycle transitions."""
    pc = player.pc_now()
    hud = None if pc is None else fields.get_hud(pc)
    if (
        pc is None
        or hud is None
        or not (S.active and cfg.crosshair and fields.in_sprint(pc))
        or S.crosshair_resync_ticks <= 0
        or S.crosshair_resync_attempts <= 0
    ):
        stop_crosshair_resync()
        return
    if obj.bScopeCrosshair or obj.bDualWieldCrosshair or not player.same(obj.MyHUDMovie, fields.hud_movie(hud)):
        return

    S.crosshair_resync_attempts -= 1
    truthful = S.crosshair_resync_truthful_cache
    # Keep the cache truthful until the final successful post-HUD repair. This
    # prevents pause restoration from repeatedly rebuilding from a synthetic Hidden
    # cache while still allowing us to end in the low-overhead steady-state design.
    final = not truthful or S.crosshair_resync_ticks == 1
    success = reassert_crosshair_visible(
        pc,
        obj,
        finalize_cache=final,
    )
    if success:
        S.crosshair_resync_missed_updates = 0
        S.crosshair_resync_ticks -= 1
    if S.crosshair_resync_ticks <= 0 or S.crosshair_resync_attempts <= 0:
        stop_crosshair_resync()


def resync_tick(obj, args, ret, func):
    if not (S.active and cfg.crosshair):
        stop_crosshair_resync()
        return
    pc = player.local_pc(obj)
    if pc is None:
        return
    if S.crosshair_resync_ticks <= 0 or S.crosshair_resync_attempts <= 0:
        stop_crosshair_resync()
        return

    # Do not abandon a pause repair merely because sprint state flickers during
    # HUD recreation. Keep the watcher bounded and wait for the persistent sprint
    # to be live again. If the user really stopped sprinting, the watcher naturally
    # expires or is removed by normal hook synchronization.
    if not fields.in_sprint(pc):
        S.crosshair_resync_attempts -= 1
        return

    if "crosshair-resync-update" in S.hooks:
        S.crosshair_resync_missed_updates += 1
        if S.crosshair_resync_missed_updates < 3:
            return
        hooks.set_hook("crosshair-resync-update", False, CROSSHAIR_UPDATE,
                  Type.POST_UNCONDITIONAL, resync_update)
        if "crosshair-resync-update" in S.hooks:
            # A failed removal must not leave two writers active.
            S.crosshair_resync_attempts -= 1
            return

    # TPS can rebuild its HUD after a deferred character-menu close. Do not
    # refresh native weapon presentation until the actual local HUD is usable.
    if IS_TPS and not crosshair_eligible(pc):
        S.crosshair_resync_attempts -= 1
        if S.crosshair_resync_attempts <= 0:
            stop_crosshair_resync()
        return

    widget = get_crosshair_widget(pc, retry_interval=0.05)

    if widget is None or not widget_ready(pc, widget):
        S.crosshair_resync_attempts -= 1
        if S.crosshair_resync_attempts <= 0:
            stop_crosshair_resync()
        return

    if IS_TPS and not right_crosshair_ready(pc, widget):
        S.crosshair_resync_attempts -= 1
        if S.crosshair_resync_attempts <= 0:
            stop_crosshair_resync()
        return

    widget_address = widget._get_address()
    if widget_address != S.crosshair_resync_native_widget_address:
        refreshed = refresh_crosshair_native_presentation(pc, widget)
        if refreshed:
            S.crosshair_resync_native_widget_address = widget_address
        # Native refresh can change association. Do not repair a retired widget.
        if not widget_ready(pc, widget):
            S.crosshair_resync_attempts -= 1
            return

    S.crosshair_resync_attempts -= 1
    truthful = S.crosshair_resync_truthful_cache
    final = not truthful or S.crosshair_resync_ticks == 1
    success = reassert_crosshair_visible(
        pc,
        widget,
        finalize_cache=final,
        retry_interval=0.05,
    )
    if success:
        S.crosshair_resync_ticks -= 1


    if S.crosshair_resync_ticks <= 0 or S.crosshair_resync_attempts <= 0:
        stop_crosshair_resync()


def pause_state_post(obj, args, ret, func):
    """Track the real GFx pause-menu lifecycle and rebuild ownership afterward.

    Closing the pause menu does not restore the same
    HUD movie. BL2 briefly sets HUDMovie=None, then installs a new movie and a new
    HUDWidget_Crosshairs generation. Any widget from before the pause is stale.
    """
    pc = player.local_pc(obj)
    if pc is None or not S.active:
        return
    steady.leave()
    try:
        is_open = bool(args.bIsOpen)
    except Exception:
        return

    if S.travel_pending and cfg.assist:
        # Fast-travel stations sometimes finish the destination's GFx pause
        # teardown *after* NotifyLoadedWorld and even after the pawn can move.
        # An early bTryToSprint is then consumed/reset by that input rebuild.
        # Record the real menu edge and rearm from a later bounded PlayerTick,
        # not from within this UI callback.
        S.travel_budget.sample(time.monotonic(), False)
        S.travel_modal_open = is_open
        S.travel_close_pending = not is_open
        travel.reset_travel_readiness()

    # Center Gap uses a real-time timestamp. Time spent in the pause menu would
    # otherwise age that timestamp out, so one transient zero-input controller
    # frame immediately after unpause can end sprint and cause a visible hitch.
    # Rebase the existing grace window at the real pause-close boundary. This is
    # inert when real movement is already present (including with Deadzone Control).
    if not is_open:
        S.pause_sprint_grace_until = 0.0
        if cfg.omni and cfg.gap > 0.0 and fields.in_sprint(pc):
            S.gate_last_moving_at = time.perf_counter()
            S.pause_sprint_grace_until = S.gate_last_moving_at + cfg.gap

    if not cfg.crosshair:
        return

    if is_open:
        S.crosshair_modal_open = True
        stop_crosshair_resync()
        stop_offhand_crosshair_retry()
        release_crosshair_visibility()
        clear_crosshair_widget()
        return

    S.crosshair_modal_open = False
    stop_crosshair_resync()
    release_crosshair_visibility()
    clear_crosshair_widget()
    if fields.in_sprint(pc) or (cfg.assist and S.armed):
        # The replacement HUD movie appears after this callback. A remembered
        # sprint can also begin after this callback from input held in the menu.
        # Poll only during this bounded transition, wait for a widget whose MyHUDMovie exactly
        # matches the new fields.get_hud(pc).HUDMovie and whose WWeap matches Pawn.Weapon,
        # then hold a truthful Visible cache for a few ticks before restoring the
        # low-overhead Hidden-cache steady state.
        schedule_crosshair_resync(
            pc,
            ticks=8,
            defer_first=True,
            truthful_cache=True,
            force_tick=True,
            max_attempts=720,
        )
        schedule_offhand_crosshair(pc)


def crouch_transition(obj, args, ret, func):
    """Crouch can directly change reticle clips without ending sprint."""
    pc = player.pc_now()
    if pc is None or not (S.active and cfg.crosshair and fields.in_sprint(pc)):
        return
    if str(obj.Class.Name).endswith("PlayerPawn") and not player.is_local_pawn(obj):
        return
    schedule_crosshair_resync(pc, ticks=12)


def associate_post(obj, args, ret, func):
    """Reacquire a crosshair widget after native HUD/weapon reassociation."""
    pc = player.pc_now()
    if pc is None or not (S.active and cfg.crosshair):
        return
    hud = fields.get_hud(pc)
    if hud is None or not player.same(obj.MyHUDMovie, fields.hud_movie(hud)):
        return
    if obj.bDualWieldCrosshair:
        if offhand_crosshair_matches(pc, obj, require_clips=False):
            schedule_offhand_crosshair(pc)
            S.offhand_associated_widget = unrealsdk.unreal.WeakPointer(obj)
        return
    if fields.in_sprint(pc):
        schedule_crosshair_resync(pc, preserve_widget=True, widget=obj)


def resync_pawn(obj, args, ret, func):
    """Repair reticle ownership on jump/fall/landing boundaries without polling."""
    if not (S.active and cfg.crosshair and player.is_local_pawn(obj)):
        return
    pc = player.pc_now()
    if pc is None or not fields.in_sprint(pc):
        return
    ensure_crosshair_visible(pc, force_clips=True)


def tps_reticle_menu_blocked(pc):
    """Status menu and deferred HUD restoration are separate from pause state."""
    try:
        hud = fields.get_hud(pc)
        return bool(fields.status_menu_open(pc) or fields.defers_movies(pc)
                    or hud is None or fields.hud_movie(hud) is None
                    or fields.status_movie(hud) is not None)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True


def tps_reticle_menu_resync(pc):
    if not (S.active and cfg.crosshair and fields.in_sprint(pc)):
        return
    # Reuse the bounded controller-tick recovery. Do not select the
    # truthful-cache steady state or rely on reflected HUD Update delivery.
    schedule_crosshair_resync(pc, ticks=8, defer_first=True,
                               force_tick=True, max_attempts=240)


def tps_reticle_status_post(obj, args, ret, func):
    if not (IS_TPS and S.active and cfg.crosshair):
        return
    pc = player.local_pc(obj)
    if pc is None:
        return
    if bool(fields.status_menu_open(pc)):
        stop_crosshair_resync()
        stop_offhand_crosshair_retry()
        # Native RunStatusMenu closes the old movie next. Avoid invoking
        # Update on that retiring widget and relinquish only our ownership.
        release_crosshair_visibility(refresh_native=False)
        clear_crosshair_widget()
    else:
        tps_reticle_menu_resync(pc)


def tps_reticle_hud_created(obj, args, ret, func):
    if not (IS_TPS and S.active and cfg.crosshair):
        return
    pc = player.pc_now()
    if pc is None or not player.same(obj, fields.get_hud(pc)) or obj.HUDMovie is None:
        return
    # CreateHUDMovie runs after the deferred OpenHUDMovie timer. The
    # character menu can close without changing pawn or sprint ownership.
    # Restart the bounded recovery now that a live HUD generation exists.
    tps_reticle_menu_resync(pc)


def tps_reticle_post_update(obj, args, ret, func):
    """Repair native TPS hides after Update; only the live main-hand reticle.

    Keep the visibility cache at Hidden. Do not modify spread, size,
    frame, scales or the original firing path. Never invoke Update recursively.
    """
    if not (IS_TPS and S.active and cfg.crosshair):
        return
    try:
        pc = player.pc_now()
        if pc is None or not fields.in_sprint(pc) or fields.is_scope_crosshair(obj) or fields.is_dual_crosshair(obj):
            return
        owned = None if S.crosshair_forced_widget is None else S.crosshair_forced_widget()
        clips = fields.outer_clip(obj), fields.inner_clip(obj)
        cached_hidden = S.crosshair_resync_truthful_cache or int(fields.crosshair_shown(obj)) == 0
        if (cached_hidden and player.same(owned, obj) and None not in clips
                and all(fields.clip_flag(clip)("_visible") for clip in clips)):
            return  # Nearly every update: nothing was hidden
        hud = fields.get_hud(pc)
        movie = None if hud is None else fields.hud_movie(hud)
        if movie is None or not player.same(obj, fields.movie_crosshair(movie)):
            return
        if not crosshair_eligible(pc, hud=hud) or not right_crosshair_ready(pc, obj):
            return
        if not player.same(owned, obj):
            take_crosshair_ownership(obj, keep_cache_hidden=True)
            return
        # Avoid per-update writes when the real clip already survived native HUD processing.
        for clip in clips:
            if not fields.clip_flag(clip)("_visible"):
                fields.show_clip(clip)(True)
        if not cached_hidden:
            obj.CrosshairVisibility = 0
    except Exception as exc:
        if not S.crosshair_failure_logged:
            logging.warning("omnimovement: TPS post-HUD reticle repair failed: " + repr(exc))
            S.crosshair_failure_logged = True


def sync_crosshair_hooks(pc=None):
    """Use native visibility events; never permanently hook HUDWidget_Crosshairs.Update."""
    if pc is None:
        pc = player.pc_now()

    sprinting = bool(
        S.active and cfg.crosshair and pc is not None and fields.in_sprint(pc)
    )
    # TPS native Update can hide the real outer clip without passing through
    # the reflected visibility setter. Scope the repair to active sprint only.
    if IS_TPS:
        hooks.set_optional_hook("tps-reticle-post-update", sprinting, CROSSHAIR_UPDATE,
                           Type.POST_UNCONDITIONAL, tps_reticle_post_update)
    modal_hooks = bool(
        S.active
        and pc is not None
        and (cfg.crosshair or (cfg.omni and cfg.gap > 0.0) or cfg.assist)
    )
    if not cfg.crosshair:
        S.crosshair_modal_open = False

    # These are rare transition events, not frame callbacks. Native/GFx can hide
    # the clips during pause and airborne transitions without ending sprint, so
    # explicitly reacquire the reticle at those boundaries.
    hooks.set_optional_hook(
        "crosshair-pause-state", modal_hooks, CROSSHAIR_PAUSE_STATE, Type.POST_UNCONDITIONAL, pause_state_post
    )
    hooks.set_optional_hook(
        "crosshair-crouch",
        sprinting,
        CROSSHAIR_CROUCH,
        Type.POST_UNCONDITIONAL,
        crouch_transition,
    )
    hooks.set_optional_hook(
        "crosshair-uncrouch",
        sprinting,
        CROSSHAIR_UNCROUCH,
        Type.POST_UNCONDITIONAL,
        crouch_transition,
    )
    hooks.set_optional_hook(
        "crosshair-associate",
        sprinting,
        CROSSHAIR_ASSOCIATE,
        Type.POST_UNCONDITIONAL,
        associate_post,
    )
    hooks.set_optional_hook(
        "crosshair-falling",
        sprinting,
        CROSSHAIR_FALLING,
        Type.POST_UNCONDITIONAL,
        resync_pawn,
    )
    hooks.set_optional_hook(
        "crosshair-landed",
        sprinting,
        CROSSHAIR_LANDED,
        Type.POST_UNCONDITIONAL,
        resync_pawn,
    )

    if not sprinting:
        # Pause/unpause can transiently clear bInSprintState for a single input
        # epoch while the replacement HUD movie is still being rebuilt. Keep an
        # already-armed bounded PlayerTick pause repair alive through that
        # transient instead of destroying it before its first useful tick.
        preserve_pause_repair = bool(
            S.crosshair_resync_force_tick
            and S.crosshair_resync_ticks > 0
            and S.crosshair_resync_attempts > 0
        )
        if not preserve_pause_repair:
            stop_crosshair_resync()
        hooks.set_hook(
            "crosshair-vis",
            False,
            CROSSHAIR_VISIBILITY,
            Type.PRE,
            visibility_pre,
        )
        hooks.set_hook(
            "crosshair-tick",
            False,
            PLAYER_TICK,
            Type.POST_UNCONDITIONAL,
            tick_fallback,
        )
        release_crosshair_visibility()
        return

    # Preferred fast path: hook only the native visibility setter and force the
    # clips once when sprint starts. Native HUD Update still updates frame/color;
    # Python no longer runs once per HUD Update.
    if S.crosshair_visibility_available and hooks.set_optional_hook(
        "crosshair-vis",
        True,
        CROSSHAIR_VISIBILITY,
        Type.PRE,
        visibility_pre,
    ):
        hooks.set_hook(
            "crosshair-tick",
            False,
            PLAYER_TICK,
            Type.POST_UNCONDITIONAL,
            tick_fallback,
        )
        if not ensure_crosshair_visible(pc) and S.crosshair_resync_ticks <= 0:
            schedule_crosshair_resync(pc, defer_first=True, max_attempts=240)
        schedule_offhand_crosshair(pc)
        return

    # Extremely conservative compatibility fallback for an SDK/game build where
    # the reflected setter is absent. Current builds expose
    # SetCrosshairVisibility and should never take this path.
    hooks.set_hook(
        "crosshair-vis",
        False,
        CROSSHAIR_VISIBILITY,
        Type.PRE,
        visibility_pre,
    )
    hooks.set_hook(
        "crosshair-tick",
        True,
        PLAYER_TICK,
        Type.POST_UNCONDITIONAL,
        tick_fallback,
    )
