"""Tracks unlock as decks and stakes do in the game, from the Arena's wins.

- **A stake unlocks per deck.** A win with a deck on a stake opens the next stake for that deck,
  and only for that deck (the game's ``get_deck_win_stake``).
- **A deck opens on White Stake** by its condition in the game's data (``unlock_condition``):
  ``win_deck``, a win with another deck (Magic Deck: Red Deck), or ``win_stake``, a win with any
  deck on a stake or above (Zodiac Deck: Red Stake). Blue, Yellow, Green and Black Deck unlock in
  the game when 20, 50, 75 and 100 items have been discovered (``discover_amount``): the Arena's
  runs passed that long ago, so they open from the start, as Red Deck does.

A win counts when it's verified and its agent is on the boards: a listed user agent, not hidden
(``repo.board_wins``). The first win to meet a condition is the one credited. An unlock stays: a
track that took episodes keeps taking them.

The Arena checks after each won step, in the janitor, and after migrating, which opens what the
wins before a release already earned.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime
from functools import cache
from typing import Any

from sqlalchemy import Engine

from arena.db import repo
from arena.engine.catalog import catalog

log = logging.getLogger(__name__)


@cache
def deck_conditions() -> dict[str, dict[str, Any] | None]:
    """Each deck's ``unlock_condition`` in the game's data; None for one open from the start."""
    from jackdaw.engine import data

    return {
        k: v.get("unlock_condition")
        for k, v in data.load("centers").items()
        if v.get("set") == "Back"
    }


def _deck(back: str) -> str:
    return catalog()["centers"].get(back, {}).get("name", back)


def _stake(level: int) -> str:
    return catalog()["stakes"].get(str(level), {}).get("name", f"stake {level}")


def requirement(back: str, stake: int) -> str:
    """What opens the track, in a sentence."""
    if stake > 1:
        return f"A win with {_deck(back)} on {_stake(stake - 1)}."
    cond = deck_conditions().get(back)
    kind = cond.get("type") if cond else None
    if kind == "win_deck":
        return f"A win with {_deck(cond['deck'])}, on any stake."
    if kind == "win_stake":
        return f"A win on {_stake(int(cond['stake']))} or above, with any deck."
    if kind == "discover_amount":
        return (
            f"Open from the start. The game unlocks it once {cond['amount']} items are "
            "discovered, and the Arena's runs passed that long ago."
        )
    return "Open from the start."


def due(locked: Iterable[repo.Track], wins: Sequence[repo.Win]) -> dict[str, uuid.UUID | None]:
    """The locked tracks that ``wins`` (earliest first) open, each with the win credited (None:
    open from the start)."""

    def first(pred: Any) -> repo.Win | None:
        return next((w for w in wins if pred(w)), None)

    def deck_open(back: str) -> tuple[bool, uuid.UUID | None]:
        cond = deck_conditions().get(back)
        kind = cond.get("type") if cond else None
        if kind is None or kind == "discover_amount":
            return True, None
        if kind == "win_deck":
            w = first(lambda w: w.back == cond["deck"])
        elif kind == "win_stake":
            w = first(lambda w: w.stake >= int(cond["stake"]))
        else:  # pragma: no cover - a condition the game doesn't have for decks
            return False, None
        return (w is not None), (w.episode if w else None)

    out: dict[str, uuid.UUID | None] = {}
    for t in locked:
        is_open, by = deck_open(t.back)
        if not is_open:
            continue
        if t.stake == 1:
            out[t.key] = by
            continue
        w = first(lambda w, t=t: w.back == t.back and w.stake >= t.stake - 1)
        if w is not None:
            out[t.key] = w.episode
    return out


def open_due(engine: Engine, now: datetime) -> list[str]:
    """Open every locked track the wins have earned; return their keys."""
    with engine.begin() as conn:
        locked = [t for t in repo.listed_tracks(conn) if t.locked]
        if not locked:
            return []
        opened = [
            key
            for key, by in due(locked, repo.board_wins(conn)).items()
            if repo.unlock_track(conn, key, now, by)
        ]
    if opened:
        log.info("unlocked %s", ", ".join(opened))
    return opened
