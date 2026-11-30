"""The client against a scripted server (respx): decoding, spaces, retries, env and evaluate."""

from __future__ import annotations

import base64
import json
import uuid

import httpx
import numpy as np
import pytest
import respx

from jackdaw_arena import (
    ArenaClient,
    ArenaEnv,
    evaluate,
    find_token,
    random_chooser,
    wire_action,
)
from jackdaw_arena.client import ArenaError

URL = "http://arena.test"
FIELDS = [
    {"name": "global", "shape": [235], "offset": 0},
    {"name": "hand_card", "shape": [8, 15], "offset": 235},
    {"name": "joker", "shape": [5, 15], "offset": 355},
    {"name": "consumable", "shape": [2, 7], "offset": 430},
    {"name": "shop_item", "shape": [10, 9], "offset": 444},
    {"name": "pack_card", "shape": [5, 15], "offset": 534},
    {"name": "entity_counts", "shape": [5], "offset": 609},
]
SPEC = {
    "engine_version": "0.2.0", "action_version": 2, "max_actions": 500,
    "obs": {"length": 614, "dtype": "<f4", "fields": FIELDS},
    "action_types": [], "rewards": {"kinds": ["sparse"], "shaped_weights": []},
    "tracks": [{"key": "red-1", "name": "Red", "episodes_per_agent": 500}], "limits": {},
}  # fmt: skip


def obs_b64(value: float) -> str:
    return base64.b64encode(np.full(614, value, dtype="<f4").tobytes()).decode()


