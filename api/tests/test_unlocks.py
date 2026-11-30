"""Tracks unlock as the game unlocks decks and stakes, from the wins of agents on the boards."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from arena.db import repo
from arena.services.unlocks import deck_conditions, due, requirement

DECKS = (
    "red", "blue", "yellow", "green", "black", "magic", "nebula", "ghost", "abandoned",
    "checkered", "zodiac", "painted", "anaglyph", "plasma", "erratic",
)  # fmt: skip
START = {"blue-1", "yellow-1", "green-1", "black-1"}  # discovery decks: open from the start


def every_track(open_: set[str] = frozenset({"red-1"})) -> list[repo.Track]:
    return [
        repo.Track(
            f"{d}-{s}",
            "",
            f"b_{d}",
            s,
            2000,
            True,
            10,
            500,
            f"{d}-{s}" in open_,
            f"{d}-{s}" not in open_,
        )  # fmt: skip
        for d in DECKS
        for s in range(1, 9)
    ]


def locked(tracks: list[repo.Track]) -> list[repo.Track]:
    return [t for t in tracks if t.locked]


def win(back: str, stake: int) -> repo.Win:
    return repo.Win(uuid.uuid4(), f"b_{back}", stake)


# --- the rules ---------------------------------------------------------------------------------


def test_the_game_data_is_what_the_rules_read():
    """The decks' conditions in jackdaw's data, which is the game's (game.lua's P_CENTERS)."""
    conds = deck_conditions()
    assert conds["b_red"] is None
    assert [conds[f"b_{d}"] for d in ("blue", "yellow", "green", "black")] == [
        {"type": "discover_amount", "amount": n} for n in (20, 50, 75, 100)
    ]
    assert [conds[f"b_{d}"]["deck"] for d in ("magic", "nebula", "ghost", "abandoned", "checkered")] == [
        "b_red", "b_blue", "b_yellow", "b_green", "b_black",
    ]  # fmt: skip
    assert [conds[f"b_{d}"]["stake"] for d in ("zodiac", "painted", "anaglyph", "plasma", "erratic")] == [
        2, 3, 4, 5, 7,
    ]  # fmt: skip


def test_without_wins_the_decks_the_game_unlocks_by_discovery_open():
    assert due(locked(every_track()), []) == dict.fromkeys(START)


def test_a_win_opens_the_next_stake_for_its_deck_only():
    first = win("red", 1)
    opened = due(locked(every_track({"red-1", *START})), [first, win("red", 1)])
    # Red Deck's next stake, and Magic Deck (a win with Red Deck), credited to the first win.
    assert opened == {"red-2": first.episode, "magic-1": first.episode}
    assert "blue-2" not in opened and "red-3" not in opened


def test_a_deck_that_needs_a_win_with_another():
    blue = win("blue", 1)
    opened = due(locked(every_track({"red-1", *START})), [blue])
    assert opened == {"blue-2": blue.episode, "nebula-1": blue.episode}


def test_a_deck_that_needs_a_win_on_a_stake_counts_any_deck_on_it_or_above():
    tracks = every_track({"red-1", *START, *(f"blue-{s}" for s in range(1, 8))})
    assert "zodiac-1" not in due(locked(tracks), [win("blue", 1)])
    orange = win("blue", 7)
    opened = due(locked(tracks), [orange])
    # Orange Stake opens every deck that needs Red Stake to Orange Stake, and Blue's Gold Stake.
    assert {k for k, by in opened.items() if by == orange.episode} == {
        "zodiac-1", "painted-1", "anaglyph-1", "plasma-1", "erratic-1", "blue-8", "nebula-1",
    }  # fmt: skip


def test_open_tracks_stay_open_and_are_not_opened_again():
    tracks = every_track({"red-1", "red-2", *START})
    assert "red-2" not in due(locked(tracks), [win("red", 1)])


def test_requirements_in_words():
    assert requirement("b_red", 2) == "A win with Red Deck on White Stake."
    assert requirement("b_blue", 8) == "A win with Blue Deck on Orange Stake."
    assert requirement("b_magic", 1) == "A win with Red Deck, on any stake."
    assert requirement("b_zodiac", 1) == "A win on Red Stake or above, with any deck."
    assert requirement("b_erratic", 1) == "A win on Orange Stake or above, with any deck."
    assert requirement("b_red", 1) == "Open from the start."
    assert requirement("b_black", 1).startswith("Open from the start. The game unlocks it once 100")


# --- in the Arena ------------------------------------------------------------------------------


def listing(client) -> dict[str, dict]:
    return {t["key"]: t for t in client.get("/api/tracks").json()}


def test_the_migrate_task_opens_what_the_wins_earned(client, agents, ended, clock):
    player, _ = agents.agent("winner")
    first = ended(player, rounds=24, ante=9, won=True, reason="won")
    clock.advance(seconds=5)
    ended(player, rounds=24, ante=9, won=True, reason="won")
    r = client.post("/events", json={"task": "migrate"}).json()
    assert sorted(r["unlocked"]) == sorted(["red-2", "magic-1", *START])
    tracks = listing(client)
    assert {k for k, t in tracks.items() if not t["locked"]} == {
        "red-1",
        "red-2",
        "magic-1",
        *START,
    }
    red2 = tracks["red-2"]
    assert red2["unlocked_by"]["episode"] == str(first)
    assert red2["unlocked_by"]["agent"]["slug"] == "winner"
    assert red2["unlocked_at"] is not None
    assert tracks["blue-1"]["unlocked_by"] is None and tracks["blue-1"]["unlocked_at"] is not None
    # Open now: it has a board, and takes episodes.
    assert client.get("/api/leaderboard", params={"track": "red-2"}).status_code == 200
    assert "red-2" in {t["key"] for t in client.get("/api/v1/spec").json()["tracks"]}
    # Again: nothing more to open.
    assert client.post("/events", json={"task": "migrate"}).json()["unlocked"] == []


@pytest.mark.parametrize("who", ["house", "unlisted", "hidden", "unverified", "lost"])
def test_wins_that_dont_count(app, engine, agents, ended, who):
    kind = "house" if who == "house" else "user"
    player, _ = agents.agent("p", kind=kind, unlisted=who == "unlisted")
    if who == "hidden":
        with engine.begin() as conn:
            conn.execute(text("UPDATE agents SET hidden = true WHERE id = :a"), {"a": player.id})
    won = who != "lost"
    ended(player, rounds=24, ante=9, won=won, reason="won" if won else "lost",
          verified=who != "unverified")  # fmt: skip
    assert sorted(app.state.episodes.unlock()) == sorted(START)


def test_the_janitor_opens_what_a_step_did_not(app, agents, ended, opened):
    opened(*START)
    player, _ = agents.agent()
    ended(player, rounds=24, ante=9, won=True, reason="won")
    assert app.state.episodes.janitor(idle_s=600)["unlocked"] == 2
    assert app.state.episodes.janitor(idle_s=600)["unlocked"] == 0


def test_an_unlock_stays_when_its_agent_leaves_the_boards(client, engine, agents, ended):
    player, _ = agents.agent("winner")
    ended(player, rounds=24, ante=9, won=True, reason="won")
    client.post("/events", json={"task": "migrate"})
    with engine.begin() as conn:
        conn.execute(text("UPDATE agents SET unlisted = true WHERE id = :a"), {"a": player.id})
    client.post("/events", json={"task": "migrate"})
    red2 = listing(client)["red-2"]
    # Still open, but the run that opened it is the unlisted agent's: it isn't named.
    assert red2["locked"] is False and red2["unlocked_by"] is None


def test_a_win_on_an_unlocked_track_opens_the_next(client, agents, ended, opened):
    opened("red-2")
    player, _ = agents.agent()
    ended(player, rounds=24, ante=9, won=True, reason="won", track="red-2")
    client.post("/events", json={"task": "migrate"})
    tracks = listing(client)
    # Red Stake: Red Deck's Green Stake, and Zodiac Deck (a win on Red Stake). A win on Red
    # Stake with Red Deck is a win with Red Deck too: Magic Deck.
    assert {k for k in ("red-3", "zodiac-1", "magic-1") if not tracks[k]["locked"]} == {
        "red-3", "zodiac-1", "magic-1",
    }  # fmt: skip
    assert tracks["red-4"]["locked"] and tracks["painted-1"]["locked"]
