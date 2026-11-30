"""A release that fixes a rule: the audit's threshold, and the reconcile task (a merge, the
episodes the release plays differently, and the budgets)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from arena.db import repo
from arena.engine.spec import ENGINE_VERSION, SEASON, SEASONS, replayable, season_of
from arena.house import house_agent, run_house
from arena.services.audit import MAX_SHARE


def corrupt(engine, n: int) -> list:
    """Make ``n`` of the house's ended episodes record another final state, as if the release
    now played them differently."""
    with engine.begin() as conn:
        ids = (
            conn.execute(
                text("SELECT id FROM episodes WHERE status = 'ended' ORDER BY id LIMIT :n"),
                {"n": n},
            )
            .scalars()
            .all()
        )
        conn.execute(
            text("UPDATE episodes SET final_state_hash = 'x' WHERE id = ANY(CAST(:i AS uuid[]))"),
            {"i": list(ids)},
        )
    return list(ids)


def used(engine, agent_id, track: str = "red-1") -> int:
    with engine.connect() as conn:
        return repo.quota_used(conn, agent_id).get((track, SEASON), 0)


def test_merged_seasons_are_the_season_they_joined():
    for season in SEASONS.values():
        for key in season.merged:
            assert season_of(key) == season.key and replayable(key) == replayable(season.key)
    assert season_of(SEASON) == SEASON and season_of("9.9.9") == "9.9.9"


def test_a_fix_that_reaches_a_few_episodes_joins_and_voids_them(client, engine):
    service = client.app.state.episodes
    run_house(service, "random", episodes=50, batch=25)
    house = house_agent(service, "random")
    assert used(engine, house.id) == 50
    (wrong,) = corrupt(engine, 1)  # 1 of 50: MAX_SHARE

    audit = client.post("/events", json={"task": "audit"}).json()
    assert audit["ok"] is True and audit["failed"] == 1 and audit["worst_share"] == MAX_SHARE
    done = client.post("/events", json={"task": "reconcile"}).json()
    assert done["ok"] is True and done["failed"] == 1
    assert done["voided"] == {"replayed_differently": 1}
    with engine.connect() as conn:
        (row,) = repo.episodes_by_ids(conn, [wrong])
    assert row.status == "void" and "reconcile" in (row.engine_error or "")
    # Off the board, back in the budget: the agent plays it again on a fresh seed.
    assert used(engine, house.id) == 49
    board = client.get("/api/leaderboard").json()
    assert [r["stats"]["n"] for r in board["house"]] == [49]
    assert client.get(f"/api/episodes/{wrong}").status_code == 404

    again = client.post("/events", json={"task": "reconcile"}).json()
    assert again["failed"] == 0 and again["voided"] == {} and again["checked"] == 49


def test_a_fix_that_reaches_more_needs_a_new_season(client, engine):
    run_house(client.app.state.episodes, "random", episodes=10, batch=10)
    corrupt(engine, 1)  # 1 of 10
    audit = client.post("/events", json={"task": "audit"}).json()
    assert audit["ok"] is False and audit["worst_share"] == 0.1
    done = client.post("/events", json={"task": "reconcile"}).json()
    assert done["ok"] is False and done["voided"] == {}  # nothing voided: the deploy stops first
    with engine.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM episodes WHERE status = 'void'")).scalar()
    assert n == 0


def test_a_merged_season_moves_here_within_each_budget(client, engine, agents, ended, clock):
    """Episodes and budgets of a merged season join the season; a board past its budget keeps
    its oldest episodes."""
    (merged,) = SEASONS[SEASON].merged
    agent, _ = agents.agent()
    other, _ = agents.agent()
    # Unverified, so the audit leaves them alone: this is about the merge and the budget.
    old = [ended(agent, 3, verified=False) for _ in range(2)]
    new = [ended(agent, 5, verified=False) for _ in range(3)]
    elsewhere = ended(other, 1, verified=False)
    with engine.begin() as conn:
        for i, eid in enumerate(old + new):
            conn.execute(
                text("UPDATE episodes SET created_at = :t, season = :s WHERE id = :i"),
                {"t": clock() + timedelta(minutes=i), "s": SEASON if eid in old else merged,
                 "i": eid},
            )  # fmt: skip
        conn.execute(text("UPDATE episodes SET season = :s WHERE id = :i"),
                     {"s": merged, "i": elsewhere})  # fmt: skip
        for a, s, n in ((agent.id, SEASON, 2), (agent.id, merged, 3), (other.id, merged, 1)):
            conn.execute(
                text(
                    "INSERT INTO quotas (agent_id, track, season, used) VALUES (:a, 'red-1', :s, :n)"
                ),
                {"a": a, "s": s, "n": n},
            )
        conn.execute(text("UPDATE tracks SET episodes_per_agent = 4 WHERE key = 'red-1'"))
    try:
        done = client.post("/events", json={"task": "reconcile"}).json()
    finally:
        with engine.begin() as conn:
            conn.execute(text("UPDATE tracks SET episodes_per_agent = 500 WHERE key = 'red-1'"))
    assert done["merged"] == {merged: {"episodes": 4, "budgets": 2}}
    assert done["voided"] == {"over_budget": 1}
    with engine.connect() as conn:
        rows = {r.id: r for r in repo.episodes_by_ids(conn, [*old, *new, elsewhere])}
        left = conn.execute(text("SELECT count(*) FROM quotas WHERE season = :s"), {"s": merged})
        assert left.scalar() == 0
    assert {r.season for r in rows.values()} == {SEASON}
    # The oldest four count; the fifth, the newest, is past the budget.
    assert [rows[e].status for e in old + new] == ["ended"] * 4 + ["void"]
    assert used(engine, agent.id) == 4 and used(engine, other.id) == 1
    board = client.get("/api/leaderboard").json()
    counts = {r["agent"]["slug"]: r["stats"]["n"] for r in board["provisional"]}
    assert counts == {agent.slug: 4, other.slug: 1}
    # The merged season's board is this one's.
    assert client.get("/api/leaderboard", params={"season": merged}).json()["season"] == SEASON
    assert ENGINE_VERSION in SEASONS[SEASON].engines


def test_a_retired_track_has_no_budget_and_wrong_voids_come_back(client, engine, agents, ended):
    """A retired track (red-1-pv) takes no episodes, so reconcile keeps no budget there; and an
    episode voided as past a budget that is within it after all is restored, with whatever
    message it held before."""
    from arena.services.reconcile import OVER_BUDGET

    agent, _ = agents.agent()
    retired = [ended(agent, 2, track="red-1-pv", verified=False) for _ in range(3)]
    on_red = ended(agent, 4, verified=False)
    with engine.begin() as conn:
        assert not conn.execute(text("SELECT active FROM tracks WHERE key = 'red-1-pv'")).scalar()
        conn.execute(
            text("INSERT INTO quotas (agent_id, track, season, used) VALUES (:a, 'red-1', :s, 1)"),
            {"a": agent.id, "s": SEASON},
        )
        # As arena 1.2.0's first reconcile left them: voided as if the track had no budget.
        conn.execute(
            text("UPDATE episodes SET status = 'void', engine_error = :w WHERE id = :i"),
            {"w": OVER_BUDGET, "i": retired[0]},
        )
        conn.execute(text("UPDATE episodes SET engine_error = 'boom' WHERE id = :i"), {"i": on_red})
    # Not replaying (an unchanged engine): the merge and the budgets only.
    done = client.post("/events", json={"task": "reconcile", "replay": False}).json()
    assert done["checked"] == 0 and done["voided"] == {} and done["restored"] == 1
    with engine.connect() as conn:
        rows = {r.id: r for r in repo.episodes_by_ids(conn, [*retired, on_red])}
    assert all(rows[e].status == "ended" and rows[e].engine_error is None for e in retired)

    # A board voided past its budget and back keeps the message it held.
    with engine.begin() as conn:
        conn.execute(text("UPDATE tracks SET episodes_per_agent = 0 WHERE key = 'red-1'"))
    try:
        done = client.post("/events", json={"task": "reconcile", "replay": False}).json()
        assert done["voided"] == {"over_budget": 1}
        with engine.connect() as conn:
            (row,) = repo.episodes_by_ids(conn, [on_red])
        assert row.status == "void" and row.engine_error == f"{OVER_BUDGET} | boom"
        assert used(engine, agent.id) == 0
    finally:
        with engine.begin() as conn:
            conn.execute(text("UPDATE tracks SET episodes_per_agent = 500 WHERE key = 'red-1'"))
    done = client.post("/events", json={"task": "reconcile", "replay": False}).json()
    assert done["restored"] == 1
    with engine.connect() as conn:
        (row,) = repo.episodes_by_ids(conn, [on_red])
    assert row.status == "ended" and row.engine_error == "boom" and used(engine, agent.id) == 1
