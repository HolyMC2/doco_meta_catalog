"""The Graph API version the catalog speaks, and the day Meta stops answering each one."""

import re
from datetime import date, timedelta

# Used when the settings hold no version, and what a saved one that is ending moves to.
DEFAULT = "v27.0"

# The catalog's edges are Marketing API, which retires a version about a year after its release,
# long before the Graph API calendar does; the Conversions API and WhatsApp calls last longer.
# Source: https://developers.facebook.com/documentation/ads-commerce/marketing-api/marketing-api-changelog
ENDS = {
    "v23.0": date(2026, 6, 9),
    "v24.0": date(2026, 11, 10),
    "v25.0": date(2027, 2, 23),
    # Meta has not dated these two: a year after their release, as the ones above lasted.
    "v26.0": date(2027, 7, 29),
    "v27.0": date(2027, 11, 4),
}


def _number(version):
    match = re.fullmatch(r"v(\d{1,3})\.(\d{1,2})", str(version or "").strip())
    return (int(match[1]), int(match[2])) if match else None


def current(version, today, days=180):
    """The version to keep in the settings: the saved one, or DEFAULT when it is older and has ended or ends within `days`."""
    number = _number(version)
    if not number or number >= _number(DEFAULT):
        return version
    # Older than every version of the table: Meta stopped answering it long ago.
    ends = ENDS.get(f"v{number[0]}.{number[1]}", date.min)
    return DEFAULT if ends <= today + timedelta(days=days) else version
