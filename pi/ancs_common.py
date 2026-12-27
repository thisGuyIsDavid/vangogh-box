"""Shared ANCS notification classification and BoxState update helpers."""

from typing import Any

from state import BoxState, NOTIFICATION_KEYS

_SMS_APP_IDS = frozenset({"com.apple.mobilesms", "mobilesms", "messages"})

ANCS_CATEGORY_NAMES: dict[int, str] = {
    0: "Other",
    1: "Incoming Call",
    2: "Missed Call",
    3: "Voicemail",
    4: "Social",
    5: "Schedule",
    6: "Email",
    7: "News",
    8: "Health And Fitness",
    9: "Business And Finance",
    10: "Location",
    11: "Entertainment",
    12: "Missed Call",
}


def classify_notification(
    category_id: Any,
    category: str,
    app_id: str,
) -> str | None:
    """Map ANCS notification fields to a VanGogh Box flag key."""
    cat_lower = category.strip().lower()
    app_lower = app_id.strip().lower()

    if category_id == 1 or "incoming call" in cat_lower:
        return "ringing"
    if category_id in (2, 12) or "missed call" in cat_lower:
        return "missed_call"
    if category_id == 3 or "voicemail" in cat_lower or "voicemail" in app_lower:
        return "voicemail"
    if app_lower == "com.microsoft.skype.teams" or "teams" in app_lower:
        return "teams_msg"
    if app_lower == "com.google.dynamite" or "dynamite" in app_lower:
        return "google_chat"
    if app_lower == "com.microsoft.office.outlook" or "outlook" in app_lower:
        return "outlook_mail"
    if app_lower == "com.apple.mobilemail" or (
        (category_id == 6 or "email" in cat_lower) and "outlook" not in app_lower
    ):
        return "apple_mail"
    if (
        app_lower in _SMS_APP_IDS
        or "message" in cat_lower
        or "sms" in cat_lower
        or "text" in cat_lower
        or (category_id == 4 and (not app_lower or "mobilesms" in app_lower))
    ):
        return "unread_text"
    return None


def is_removal_event(payload: dict[str, Any], msg: dict[str, Any]) -> bool:
    """Return True when an ANCS payload explicitly signals notification removal."""
    event_id = payload.get("event_id", msg.get("event_id"))
    action = str(payload.get("action", msg.get("action", ""))).strip().lower()
    if isinstance(event_id, str) and event_id.strip().lower() == "removed":
        return True
    return event_id == 2 or action == "removed"


def apply_ancs_notification(
    state: BoxState,
    *,
    category_id: Any,
    category: str,
    app_id: str,
    title: str = "",
    subtitle: str = "",
    preview: str = "",
    alert_id: str | int | None = None,
    removed: bool = False,
    wall_ts: str = "",
) -> tuple[str | None, dict[str, bool]]:
    """Apply an ANCS notification event to BoxState and return (flag_key, changed)."""
    flag_key = classify_notification(category_id, category, app_id)
    alert_key = str(alert_id) if alert_id is not None else f"{flag_key}:{title}:{wall_ts}"
    changed: dict[str, bool] = {}
    patch: dict[str, bool] = {}
    body = preview or subtitle

    if flag_key in NOTIFICATION_KEYS:
        if removed:
            changed.update(state.decrement_notification(flag_key))
            if alert_id is not None and state.remove_alert(alert_key):
                changed.setdefault(flag_key, bool(state.flags.get(flag_key, False)))
        else:
            changed.update(state.record_notification(flag_key))
            if state.upsert_alert(alert_key, flag_key, title, body, wall_ts):
                changed.setdefault(flag_key, True)
    elif flag_key == "ringing":
        if removed:
            if alert_id is not None and state.remove_alert(alert_key):
                changed.setdefault("ringing", bool(state.flags.get("ringing", False)))
        else:
            patch["ringing"] = True
            if state.upsert_alert(alert_key, flag_key, title, body, wall_ts):
                changed.setdefault("ringing", True)

    if patch:
        changed.update(state.apply_flags(patch))
    return flag_key, changed
