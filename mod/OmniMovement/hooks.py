"""Installing and removing SDK hooks, with a ledger of what this mod owns."""
from __future__ import annotations

import unrealsdk
from unrealsdk import logging

from .state import S


def hook_id(tag):
    S.hook_sequence += 1
    return "OmniMovement/" + tag + "/" + S.hook_instance_nonce + "/" + str(S.hook_sequence)


def function_exists(path):
    # UFunction objects are stable once resolved. Cache only positive results so
    # repeated sprint/presentation hook synchronization does not keep crossing
    # into GObjects for functions we already proved exist. Never cache failures:
    # a class may become available later during startup/travel.
    if path in S.known_functions:
        return True
    try:
        exists = unrealsdk.find_object("Function", path) is not None
    except Exception:
        return False
    if exists:
        S.known_functions.add(path)
    return exists


def set_hook(tag, enabled, path, kind, callback):
    current = S.hooks.get(tag)
    if not enabled:
        if current is not None:
            try:
                unrealsdk.hooks.remove_hook(current[0], current[1], current[2])
                if unrealsdk.hooks.has_hook(*current):
                    raise RuntimeError('hook remains registered')
            except Exception as exc:
                logging.warning('omnimovement: hook removal deferred ' + tag + ': ' + repr(exc))
                return False
            S.hooks.pop(tag, None)
        return False

    if current is not None:
        try:
            if unrealsdk.hooks.has_hook(*current):
                return True
        except Exception as exc:
            logging.warning('omnimovement: hook ownership check failed ' + tag + ': ' + repr(exc))
            return False
        # The SDK does not have our recorded callback. Retry registration
        # rather than reporting a stale ledger entry as an active feature.
        S.hooks.pop(tag, None)

    ident = hook_id(tag)
    try:
        occupied = unrealsdk.hooks.has_hook(path, kind, ident)
    except Exception:
        # A failed preflight is not a post-install exception. Never claim it.
        return False
    if occupied:
        logging.warning('omnimovement: hook identifier already in use: ' + ident)
        return False
    # True is unambiguous; False is unreliable on an already-populated
    # function/stage list in the SDK revision shipped with UnrealSDK 3.2.0.
    # Keep positive-return provenance if the later presence check throws.
    added = None
    try:
        added = unrealsdk.hooks.add_hook(path, kind, ident, callback)
    except Exception:
        # Preserve the established post-install-exception cleanup contract.
        # This is not evidence that a False add return owns an existing ID.
        try:
            if not unrealsdk.hooks.has_hook(path, kind, ident):
                return False
        except Exception:
            return False
    # UnrealSDK 3.2.0 can return False *after installing* a new hook when a
    # different identifier already occupies the same function/stage list.
    # The preflight found our ID absent; use postflight presence, not the
    # unreliable add_hook return, to decide whether registration succeeded.
    try:
        confirmed = unrealsdk.hooks.has_hook(path, kind, ident)
    except Exception:
        if added is True:
            # add_hook(True) is the SDK's positive ownership evidence.
            # Preserve the ledger for eventual cleanup instead of orphaning
            # an installed callback when the verification query fails.
            S.hooks[tag] = (path, kind, ident)
            return True
        return False
    if confirmed:
        S.hooks[tag] = (path, kind, ident)
        return True
    logging.warning('omnimovement: hook registration unconfirmed ' + ident)
    return False


def set_optional_hook(tag, enabled, path, kind, callback):
    if not enabled:
        return set_hook(tag, False, path, kind, callback)
    if not function_exists(path):
        return False
    return set_hook(tag, True, path, kind, callback)


def remove_all_hooks():
    for tag, (path, kind, ident) in tuple(S.hooks.items()):
        set_hook(tag, False, path, kind, None)


def sync(rows, *, required=False):
    """Bring each (tag, enabled, path, kind, callback) row to the wanted state.

    A missing required hook raises, so the mod is never reported as enabled with a
    feature silently absent. Other rows are skipped when the game lacks the function.
    """
    for tag, enabled, path, kind, callback in rows:
        enabled = bool(enabled)
        if required:
            if not set_hook(tag, enabled, path, kind, callback) and enabled:
                raise RuntimeError("required hook unavailable: " + path)
        else:
            set_optional_hook(tag, enabled, path, kind, callback)
