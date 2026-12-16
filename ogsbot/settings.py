"""Game preferences, time control presets, and the OGS challenge payload.

Field names follow what the OGS web client sends when it creates a challenge
(online-go.com repo: src/components/ChallengeModal and src/components/TimeControl).
All times are in seconds.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Dict, Optional, Tuple

# Seconds each player must wait between challenges.
CHALLENGE_COOLDOWN = 30

BOARD_SIZES: Tuple[int, ...] = (9, 13, 19)
RULES: Tuple[str, ...] = ("japanese", "chinese", "aga", "korean", "nz", "ing")
COLORS: Tuple[str, ...] = ("automatic", "random", "black", "white")
HANDICAPS: Tuple[str, ...] = ("none", "auto")

RULE_LABELS: Dict[str, str] = {
    "japanese": "Japanese",
    "chinese": "Chinese",
    "aga": "AGA",
    "korean": "Korean",
    "nz": "New Zealand",
    "ing": "Ing",
}

# Presets are easy to adjust: each is a time_control_parameters object minus
# the bookkeeping fields that build_time_control() adds.
TIME_CONTROLS: Dict[str, Dict[str, Any]] = {
    "blitz": {
        "system": "byoyomi",
        "speed": "blitz",
        "main_time": 30,
        "period_time": 5,
        "periods": 5,
    },
    "rapid": {
        "system": "byoyomi",
        "speed": "rapid",
        "main_time": 300,
        "period_time": 30,
        "periods": 3,
    },
    "live": {
        "system": "byoyomi",
        "speed": "live",
        "main_time": 1200,
        "period_time": 30,
        "periods": 5,
    },
    "correspondence": {
        "system": "fischer",
        "speed": "correspondence",
        "initial_time": 3 * 86400,
        "time_increment": 86400,
        "max_time": 7 * 86400,
    },
}


@dataclass(frozen=True)
class GamePrefs:
    size: int = 19
    rules: str = "japanese"
    time_control: str = "live"
    ranked: bool = False
    color: str = "automatic"
    handicap: str = "none"

    def validate(self) -> None:
        if self.size not in BOARD_SIZES:
            raise ValueError(f"Board size must be one of {BOARD_SIZES}")
        if self.rules not in RULES:
            raise ValueError(f"Rules must be one of {RULES}")
        if self.time_control not in TIME_CONTROLS:
            raise ValueError(f"Time control must be one of {tuple(TIME_CONTROLS)}")
        if self.color not in COLORS:
            raise ValueError(f"Color must be one of {COLORS}")
        if self.handicap not in HANDICAPS:
            raise ValueError(f"Handicap must be one of {HANDICAPS}")

    def with_overrides(self, **overrides: Any) -> "GamePrefs":
        """Return a copy with every non-None override applied."""
        changes = {k: v for k, v in overrides.items() if v is not None}
        updated = replace(self, **changes)
        updated.validate()
        return updated

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "GamePrefs":
        """Build prefs from stored data, keeping defaults for anything unknown or invalid."""
        prefs = cls()
        if not data:
            return prefs
        known = {f.name for f in fields(cls)}
        for key, value in data.items():
            if key not in known:
                continue
            try:
                prefs = prefs.with_overrides(**{key: value})
            except (TypeError, ValueError):
                continue
        return prefs


def build_time_control(name: str, pause_on_weekends: bool = False) -> Dict[str, Any]:
    params = dict(TIME_CONTROLS[name])
    params["pause_on_weekends"] = pause_on_weekends
    # The OGS backend still expects a copy of the system named `time_control`.
    params["time_control"] = params["system"]
    return params


def build_challenge(prefs: GamePrefs, name: str) -> Dict[str, Any]:
    """Build the JSON body for POST /api/v1/players/{id}/challenge."""
    prefs.validate()
    time_control = build_time_control(prefs.time_control)
    game: Dict[str, Any] = {
        "name": name[:60],
        "rules": prefs.rules,
        "ranked": prefs.ranked,
        "width": prefs.size,
        "height": prefs.size,
        "handicap": -1 if prefs.handicap == "auto" else 0,
        "komi_auto": "automatic",
        "disable_analysis": False,
        "initial_state": None,
        "private": False,
        "rengo": False,
        "pause_on_weekends": time_control["pause_on_weekends"],
        "time_control": time_control["system"],
        "time_control_parameters": time_control,
    }
    return {
        "challenger_color": prefs.color,
        "min_ranking": -1000,
        "max_ranking": 1000,
        "invite_only": False,
        "game": game,
    }


def format_duration(seconds: int) -> str:
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            amount, seconds = divmod(seconds, size)
            parts.append(f"{amount}{unit}")
    return "".join(parts) or "0s"


def describe_time_control(name: str) -> str:
    p = TIME_CONTROLS[name]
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


def describe_prefs(prefs: GamePrefs) -> str:
    handicap = "automatic handicap" if prefs.handicap == "auto" else "even game"
    return (
        f"{prefs.size}×{prefs.size}, {RULE_LABELS[prefs.rules]} rules, "
        f"{prefs.time_control} ({describe_time_control(prefs.time_control)}), "
        f"{'ranked' if prefs.ranked else 'unranked'}, {handicap}, "
        f"challenger color: {prefs.color}"
    )
