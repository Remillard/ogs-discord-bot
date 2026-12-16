"""Reading, describing and classifying time controls. All times are in seconds.

Params are OGS time_control_parameters fields: "system" plus that system's times.
"""

from __future__ import annotations

import re
from typing import Any, Dict

EXAMPLES = (
    "`30m+10s` (Fischer), `30m+10s max 1h` (Fischer with a cap), "
    "`20m+5x30s` (byo-yomi: 5 periods of 30s) or "
    "`20m+10m/25` (Canadian: 25 stones per 10m)"
)

# Limits match the widest the OGS site offers.
MAX_TIME = 28 * 86400
MAX_PERIODS = 300
MAX_STONES = 50

_UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_PART = (
    r"\d{1,7}(?:days?|d|hours?|hrs?|hr?|minutes?|mins?|m(?!ax)|seconds?|secs?|s)"
)
_TIME = rf"(?:{_PART})+"
_FISCHER = re.compile(rf"(?P<main>{_TIME})\+(?P<inc>{_TIME})(?:/move)?(?:,?max(?P<max>{_TIME}))?")
_BYOYOMI = re.compile(rf"(?P<main>0|{_TIME})\+(?P<count>\d{{1,4}})[x×*](?P<period>{_TIME})")
_CANADIAN = re.compile(rf"(?P<main>0|{_TIME})\+(?P<period>{_TIME})/(?P<count>\d{{1,4}})")


def _seconds(text: str) -> int:
    return sum(int(n) * _UNITS[unit] for n, unit in re.findall(r"(\d+)([a-z])", text))


def _check(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ValueError(
            f"{label} must be between {format_duration(low)} and {format_duration(high)}."
        )


def _check_count(label: str, value: int, high: int) -> None:
    if not 1 <= value <= high:
        raise ValueError(f"{label} must be between 1 and {high}.")


def parse_custom_time(text: str) -> Dict[str, Any]:
    """Turn text like "30m+10s" into params, or raise ValueError with a reply for the user."""
    compact = re.sub(r"\s+", "", text.lower())

    match = _FISCHER.fullmatch(compact)
    if match:
        initial, increment = _seconds(match["main"]), _seconds(match["inc"])
        # OGS always needs a cap. Without one given, allow double the starting time.
        cap = _seconds(match["max"]) if match["max"] else min(
            max(2 * initial, increment), MAX_TIME
        )
        _check("Main time", initial, 5, MAX_TIME)
        _check("Time added per move", increment, 1, 7 * 86400)
        _check("Maximum time", cap, 5, MAX_TIME)
        if cap < max(initial, increment):
            raise ValueError(
                "The maximum can't be less than the main time or the time added per move."
            )
        return {
            "system": "fischer",
            "initial_time": initial,
            "time_increment": increment,
            "max_time": cap,
        }

    match = _BYOYOMI.fullmatch(compact)
    if match:
        main, period, count = _seconds(match["main"]), _seconds(match["period"]), int(match["count"])
        _check("Main time", main, 0, MAX_TIME)
        _check("Period time", period, 1, MAX_TIME)
        _check_count("The number of periods", count, MAX_PERIODS)
        return {"system": "byoyomi", "main_time": main, "period_time": period, "periods": count}

    match = _CANADIAN.fullmatch(compact)
    if match:
        main, period, count = _seconds(match["main"]), _seconds(match["period"]), int(match["count"])
        _check("Main time", main, 0, MAX_TIME)
        _check("Period time", period, 5, MAX_TIME)
        _check_count("The number of stones", count, MAX_STONES)
        return {
            "system": "canadian",
            "main_time": main,
            "period_time": period,
            "stones_per_period": count,
        }

    raise ValueError(f"I couldn't read that time. Try {EXAMPLES}. Every time needs a unit: d, h, m or s.")


def custom_time_text(p: Dict[str, Any]) -> str:
    """Write params in the form parse_custom_time() reads, with nothing left to defaults."""
    if p["system"] == "fischer":
        return (
            f"{format_duration(p['initial_time'])}+{format_duration(p['time_increment'])}"
            f" max {format_duration(p['max_time'])}"
        )
    main = format_duration(p["main_time"])
    if p["system"] == "byoyomi":
        return f"{main}+{p['periods']}x{format_duration(p['period_time'])}"
    return f"{main}+{format_duration(p['period_time'])}/{p['stones_per_period']}"


def game_speed(p: Dict[str, Any], size: int) -> str:
    """Classify a game as OGS does (classifyGameSpeed in its web client).

    Like OGS's version, this never returns "rapid".
    """
    moves = int(0.7 * size * size + 0.5) / 2  # each player's share of an average game
    if p["system"] == "fischer":
        per_move = p["initial_time"] / moves + p["time_increment"]
    elif p["system"] == "byoyomi":
        per_move = p["main_time"] / moves + p["period_time"]
    else:
        per_move = p["main_time"] / moves + p["period_time"] / p["stones_per_period"]
    per_move = int(per_move + 0.5)
    if per_move == 0 or per_move > 3600:
        return "correspondence"
    return "blitz" if per_move < 10 else "live"


def format_duration(seconds: int) -> str:
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            amount, seconds = divmod(seconds, size)
            parts.append(f"{amount}{unit}")
    return "".join(parts) or "0s"


def describe_params(p: Dict[str, Any]) -> str:
    system = p["system"]
    if system == "byoyomi":
        return (
            f"byo-yomi {format_duration(p['main_time'])}"
            f" + {p['periods']}×{format_duration(p['period_time'])}"
        )
    if system == "fischer":
        return (
            f"Fischer {format_duration(p['initial_time'])}"
            f" + {format_duration(p['time_increment'])}/move"
            f", max {format_duration(p['max_time'])}"
        )
    if system == "canadian":
        return (
            f"Canadian {format_duration(p['main_time'])}"
            f" + {p['stones_per_period']} stones/{format_duration(p['period_time'])}"
        )
    if system == "simple":
        return f"simple {format_duration(p['per_move'])}/move"
    if system == "absolute":
        return f"absolute {format_duration(p['total_time'])}"
    return system
