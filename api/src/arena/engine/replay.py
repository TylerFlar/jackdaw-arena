"""Replay frames with what a replay needs to show each action play out.

Frame ``i`` is the state before the ``i``-th tape action, as ``/frames`` gives it, with:

- every card's ``id`` (its sort id), so a card can be followed from one area to another;
- the blind-select row's keys and rewards, the areas' limits, the reroll cost and the open pack;
- ``round_eval``: in a round's evaluation, the cash-out screen's rows (jackdaw's
  ``Game.last_cash_out``);
- ``outcome``: what the frame's action did. A play's scoring, event by event (jackdaw's
  ``Game.last_play``), a discard's (``Game.last_discard``), the money a cash out paid, and the
  hand levels any action changed.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from functools import cache
from typing import Any

from jackdaw import _core
from jackdaw.core import Game
from jackdaw.core.views import CardView, CashOut, Discard, ScoreEvent
from jackdaw.engine import data

from arena.engine.catalog import catalog, name_of
from arena.engine.frames import _blinds, _card, describe, num
from arena.engine.live import RunSpec


def _with_id(c: CardView) -> dict[str, Any]:
    return {"id": c.sort_id, **_card(c)}


def _face_up(c: CardView) -> dict[str, Any]:
    """A face-down card as it shows once turned over: a played card goes into the play area
    face up (``draw_card(G.hand, G.play, ..., 'up')``)."""
    return {"id": c.sort_id, **_card(replace(c, face_down=False))}


@cache
def _keys(table: str) -> dict[str, str]:
    """A catalog table's keys by name: the blind-select row names its blinds and tags."""
    return {v["name"]: k for k, v in catalog()[table].items()}


@cache
def _rewards() -> dict[str, float]:
    """Each blind's reward for beating it, by key."""
    return {k: float(v.get("dollars", 0)) for k, v in data.load("blinds").items()}


def _blind_row(raw: Any, game: Game) -> dict[str, Any] | None:
    """The blind-select row, with each blind's reward: none for a blind the stake takes it
    from (Red Stake's Small Blind: ``G.GAME.modifiers.no_blind_reward``)."""
    row = _blinds(raw)
    if not row:
        return row
    none = game._view("modifiers").get("no_blind_reward") or {}
    for slot, b in row.items():
        b["key"] = _keys("blinds").get(b["name"] or "")
        b["tag_key"] = _keys("tags").get(b["tag"] or "")
        reward = _rewards().get(b["key"] or "")
        b["dollars"] = None if reward is None else (0.0 if none.get(slot.title()) else reward)
    return row


def _event(e: ScoreEvent) -> dict[str, Any]:
    return {
        "kind": e.kind, "card": e.card, "target": e.target, "chips": num(e.chips),
        "mult": num(e.mult), "x_mult": num(e.x_mult), "dollars": num(e.dollars),
        "level": num(e.level), "swap": e.swap, "shattered": e.shattered,
        "hand_chips": num(e.hand_chips), "hand_mult": num(e.hand_mult),
    }  # fmt: skip


def _discard(d: Discard) -> dict[str, Any]:
    return {
        "cards": list(d.cards),
        "hook": d.hook,
        "events": [
            {
                "kind": e.kind,
                "card": e.card,
                "target": e.target,
                "dollars": num(e.dollars),
                "mult": num(e.mult),
                "x_mult": num(e.x_mult),
                "note": e.note,
                "shattered": e.shattered,
            }  # fmt: skip
            for e in d.events
        ],
    }


def _cash_out(c: CashOut) -> dict[str, Any]:
    return {
        "rows": [
            {
                "kind": r.kind,
                "dollars": num(r.dollars),
                "blind": r.blind,
                "chips": num(r.chips),
                "saved": r.saved,
                "count": num(r.count),
                "per": num(r.per),
                "max": num(r.max),
                "card": r.card,
                "tag": r.tag,
            }  # fmt: skip
            for r in c.rows
        ],
        "total": num(c.total),
    }


