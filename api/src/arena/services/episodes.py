"""The agent protocol's logic: start episodes, step them in batches, resume, forfeit.

Each process (one Lambda environment, or a local uvicorn) keeps live episodes in an LRU cache.
The database is the source of truth. Every step commits only if the stored ``t`` still matches,
so two processes stepping the same episode can't both succeed. A cache entry that disagrees with
a request is rebuilt from the database, which replays exactly. Responses go out only after the
commit, so an agent never sees a state the database doesn't have.

A deploy can change the jackdaw release under a running episode, and another release may replay
its steps differently: an index names an action only in its release's table. Each step records
its release and the digest of what the agent saw after it, and a release that rebuilds another
release's step continues the episode only if it rebuilds to the same digest, so the agent's next
index names the action it chose. An episode it can't continue (that, or one from another season)
is void: it ends without a result, and goes back to the agent's budget.
"""

from __future__ import annotations

import base64
import logging
import threading
import uuid
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from jackdaw.env.action_space import ACTION_VERSION
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError

from arena.clock import Clock
from arena.db import repo
from arena.db.engine import is_serialization_failure, retrying
from arena.engine.live import (
    NEVER_CATCH,
    CorruptTrace,
    EnvFactory,
    LiveEpisode,
    Outcome,
    RunSpec,
    Step,
    StepResult,
    gym_env,
    step_json,
)
from arena.engine.spec import ENGINE_VERSION, SEASON, reward_weights, season_of
from arena.services.seeds import SeedSource
from arena.services.unlocks import open_due, requirement

log = logging.getLogger("arena.episodes")


class ProtocolError(Exception):
    """A request the protocol refuses as a whole."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass(frozen=True)
class StepItem:
    id: uuid.UUID
    t: int
    action: Step


@dataclass(frozen=True)
class Limits:
    max_running: int = 64
    max_batch: int = 256
    max_new: int = 64


def final_of(row: repo.EpisodeRow) -> dict[str, Any]:
    """An ended episode's outcome, as the protocol reports it. The seeds are revealed here."""
    return {
        "end_reason": row.end_reason, "won": row.won, "ante_reached": row.ante_reached,
        "rounds_beaten": row.rounds_beaten, "length": row.t, "seed": row.seed,
        "rng_seed": row.rng_seed, "final_state_hash": row.final_state_hash,
        "verified": row.verified, "refused": row.refused, "not_ported": row.not_ported,
    }  # fmt: skip


def _final(outcome: Outcome, live: LiveEpisode) -> dict[str, Any]:
    return {
        "end_reason": outcome.end_reason, "won": outcome.won,
        "ante_reached": outcome.ante_reached, "rounds_beaten": outcome.rounds_beaten,
        "length": outcome.length, "seed": live.spec.seed, "rng_seed": live.spec.rng_seed,
        "final_state_hash": outcome.final_state_hash, "verified": outcome.verified,
        "refused": outcome.refused, "not_ported": outcome.not_ported,
    }  # fmt: skip


def _ok(eid: uuid.UUID, r: StepResult, live: LiveEpisode, view: bool = False) -> dict[str, Any]:
    """A step's response. ``r`` is the episode's last step, so the view is of the state after
    it, which the env still holds."""
    out: dict[str, Any] = {
        "id": eid, "ok": True, "t": r.t, "obs": base64.b64encode(r.obs).decode("ascii"),
        "n_actions": r.n_actions, "reward": r.reward, "terminated": r.terminated,
        "truncated": r.truncated, "final": None, "view": live.view() if view else None,
    }  # fmt: skip
    if r.outcome is not None:
        out["final"] = _final(r.outcome, live)
    return out


def _err(eid: uuid.UUID, code: str, t: int | None = None, **extra: Any) -> dict[str, Any]:
    return {"id": eid, "ok": False, "error": code, "t": t, **extra}


