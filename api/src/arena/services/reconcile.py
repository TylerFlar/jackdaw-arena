"""Bring a season's records in line with the release serving it, once the new version takes
traffic. It's safe to run again.

1. **Merge** the seasons ``SEASONS[season].merged`` lists into it: their episodes and the
   budgets their agents spent.
2. **Void what the release plays differently.** The audit (``arena.services.audit``) replays
   every verified ended episode; one that doesn't reach its recorded final state is one a rule
   fix reached. It's voided and goes back to its agent's budget, to be played again on a fresh
   seed. Every other episode is exactly what its agent would have played under this release,
   so it stays on the board. Nothing is voided when a board has more than ``MAX_SHARE`` of its
   episodes ending differently: such a release needs a new season, and the deploy's audit
   stops it before it gets here.
3. **Keep each board within its budget.** After a merge an agent may have more episodes on an
   open track than its budget: the oldest count, and the rest are voided. One voided for that
   which is within the budget after all is restored. (A retired track takes no episodes, so it
   has no budget to keep: arena 1.2.0's reconcile voided red-1-pv's season-1 episodes as if it
   had none, and this restores them.)

Deploys run it after every release; it replays the season (step 2) only when the audit ran.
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
# Why an episode past its board's budget was voided; one voided so that's within it again (a
# board whose budget changed, or one voided in error) is restored.
OVER_BUDGET = "past its board's budget after a merge"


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


def budget_fix(engine: Engine, season: str) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """The ended episodes past their board's budget (the oldest count first), and the ones
    voided for that which are within it after all. Only the open tracks have budgets: a retired
    track takes no episodes, so no merge can put one past its budget."""
    with engine.connect() as conn:
        budgets = {t.key: t.episodes_per_agent for t in repo.list_tracks(conn)}
        counted = repo.season_counted(conn, season, OVER_BUDGET)
    seen: Counter[tuple[uuid.UUID, str]] = Counter()
    void, restore = [], []
    for eid, agent_id, track, status in counted:
        seen[(agent_id, track)] += 1
        past = track in budgets and seen[(agent_id, track)] > budgets[track]
        if past and status == "ended":
            void.append(eid)
        elif not past and status == "void":
            restore.append(eid)
    return void, restore


def reconcile(engine: Engine, season: str, *, replay: bool = True) -> dict[str, Any]:
    """Merge, void what the release plays differently (when ``replay``: it replays the season),
    and keep each board within its budget."""
    merged = {src: merge(engine, src, season) for src in SEASONS[season].merged}

    checked, wrong = mismatches(engine, season) if replay else (0, [])
    worst = worst_share(engine, season, wrong)
    voided: dict[str, int] = defaultdict(int)
    if wrong and worst <= MAX_SHARE:
        why = f"jackdaw {ENGINE_VERSION} plays it differently (reconcile)"
        voided["replayed_differently"] = _void(engine, [row for row, _ in wrong], why)

    extra, back = budget_fix(engine, season)
    if extra:
        with engine.connect() as conn:
            rows = repo.episodes_by_ids(conn, extra)
        voided["over_budget"] = _void(engine, rows, OVER_BUDGET)
    restored = 0
    if back:
        with engine.connect() as conn:
            rows = repo.episodes_by_ids(conn, back)
        for row in rows:

            def one(r: repo.EpisodeRow = row) -> bool:
                with engine.begin() as conn:
                    return repo.unvoid(conn, r, OVER_BUDGET)

            restored += retrying(one)

    return {
        "ok": worst <= MAX_SHARE,
        "season": season,
        "engine": ENGINE_VERSION,
        "merged": merged,
        "checked": checked,
        "failed": len(wrong),
        "worst_share": round(worst, 4),
        "voided": dict(voided),
        "restored": restored,
    }