def frame(game: Game, view: dict[str, Any]) -> dict[str, Any]:
    """The state, read from the run and from BalatroBot's view of it (``view``)."""
    blind = game.blind
    if blind is not None and not blind.key:
        blind = None  # between rounds the run's blind is cleared
    last = game.last_score
    pack = game._view("pack") if game.phase.value == "pack_opening" else None
    return {
        "phase": game.phase.value,
        "ante": game.ante,
        "round": game.round,
        "dollars": game.dollars,
        "chips": num(game.chips),
        "hands_left": game.hands_left,
        "discards_left": game.discards_left,
        "blind": None
        if blind is None
        else {
            "key": blind.key,
            "name": name_of(blind.key),
            "chips": num(blind.chips),
            "boss": blind.boss,
            "disabled": blind.disabled,
            "dollars": num(blind.dollars),
        },  # fmt: skip
        "blinds": _blind_row(view.get("blinds"), game),
        "hand": [_with_id(c) for c in game.hand],
        "jokers": [_with_id(c) for c in game.jokers],
        "consumables": [_with_id(c) for c in game.consumables],
        "shop": {
            "cards": [_with_id(c) for c in game.shop_jokers],
            "vouchers": [_with_id(c) for c in game.shop_vouchers],
            "boosters": [_with_id(c) for c in game.shop_boosters],
        },
        "pack": [_with_id(c) for c in game.pack_cards],
        "pack_info": None
        if not pack
        else {"kind": pack["kind"], "choices": pack["choices_remaining"]},
        "tags": [{"key": t, "name": name_of(t)} for t in game.tags],
        "last_score": None
        if last is None
        else {
            "hand_type": last.hand_type,
            "chips": num(last.chips),
            "mult": num(last.mult),
            "total": num(last.total),
            "dollars": num(last.dollars),
            "debuffed": last.debuffed,
        },  # fmt: skip
        "limits": {
            "hand": view["hand"]["limit"],
            "jokers": view["jokers"]["limit"],
            "consumables": view["consumables"]["limit"],
        },
        "reroll_cost": num(view["round"]["reroll_cost"]),
        "deck_size": view["cards"]["count"],
        "discard_size": len(game.discard_pile),
    }


def outcome(
    game: Game,
    action: list[Any],
    dollars: float,
    before: dict[str, Any],
    after: dict[str, Any],
    hidden: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """What ``action`` did: ``game`` and ``after`` are the run after it, ``dollars`` and
    ``before`` before it, and ``hidden`` the face-down hand cards before it, face up."""
    out: dict[str, Any] = {}
    play = game.last_play if action[0] == "PlayHand" else None
    if play is not None:
        out["play"] = {
            "hand": play.hand, "level": num(play.level), "played": list(play.played),
            "scoring": list(play.scoring), "events": [_event(e) for e in play.events],
            # The played cards that were face down, as they turn over into the play area.
            "revealed": [hidden[i] for i in play.played if hidden and i in hidden],
        }  # fmt: skip
    discard = game.last_discard
    if discard is not None:
        out["discard"] = _discard(discard)
    if action[0] == "CashOut":
        out["cash_out"] = num(game._g.dollars - dollars)
    old = before["hands"]
    ups = [
        {"hand": name, "level": h["level"], "chips": num(h["chips"]), "mult": num(h["mult"])}
        for name, h in after["hands"].items()
        if name in old and h["level"] != old[name]["level"]
    ]
    if ups:
        out["level_ups"] = ups
    return out or None


def replay(
    spec: RunSpec, tape: Sequence[Any], start: int = 0, limit: int = 200
) -> list[dict[str, Any]]:
    """Frames ``start`` to ``start + limit - 1`` of an episode, each with its action's
    outcome; the last frame is the final state."""
    game = Game(_core.Game.new(spec.back, spec.stake, spec.seed, spec.challenge))
    game.record_scoring = True
    out: list[dict[str, Any]] = []
    view: dict[str, Any] | None = None
    # The cash-out screen of the round being evaluated: from the step that ended it, which can
    # come before ``start``.
    cash_out: dict[str, Any] | None = None
    for i in range(min(len(tape) + 1, start + limit)):
        action = tape[i] if i < len(tape) else None
        f: dict[str, Any] | None = None
        if i >= start:
            if view is None:
                view = json.loads(game._g.bot_view())
            f = frame(game, view)
            f["i"] = i
            f["round_eval"] = cash_out if f["phase"] == "round_eval" else None
            f["action"] = action
            f["description"] = describe(action, f) if action is not None else None
            f["outcome"] = None
            out.append(f)
        if action is None:
            break
        dollars = game._g.dollars
        hidden = (
            {c.sort_id: _face_up(c) for c in game.hand if c.face_down}
            if f is not None and action[0] == "PlayHand"
            else None
        )
        game._g.step(json.dumps(action))
        ended = game.last_cash_out
        if ended is not None:
            cash_out = _cash_out(ended)
        elif game.phase.value != "round_eval":
            cash_out = None
        if f is not None and view is not None:
            after = json.loads(game._g.bot_view())
            f["outcome"] = outcome(game, action, dollars, view, after, hidden)
            view = after
    return out