class EpisodeService:
    def __init__(
        self,
        engine: Engine,
        clock: Clock,
        seeds: SeedSource,
        env_factory: EnvFactory = gym_env,
        cache_size: int = 512,
        limits: Limits | None = None,
        season: str = SEASON,
        release: str = ENGINE_VERSION,
    ) -> None:
        """``release``: the jackdaw release this service plays as (``ENGINE_VERSION``)."""
        self.engine, self.clock, self.seeds = engine, clock, seeds
        self.env_factory, self.cache_size, self.limits, self.season = (
            env_factory,
            cache_size,
            limits or Limits(),
            season,
        )
        self.release = release
        # episode id -> (owning agent id, live episode). Lookups check the owner: a cached
        # episode is still only the agent's that started it.
        self._cache: OrderedDict[uuid.UUID, tuple[uuid.UUID, LiveEpisode]] = OrderedDict()
        # One lock per process: mutations here are microseconds; correctness across processes
        # comes from the database's conditional updates.
        self._lock = threading.RLock()

    # --- cache ----------------------------------------------------------------------------------

    def _get(self, eid: uuid.UUID, agent_id: uuid.UUID) -> LiveEpisode | None:
        entry = self._cache.get(eid)
        if entry is None or entry[0] != agent_id:
            return None
        self._cache.move_to_end(eid)
        return entry[1]

    def _put(self, eid: uuid.UUID, agent_id: uuid.UUID, live: LiveEpisode) -> None:
        if self.cache_size <= 0:
            return
        self._cache[eid] = (agent_id, live)
        self._cache.move_to_end(eid)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    def evict(self, eid: uuid.UUID) -> None:
        self._cache.pop(eid, None)

    # --- rebuilding -----------------------------------------------------------------------------

    def _replay(self, row: repo.EpisodeRow) -> LiveEpisode | str:
        """The running episode ``row`` holds, rebuilt from its steps; or, when this release can't
        continue it as it was played, why not. Its own release replays it exactly; any other must
        rebuild the step it served to the digest it recorded."""
        if season_of(row.season) != self.season:
            return f"from season {row.season}, whose game jackdaw {self.release} doesn't play"
        if row.played_by == self.release:
            try:
                return LiveEpisode.rebuild(row.spec, row.steps, self.env_factory)
            except CorruptTrace as exc:  # a damaged row: never seen, and nothing a void would fix
                raise ProtocolError(
                    500, "corrupt_episode", f"episode {row.id} does not replay: {exc}"
                ) from exc
        try:
            live = LiveEpisode.rebuild(row.spec, row.steps, self.env_factory)
            if live.digest() == row.state_digest:
                return live
            return (
                f"jackdaw {self.release} rebuilds another step than the one {row.played_by} "
                "served (its observation or its action table)"
            )
        except NEVER_CATCH:
            raise
        except BaseException as exc:  # noqa: BLE001 - anything it can't rebuild (PyO3 panics too)
            return (
                f"jackdaw {self.release} can't rebuild the steps {row.played_by} took: "
                f"{type(exc).__name__}: {exc}"
            )

    def _resume(self, row: repo.EpisodeRow) -> tuple[LiveEpisode | None, repo.EpisodeRow]:
        """``row``'s running episode rebuilt, or ``(None, the row now)`` once it isn't running:
        void, when this release can't continue it, or ended by another process meanwhile."""
        for _ in range(3):
            live = self._replay(row)
            if not isinstance(live, str):
                return live, row
            self._void(row, live)
            with self.engine.connect() as conn:
                now = repo.get_episode(conn, row.id)
            assert now is not None
            if now.status != "running":
                return None, now
            row = now  # another process stepped it first: decide again on its new step
        raise ProtocolError(409, "conflict", "the episode kept moving; try again")

    def _void(self, row: repo.EpisodeRow, why: str) -> bool:
        """Void ``row``'s running episode (``repo.void_episode``). False if it moved on first."""
        self.evict(row.id)

        def void() -> bool:
            # It writes the agent's quota row too, which its creates and its other voids also
            # write: after a deploy, a burst of voids can lose races on DSQL.
            with self.engine.begin() as conn:
                return repo.void_episode(conn, row, why, self.clock())

        voided = retrying(void)
        if voided:
            log.warning("voided episode %s at t=%d: %s", row.id, row.t, why)
        return voided

    # --- create ---------------------------------------------------------------------------------

    def create(
        self,
        agent: repo.Agent,
        track_key: str,
        keys: Sequence[uuid.UUID],
        reward_kind: str = "sparse",
        weights: dict[str, float] | None = None,
        view: bool = False,
    ) -> list[dict[str, Any]]:
        """Start one episode per idempotency key. Keys already used return their episode.
        ``view``: each running episode's player view too."""
        if not 1 <= len(keys) <= self.limits.max_new:
            raise ProtocolError(422, "bad_request", f"send 1 to {self.limits.max_new} keys")
        if len(set(keys)) != len(keys):
            raise ProtocolError(422, "bad_request", "keys must be distinct")
        try:
            weight_values = reward_weights(reward_kind, weights)
        except ValueError as exc:
            raise ProtocolError(422, "bad_reward", str(exc)) from None

        with self._lock:
            rows, started = self._create_rows(agent, track_key, keys, reward_kind, weight_values)
            out = []
            for key in keys:
                row = rows[key]
                live = None
                if row.status == "running":
                    live = self._get(row.id, agent.id) or started.get(row.id)
                    if live is None:
                        live, row = self._resume(row)
                    if live is not None:
                        self._put(row.id, agent.id, live)
                if live is None:
                    out.append({"id": row.id, "key": key, "status": row.status, "t": row.t,
                                "obs": None, "n_actions": 0, "final": final_of(row)})  # fmt: skip
                    continue
                out.append({
                    "id": row.id, "key": key, "status": "running", "t": live.t,
                    "obs": base64.b64encode(live.obs).decode("ascii"),
                    "n_actions": live.n_actions, "final": None,
                    "view": live.view() if view else None,
                })  # fmt: skip
            return out

    def _create_rows(
        self,
        agent: repo.Agent,
        track_key: str,
        keys: Sequence[uuid.UUID],
        reward_kind: str,
        weight_values: tuple[float, ...] | None,
    ) -> tuple[dict[uuid.UUID, repo.EpisodeRow], dict[uuid.UUID, LiveEpisode]]:
        """The episodes for ``keys`` by key, inserting the new ones, and the new ones started
        (by id): each new row records the digest of its first step."""
        for attempt in range(3):
            started: dict[uuid.UUID, LiveEpisode] = {}
            try:
                with self.engine.begin() as conn:
                    track = repo.get_track(conn, track_key)
                    if track is not None and track.locked:
                        raise ProtocolError(
                            403, "locked_track",
                            f"track {track_key!r} is locked. What opens it: "
                            f"{requirement(track.back, track.stake)}",
                        )  # fmt: skip
                    if track is None or not track.active:
                        raise ProtocolError(404, "unknown_track", f"no track {track_key!r}")
                    existing = {
                        r.client_key: r for r in repo.episodes_by_keys(conn, agent.id, keys)
                    }
                    new = [k for k in keys if k not in existing]
                    if new:
                        running = repo.count_running(conn, agent.id)
                        if running + len(new) > self.limits.max_running:
                            raise ProtocolError(
                                429, "too_many_running",
                                f"{running} episodes running; "
                                f"the limit is {self.limits.max_running}",
                            )  # fmt: skip
                        used = repo.reserve_quota(
                            conn, agent.id, track.key, self.season, len(new),
                            track.episodes_per_agent,
                        )  # fmt: skip
                        if used is None:
                            raise ProtocolError(
                                403, "budget_exhausted",
                                f"this agent has used its {track.episodes_per_agent} episodes "
                                f"on {track.key} this season",
                            )  # fmt: skip
                        now = self.clock()
                        fresh = []
                        for k in new:
                            seed, rng_seed = self.seeds()
                            spec = RunSpec(
                                back=track.back, stake=track.stake, seed=seed, rng_seed=rng_seed,
                                max_steps=track.max_steps, end_on_win=track.end_on_win,
                                max_free_moves=track.max_free_moves, reward_kind=reward_kind,
                                reward_weights=weight_values,
                            )  # fmt: skip
                            eid = uuid.uuid4()
                            started[eid] = LiveEpisode.start(spec, self.env_factory)
                            fresh.append({
                                "id": eid, "agent_id": agent.id, "track": track.key,
                                "client_key": k, "season": self.season,
                                "engine_version": self.release,
                                "state_digest": started[eid].digest(),
                                "action_version": ACTION_VERSION, "seed": seed,
                                "rng_seed": rng_seed, "back": track.back, "stake": track.stake,
                                "max_steps": track.max_steps, "end_on_win": track.end_on_win,
                                "max_free_moves": track.max_free_moves, "reward_kind": reward_kind,
                                "reward_weights": list(weight_values) if weight_values else None,
                                "trace": b"", "now": now,
                            })  # fmt: skip
                        repo.insert_episodes(conn, fresh)
                        existing.update(
                            {r.client_key: r for r in repo.episodes_by_keys(conn, agent.id, new)}
                        )
                    return existing, started
            except IntegrityError:
                # A concurrent request used the same key (or, astronomically rarely, the same
                # seed). Try again: the keys now exist and come back as they are.
                if attempt == 2:
                    raise
            except DBAPIError as exc:
                if attempt == 2 or not is_serialization_failure(exc):
                    raise
        raise AssertionError("unreachable")

    # --- step -----------------------------------------------------------------------------------

    def step(
        self, agent: repo.Agent, items: Sequence[StepItem], view: bool = False
    ) -> list[dict[str, Any]]:
        """Take one step in each episode. ``view``: each one's player view after it too."""
        if not 1 <= len(items) <= self.limits.max_batch:
            raise ProtocolError(422, "bad_request", f"send 1 to {self.limits.max_batch} steps")
        if len({it.id for it in items}) != len(items):
            raise ProtocolError(422, "bad_request", "each episode may appear once per batch")
        results = self._step_batch(agent, items, view)
        on_boards = agent.kind == "user" and not agent.hidden and not agent.unlisted
        if on_boards and any((r.get("final") or {}).get("won") for r in results):
            self.unlock()
        return results

    def _step_batch(
        self, agent: repo.Agent, items: Sequence[StepItem], view: bool
    ) -> list[dict[str, Any]]:
        with self._lock:
            for attempt in range(2):
                try:
                    return self._step(agent, items, view)
                except DBAPIError as exc:
                    # The whole batch lost a race (DSQL optimistic concurrency): nothing was
                    # committed. Drop what this process applied and replay from the database.
                    for it in items:
                        self.evict(it.id)
                    if attempt == 1 or not is_serialization_failure(exc):
                        raise
        raise AssertionError("unreachable")

    def unlock(self) -> list[str]:
        """Open the tracks the wins have earned (``arena.services.unlocks``). After a step it's
        best effort: the step is already committed, and the janitor tries again."""
        try:
            return open_due(self.engine, self.clock())
        except NEVER_CATCH:
            raise
        except Exception as exc:  # noqa: BLE001 - a lost race on DSQL, say
            log.warning("unlocking tracks: %s: %s", type(exc).__name__, exc)
            return []

    def _step(
        self, agent: repo.Agent, items: Sequence[StepItem], view: bool
    ) -> list[dict[str, Any]]:
        def fresh_enough(it: StepItem, live: LiveEpisode | None) -> bool:
            if live is None:
                return False
            if it.t == live.t:
                return live.outcome is None
            return it.t == live.t - 1 and live.last is not None and live.last[0] == it.action

        lives: dict[uuid.UUID, LiveEpisode] = {}
        stale = []
        for it in items:
            cached = self._get(it.id, agent.id)
            if fresh_enough(it, cached):
                assert cached is not None
                lives[it.id] = cached
            else:
                stale.append(it.id)
        rows: dict[uuid.UUID, repo.EpisodeRow] = {}
        if stale:
            with self.engine.connect() as conn:
                rows = {r.id: r for r in repo.episodes_by_ids(conn, stale, agent.id)}
            for eid in stale:
                self.evict(eid)
                row = rows.get(eid)
                if row is not None and row.status == "running":
                    try:
                        live, rows[eid] = self._resume(row)
                    except ProtocolError as exc:
                        if exc.code != "conflict":
                            raise
                        continue  # it kept moving: reported as a conflict below
                    if live is not None:
                        lives[eid] = live
                        self._put(eid, agent.id, live)

        results: dict[uuid.UUID, dict[str, Any]] = {}
        pending: list[tuple[StepItem, LiveEpisode, StepResult, int]] = []
        for it in items:
            live = lives.get(it.id)
            row = rows.get(it.id)
            if live is None:
                if row is None:
                    results[it.id] = _err(it.id, "not_found")
                elif row.status == "running":
                    results[it.id] = _err(it.id, "conflict", None)
                else:
                    results[it.id] = self._ended(it, row, view)
                continue
            if it.t == live.t - 1 and live.last is not None and live.last[0] == it.action:
                results[it.id] = _ok(it.id, live.last[1], live, view)  # a retry: the same response
            elif live.outcome is not None:
                results[it.id] = _err(it.id, "ended", live.t)
            elif it.t != live.t:
                results[it.id] = _err(it.id, "conflict", live.t)
            elif not live.legal(it.action):
                results[it.id] = _err(it.id, "illegal_action", live.t, n_actions=live.n_actions)
            else:
                t_before = live.t
                pending.append((it, live, live.apply(it.action), t_before))

        if pending:
            now = self.clock()
            steps = [
                (it.id, t0, repo.pack_step(it.action), live.digest())
                for it, live, r, t0 in pending
                if r.outcome is None
            ]
            with self.engine.begin() as conn:
                advanced = repo.commit_steps(conn, steps, self.release, now)
                for it, live, r, t0 in pending:
                    if r.outcome is not None and repo.end_episode(
                        conn, it.id, t0, repo.pack_step(it.action), r.outcome, live.tape,
                        live.engine_error, self.release, now,
                    ):  # fmt: skip
                        advanced.add(it.id)
            for it, live, r, _ in pending:
                if it.id in advanced:
                    results[it.id] = _ok(it.id, r, live, view)
                else:
                    # Another process moved this episode on first: forget our copy and report
                    # where the database has it.
                    self.evict(it.id)
                    with self.engine.connect() as conn:
                        current = repo.get_episode(conn, it.id)
                    results[it.id] = _err(it.id, "conflict", current.t if current else None)
        return [results[it.id] for it in items]

    def _ended(self, it: StepItem, row: repo.EpisodeRow, view: bool) -> dict[str, Any]:
        """A step for an episode that is over (ended, or void). If it retries the step that
        ended it, answer with that step's response again, rebuilt by replay: by the release
        that played it, or by another that ends it in the state recorded."""
        steps = row.steps
        if row.status == "ended" and steps and it.t == row.t - 1 and steps[-1] == it.action:
            own = row.played_by == self.release
            live: LiveEpisode | None = None
            try:
                live = LiveEpisode.rebuild(row.spec, steps, self.env_factory)
            except NEVER_CATCH:
                raise
            except BaseException:  # noqa: BLE001 - another release that can't replay it
                if own:
                    raise
            last = live.last if live is not None else None
            if (
                live is not None
                and last is not None
                and last[1].outcome is not None
                and (own or last[1].outcome.final_state_hash == row.final_state_hash)
            ):
                ok = _ok(it.id, last[1], live, view)
                ok["final"] = final_of(row)
                return ok
        return _err(it.id, "ended", row.t, final=final_of(row))

    # --- read, forfeit, janitor -----------------------------------------------------------------

    def get(self, agent: repo.Agent, eid: uuid.UUID, view: bool = False) -> dict[str, Any]:
        """A running episode's state (``view``: and its player view), or how it ended."""
        with self.engine.connect() as conn:
            rows = repo.episodes_by_ids(conn, [eid], agent.id)
        if not rows:
            raise ProtocolError(404, "not_found", "no such episode for this agent")
        row = rows[0]
        with self._lock:
            live = None
            if row.status == "running":
                live = self._get(eid, agent.id)
                if live is None or live.t != row.t:
                    live, row = self._resume(row)
                    if live is not None:
                        self._put(eid, agent.id, live)
            if live is None:
                return {"id": row.id, "key": row.client_key, "status": row.status, "t": row.t,
                        "obs": None, "n_actions": 0, "last": None,
                        "final": final_of(row)}  # fmt: skip
            last = None
            if live.last is not None:
                a, r = live.last
                last = {"t": r.t, "action": step_json(a), "reward": r.reward,
                        "terminated": r.terminated, "truncated": r.truncated}  # fmt: skip
            return {
                "id": row.id, "key": row.client_key, "status": "running", "t": live.t,
                "obs": base64.b64encode(live.obs).decode("ascii"), "n_actions": live.n_actions,
                "last": last, "final": None, "view": live.view() if view else None,
            }  # fmt: skip

    def live(self, agent: repo.Agent, eid: uuid.UUID) -> LiveEpisode:
        """The agent's running episode as this process holds it, rebuilt if needed. For
        in-process players (the house baselines): read it, don't step it directly."""
        with self._lock:
            live = self._get(eid, agent.id)
            if live is not None:
                return live
            with self.engine.connect() as conn:
                rows = repo.episodes_by_ids(conn, [eid], agent.id)
            if rows and rows[0].status == "running":
                live, _ = self._resume(rows[0])
                if live is not None:
                    self._put(eid, agent.id, live)
                    return live
            raise ProtocolError(404, "not_found", "no running episode for this agent")

    def running(self, agent: repo.Agent) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = repo.running_of(conn, agent.id)
        return [{"id": r.id, "key": r.client_key, "t": r.t, "track": r.track} for r in rows]

    def forfeit(self, agent: repo.Agent, eid: uuid.UUID) -> dict[str, Any]:
        with self._lock:
            for _ in range(3):
                with self.engine.connect() as conn:
                    rows = repo.episodes_by_ids(conn, [eid], agent.id)
                if not rows:
                    raise ProtocolError(404, "not_found", "no such episode for this agent")
                row = rows[0]
                if row.status != "running":
                    return final_of(row)  # already over: forfeiting is idempotent
                if self._end(row, "forfeit") is not None:
                    with self.engine.connect() as conn:
                        ended = repo.get_episode(conn, eid)
                    assert ended is not None
                    return final_of(ended)
            raise ProtocolError(409, "conflict", "the episode kept moving; try again")

    def _end(self, row: repo.EpisodeRow, reason: str) -> str | None:
        """End a running episode at the step ``row`` holds, without taking one (forfeit, idle),
        or void it when this release can't continue it. The status this left it in; None if it
        had moved on, which leaves it alone (a step means its agent came back)."""
        self.evict(row.id)
        live = self._replay(row)
        if isinstance(live, str):
            return "void" if self._void(row, live) else None
        outcome = live.end(reason)

        def end() -> bool:
            with self.engine.begin() as conn:
                return repo.end_episode(
                    conn, row.id, row.t, None, outcome, live.tape, None, self.release, self.clock()
                )

        return "ended" if retrying(end) else None

    def janitor(self, idle_s: int, limit: int = 200) -> dict[str, int]:
        """End the episodes idle for over ``idle_s`` seconds: forfeit each, or void the ones this
        release can't continue. Returns how many it ``ended`` and ``voided``. One that fails is
        logged and left running, unless the database failed, which fails the task. First, it
        opens the tracks the wins have earned that a step didn't (``unlocked``)."""
        from datetime import timedelta

        before = self.clock() - timedelta(seconds=idle_s)
        with self.engine.connect() as conn:
            rows = repo.idle_running(conn, before, limit)
        done = {"ended": 0, "voided": 0, "unlocked": len(open_due(self.engine, self.clock()))}
        with self._lock:
            for row in rows:
                try:
                    status = self._end(row, "idle")
                except (DBAPIError, *NEVER_CATCH):
                    raise
                except BaseException as exc:  # noqa: BLE001 - one mustn't stop the rest
                    log.error("janitor: episode %s: %s: %s", row.id, type(exc).__name__, exc)
                    continue
                if status == "ended":
                    done["ended"] += 1
                elif status == "void":
                    done["voided"] += 1
        return done
