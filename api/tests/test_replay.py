"""Replay v2 (``/api/episodes/{id}/replay``): the frames of ``/frames`` with card ids and what
each action did, checked against the frames around it."""

from __future__ import annotations

import math
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from arena.engine.live import RunSpec
from arena.engine.replay import replay
from arena.house import run_house
from arena.services.seeds import FixedSeeds

# A red-1 run the smart agent plays for 25 steps, beating three blinds (the house's episode
# 3a2bae90 of season 1). On a random seed it loses its first blind about one time in fifteen,
# and then there is no cash out to check.
SEED = ("SA66WT21DYU5QXIM", 5360536245564066246)


@pytest.fixture
def client(make_app) -> Iterator[TestClient]:
    with TestClient(make_app(seeds=FixedSeeds([SEED]))) as c:
        yield c


def _same(a, b) -> bool:
    return a == b or (
        isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b)
    )


def _ids(f: dict) -> list[int]:
    shop = f["shop"]
    areas = [f["hand"], f["jokers"], f["consumables"], f["pack"]]
    areas += [shop["cards"], shop["vouchers"], shop["boosters"]]
    return [c["id"] for area in areas for c in area]


def _ended(client) -> str:
    run_house(client.app.state.episodes, "smart", episodes=1)
    with client.app.state.engine.connect() as conn:
        return str(conn.execute(text("SELECT id FROM episodes")).scalar_one())


def test_replay_frames_follow_cards_and_explain_each_action(client):
    eid = _ended(client)
    r = client.get(f"/api/episodes/{eid}/replay")
    assert "immutable" in r.headers["cache-control"]
    doc = r.json()
    frames = doc["frames"]
    assert doc["total"] == len(frames) and frames[-1]["action"] is None
    v1 = client.get(f"/api/episodes/{eid}/frames").json()["frames"]
    plays = cash_outs = discards = 0
    for f, old in zip(frames, v1, strict=True):
        # Everything /frames has, unchanged.
        assert {k: v for k, v in f.items() if k in old and k not in _NEW} == {
            k: v for k, v in old.items() if k not in _NEW
        }
        ids = _ids(f)
        assert len(ids) == len(set(ids)), f"frame {f['i']}: an id twice"
        # A blind between rounds is none, not a nameless one.
        assert f["blind"] is None or f["blind"]["key"], f"frame {f['i']}: {f['blind']}"
        assert f["blind"] is None or f["phase"] == "selecting_hand" or f["phase"] == "game_over"
        assert f["limits"]["hand"] >= 1 and f["deck_size"] == old["deck_size"]
        # The cash-out screen, in a round's evaluation: its rows add up to what it pays.
        screen = f["round_eval"]
        assert (screen is not None) == (f["phase"] == "round_eval"), f"frame {f['i']}"
        if screen is not None:
            assert screen["rows"][0]["kind"] == "blind"
            assert math.isclose(sum(r["dollars"] for r in screen["rows"]), screen["total"])
    for f, nxt in zip(frames, frames[1:], strict=False):
        out = f["outcome"]
        kind = f["action"][0]
        if kind == "PlayHand":
            play = out["play"]
            hand_ids = {c["id"] for c in f["hand"]}
            assert set(play["played"]) <= hand_ids
            assert set(play["scoring"]) <= set(play["played"])
            assert not set(play["played"]) & {c["id"] for c in nxt["hand"]}
            last = play["events"][-1]
            score = nxt["last_score"]
            assert _same(last["hand_chips"], score["chips"]) and _same(
                last["hand_mult"], score["mult"]
            )
            assert play["hand"] == score["hand_type"]
            plays += 1
        elif out is not None:
            assert "play" not in out or out["play"] is None
        if kind == "CashOut":
            assert out["cash_out"] == nxt["dollars"] - f["dollars"] > 0
            assert out["cash_out"] == f["round_eval"]["total"]
            cash_outs += 1
        if kind == "Discard":
            d = out["discard"]
            assert d["cards"] == [f["hand"][i]["id"] for i in sorted(f["action"][1])]
            assert not d["hook"]
            gone = {e["card"] for e in d["events"] if e["kind"] == "destroyed"}
            assert gone <= set(d["cards"])
            discards += 1
        elif out is not None and out.get("discard") is not None:
            assert kind == "PlayHand" and out["discard"]["hook"]
    assert plays > 3 and cash_outs > 0 and discards > 0

    part = client.get(f"/api/episodes/{eid}/replay", params={"from": 5, "limit": 4}).json()
    assert part["frames"] == frames[5:9]


def test_the_blind_select_row_names_its_keys(client):
    eid = _ended(client)
    first = client.get(f"/api/episodes/{eid}/replay", params={"limit": 1}).json()["frames"][0]
    row = first["blinds"]
    assert row["small"]["key"] == "bl_small" and row["big"]["key"] == "bl_big"
    assert row["boss"]["key"].startswith("bl_")
    assert row["small"]["tag_key"].startswith("tag_")
    # What beating each pays, as the blind-select screen offers it.
    assert (row["small"]["dollars"], row["big"]["dollars"]) == (3, 4)
    assert row["boss"]["dollars"] >= 5


def test_red_stake_takes_the_small_blinds_reward():
    """From Red Stake on, the Small Blind gives no reward money (game.lua:2051-2052): the
    blind-select row offers none, and the blind itself pays none."""
    spec = RunSpec(back="b_red", stake=2, seed=SEED[0], rng_seed=SEED[1], max_steps=2000)
    first, playing = replay(spec, [["SelectBlind"]], 0, 2)
    row = first["blinds"]
    assert (row["small"]["dollars"], row["big"]["dollars"]) == (0, 4)
    assert playing["blind"]["key"] == "bl_small" and playing["blind"]["dollars"] == 0


# Fields that replay frames carry beyond /frames, or carry differently (cards have ids).
_NEW = {
    "hand", "jokers", "consumables", "shop", "pack", "blinds", "last_score", "limits",
    "reroll_cost", "pack_info", "outcome", "round_eval",
}  # fmt: skip
