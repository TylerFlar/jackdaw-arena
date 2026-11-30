"""Bring a season's records in line with the release serving it. Deploys run this once the new
version takes traffic, when the engine or the season changed; it's safe to run again.

1. **Merge** the seasons ``SEASONS[season].merged`` lists into it: their episodes and the
   budgets their agents spent.
2. **Void what the release plays differently.** The audit (``arena.services.audit``) replays
   every verified ended episode; one that doesn't reach its recorded final state is one a rule
   fix reached. It's voided and goes back to its agent's budget, to be played again on a fresh
   seed. Every other episode is exactly what its agent would have played under this release,
   so it stays on the board. Nothing is voided when a board has more than ``MAX_SHARE`` of its
   episodes ending differently: such a release needs a new season, and the deploy's audit
   stops it before it gets here.
3. **Keep each board within its budget.** After a merge an agent may have more episodes on a
   track than its budget: the oldest count, and the rest are voided.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import Engine

from arena.db import repo
from arena.db.engine import retrying
from arena.engine.spec import ENGINE_VERSION, SEASONS
from arena.services.audit import MAX_SHARE, mismatches, worst_share

CHUNK = 500  # episodes moved per transaction (Aurora DSQL caps the rows one may change)


def merge(engine: Engine, source: str, season: str) -> dict[str, int]:
    """Move season ``source``'s episodes and budgets into ``season``."""
    moved = 0
    while True:

        def chunk() -> int:
            with engine.begin() as conn:
                ids = repo.season_episode_ids(conn, source, CHUNK)
                return repo.move_episodes(conn, ids, season) if ids else 0

        n = retrying(chunk)
        if not n:
            break
        moved += n
    quotas = 0
    for _ in range(5):  # a budget row that changed under us is read again
        with engine.connect() as conn:
            rows = repo.season_quotas(conn, source)
        if not rows:
            break
        for agent_id, track, used in rows:

            def one(a: uuid.UUID = agent_id, t: str = track, u: int = used) -> bool:
                with engine.begin() as conn:
                    return repo.move_quota(conn, a, t, u, source, season)

            quotas += retrying(one)
    return {"episodes": moved, "budgets": quotas}


def _void(engine: Engine, rows: list[repo.EpisodeRow], why: str) -> int:
    voided = 0
    for row in rows:

        def one(r: repo.EpisodeRow = row) -> bool:
            with engine.begin() as conn:
                return repo.void_ended(conn, r, why)

        voided += retrying(one)
    return voided


def over_budget(engine: Engine, season: str) -> list[uuid.UUID]:
    """The ended episodes past their board's budget, the oldest counting first."""
    with engine.connect() as conn:
        budgets = {t.key: t.episodes_per_agent for t in repo.list_tracks(conn)}
        counted = repo.season_counted(conn, season)
    seen: Counter[tuple[uuid.UUID, str]] = Counter()
    extra = []
    for eid, agent_id, track, status in counted:
        seen[(agent_id, track)] += 1
        if seen[(agent_id, track)] > budgets.get(track, 0) and status == "ended":
            extra.append(eid)
    return extra


def reconcile(engine: Engine, season: str) -> dict[str, Any]:
    merged = {src: merge(engine, src, season) for src in SEASONS[season].merged}

    checked, wrong = mismatches(engine, season)
    worst = worst_share(engine, season, wrong)
    voided: dict[str, int] = defaultdict(int)
    if wrong and worst <= MAX_SHARE:
        why = f"jackdaw {ENGINE_VERSION} plays it differently (reconcile)"
        voided["replayed_differently"] = _void(engine, [row for row, _ in wrong], why)

    extra = over_budget(engine, season)
    if extra:
        with engine.connect() as conn:
            rows = repo.episodes_by_ids(conn, extra)
        voided["over_budget"] = _void(engine, rows, "past its board's budget after a merge")

    return {
        "ok": worst <= MAX_SHARE,
        "season": season,
        "engine": ENGINE_VERSION,
        "merged": merged,
        "checked": checked,
        "failed": len(wrong),
        "worst_share": round(worst, 4),
        "voided": dict(voided),
    }
