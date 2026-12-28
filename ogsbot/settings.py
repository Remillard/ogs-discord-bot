"""Game preferences, time control presets, and the OGS challenge payload.

Field names follow what the OGS web client sends when it creates a challenge
(online-go.com repo: src/components/ChallengeModal and src/components/TimeControl).
All times are in seconds.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Dict, Optional, Tuple

from .time_control import (
    EXAMPLES,
    custom_time_text,
    describe_params,
    game_speed,
    parse_custom_time,
)

# Seconds each player must wait between challenges.
CHALLENGE_COOLDOWN = 30

BOARD_SIZES: Tuple[int, ...] = (9, 13, 19)
RULES: Tuple[str, ...] = ("japanese", "chinese", "aga", "korean", "nz", "ing")
COLORS: Tuple[str, ...] = ("automatic", "random", "black", "white")

# OGS takes up to 9 stones in ranked games and 36 in unranked ones. Stopping at 9
# keeps every choice valid for both.
MAX_HANDICAP = 9
STONES: Tuple[str, ...] = tuple(str(n) for n in range(1, MAX_HANDICAP + 1))
# Only for open challenges: whoever accepts picks one of the others.
VARIABLE = "variable"
HANDICAPS: Tuple[str, ...] = ("none", "auto", *STONES, VARIABLE)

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


# The time_control value that means "use custom_time instead of a preset".
CUSTOM = "custom"


@dataclass(frozen=True)
class GamePrefs:
    size: int = 19
    rules: str = "japanese"
    # Kept even while a preset is selected, so it can be picked again later.
    # Comes before time_control because from_dict() loads the fields in order.
    custom_time: str = ""
    time_control: str = "live"
    ranked: bool = False
    color: str = "automatic"
    handicap: str = "none"

    def validate(self) -> None:
        if self.size not in BOARD_SIZES:
            raise ValueError(f"Board size must be one of {BOARD_SIZES}")
        if self.rules not in RULES:
            raise ValueError(f"Rules must be one of {RULES}")
        if self.custom_time:
            parse_custom_time(self.custom_time)
        if self.time_control == CUSTOM:
            if not self.custom_time:
                raise ValueError(
                    f"You don't have a custom time saved. Fill in `custom_time`, like {EXAMPLES}."
                )
        elif self.time_control not in TIME_CONTROLS:
            raise ValueError(f"Time control must be one of {(*TIME_CONTROLS, CUSTOM)}")
        if self.color not in COLORS:
            raise ValueError(f"Color must be one of {COLORS}")
        if self.handicap not in HANDICAPS:
            raise ValueError(f"Handicap must be one of {HANDICAPS}")
        if self.color == "random" and self.handicap in (*STONES, VARIABLE):
            # Black gets the stones, so this would give them to either player by chance.
            raise ValueError(
                "Handicap stones go to Black, so they don't work with a random color. "
                "Set `color` to Black, White or Automatic."
            )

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
        for field in fields(cls):
            if field.name not in data:
                continue
            try:
                prefs = prefs.with_overrides(**{field.name: data[field.name]})
            except (TypeError, ValueError):
                continue
        return prefs


def time_overrides(time_control: Optional[str], custom_time: Optional[str]) -> Dict[str, Any]:
    """Combine the two time options of a command. Typing a custom time selects Custom."""
    if custom_time is None:
        return {"time_control": time_control}
    if time_control not in (None, CUSTOM):
        raise ValueError(
            "You picked a preset and typed a custom time. Use one or the other."
        )
    return {
        "time_control": CUSTOM,
        "custom_time": custom_time_text(parse_custom_time(custom_time)),
    }


def time_params(prefs: GamePrefs) -> Dict[str, Any]:
    """Return the preset or custom time control these prefs select."""
    if prefs.time_control != CUSTOM:
        return dict(TIME_CONTROLS[prefs.time_control])
    params = parse_custom_time(prefs.custom_time)
    params["speed"] = game_speed(params, prefs.size)
    return params


def build_time_control(prefs: GamePrefs, pause_on_weekends: bool = False) -> Dict[str, Any]:
    params = time_params(prefs)
    params["pause_on_weekends"] = pause_on_weekends
    # The OGS backend still expects a copy of the system named `time_control`.
    params["time_control"] = params["system"]
    return params


def _ogs_handicap(handicap: str) -> int:
    """The OGS value: 0 for an even game, -1 for automatic, otherwise the stones."""
    if handicap == VARIABLE:
        raise ValueError("The handicap has to be picked before the challenge is sent.")
    if handicap == "none":
        return 0
    if handicap == "auto":
        return -1
    return int(handicap)


def build_challenge(prefs: GamePrefs, name: str) -> Dict[str, Any]:
    """Build the JSON body for POST /api/v1/players/{id}/challenge."""
    prefs.validate()
    time_control = build_time_control(prefs)
    game: Dict[str, Any] = {
        "name": name[:60],
        "rules": prefs.rules,
        "ranked": prefs.ranked,
        "width": prefs.size,
        "height": prefs.size,
        "handicap": _ogs_handicap(prefs.handicap),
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


def describe_time_control(name: str) -> str:
    return describe_params(TIME_CONTROLS[name])


def describe_color(color: str, player: str = "you") -> str:
    """Say who plays which color. The color setting is always the sender's.

    player is whoever sends or offers the game: "you", or a Discord mention.
    """
    if color in ("automatic", "random"):
        return f"{color} colors"
    verb = "play" if player == "you" else "plays"
    return f"{player} {verb} {color.title()}"


def describe_handicap(handicap: str) -> str:
    if handicap == "none":
        return "even game"
    if handicap == "auto":
        return "automatic handicap"
    if handicap == VARIABLE:
        return "handicap set by whoever accepts"
    return f"{handicap}-stone handicap"


def describe_prefs(prefs: GamePrefs, player: str = "you") -> str:
    return (
        f"{prefs.size}×{prefs.size}, {RULE_LABELS[prefs.rules]} rules, "
        f"{prefs.time_control} ({describe_params(time_params(prefs))}), "
        f"{'ranked' if prefs.ranked else 'unranked'}, {describe_handicap(prefs.handicap)}, "
        f"{describe_color(prefs.color, player)}"
    )


def summarize_prefs(prefs: GamePrefs, player: str) -> str:
    """A short description for game lists and offers.

    Like "19×19 live (20m+5x30s), Japanese, unranked, automatic colors". The
    clock is written the way custom_time takes it. player is the sender's
    Discord mention, for a fixed color.
    """
    params = time_params(prefs)
    parts = [
        f"{prefs.size}×{prefs.size} {params['speed']} ({custom_time_text(params)})",
        RULE_LABELS[prefs.rules],
        "ranked" if prefs.ranked else "unranked",
    ]
    if prefs.handicap != "none":
        parts.append(describe_handicap(prefs.handicap))
    parts.append(describe_color(prefs.color, player))
    return ", ".join(parts)


def describe_defaults(prefs: GamePrefs) -> str:
    """Describe someone's saved prefs, including a custom time that isn't in use."""
    text = describe_prefs(prefs)
    if prefs.custom_time and prefs.time_control != CUSTOM:
        saved = describe_params(parse_custom_time(prefs.custom_time))
        text += f"\nSaved custom time: {saved}"
    return text
