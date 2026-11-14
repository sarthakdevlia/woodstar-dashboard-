"""Who may change which step. Enforced here on the server; the browser only mirrors
these rules to grey out buttons, so editing the page changes nothing."""

from .stages import STAGE_KEYS, STAGE_LABELS


def check_tick(is_owner, duties, stage, done, on_duty=()):
    """Return None if this person may flip `stage`, else the reason they may not.

    `duties` are the steps they hold today, `done` the steps already complete on the job,
    `on_duty` the names of whoever does hold `stage` today (for the message only).
    """
    idx = STAGE_KEYS.index(stage)
    label = STAGE_LABELS[stage]
    if not is_owner and stage not in duties:
        whose = f"{' or '.join(on_duty)}'s" if on_duty else "nobody's"
        return f'"{label}" is {whose} duty today, not yours.'
    if stage in done:
        if not is_owner:
            return "Only the owner can undo a completed step."
        if any(key in done for key in STAGE_KEYS[idx + 1:]):
            return "Undo the later steps first."
        return None
    if idx > 0 and STAGE_KEYS[idx - 1] not in done:
        return f'"{STAGE_LABELS[STAGE_KEYS[idx - 1]]}" has to be done first.'
    return None


def check_chats(is_owner, duties):
    """Customer chats are the counter's work: the owner, or whoever is on Order received."""
    if is_owner or STAGE_KEYS[0] in duties:
        return None
    return f'Customer chats are answered by the owner, or by whoever has "{STAGE_LABELS[STAGE_KEYS[0]]}" as their duty today.'


def check_create(is_owner, duties):
    """Orders are written at the counter: by the owner, or whoever is on Order received."""
    if is_owner or STAGE_KEYS[0] in duties:
        return None
    return f'Orders are created by whoever has "{STAGE_LABELS[STAGE_KEYS[0]]}" as their duty today, or by the owner.'


def check_edit(is_owner, duties):
    """An order is corrected by whoever writes orders: the owner, or whoever is on Order received."""
    if is_owner or STAGE_KEYS[0] in duties:
        return None
    return f'Orders are edited by whoever has "{STAGE_LABELS[STAGE_KEYS[0]]}" as their duty today, or by the owner.'


# Material is handled by the counter (who knows what is in the godown when the order is
# taken), whoever orders from suppliers, and whoever receives what arrives.
MATERIAL_STEPS = ("received", "ordered", "arrived")


# An item is handed over by whoever loads or delivers that day.
DELIVERY_STEPS = ("dispatch", "delivered")


def check_delivery(is_owner, duties):
    """Marking single items delivered, for an order that goes out in parts."""
    if is_owner or any(step in duties for step in DELIVERY_STEPS):
        return None
    names = " or ".join(f'"{STAGE_LABELS[s]}"' for s in DELIVERY_STEPS)
    return f"Items are marked delivered by whoever has {names} as their duty today, or by the owner."


def check_material(is_owner, duties):
    """Marking items in stock, placing purchases with suppliers and receiving them."""
    if is_owner or any(step in duties for step in MATERIAL_STEPS):
        return None
    names = ", ".join(f'"{STAGE_LABELS[s]}"' for s in MATERIAL_STEPS)
    return f"Material is handled by the owner, or by whoever has {names} as a duty today."
