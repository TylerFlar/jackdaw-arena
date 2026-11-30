"""``evaluate()``: play an exact number of Arena episodes, in batches, and summarise them.

The chooser has the signature of ``examples/balatro_sb3.py``'s choosers in the jackdaw repo,
``choose(envs, batch_obs, masks) -> actions``, so the same function evaluates locally and
here. ``model_chooser(MaskablePPO.load(...))`` works unchanged. ``envs`` holds one handle
per episode (its ``id`` and ``t``, and with ``view=True`` its player ``view`` and
``view_game()``); there is no local run to read. An action is an index into the episode's
table, or a factored action (``jackdaw_arena.client.wire_action``).
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from jackdaw_arena.client import ArenaClient, is_void, wire_action
from jackdaw_arena.spec import Spec
from jackdaw_arena.view import ViewGame


@dataclass
class Handle:
    id: str
    t: int
    n_actions: int
    obs: dict[str, np.ndarray]
    reward: float = 0.0
    view: dict[str, Any] | None = None
    spec: Spec | None = field(default=None, repr=False)
    _view_game: ViewGame | None = field(default=None, repr=False)

    def view_game(self, fill: Mapping[int, Mapping[str, Any]] | None = None) -> Any:
        """The episode as its ``view`` shows it, as a jackdaw ``Game`` to plan on, kept across
        the episode with the actions chosen for it (as ``ArenaEnv.view_game()``, ``fill``
        too). Needs ``evaluate(..., view=True)`` and jackdaw, best the Arena's release; choose
        factored actions."""
        if self.view is None:
            raise RuntimeError("view_game() needs the episode's view: evaluate(..., view=True)")
        if self._view_game is None:
            self._view_game = ViewGame(self.spec)
        return self._view_game.game(self.view, fill)


@dataclass(frozen=True)
class EpisodeResult:
    id: str
    seed: str
    ante_reached: int
    blinds_beaten: int
    won: bool
    reward: float
    length: int
    truncated: bool
    refused: bool
    verified: bool
    end_reason: str


@dataclass
class Evaluation:
    results: list[EpisodeResult] = field(default_factory=list)
    voided: list[str] = field(default_factory=list)
    """The episodes that ended void (``is_void``), each replaced by another."""

    def summary(self) -> dict[str, float]:
        """The fields ``examples/balatro_sb3.summarize`` reports, plus the SEM. A refused
        episode (an env bug) scores zero, as there."""
        r = self.results
        if not r:
            return {"episodes": 0.0}
        blinds = np.array([0 if e.refused else e.blinds_beaten for e in r], dtype=float)
        return {
            "episodes": float(len(r)),
            "ante_reached": float(np.mean([0 if e.refused else e.ante_reached for e in r])),
            "blinds_beaten": float(blinds.mean()),
            "blinds_beaten_sem": float(blinds.std(ddof=1) / np.sqrt(len(r))) if len(r) > 1 else 0.0,
            "win_rate": float(np.mean([e.won and not e.refused for e in r])),
            "reward": float(np.mean([e.reward for e in r])),
            "length": float(np.mean([e.length for e in r])),
            "truncated": float(np.mean([e.truncated for e in r])),
            "refused": float(sum(e.refused for e in r)),
            "max_ante": float(max(0 if e.refused else e.ante_reached for e in r)),
            "verified": float(all(e.verified for e in r)),
        }


Chooser = Callable[[list[Handle], dict[str, np.ndarray], np.ndarray], Sequence[Any]]


def random_chooser(seed: int = 0) -> Chooser:
    rng = np.random.default_rng(seed)

    def choose(envs: list[Handle], obs: dict[str, np.ndarray], masks: np.ndarray) -> list[int]:
        return [int(rng.choice(np.flatnonzero(m))) for m in masks]

    return choose


def evaluate(
    choose: Chooser,
    episodes: int,
    *,
    track: str = "red-1",
    reward: str = "sparse",
    batch: int = 32,
    client: ArenaClient | None = None,
    progress: bool = True,
    view: bool = False,
) -> Evaluation:
    """Play ``episodes`` episodes, ``batch`` at a time, and return their results.

    Episodes this agent left running (an interrupted run) are adopted first, so no budget is
    lost. Only as many new episodes are started as are needed, and every started episode is
    played to its end. One that ends void, which a deploy can cause, counts nowhere and gives
    its episode back to the budget: it's listed in ``voided`` and another takes its place.
    ``view``: each handle carries its episode's player view.
    """
    client = client or ArenaClient()
    spec = client.spec()
    out = Evaluation()
    active: dict[str, Handle] = {}

    for r in [r for r in client.running() if r["track"] == track][:episodes]:
        state = client.get(r["id"], view=view)
        if state["status"] == "running":
            active[r["id"]] = Handle(
                r["id"], state["t"], state["n_actions"], spec.decode(state["obs"]),
                view=state.get("view"), spec=spec,
            )  # fmt: skip
        elif is_void(state.get("final")):
            out.voided.append(r["id"])  # its place goes to a new episode, as any not adopted
    to_start = episodes - len(active)

    def record(eid: str, h: Handle, step: dict[str, Any] | None, final: dict[str, Any]) -> None:
        nonlocal to_start
        if is_void(final):
            out.voided.append(eid)
            to_start += 1
            if progress:
                print(f"\repisode {eid} ended void (the Arena's release changed): playing "
                      "another", file=sys.stderr)  # fmt: skip
            return
        out.results.append(
            EpisodeResult(
                id=eid,
                seed=final["seed"],
                ante_reached=int(final["ante_reached"] or 0),
                blinds_beaten=int(final["rounds_beaten"] or 0),
                won=bool(final["won"]),
                reward=h.reward,
                length=int(final["length"]),
                truncated=(
                    bool(step["truncated"]) if step else final["end_reason"] not in ("won", "lost")
                ),
                refused=final.get("refused") is not None,
                verified=bool(final["verified"]),
                end_reason=final["end_reason"],
            )  # fmt: skip
        )
        if progress:
            print(f"\r{len(out.results)}/{episodes} episodes", end="", file=sys.stderr, flush=True)

    while active or to_start > 0:
        if len(active) < batch and to_start > 0:
            n = min(batch - len(active), to_start, 64)
            keys = [str(uuid.uuid4()) for _ in range(n)]
            for ep in client.create(n, track, reward, keys=keys, view=view):
                if ep["status"] == "running":
                    active[ep["id"]] = Handle(
                        ep["id"], ep["t"], ep["n_actions"], spec.decode(ep["obs"]),
                        view=ep.get("view"), spec=spec,
                    )  # fmt: skip
                elif ep.get("final"):
                    record(ep["id"], Handle(ep["id"], ep["t"], 0, {}), None, ep["final"])
            to_start -= n
        if not active:
            continue
        ids = list(active)
        handles = [active[i] for i in ids]
        obs = {k: np.stack([h.obs[k] for h in handles]) for k in handles[0].obs}
        masks = np.stack([spec.mask(h.n_actions) for h in handles])
        chosen = choose(handles, obs, masks)
        if isinstance(chosen, np.ndarray):
            chosen = chosen.reshape(-1).tolist()
        actions = [wire_action(a) for a in chosen]
        for h in handles:
            if h._view_game is not None:
                h._view_game.before_step(h.view)
        steps = [(i, active[i].t, a) for i, a in zip(ids, actions, strict=True)]
        for i, a, r in zip(ids, actions, client.step(steps, view=view), strict=True):
            h = active[i]
            if r["ok"]:
                if h._view_game is not None:
                    h._view_game.stepped(a)
                h.reward += float(r["reward"])
                if r["final"] is not None:
                    record(i, h, r, r["final"])
                    del active[i]
                else:
                    h.t, h.n_actions, h.obs = r["t"], r["n_actions"], spec.decode(r["obs"])
                    h.view = r.get("view")
            elif r["error"] == "ended":
                record(i, h, None, r.get("final") or client.get(i)["final"])
                del active[i]
            elif r["error"] == "conflict":
                state = client.get(i, view=view)  # another process moved it on: resync
                if state["status"] == "running":
                    h.t, h.n_actions = state["t"], state["n_actions"]
                    h.obs, h.view = spec.decode(state["obs"]), state.get("view")
                    if h._view_game is not None:
                        h._view_game.reset()  # moved on by steps it never saw
                else:
                    record(i, h, None, state["final"])
                    del active[i]
            else:
                raise RuntimeError(f"step refused for {i}: {r}")
    if progress:
        print(file=sys.stderr)
    return out
