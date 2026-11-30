"""The public API: leaderboard statistics, agent pages, episodes, replays and tapes."""

from __future__ import annotations

import math
import uuid

import numpy as np
import pytest
from sqlalchemy import text

from arena.engine.live import RunSpec, verify_tape
from arena.engine.spec import ENGINE_VERSION
from arena.services.leaderboard import Z95, wilson
from tests.conftest import bearer


def set_budget(engine, k: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tracks SET episodes_per_agent = :k WHERE key = 'red-1'"), {"k": k}
        )


@pytest.fixture
def budget_3(engine):
    set_budget(engine, 3)
    yield
    set_budget(engine, 500)


def test_wilson_interval():
    lo, hi = wilson(0, 500)
    assert lo == 0.0 and 0.0 < hi < 0.01
    lo, hi = wilson(50, 100)
    assert lo < 0.5 < hi and math.isclose(lo + hi, 1.0)


def test_leaderboard_statistics_and_sections(client, agents, ended, budget_3):
    full, _ = agents.agent("full-run")
    for rounds, won in ((4, False), (6, False), (8, True)):
        ended(full, rounds=rounds, ante=1 + rounds // 3, won=won)
    partial, _ = agents.agent("partial-run")
    ended(partial, rounds=9, ante=4)
    refused, _ = agents.agent("refused-run")
    for reason in ("lost", "lost", "refused"):
        ended(refused, rounds=6, ante=3, reason=reason)
    house, _ = agents.agent("house-random", kind="house")
    ended(house, rounds=0)
    hidden, _ = agents.agent("hidden-run")
    for _ in range(3):
        ended(hidden, rounds=12)
    with client.app.state.engine.begin() as conn:
        conn.execute(text("UPDATE agents SET hidden = true WHERE slug = 'hidden-run'"))

    r = client.get("/api/leaderboard")
    assert r.headers["cache-control"] == "public, max-age=0, s-maxage=60"
    board = r.json()
    assert board["k"] == 3
    ranked = {row["agent"]["slug"]: row for row in board["ranked"]}
    assert list(ranked) == ["full-run", "refused-run"]  # by win rate: 1 of 3, then none
    s = ranked["full-run"]["stats"]
    assert s["n"] == 3 and s["blinds_mean"] == 6.0 and ranked["full-run"]["rank"] == 1
    sem = np.std([4, 6, 8], ddof=1) / math.sqrt(3)
    assert math.isclose(s["blinds_sem"], sem)
    assert math.isclose(s["blinds_ci95"][1] - 6.0, Z95 * sem)
    assert math.isclose(s["win_rate"], 1 / 3) and s["win_ci95"] == list(wilson(1, 3))
    assert s["last_played"] is not None  # when the latest run ended
    # A refused episode (an env bug) scores zero, as in the repo's evaluation.
    assert ranked["refused-run"]["stats"]["blinds_mean"] == 4.0
    assert [row["agent"]["slug"] for row in board["provisional"]] == ["partial-run"]
    assert [row["agent"]["slug"] for row in board["house"]] == ["house-random"]
    assert "hidden-run" not in str(board)


def test_board_ranks_by_win_rate_then_by_blinds(client, agents, ended, budget_3):
    """An agent that wins more ranks higher, however deep the other's lost runs go: a run lost at
    ante 7 is still lost (#31). Agents that win as often, as all do that have yet to win, rank by
    mean blinds beaten. The baselines, never ranked, are listed in the same order."""

    def play(slug: str, runs: list[tuple[int, bool]], kind: str = "user") -> None:
        agent, _ = agents.agent(slug, kind=kind)
        for rounds, won in runs:
            ended(agent, rounds=rounds, ante=1 + rounds // 3, won=won)

    play("deep-losses", [(24, True), (21, False), (21, False)])  # 1 win, 22.0 blinds
    play("more-wins", [(24, True), (24, True), (0, False)])  # 2 wins, 16.0 blinds
    play("far-no-win", [(12, False)] * 3)  # 12.0 blinds
    play("near-no-win", [(3, False)] * 3)  # 3.0 blinds
    play("house-steady", [(12, False)] * 3, kind="house")  # 12.0 blinds
    play("house-lucky", [(24, True), (0, False), (0, False)], kind="house")  # 1 win, 8.0 blinds

    board = client.get("/api/leaderboard").json()
    ranked = [(row["agent"]["slug"], row["rank"]) for row in board["ranked"]]
    assert ranked == [("more-wins", 1), ("deep-losses", 2), ("far-no-win", 3), ("near-no-win", 4)]
    assert [row["agent"]["slug"] for row in board["house"]] == ["house-lucky", "house-steady"]
    # The site's ante column: the mean ante reached, which a single won run doesn't pin at 9.
    s = board["ranked"][0]["stats"]
    assert math.isclose(s["ante_mean"], 19 / 3) and s["max_ante"] == 9


def test_agent_page_and_histogram(client, agents, ended):
    agent, _ = agents.agent("histo")
    for rounds in (0, 2, 2, 5):
        ended(agent, rounds=rounds)
    page = client.get("/api/agents/histo").json()
    assert page["histogram"]["red-1"] == [1, 0, 2, 0, 0, 1]
    assert page["tracks"]["red-1"]["n"] == 4 and len(page["recent"]) == 4
    assert client.get("/api/agents/nope").status_code == 404


def test_episode_pagination(client, agents, ended, clock):
    agent, _ = agents.agent("pager")
    for i in range(5):
        clock.advance(seconds=1)
        ended(agent, rounds=i)
    first = client.get("/api/agents/pager/episodes", params={"limit": 2}).json()
    assert len(first["episodes"]) == 2 and first["next"]
    seen = [e["id"] for e in first["episodes"]]
    cursor = first["next"]
    while cursor:
        page = client.get(
            "/api/agents/pager/episodes", params={"limit": 2, "before": cursor}
        ).json()
        seen += [e["id"] for e in page["episodes"]]
        cursor = page["next"]
    assert len(seen) == len(set(seen)) == 5


def test_episode_pagination_through_ties(client, agents, ended, clock, sign_in):
    """The episodes that end in one batched step share their end time. A page that ended inside
    such a tie used to skip the rest of it, since the next page started at the episodes that
    ended strictly before. Ties go by id now, and the cursor holds it."""
    owner = agents.user("tie-owner")
    agent, _ = agents.agent("ties", user=owner)
    batches = []
    for size in (3, 1, 4):
        clock.advance(seconds=1)
        batches.append([ended(agent, rounds=0) for _ in range(size)])
    expected = [str(e) for batch in reversed(batches) for e in sorted(batch, reverse=True)]
    sign_in(client, owner)
    for listing in ("/api/agents/ties/episodes", "/api/me/agents/ties/episodes"):
        for limit in (1, 2, 3, 8):
            seen, cursor = [], None
            while True:
                params = {"limit": limit} | ({"before": cursor} if cursor else {})
                page = client.get(listing, params=params).json()
                seen += [e["id"] for e in page["episodes"]]
                cursor = page["next"]
                if not cursor:
                    break
            assert seen == expected, (listing, limit)


def test_episode_cursors_need_no_escaping_and_bad_ones_are_422(
    client, agents, ended, clock, sign_in
):
    """`next` is the last episode's end time in UTC, ending in Z, then "_" and its id, so a
    client that puts it in a URL as it is gets the next page. A time alone, as the cursors were
    until 0.2.0, gives the episodes that ended before it. Anything else as `before` is the
    client's error (422), not the server's (500): such as 0.1.4's "+00:00" cursor sent unescaped,
    whose "+" arrives as a space."""
    owner = agents.user("cursor-owner")
    agent, _ = agents.agent("cursor-2", user=owner)
    for i in range(3):
        clock.advance(seconds=1)
        ended(agent, rounds=i)
    url = "/api/agents/cursor-2/episodes"
    first = client.get(url, params={"limit": 1}).json()
    cursor = first["next"]
    time, _, eid = cursor.partition("_")
    assert time.endswith("Z") and eid == first["episodes"][0]["id"] and "+" not in cursor
    second = client.get(f"{url}?limit=1&before={cursor}").json()
    assert second["episodes"][0]["id"] != first["episodes"][0]["id"]
    assert client.get(f"{url}?limit=1&before={time}").json() == second  # 0.1.5's cursor
    offset = time.removesuffix("Z") + "+00:00"  # 0.1.4's, escaped
    assert client.get(url, params={"limit": 1, "before": offset}).json() == second
    sign_in(client, owner)
    for listing in (url, "/api/me/agents/cursor-2/episodes"):
        for bad in ("yesterday", offset, f"{time}_", f"{time}_nope", f"_{eid}"):  # "+" unescaped
            r = client.get(f"{listing}?before={bad}")
            assert r.status_code == 422, (listing, bad, r.status_code, r.text)
            assert r.json()["detail"][0]["loc"] == ["query", "before"], r.text


def play_to_end(client, token, seed_rng=0):
    r = client.post("/api/v1/episodes", json={"keys": [str(uuid.uuid4())]}, headers=bearer(token))
    ep = r.json()["episodes"][0]
    rng, t, n = np.random.default_rng(seed_rng), 0, ep["n_actions"]
    while True:
        res = client.post("/api/v1/step", json={"steps": [{"id": ep["id"], "t": t,
                          "action": int(rng.integers(n))}]}, headers=bearer(token))  # fmt: skip
        out = res.json()["results"][0]
        if out["final"]:
            return ep["id"], out
        t, n = out["t"], out["n_actions"]


def test_running_episodes_are_public_but_keep_their_secrets(client, agents):
    _, token = agents.agent("live-one")
    r = client.post("/api/v1/episodes", json={"keys": [str(uuid.uuid4())]}, headers=bearer(token))
    eid = r.json()["episodes"][0]["id"]
    pub = client.get(f"/api/episodes/{eid}")
    assert pub.json()["status"] == "running" and pub.json()["final"] is None
    assert pub.headers["cache-control"] == "public, max-age=0, s-maxage=5"
    assert client.get(f"/api/episodes/{eid}/frames").status_code == 404
    assert client.get(f"/api/episodes/{eid}/tape").status_code == 404


def test_replay_frames_and_tape_verify(client, agents):
    _, token = agents.agent("replayer")
    eid, final = play_to_end(client, token, 3)
    summary = client.get(f"/api/episodes/{eid}")
    assert summary.json()["final"]["seed"] == final["final"]["seed"]
    assert summary.json()["engine_version"] == ENGINE_VERSION
    assert "immutable" in summary.headers["cache-control"]

    tape = client.get(f"/api/episodes/{eid}/tape").json()
    spec = RunSpec(back=tape["back"], stake=tape["stake"], seed=tape["seed"],
                   rng_seed=int(tape["rng_seed"]), max_steps=tape["max_steps"])  # fmt: skip
    import json

    lines = [json.dumps(a, separators=(",", ":")) for a in tape["tape"]]
    assert (
        verify_tape(spec, lines) == tape["final_state_hash"] == final["final"]["final_state_hash"]
    )
    assert len(tape["indices"]) == final["t"]

    r = client.get(f"/api/episodes/{eid}/frames")
    assert "immutable" in r.headers["cache-control"]
    doc = r.json()
    assert doc["total"] == final["t"] + 1 == len(doc["frames"])
    first, last = doc["frames"][0], doc["frames"][-1]
    assert first["phase"] == "blind_select"
    assert first["description"].startswith(("Select", "Skip"))
    assert last["action"] is None and last["description"] is None
    part = client.get(f"/api/episodes/{eid}/frames", params={"from": 2, "limit": 3}).json()
    assert [f["i"] for f in part["frames"]] == [2, 3, 4][: max(0, doc["total"] - 2)]


def test_catalog_and_tracks(client):
    r = client.get("/api/catalog")
    assert r.headers["cache-control"] == "public, max-age=300, s-maxage=86400"
    cat = r.json()
    assert cat["centers"]["j_joker"]["name"] == "Joker"
    assert cat["blinds"]["bl_hook"]["name"] == "The Hook"
    caino = cat["centers"]["j_caino"]
    assert caino["pos"] == [3, 8] and caino["soul"] == [3, 9]  # a legendary's floating face
    assert cat["centers"]["b_red"]["pos"] == [0, 0] and cat["tags"]["tag_boss"]["pos"] == [0, 2]
    assert cat["stakes"]["1"]["name"] == "White Stake" and cat["stakes"]["4"]["pos"] == [4, 0]
    tracks = client.get("/api/tracks").json()
    assert tracks[0]["key"] == "red-1" and tracks[0]["episodes_per_agent"] == 500


def test_every_deck_on_every_stake_is_listed_in_the_games_order(client):
    tracks = client.get("/api/tracks").json()
    assert len(tracks) == 15 * 8 and "red-1-pv" not in {t["key"] for t in tracks}
    # By deck as the game's deck select lists them, then by stake.
    assert [t["key"] for t in tracks[:10]] == [
        "red-1", "red-2", "red-3", "red-4", "red-5", "red-6", "red-7", "red-8", "blue-1", "blue-2",
    ]  # fmt: skip
    assert tracks[-1]["key"] == "erratic-8"
    assert {t["back"] for t in tracks} == {
        "b_red", "b_blue", "b_yellow", "b_green", "b_black", "b_magic", "b_nebula", "b_ghost",
        "b_abandoned", "b_checkered", "b_zodiac", "b_painted", "b_anaglyph", "b_plasma",
        "b_erratic",
    }  # fmt: skip
    by = {t["key"]: t for t in tracks}
    assert by["magic-3"]["name"] == "Magic Deck, Green Stake" and by["magic-3"]["stake"] == 3
    assert all(t["episodes_per_agent"] == 500 and t["max_steps"] == 2000 for t in tracks)
    # Until the migrate task (or the janitor) runs, only red-1 is open.
    assert [t["key"] for t in tracks if not t["locked"]] == ["red-1"]
    assert by["red-2"]["unlock"] == "A win with Red Deck on White Stake."
    assert by["red-1"]["unlocked_by"] is None and by["red-1"]["unlocked_at"] is None


def test_a_locked_track_takes_no_episodes_and_has_no_board(client, agents):
    _, token = agents.agent()
    r = client.post("/api/v1/episodes", json={"track": "red-2", "keys": [str(uuid.uuid4())]},
                    headers=bearer(token))  # fmt: skip
    assert r.status_code == 403 and r.json()["error"] == "locked_track"
    assert "A win with Red Deck on White Stake" in r.json()["message"]
    r = client.get("/api/leaderboard", params={"track": "red-2"})
    assert r.status_code == 404 and "locked" in r.json()["message"]
    # Agents see the open tracks only.
    assert [t["key"] for t in client.get("/api/v1/spec").json()["tracks"]] == ["red-1"]


@pytest.mark.parametrize("track", ["red-2", "blue-1"])
def test_each_track_has_its_own_board_and_budget(client, agents, ended, opened, track):
    opened(track)
    agent, _ = agents.agent("both")
    ended(agent, rounds=3)
    ended(agent, rounds=7, track=track)
    board = client.get("/api/leaderboard", params={"track": track}).json()
    assert board["track"] == track and board["k"] == 500
    (row,) = board["provisional"]
    assert row["stats"]["n"] == 1 and row["stats"]["blinds_mean"] == 7.0
    page = client.get("/api/agents/both").json()
    assert page["tracks"]["red-1"]["blinds_mean"] == 3.0
    assert page["tracks"][track]["blinds_mean"] == 7.0


def test_red_1_pv_is_retired(client, engine, agents):
    """jackdaw 0.3.0 has one observation, so red-1-pv (red-1's game with the player view) is
    red-1 again, and migration 0004 retires it: it isn't listed, its board is gone, and it takes
    no new episodes."""
    with engine.connect() as conn:
        active = conn.execute(text("SELECT active FROM tracks WHERE key = 'red-1-pv'")).scalar_one()
    assert active is False
    assert "red-1-pv" not in [t["key"] for t in client.get("/api/tracks").json()]
    assert client.get("/api/leaderboard", params={"track": "red-1-pv"}).status_code == 404
    _, token = agents.agent()
    r = client.post("/api/v1/episodes", json={"track": "red-1-pv", "keys": [str(uuid.uuid4())]},
                    headers=bearer(token))  # fmt: skip
    assert r.status_code == 404 and r.json()["error"] == "unknown_track"


def test_tapes_name_the_release_that_recorded_them(client, engine):
    from arena.engine.spec import ENGINE_VERSION, SEASON, SEASONS, replayable
    from arena.house import run_house

    assert ENGINE_VERSION in SEASONS[SEASON].engines and replayable(SEASON)
    assert not replayable("9.9.9")
    run_house(client.app.state.episodes, "random", episodes=1)
    with engine.connect() as conn:
        eid = conn.execute(text("SELECT id FROM episodes")).scalar_one()
    assert client.get(f"/api/episodes/{eid}/tape").json()["engine_version"] == ENGINE_VERSION
    with engine.begin() as conn:  # a row from before the column: its season's first release
        conn.execute(text("UPDATE episodes SET engine_version = NULL"))
    assert client.get(f"/api/episodes/{eid}/tape").json()["engine_version"] == SEASON