class Server:
    """A tiny scripted Arena: every episode lasts ``length`` steps."""

    def __init__(self, mock: respx.MockRouter, length: int = 3) -> None:
        self.length, self.episodes, self.created, self.forfeited = length, {}, [], []
        self.running_ids: list[str] = []
        self.actions: list[object] = []
        self.void_next = 0  # how many of the next episodes a deploy voids at their second step
        self.void: set[str] = set()
        self.void_as = "ended"  # how a step on one says so: "ended", or "conflict"
        self.void_created = 0  # how many of the next creates come back void already
        self.voided: set[str] = set()  # the episodes void now
        mock.get(f"{URL}/api/v1/spec").respond(json=SPEC)
        mock.post(f"{URL}/api/v1/episodes").mock(side_effect=self.create)
        mock.post(f"{URL}/api/v1/step").mock(side_effect=self.step)
        mock.get(f"{URL}/api/v1/episodes").mock(
            side_effect=lambda r: httpx.Response(
                200, json=[{"id": i, "key": i, "t": self.episodes[i], "track": "red-1"}
                           for i in self.running_ids]))  # fmt: skip
        mock.get(url__regex=rf"{URL}/api/v1/episodes/[^/]+$").mock(side_effect=self.get)
        mock.post(url__regex=rf"{URL}/api/v1/episodes/[^/]+/forfeit").mock(side_effect=self.forfeit)

    def create(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer jdk_test"
        body = json.loads(request.content)
        out = []
        for k in body["keys"]:
            self.episodes[k] = 0
            self.created.append(k)
            if self.void_created:
                self.void_created -= 1
                self.voided.add(k)
                out.append({"id": k, "key": k, "status": "void", "t": 0, "obs": None,
                            "n_actions": 0, "final": self.void_final(k)})  # fmt: skip
                continue
            if self.void_next:
                self.void_next -= 1
                self.void.add(k)
            out.append({"id": k, "key": k, "status": "running", "t": 0, "obs": obs_b64(0),
                        "n_actions": 4, "final": None,
                        "view": {"t": 0} if body.get("view") else None})  # fmt: skip
        return httpx.Response(201, json={"episodes": out})

    def final(self, eid: str) -> dict:
        return {"end_reason": "lost", "won": False, "ante_reached": 1, "rounds_beaten": 2,
                "length": self.length, "seed": f"SEED-{eid[:4]}", "rng_seed": "7",
                "final_state_hash": "h", "verified": True}  # fmt: skip

    def void_final(self, eid: str) -> dict:
        return {**self.final(eid), "end_reason": "release", "won": None, "ante_reached": None,
                "rounds_beaten": None, "length": self.episodes[eid], "final_state_hash": None,
                "verified": None}  # fmt: skip

    def step(self, request: httpx.Request) -> httpx.Response:
        results = []
        body = json.loads(request.content)
        for s in body["steps"]:
            t = self.episodes[s["id"]]
            a = s["action"]
            assert s["t"] == t and (isinstance(a, dict) or 0 <= a < 4)
            if s["id"] in self.void and t == 1:
                self.voided.add(s["id"])
                if self.void_as == "conflict":  # a process that held it found it gone
                    results.append({"id": s["id"], "ok": False, "error": "conflict", "t": None})
                else:
                    results.append({"id": s["id"], "ok": False, "error": "ended", "t": 1,
                                    "final": self.void_final(s["id"])})  # fmt: skip
                continue
            self.actions.append(a)
            t += 1
            self.episodes[s["id"]] = t
            done = t == self.length
            results.append({"id": s["id"], "ok": True, "t": t, "obs": obs_b64(t),
                            "n_actions": 0 if done else 4, "reward": 1.0 if done else 0.0,
                            "terminated": done, "truncated": False,
                            "final": self.final(s["id"]) if done else None,
                            "view": {"t": t} if body.get("view") else None})  # fmt: skip
        return httpx.Response(200, json={"results": results})

    def get(self, request: httpx.Request) -> httpx.Response:
        eid = request.url.path.rsplit("/", 1)[1]
        t = self.episodes[eid]
        if eid in self.voided:
            return httpx.Response(200, json={"id": eid, "key": eid, "status": "void", "t": t,
                                             "obs": None, "n_actions": 0, "last": None,
                                             "final": self.void_final(eid)})  # fmt: skip
        view = {"t": t} if request.url.params.get("view") == "true" else None
        return httpx.Response(200, json={"id": eid, "key": eid, "status": "running", "t": t,
                                         "obs": obs_b64(t), "n_actions": 4, "final": None,
                                         "view": view})  # fmt: skip

    def forfeit(self, request: httpx.Request) -> httpx.Response:
        eid = request.url.path.split("/")[-2]
        self.forfeited.append(eid)
        return httpx.Response(200, json={**self.final(eid), "end_reason": "forfeit"})


@pytest.fixture
def server():
    with respx.mock(assert_all_called=False) as mock:
        yield Server(mock)


@pytest.fixture
def client() -> ArenaClient:
    return ArenaClient("jdk_test", URL, retries=3)


def test_spec_spaces_match_the_gymnasium_env(client, server):
    spec = client.spec()
    space = spec.observation_space()
    # gymnasium sorts a Dict space's keys, as for BalatroGymnasiumEnv's own space.
    assert sorted(space.spaces) == sorted(f["name"] for f in FIELDS)
    assert space["hand_card"].shape == (8, 15) and space["global"].dtype == np.float32
    assert list(space["entity_counts"].high) == [8, 5, 2, 10, 5]
    obs = spec.decode(obs_b64(1.5))
    assert obs["joker"].shape == (5, 15) and (obs["global"] == 1.5).all()
    obs["global"][0] = 0  # writable
    assert spec.mask(3).tolist()[:4] == [True, True, True, False] and spec.mask(3).sum() == 3
    with pytest.raises(ValueError):
        spec.decode(base64.b64encode(b"\0" * 8).decode())


def test_env_plays_an_episode_like_balatro_gymnasium_env(client, server):
    env = ArenaEnv(client)
    obs, info = env.reset()
    assert env.observation_space.contains(obs) and info["action_mask"].sum() == 4
    done, steps = False, 0
    while not done:
        obs, reward, term, trunc, info = env.step(int(np.flatnonzero(env.action_masks())[0]))
        steps, done = steps + 1, term or trunc
    assert steps == 3 and reward == 1.0 and info["balatro/rounds_beaten"] == 2
    assert info["arena/seed"].startswith("SEED-") and env.action_masks().sum() == 0
    with pytest.raises(RuntimeError):
        env.step(0)
    env.close()
    assert server.forfeited == []  # nothing running to forfeit


def test_reset_and_close_mid_episode_forfeit(client, server):
    env = ArenaEnv(client)
    env.reset()
    first = env.episode_id
    with pytest.warns(UserWarning, match="forfeits"):
        env.reset()
    with pytest.warns(UserWarning) as caught:
        env.reset(seed=3)
    assert {"ignored", "forfeits"} <= {w for c in caught for w in str(c.message).split()}
    env.close()
    assert server.forfeited[0] == first and len(server.forfeited) == 3


def test_evaluate_plays_exactly_the_budget(client, server):
    result = evaluate(random_chooser(0), 7, batch=3, client=client, progress=False)
    assert len(result.results) == 7 and len(server.created) == 7
    s = result.summary()
    assert s["episodes"] == 7 and s["blinds_beaten"] == 2 and s["length"] == 3 and s["verified"]


def test_evaluate_replaces_a_void_episode(client, server):
    """A void episode counts nowhere and its episode is back in the budget: another replaces
    it, and the evaluation still has exactly the episodes asked for."""
    server.void_next = 2
    result = evaluate(random_chooser(0), 4, batch=3, client=client, progress=False)
    assert len(result.results) == 4 and len(server.created) == 6
    assert sorted(result.voided) == sorted(server.void)
    assert not {r.id for r in result.results} & server.void
    assert result.summary()["blinds_beaten"] == 2


def test_env_truncates_a_void_episode(client, server):
    server.void_next = 1
    env = ArenaEnv(client)
    obs, _ = env.reset()
    first = env.episode_id
    env.step(0)
    again, reward, term, trunc, info = env.step(0)
    assert (reward, term, trunc) == (0.0, False, True) and info["arena/void"]
    assert info["arena/final"]["end_reason"] == "release" and "balatro/won" not in info
    assert (again["global"] == 1).all() and env.action_masks().sum() == 0
    with pytest.raises(RuntimeError):
        env.step(0)
    env.reset()  # nothing to forfeit
    assert env.episode_id != first and server.forfeited == []


def test_env_truncates_a_void_reported_as_a_conflict(client, server):
    """A process that still held the episode finds it void, and answers conflict: the env asks
    the episode, and ends it as void all the same."""
    server.void_next, server.void_as = 1, "conflict"
    env = ArenaEnv(client)
    env.reset()
    env.step(0)
    _, reward, term, trunc, info = env.step(0)
    assert (reward, term, trunc) == (0.0, False, True) and info["arena/void"]
    assert info["arena/final"]["end_reason"] == "release"


def test_env_reset_starts_another_episode_when_one_comes_back_void(client, server):
    server.void_created = 1
    env = ArenaEnv(client)
    obs, info = env.reset()
    assert len(server.created) == 2 and env.episode_id == server.created[1]
    assert info["action_mask"].sum() == 4 and (obs["global"] == 0).all()


def test_evaluate_lists_a_void_it_finds_adopting(client, server):
    left = str(uuid.uuid4())
    server.episodes[left], server.running_ids = 1, [left]
    server.voided.add(left)
    result = evaluate(random_chooser(0), 2, client=client, progress=False)
    assert result.voided == [left] and len(result.results) == 2 and len(server.created) == 2


def test_evaluate_adopts_running_episodes(client, server):
    left = str(uuid.uuid4())
    server.episodes[left] = 1
    server.running_ids = [left]
    result = evaluate(random_chooser(0), 2, client=client, progress=False)
    assert {r.id for r in result.results} >= {left} and len(server.created) == 1


def test_retries_transient_failures():
    with respx.mock() as mock:
        route = mock.get(f"{URL}/api/v1/spec").mock(
            side_effect=[
                httpx.Response(503),
                httpx.ConnectError("down"),
                httpx.Response(200, json=SPEC),
            ]
        )
        c = ArenaClient("jdk_test", URL, retries=3)
        import jackdaw_arena.client as mod

        mod.time.sleep = lambda s: None  # don't actually wait
        assert c.spec().max_actions == 500 and route.call_count == 3


def test_errors_carry_the_server_code():
    with respx.mock() as mock:
        mock.get(f"{URL}/api/v1/me").respond(401, json={"error": "unauthorized", "message": "no"})
        with pytest.raises(ArenaError) as e:
            ArenaClient("jdk_test", URL).me()
        assert e.value.status == 401 and e.value.code == "unauthorized"


def test_token_lookup(monkeypatch, tmp_path):
    monkeypatch.setenv("ARENA_TOKEN", "jdk_env")
    assert find_token() == "jdk_env" and find_token("jdk_arg") == "jdk_arg"
    monkeypatch.delenv("ARENA_TOKEN")
    import jackdaw_arena.client as mod

    f = tmp_path / "token"
    f.write_text("jdk_file\n")
    monkeypatch.setattr(mod, "TOKEN_FILE", f)
    assert find_token() == "jdk_file"
    f.unlink()
    with pytest.raises(ArenaError):
        find_token()


# --- verify: with whichever jackdaw is installed ----------------------------------------------


def fake_jackdaw(monkeypatch, version: str, *, rules: str = "same") -> None:
    """A stand-in jackdaw: its final state hash is a digest of the actions, with "changed"
    rules mixed in, and a "refused" action an engine of that version won't play."""
    import hashlib
    import sys
    import types

    class Game:
        def __init__(self) -> None:
            self.played: list[str] = []

        @classmethod
        def new(cls, back: str, stake: int, seed: str) -> Game:
            return cls()

        def step(self, action: object) -> None:
            if action == ["Refused"]:
                raise RuntimeError("not legal here")
            self.played.append(json.dumps(action))

        def state_hash(self) -> str:
            extra = "" if rules == "same" else rules
            return hashlib.sha256(("|".join(self.played) + extra).encode()).hexdigest()

    core = types.ModuleType("jackdaw._core")
    core.__version__ = version
    public = types.ModuleType("jackdaw.core")
    public.Game = Game
    package = types.ModuleType("jackdaw")
    package._core, package.core = core, public
    for name, module in (("jackdaw", package), ("jackdaw._core", core), ("jackdaw.core", public)):
        monkeypatch.setitem(sys.modules, name, module)


def a_tape(actions: list[object], version: str = "0.2.0") -> dict:
    import hashlib

    digest = hashlib.sha256("|".join(json.dumps(a) for a in actions).encode()).hexdigest()
    return {"id": "e1", "engine_version": version, "back": "b_red", "stake": 1, "seed": "S",
            "tape": actions, "final_state_hash": digest}  # fmt: skip


def test_verify_accepts_any_version_that_reproduces_the_final_state(monkeypatch):
    from jackdaw_arena.cli import verify

    tape = a_tape([["SkipBlind"], ["PlayHand", [0, 1]]])
    fake_jackdaw(monkeypatch, "0.2.0")
    assert verify(tape).status == "verified"
    fake_jackdaw(monkeypatch, "0.2.1")  # a release that kept the rules
    v = verify(tape)
    assert v.status == "verified" and "with 0.2.1, recorded with 0.2.0" in v.message


def test_verify_tells_a_wrong_record_from_a_rules_change(monkeypatch):
    from jackdaw_arena.cli import verify

    tape = a_tape([["SkipBlind"]])
    tape["final_state_hash"] = "0" * 64  # the record doesn't match its own engine
    fake_jackdaw(monkeypatch, "0.2.0")
    assert verify(tape).status == "mismatch"
    fake_jackdaw(monkeypatch, "0.3.0", rules="changed")
    v = verify(a_tape([["SkipBlind"]]))
    assert v.status == "inconclusive" and "--tag v0.2.0" in v.message
    v = verify(a_tape([["Refused"]]))  # 0.3.0 won't even play it
    assert v.status == "inconclusive" and "won't play" in v.message


def test_verify_exit_codes(monkeypatch, tmp_path):
    from jackdaw_arena.cli import main

    fake_jackdaw(monkeypatch, "0.2.1")
    path = tmp_path / "tape.json"
    wrong = {**a_tape([["SkipBlind"]]), "final_state_hash": "x"}
    for tape, code in ((a_tape([["SkipBlind"]]), 0), (wrong, 2)):
        path.write_text(json.dumps(tape))
        with pytest.raises(SystemExit) as e:
            main(["--url", URL, "verify", str(path)])
        assert e.value.code == code


# --- factored actions and the player view ------------------------------------------------------


def test_wire_action_takes_indices_and_factored_actions():
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class FactoredAction:  # jackdaw's, as far as the wire goes
        action_type: int
        card_target: tuple[int, ...] | None = None
        entity_target: int | None = None

    play = {"action_type": 0, "entity_target": None, "card_target": [0, 2, 7]}
    assert wire_action(3) == 3 and wire_action(np.int64(3)) == 3
    assert wire_action(FactoredAction(0, card_target=(0, 2, 7))) == play
    assert wire_action((0, None, (0, 2, 7))) == play
    assert wire_action({"action_type": 0, "card_target": [0, 2, 7]}) == play
    assert wire_action((11, 1, None)) == {
        "action_type": 11, "entity_target": 1, "card_target": None,
    }  # fmt: skip


def test_env_steps_factored_actions_and_shows_the_view(client, server):
    env = ArenaEnv(client, view=True)
    env.reset()
    assert env.player_view() == {"t": 0}
    env.step_factored((0, None, (1, 3)))
    assert server.actions[-1] == {"action_type": 0, "entity_target": None, "card_target": [1, 3]}
    assert env.player_view() == {"t": 1}
    env.step(2)
    assert server.actions[-1] == 2 and env.player_view() == {"t": 2}
    env.close()


def test_env_fetches_the_view_when_not_kept(client, server):
    env = ArenaEnv(client)
    env.reset()
    env.step(0)
    assert env.player_view() == {"t": 1}  # asked for with GET ?view=true
    env.close()


def test_evaluate_passes_factored_actions_and_views(client, server):
    seen: list[object] = []

    def choose(envs, obs, masks):
        seen.extend(h.view for h in envs)
        return [{"action_type": 0, "card_target": [0]} for _ in envs]

    result = evaluate(choose, 2, batch=2, client=client, progress=False, view=True)
    assert len(result.results) == 2
    assert all(isinstance(a, dict) for a in server.actions)
    assert seen and all(v is not None for v in seen)


# --- view_game(): a jackdaw Game built from the view ---------------------------------------------


def fake_tracker(monkeypatch, fill: bool = True) -> list[tuple]:
    """A stand-in jackdaw.core.ViewTracker that records what it's given; ``fill=False``, one from
    before jackdaw 0.4.1, whose ``update`` takes no fill."""
    import sys
    import types

    calls: list[tuple] = []

    class Game:
        def __init__(self, view: dict) -> None:
            self.view = view

        def clone(self) -> Game:
            return self

    class ViewTracker:
        def update(self, view: dict, fill: dict | None = None) -> Game:
            calls.append(("update", view) if fill is None else ("update", view, fill))
            return Game(view)

        def step(self, action: object) -> None:
            calls.append(("step", action))

        def reset(self) -> None:
            calls.append(("reset",))

    class OldViewTracker(ViewTracker):
        def update(self, view: dict) -> Game:  # type: ignore[override]
            return super().update(view)

    public = types.ModuleType("jackdaw.core")
    public.ViewTracker = ViewTracker if fill else OldViewTracker
    package = types.ModuleType("jackdaw")
    package.core = public
    monkeypatch.setitem(sys.modules, "jackdaw", package)
    monkeypatch.setitem(sys.modules, "jackdaw.core", public)
    return calls


def test_view_game_keeps_a_game_across_the_episode(client, server, monkeypatch):
    """The game is built before each step it hasn't been for, a factored step steps it, an index
    can't (the table is the server's), and a new episode starts another."""
    calls = fake_tracker(monkeypatch)
    env = ArenaEnv(client)
    env.reset()
    assert env.view_game().view == {"t": 0}
    assert env.view  # every step fetches the view from now on
    env.step_factored((0, None, (1, 3)))
    env.step(2)
    assert env.view_game().view == {"t": 2}
    played = {"action_type": 0, "entity_target": None, "card_target": [1, 3]}
    assert calls == [
        ("update", {"t": 0}),
        ("step", played),
        ("update", {"t": 1}),
        ("update", {"t": 2}),
    ]
    with pytest.warns(UserWarning, match="forfeits"):
        env.reset()
    assert calls[-1] == ("reset",)
    env.close()


def test_view_game_takes_a_fill(client, server, monkeypatch):
    """``view_game(fill=...)`` builds the state's game again with the fill (jackdaw#77), and so
    do evaluate()'s handles."""
    calls = fake_tracker(monkeypatch)
    env = ArenaEnv(client)
    env.reset()
    env.view_game()
    fill = {7: {"key": "c_base", "front": "H_Q"}}
    assert env.view_game(fill).view == {"t": 0}
    assert env.view_game().view == {"t": 0}  # the filled game, kept
    assert calls == [("update", {"t": 0}), ("update", {"t": 0}, fill)]
    env.close()

    def choose(envs, obs, masks):
        for h in envs:
            h.view_game(fill)
        return [{"action_type": 0, "card_target": [0]} for _ in envs]

    evaluate(choose, 1, batch=1, client=client, progress=False, view=True)
    assert ("update", {"t": 0}, fill) in calls[2:]


def test_view_game_fill_needs_jackdaw_0_4_1(client, server, monkeypatch):
    fake_tracker(monkeypatch, fill=False)
    env = ArenaEnv(client)
    env.reset()
    env.view_game()
    with pytest.raises(TypeError, match=r"jackdaw 0\.4\.1"):
        env.view_game({7: {}})
    env.close()


def test_view_game_needs_jackdaw(client, server, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "jackdaw", None)
    env = ArenaEnv(client)
    env.reset()
    with pytest.raises(ImportError, match="jackdaw 0.3.2"):
        env.view_game()
    env.close()


def fake_core(monkeypatch, version: str, action_version: int) -> None:
    """A jackdaw._core with a release's version and action space, next to fake_tracker's."""
    import sys
    import types

    core = types.ModuleType("jackdaw._core")
    core.__version__ = version
    core.ACTION_VERSION = action_version
    monkeypatch.setattr(sys.modules["jackdaw"], "_core", core, raising=False)
    monkeypatch.setitem(sys.modules, "jackdaw._core", core)


def test_view_game_warns_on_another_action_space(client, server, monkeypatch):
    """An agent that plans with a jackdaw whose action space isn't the Arena's may choose actions
    the Arena doesn't offer (jackdaw 0.4 has Aura name its card): view_game() says so, and names
    the Arena's release. The scripted server runs jackdaw 0.2.0, action space 2."""
    fake_tracker(monkeypatch)
    fake_core(monkeypatch, "0.1.9", 1)
    env = ArenaEnv(client)
    env.reset()
    with pytest.warns(UserWarning, match=r"action space 1, the Arena's \(jackdaw 0\.2\.0\) 2"):
        env.view_game()
    env.close()

    games: list[object] = []

    def choose(envs, obs, masks):
        games.extend(h.view_game() for h in envs)
        return [{"action_type": 0, "card_target": [0]} for _ in envs]

    with pytest.warns(UserWarning, match=r"--tag v0\.2\.0"):
        evaluate(choose, 1, batch=1, client=client, progress=False, view=True)
    assert games


def test_view_game_warns_on_an_older_release(client, server, monkeypatch):
    """On the Arena's action space, an older jackdaw may still not build every view the Arena
    serves (jackdaw 0.4.1 shows the face-down cards a Tarot turns over): view_game() says so.
    The scripted server runs jackdaw 0.2.0."""
    fake_tracker(monkeypatch)
    fake_core(monkeypatch, "0.1.9", 2)
    env = ArenaEnv(client)
    env.reset()
    with pytest.warns(UserWarning, match=r"\(0\.1\.9\) is older than the Arena's \(0\.2\.0\)"):
        env.view_game()
    env.close()


def test_view_game_is_quiet_on_the_arenas_action_space(client, server, monkeypatch):
    import warnings

    fake_tracker(monkeypatch)
    fake_core(monkeypatch, "0.2.0", 2)
    env = ArenaEnv(client)
    env.reset()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        env.view_game()
    env.close()


def test_evaluate_handles_keep_a_view_game(client, server, monkeypatch):
    calls = fake_tracker(monkeypatch)
    games: list[object] = []

    def choose(envs, obs, masks):
        games.extend(h.view_game() for h in envs)
        return [{"action_type": 0, "card_target": [0]} for _ in envs]

    evaluate(choose, 1, batch=1, client=client, progress=False, view=True)
    steps = [c for c in calls if c[0] == "step"]
    assert games and len(steps) == len(games)
    assert all(s[1]["action_type"] == 0 for s in steps)
    with pytest.raises(RuntimeError, match="view=True"):
        evaluate(lambda envs, o, m: [e.view_game() for e in envs], 1, client=client,
                 progress=False)  # fmt: skip
