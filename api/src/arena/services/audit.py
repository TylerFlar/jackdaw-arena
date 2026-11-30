"""Replay a season's ended episodes with the running engine.

A jackdaw release joins a season if it plays the season's game: its verified episodes replay
from their seeds and tapes to the final states the server recorded. A release that fixes a
rule may play a few of them differently; it still joins if, on every board (an agent on a
track), at most ``MAX_SHARE`` of the episodes end differently. Those are the episodes the fix
reached, and the reconcile task voids them, giving them back to their agents' budgets; every
other episode is one its agent would have played the same way under the new release. Deploys
run this when the engine or the season changes, before the new version takes traffic.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from sqlalchemy import Engine

from arena.db import repo
from arena.engine.live import verify_tape
from arena.engine.spec import ENGINE_VERSION

# The most of one agent's episodes on one track a release may play differently and still join
# the season. Voiding them and replaying on fresh seeds shifts that board's mean by far less
# than its standard error; a fix that reaches more starts a new season.
MAX_SHARE = 0.02


def mismatches(engine: Engine, season: str, *, batch: int = 200) -> tuple[int, list[Any]]:
    """The number of the season's verified ended episodes, and those of them the running engine
    doesn't replay to their recorded final state: ``(row, why)`` pairs."""
    checked = 0
    wrong: list[Any] = []
    after = None
    while True:
        with engine.connect() as conn:
            rows = repo.verified_episodes(conn, season, after, batch)
        if not rows:
            break
        for row in rows:
            checked += 1
            try:
                final = verify_tape(row.spec, [json.dumps(a) for a in row.tape or []])
            except Exception as exc:  # noqa: BLE001 - an action this engine won't play
                wrong.append((row, type(exc).__name__))
                continue
            if final != row.final_state_hash:
                wrong.append((row, "a different final state"))
        after = rows[-1].id
    return checked, wrong


def worst_share(engine: Engine, season: str, wrong: list[Any]) -> float:
    """The largest share of one board's (agent, track) verified episodes in ``wrong``."""
    if not wrong:
        return 0.0
    with engine.connect() as conn:
        sizes = Counter(repo.verified_boards(conn, season))
    per_board = Counter((row.agent_id, row.track) for row, _ in wrong)
    return max(n / sizes[b] for b, n in per_board.items())


def audit(engine: Engine, season: str, *, batch: int = 200, examples: int = 20) -> dict[str, Any]:
    checked, wrong = mismatches(engine, season, batch=batch)
    worst = worst_share(engine, season, wrong)
    return {
        "ok": worst <= MAX_SHARE,
        "season": season,
        "engine": ENGINE_VERSION,
        "checked": checked,
        "failed": len(wrong),
        "worst_share": round(worst, 4),
        "examples": [f"{row.id}: {why}" for row, why in wrong[:examples]],
    }
