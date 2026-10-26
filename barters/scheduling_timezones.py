"""Scheduling-only display preferences; stored session instants remain unchanged."""
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

DEFAULT_TIMEZONE = "Asia/Kolkata"
SESSION_TIMEZONE_KEY = "scheduling_timezone"


@lru_cache(maxsize=1)
def timezone_choices():
    names = available_timezones() | {DEFAULT_TIMEZONE, "UTC"}
    return tuple((name, name.replace("_", " ")) for name in
                 [DEFAULT_TIMEZONE, "UTC", *sorted(names - {DEFAULT_TIMEZONE, "UTC"})]
                 if not name.startswith(("posix/", "right/")) and name != "localtime")


def valid_timezone(value):
    if not isinstance(value, str) or value not in dict(timezone_choices()):
        return False
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        return False
    return True


def display_timezone(value):
    return value if valid_timezone(value) else DEFAULT_TIMEZONE
