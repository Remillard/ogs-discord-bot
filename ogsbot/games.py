"""Game lists: the state of each challenge sent through the bot, and how to show them.

Nothing here talks to Discord or OGS, so it can be tested on its own.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .db import Challenge, OpenChallenge
from .settings import summarize_prefs

# Challenge states stored in the challenges table.
PENDING = "pending"  # sent, waiting for the opponent to accept or decline
UNDERWAY = "underway"  # accepted, game in progress
FINISHED = "finished"  # game over: the result is posted, then the row deleted
LISTED = (PENDING, UNDERWAY)

# How often to check each game on OGS, in seconds.
CHECK_LIVE = 60  # blitz, rapid and live games, and challenges for them
CHECK_CORRESPONDENCE_GAME = 30 * 60
CHECK_CORRESPONDENCE_CHALLENGE = 10 * 60
CHECK_OLD_CHALLENGE = 60 * 60  # waiting for an answer for over a day
OLD_CHALLENGE_AGE = 24 * 3600

# Discord allows 4096 characters in an embed description.
MAX_LIST_LENGTH = 4000

EMPTY_LIST = (
    "No open challenges or games right now. Start one with `/ogs open` or `/ogs challenge`."
)


def game_state(game: Dict[str, Any]) -> str:
    """Classify a GET /api/v1/games/{id} response.

    Check `ended` first: black_lost and white_lost are both true until the game ends.
    """
    if game.get("ended"):
        return FINISHED
    if game.get("started"):
        return UNDERWAY
    return PENDING


def check_interval(challenge: Challenge, age: float) -> float:
    """How long to wait between checks of a challenge sent `age` seconds ago."""
    correspondence = challenge.speed == "correspondence"
    if challenge.state == PENDING:
        if age > OLD_CHALLENGE_AGE:
            return CHECK_OLD_CHALLENGE
        return CHECK_CORRESPONDENCE_CHALLENGE if correspondence else CHECK_LIVE
    return CHECK_CORRESPONDENCE_GAME if correspondence else CHECK_LIVE


def due_games(
    tracked: Sequence[Tuple[Challenge, float]], now: float
) -> List[Challenge]:
    """Return the challenges due for a check, most overdue first.

    tracked holds (challenge, created_at) pairs. Never checked counts as most overdue.
    """
    due = []
    for challenge, created_at in tracked:
        if challenge.checked_at is None:
            due.append((float("-inf"), challenge))
            continue
        next_check = challenge.checked_at + check_interval(challenge, now - created_at)
        if next_check <= now:
            due.append((next_check, challenge))
    due.sort(key=lambda item: item[0])
    return [challenge for _, challenge in due]


def winner_of(game: Dict[str, Any]) -> Optional[int]:
    """The winner's OGS player ID from a finished game, if there is one."""
    winner = (game.get("gamedata") or {}).get("winner", game.get("winner"))
    try:
        return int(winner) if winner else None
    except (TypeError, ValueError):
        return None


def render_result(
    challenge: Challenge,
    game: Dict[str, Any],
    winner_id: Optional[int],
    game_url: Callable[[int], str],
) -> str:
    """The message posted when a game ends. winner_id is a Discord ID, if known."""
    heading = [f"**Game over:** <@{challenge.challenger_id}> vs <@{challenge.opponent_id}>"]
    if challenge.summary:
        heading.append(challenge.summary)
    outcome = str(game.get("outcome") or "").strip()
    if winner_id is not None:
        result = f"<@{winner_id}> won" + (f" by {outcome.lower()}" if outcome else "")
    else:
        result = f"Result: {outcome}" if outcome else "No result given."
    if challenge.game_id:
        result += f" · [Open on OGS]({game_url(challenge.game_id)})"
    return " · ".join(heading) + "\n" + result


def _line(challenge: Challenge, game_url: Callable[[int], str]) -> str:
    players = f"<@{challenge.challenger_id}>"
    if challenge.state == UNDERWAY:
        players += f" vs <@{challenge.opponent_id}>"
    else:
        players += f" → <@{challenge.opponent_id}>"
    parts = [players]
    if challenge.summary:
        parts.append(challenge.summary)
    if challenge.state == UNDERWAY and challenge.game_id:
        parts.append(f"[Open on OGS]({game_url(challenge.game_id)})")
    return " · ".join(parts)


def _open_line(item: OpenChallenge) -> str:
    return (
        f"**#{item.open_id}** <@{item.challenger_id}>"
        f" · {summarize_prefs(item.prefs, f'<@{item.challenger_id}>')}"
        f" · `/ogs accept {item.open_id}`"
    )


def render_games(
    challenges: Sequence[Challenge],
    game_url: Callable[[int], str],
    max_length: int = MAX_LIST_LENGTH,
    open_challenges: Sequence[OpenChallenge] = (),
) -> str:
    """Show a server's open challenges, games underway and challenges waiting for an answer.

    Players are Discord mentions, which show as names and don't notify anyone in
    an embed. Past max_length, the rest are counted instead of listed.
    """
    sections = [
        ("Open: anyone can accept", [_open_line(o) for o in open_challenges]),
        ("Underway", [_line(c, game_url) for c in challenges if c.state == UNDERWAY]),
        ("Waiting for an answer", [_line(c, game_url) for c in challenges if c.state == PENDING]),
    ]
    if not any(rows for _, rows in sections):
        return EMPTY_LIST
    budget = max_length - len("\n…and 9999 more")
    lines: List[str] = []
    left_out = 0
    for heading, rows in sections:
        if not rows:
            continue
        if left_out:
            left_out += len(rows)
            continue
        lines.extend([f"**{heading}**"] if not lines else ["", f"**{heading}**"])
        for index, text in enumerate(rows):
            if len("\n".join(lines)) + 1 + len(text) > budget:
                left_out = len(rows) - index
                break
            lines.append(text)
    if left_out:
        lines.append(f"…and {left_out} more")
    return "\n".join(lines)
