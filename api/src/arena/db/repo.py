"""All SQL. Functions take a ``Connection`` so callers decide what one transaction covers.

The SQL is plain PostgreSQL that Aurora DSQL also accepts: arrays appear only at query time
(``unnest``, ``ANY``), and the per-step trace is ``bytea`` appended with ``||``.
"""

from __future__ import annotations

import json
import struct
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import Connection, text

from arena.engine.catalog import deck_order
from arena.engine.live import CorruptTrace, Factored, Outcome, RunSpec, Step

# --- traces ------------------------------------------------------------------------------------
#
# A trace is uint16 little-endian words, one step after another. An index (below 0xFFFF; a table
# holds at most 500) is one word. A factored action is 0xFFFF, then its action type, its entity
# target, its card count and its cards, with 0xFFFF for a target it doesn't have. Traces from
# before factored steps hold indices alone, and read the same.

_FACTORED = 0xFFFF
_NONE = 0xFFFF


def pack_step(a: Step) -> bytes:
    if isinstance(a, Factored):
        cards = a.card_target
        words = [
            _FACTORED,
            a.action_type,
            _NONE if a.entity_target is None else a.entity_target,
            _NONE if cards is None else len(cards),
            *(cards or ()),
        ]
        return struct.pack(f"<{len(words)}H", *words)
    return struct.pack("<H", a)


def unpack_trace(trace: bytes) -> list[Step]:
    words = [w for (w,) in struct.iter_unpack("<H", trace)]
    out: list[Step] = []
    i = 0
    while i < len(words):
        if words[i] != _FACTORED:
            out.append(words[i])
            i += 1
            continue
        if i + 4 > len(words):
            raise CorruptTrace(f"a factored step cut short at word {i}")
        t, entity, n = words[i + 1 : i + 4]
        count = 0 if n == _NONE else n
        if i + 4 + count > len(words):
            raise CorruptTrace(f"a factored step's cards cut short at word {i}")
        cards = None if n == _NONE else tuple(words[i + 4 : i + 4 + count])
        out.append(Factored(t, None if entity == _NONE else entity, cards))
        i += 4 + count
    return out


# --- tracks ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Track:
    key: str
    name: str
    back: str
    stake: int
    max_steps: int
    end_on_win: bool
    max_free_moves: int | None
    episodes_per_agent: int
    active: bool
    locked: bool | None = None  # NULL on tracks from before locking: not locked
    unlocked_at: datetime | None = None
    unlocked_by: uuid.UUID | None = None  # the win that opened it

    def public(self) -> dict[str, Any]:
        return {
            "key": self.key, "name": self.name, "back": self.back, "stake": self.stake,
            "max_steps": self.max_steps, "end_on_win": self.end_on_win,
            "max_free_moves": self.max_free_moves, "episodes_per_agent": self.episodes_per_agent,
        }  # fmt: skip


_TRACK_COLS = (
    "key, name, back, stake, max_steps, end_on_win, max_free_moves, episodes_per_agent, active, "
    "locked, unlocked_at, unlocked_by"
)


def _game_order(rows: Iterable[Any]) -> list[Track]:
    """Tracks in the game's order: by deck as its deck select lists them, then by stake. Red
    Deck, White Stake comes first."""
    order = deck_order()
    return sorted((Track(*r) for r in rows), key=lambda t: (order.get(t.back, 99), t.stake, t.key))


def list_tracks(conn: Connection) -> list[Track]:
    """The open tracks: the ones that take episodes and have a leaderboard."""
    return _game_order(conn.execute(text(f"SELECT {_TRACK_COLS} FROM tracks WHERE active")))


def listed_tracks(conn: Connection) -> list[Track]:
    """The open tracks and the locked ones: all but the retired."""
    sql = f"SELECT {_TRACK_COLS} FROM tracks WHERE active OR locked"
    return _game_order(conn.execute(text(sql)))


def get_track(conn: Connection, key: str) -> Track | None:
    row = conn.execute(text(f"SELECT {_TRACK_COLS} FROM tracks WHERE key = :k"), {"k": key}).first()
    return Track(*row) if row else None


def unlock_track(conn: Connection, key: str, now: datetime, by: uuid.UUID | None) -> bool:
    """Open a locked track; False if it wasn't locked (another process opened it first)."""
    r = conn.execute(
        text(
            "UPDATE tracks SET active = true, locked = false, unlocked_at = :now, "
            "unlocked_by = :by WHERE key = :k AND locked"
        ),
        {"k": key, "now": now, "by": by},
    )
    return r.rowcount == 1


class Win(NamedTuple):
    episode: uuid.UUID
    back: str
    stake: int


def board_wins(conn: Connection) -> list[Win]:
    """The won runs that unlock tracks, earliest first: verified, and played by an agent on the
    boards (a listed user agent, not hidden). The house baselines don't count: smart reads
    face-down cards."""
    rows = conn.execute(
        text(
            "SELECT e.id, e.back, e.stake FROM episodes e JOIN agents a ON a.id = e.agent_id "
            "WHERE e.status = 'ended' AND e.won AND e.verified "
            "AND a.kind = 'user' AND NOT a.hidden AND NOT a.unlisted "
            "ORDER BY e.ended_at, e.id"
        )
    )
    return [Win(*r) for r in rows]


def episode_agents(conn: Connection, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Agent]:
    """The agent that played each of these episodes."""
    if not ids:
        return {}
    rows = conn.execute(
        text(
            f"SELECT e.id, {_AGENT_COLS} FROM episodes e JOIN agents a ON a.id = e.agent_id "
            "LEFT JOIN users u ON u.id = a.user_id WHERE e.id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": list(ids)},
    )
    return {r[0]: Agent(*r[1:]) for r in rows}


# --- users, identities, sessions ---------------------------------------------------------------


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    login: str
    name: str | None
    avatar_url: str | None
    is_admin: bool


_USER_COLS = "u.id, u.login, u.name, u.avatar_url, u.is_admin"


def upsert_identity_user(
    conn: Connection,
    provider: str,
    subject: str,
    login: str,
    name: str | None,
    avatar_url: str | None,
    is_admin: bool,
    now: datetime,
) -> User:
    """The user behind an external identity, created on first sign-in. Profile fields follow
    the provider; accounts are never linked by email."""
    row = conn.execute(
        text(
            f"SELECT {_USER_COLS} FROM identities i JOIN users u ON u.id = i.user_id "
            "WHERE i.provider = :p AND i.subject = :s"
        ),
        {"p": provider, "s": subject},
    ).first()
    if row:
        conn.execute(
            text(
                "UPDATE users SET login = :login, name = :name, avatar_url = :avatar, "
                "is_admin = :admin WHERE id = :id"
            ),
            {"login": login, "name": name, "avatar": avatar_url, "admin": is_admin, "id": row[0]},
        )
        return User(row[0], login, name, avatar_url, is_admin)
    uid = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO users (id, login, name, avatar_url, is_admin, created_at) "
            "VALUES (:id, :login, :name, :avatar, :admin, :now)"
        ),
        {"id": uid, "login": login, "name": name, "avatar": avatar_url, "admin": is_admin,
         "now": now},
    )  # fmt: skip
    conn.execute(
        text(
            "INSERT INTO identities (provider, subject, user_id, created_at) "
            "VALUES (:p, :s, :u, :now)"
        ),
        {"p": provider, "s": subject, "u": uid, "now": now},
    )
    return User(uid, login, name, avatar_url, is_admin)


def create_session(
    conn: Connection, id_hash: str, user_id: uuid.UUID, now: datetime, expires: datetime
) -> None:
    conn.execute(
        text(
            "INSERT INTO sessions (id_hash, user_id, created_at, expires_at) "
            "VALUES (:h, :u, :now, :exp)"
        ),
        {"h": id_hash, "u": user_id, "now": now, "exp": expires},
    )


def session_user(conn: Connection, id_hash: str, now: datetime) -> User | None:
    row = conn.execute(
        text(
            f"SELECT {_USER_COLS} FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.id_hash = :h AND s.expires_at > :now"
        ),
        {"h": id_hash, "now": now},
    ).first()
    return User(*row) if row else None


def delete_session(conn: Connection, id_hash: str) -> None:
    conn.execute(text("DELETE FROM sessions WHERE id_hash = :h"), {"h": id_hash})


# --- agents and tokens -------------------------------------------------------------------------


@dataclass(frozen=True)
class Agent:
    id: uuid.UUID
    user_id: uuid.UUID
    slug: str
    name: str
    description: str
    url: str | None
    kind: str
    unlisted: bool
    hidden: bool
    created_at: datetime
    owner_login: str | None = None
    owner_avatar: str | None = None


_AGENT_COLS = (
    "a.id, a.user_id, a.slug, a.name, a.description, a.url, a.kind, a.unlisted, a.hidden, "
    "a.created_at, u.login, u.avatar_url"
)
_AGENT_FROM = "agents a LEFT JOIN users u ON u.id = a.user_id"


def agent_by_slug(conn: Connection, slug: str) -> Agent | None:
    row = conn.execute(
        text(f"SELECT {_AGENT_COLS} FROM {_AGENT_FROM} WHERE a.slug = :s"), {"s": slug}
    ).first()
    return Agent(*row) if row else None


def agent_by_id(conn: Connection, agent_id: uuid.UUID) -> Agent | None:
    row = conn.execute(
        text(f"SELECT {_AGENT_COLS} FROM {_AGENT_FROM} WHERE a.id = :i"), {"i": agent_id}
    ).first()
    return Agent(*row) if row else None


def agents_of(conn: Connection, user_id: uuid.UUID) -> list[Agent]:
    rows = conn.execute(
        text(f"SELECT {_AGENT_COLS} FROM {_AGENT_FROM} WHERE a.user_id = :u ORDER BY a.created_at"),
        {"u": user_id},
    )
    return [Agent(*r) for r in rows]


def create_agent(
    conn: Connection,
    user_id: uuid.UUID,
    slug: str,
    name: str,
    description: str,
    url: str | None,
    kind: str,
    unlisted: bool,
    now: datetime,
) -> uuid.UUID:
    aid = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO agents (id, user_id, slug, name, description, url, kind, unlisted, "
            "hidden, created_at) VALUES (:id, :u, :slug, :name, :d, :url, :kind, :unl, false, :now)"
        ),
        {"id": aid, "u": user_id, "slug": slug, "name": name, "d": description, "url": url,
         "kind": kind, "unl": unlisted, "now": now},
    )  # fmt: skip
    return aid


def update_agent(conn: Connection, agent_id: uuid.UUID, **fields: Any) -> None:
    allowed = {"name", "description", "url", "unlisted", "hidden"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    assignments = ", ".join(f"{k} = :{k}" for k in sets)
    conn.execute(text(f"UPDATE agents SET {assignments} WHERE id = :id"), {**sets, "id": agent_id})


@dataclass(frozen=True)
class TokenAgent:
    token_id: uuid.UUID
    last_used_at: datetime | None
    agent: Agent


def agent_for_token(conn: Connection, token_hash: str) -> TokenAgent | None:
    row = conn.execute(
        text(
            f"SELECT t.id, t.last_used_at, {_AGENT_COLS} FROM api_tokens t "
            f"JOIN {_AGENT_FROM} ON a.id = t.agent_id "
            "WHERE t.token_hash = :h AND t.revoked_at IS NULL AND NOT a.hidden"
        ),
        {"h": token_hash},
    ).first()
    return TokenAgent(row[0], row[1], Agent(*row[2:])) if row else None


def touch_token(conn: Connection, token_id: uuid.UUID, now: datetime) -> None:
    conn.execute(
        text("UPDATE api_tokens SET last_used_at = :now WHERE id = :id"),
        {"now": now, "id": token_id},
    )


def create_token(
    conn: Connection, agent_id: uuid.UUID, token_hash: str, prefix: str, label: str, now: datetime
) -> uuid.UUID:
    tid = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO api_tokens (id, agent_id, token_hash, prefix, label, created_at) "
            "VALUES (:id, :a, :h, :p, :l, :now)"
        ),
        {"id": tid, "a": agent_id, "h": token_hash, "p": prefix, "l": label, "now": now},
    )
    return tid


def tokens_of(conn: Connection, agent_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            "SELECT id, prefix, label, created_at, last_used_at FROM api_tokens "
            "WHERE agent_id = :a AND revoked_at IS NULL ORDER BY created_at"
        ),
        {"a": agent_id},
    )
    return [dict(r._mapping) for r in rows]


def revoke_token(
    conn: Connection, token_id: uuid.UUID, agent_ids: Sequence[uuid.UUID], now: datetime
) -> bool:
    result = conn.execute(
        text(
            "UPDATE api_tokens SET revoked_at = :now WHERE id = :id AND revoked_at IS NULL "
            "AND agent_id = ANY(CAST(:agents AS uuid[]))"
        ),
        {"now": now, "id": token_id, "agents": list(agent_ids)},
    )
    return result.rowcount > 0


# --- episodes ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class EpisodeRow:
    id: uuid.UUID
    agent_id: uuid.UUID
    track: str
    client_key: uuid.UUID
    season: str
    action_version: int
    seed: str
    rng_seed: int
    back: str
    stake: int
    max_steps: int
    end_on_win: bool
    max_free_moves: int | None
    reward_kind: str
    reward_weights: list[float] | None
    status: str
    t: int
    trace: bytes
    created_at: datetime
    last_step_at: datetime
    ended_at: datetime | None
    end_reason: str | None
    won: bool | None
    ante_reached: int | None
    rounds_beaten: int | None
    refused: str | None
    not_ported: str | None
    attempted: Any
    tape: list[Any] | None
    final_state_hash: str | None
    verified: bool | None
    engine_error: str | None  # for operators: what the engine raised, or why it was voided
    engine_version: str | None  # the jackdaw release that recorded it (null: the season's first)
    last_engine_version: str | None  # the release that took its last step (null: engine_version)
    state_digest: str | None  # what its agent saw after that step (``view_digest``)

    @property
    def played_by(self) -> str | None:
        """The jackdaw release that served the episode's current step to its agent."""
        return self.last_engine_version or self.engine_version

    @property
    def spec(self) -> RunSpec:
        return RunSpec(
            back=self.back, stake=self.stake, seed=self.seed, rng_seed=self.rng_seed,
            max_steps=self.max_steps, end_on_win=self.end_on_win,
            max_free_moves=self.max_free_moves, reward_kind=self.reward_kind,
            reward_weights=tuple(self.reward_weights) if self.reward_weights else None,
        )  # fmt: skip

    @property
    def steps(self) -> list[Step]:
        return unpack_trace(bytes(self.trace))


_EP_COLS = (
    "id, agent_id, track, client_key, season, action_version, seed, rng_seed, back, stake, "
    "max_steps, end_on_win, max_free_moves, reward_kind, reward_weights, status, t, trace, "
    "created_at, last_step_at, ended_at, end_reason, won, ante_reached, rounds_beaten, refused, "
    "not_ported, attempted, tape, final_state_hash, verified, engine_error, engine_version, "
    "last_engine_version, state_digest"
)


def _episode(row: Any) -> EpisodeRow:
    return EpisodeRow(*row)


def episodes_by_keys(
    conn: Connection, agent_id: uuid.UUID, keys: Sequence[uuid.UUID]
) -> list[EpisodeRow]:
    rows = conn.execute(
        text(
            f"SELECT {_EP_COLS} FROM episodes "
            "WHERE agent_id = :a AND client_key = ANY(CAST(:keys AS uuid[]))"
        ),
        {"a": agent_id, "keys": list(keys)},
    )
    return [_episode(r) for r in rows]


def episodes_by_ids(
    conn: Connection, ids: Sequence[uuid.UUID], agent_id: uuid.UUID | None = None
) -> list[EpisodeRow]:
    sql = f"SELECT {_EP_COLS} FROM episodes WHERE id = ANY(CAST(:ids AS uuid[]))"
    params: dict[str, Any] = {"ids": list(ids)}
    if agent_id is not None:
        sql += " AND agent_id = :a"
        params["a"] = agent_id
    return [_episode(r) for r in conn.execute(text(sql), params)]


def count_running(conn: Connection, agent_id: uuid.UUID) -> int:
    return conn.execute(
        text("SELECT count(*) FROM episodes WHERE agent_id = :a AND status = 'running'"),
        {"a": agent_id},
    ).scalar_one()


def reserve_quota(
    conn: Connection, agent_id: uuid.UUID, track: str, season: str, n: int, budget: int
) -> int | None:
    """Count ``n`` more episodes against the agent's budget; the new total, or None if over.
    Two concurrent reservations conflict on the quota row, so the budget is exact."""
    conn.execute(
        text(
            "INSERT INTO quotas (agent_id, track, season, used) VALUES (:a, :t, :s, 0) "
            "ON CONFLICT (agent_id, track, season) DO NOTHING"
        ),
        {"a": agent_id, "t": track, "s": season},
    )
    return conn.execute(
        text(
            "UPDATE quotas SET used = used + :n WHERE agent_id = :a AND track = :t "
            "AND season = :s AND used + :n <= :budget RETURNING used"
        ),
        {"n": n, "a": agent_id, "t": track, "s": season, "budget": budget},
    ).scalar()


def quota_used(conn: Connection, agent_id: uuid.UUID) -> dict[tuple[str, str], int]:
    rows = conn.execute(
        text("SELECT track, season, used FROM quotas WHERE agent_id = :a"), {"a": agent_id}
    )
    return {(t, s): u for t, s, u in rows}


def insert_episodes(conn: Connection, rows: Iterable[dict[str, Any]]) -> None:
    conn.execute(
        text(
            "INSERT INTO episodes (id, agent_id, track, client_key, season, engine_version, "
            "last_engine_version, state_digest, action_version, seed, rng_seed, back, stake, "
            "max_steps, end_on_win, max_free_moves, reward_kind, reward_weights, status, t, "
            "trace, created_at, last_step_at) VALUES "
            "(:id, :agent_id, :track, :client_key, :season, :engine_version, :engine_version, "
            ":state_digest, :action_version, :seed, :rng_seed, :back, :stake, :max_steps, "
            ":end_on_win, :max_free_moves, :reward_kind, CAST(:reward_weights AS jsonb), "
            "'running', 0, :trace, :now, :now)"
        ),
        [
            {**r, "reward_weights": json.dumps(r["reward_weights"])
             if r["reward_weights"] is not None else None}
            for r in rows
        ],
    )  # fmt: skip


def commit_steps(
    conn: Connection,
    steps: Sequence[tuple[uuid.UUID, int, bytes, str]],
    release: str,
    now: datetime,
) -> set[uuid.UUID]:
    """Advance running episodes by one step each: ``(id, t_before, packed step, digest after
    it)``, taken by jackdaw ``release``. Returns the ids it advanced; any other was moved on by
    someone else."""
    if not steps:
        return set()
    rows = conn.execute(
        text(
            "UPDATE episodes AS e SET t = e.t + 1, trace = e.trace || v.b, last_step_at = :now, "
            "last_engine_version = :release, state_digest = v.d "
            "FROM unnest(CAST(:ids AS uuid[]), CAST(:ts AS integer[]), CAST(:bs AS bytea[]), "
            "CAST(:ds AS text[])) AS v(id, t, b, d) "
            "WHERE e.id = v.id AND e.t = v.t AND e.status = 'running' RETURNING e.id"
        ),
        {
            "ids": [s[0] for s in steps],
            "ts": [s[1] for s in steps],
            "bs": [s[2] for s in steps],
            "ds": [s[3] for s in steps],
            "release": release,
            "now": now,
        },
    )
    return {r[0] for r in rows}


def end_episode(
    conn: Connection,
    episode_id: uuid.UUID,
    t_before: int,
    step: bytes | None,
    outcome: Outcome,
    tape: Sequence[str],
    engine_error: str | None,
    release: str,
    now: datetime,
) -> bool:
    """End a running episode, taking its final step (``step``) if it has one, as jackdaw
    ``release`` scored it. False if someone else moved it on first."""
    advance = "t = t + 1, trace = trace || :b, " if step is not None else ""
    result = conn.execute(
        text(
            f"UPDATE episodes SET {advance}status = 'ended', last_step_at = :now, ended_at = :now, "
            "end_reason = :reason, won = :won, ante_reached = :ante, rounds_beaten = :rounds, "
            "refused = :refused, not_ported = :not_ported, attempted = CAST(:attempted AS jsonb), "
            "tape = CAST(:tape AS jsonb), final_state_hash = :hash, verified = :verified, "
            "engine_error = :error, last_engine_version = :release "
            "WHERE id = :id AND t = :t AND status = 'running'"
        ),
        {
            "b": step, "now": now, "reason": outcome.end_reason, "won": outcome.won,
            "ante": outcome.ante_reached, "rounds": outcome.rounds_beaten,
            "refused": outcome.refused, "not_ported": outcome.not_ported,
            "attempted": json.dumps(outcome.attempted) if outcome.attempted is not None else None,
            "tape": "[" + ",".join(tape) + "]", "hash": outcome.final_state_hash,
            "verified": outcome.verified, "error": engine_error, "release": release,
            "id": episode_id, "t": t_before,
        },
    )  # fmt: skip
    return result.rowcount > 0


def void_episode(conn: Connection, row: EpisodeRow, why: str, now: datetime) -> bool:
    """Void a running episode that the release serving now can't continue as it was played (see
    ``EpisodeService``): it ends without a result, and so leaves every board, listing and audit
    (they read ``status = 'ended'``), and its episode goes back to the agent's budget. ``why``
    is kept for operators. False if someone else moved it on first."""
    voided = conn.execute(
        text(
            "UPDATE episodes SET status = 'void', end_reason = 'release', ended_at = :now, "
            "last_step_at = :now, engine_error = :why "
            "WHERE id = :id AND t = :t AND status = 'running'"
        ),
        {"now": now, "why": why[:500], "id": row.id, "t": row.t},
    ).rowcount
    if not voided:
        return False
    conn.execute(
        text(
            "UPDATE quotas SET used = used - 1 WHERE agent_id = :a AND track = :tr "
            "AND season = :s AND used > 0"
        ),
        {"a": row.agent_id, "tr": row.track, "s": row.season},
    )
    return True


def void_ended(conn: Connection, row: EpisodeRow, why: str) -> bool:
    """Void an ended episode (reconcile): it leaves every board, listing and audit, keeping its
    record for operators with ``why``, and no longer counts against the agent's budget. False
    if it wasn't ended (voided already)."""
    voided = conn.execute(
        text(
            # Any message it held stays after the reason, for ``unvoid`` to put back.
            "UPDATE episodes SET status = 'void', engine_error = CASE WHEN engine_error IS NULL "
            "THEN :why ELSE :why || ' | ' || engine_error END "
            "WHERE id = :id AND status = 'ended'"
        ),
        {"why": why, "id": row.id},
    ).rowcount
    if voided:
        conn.execute(
            text(
                "UPDATE quotas SET used = used - 1 WHERE agent_id = :a AND track = :tr "
                "AND season = :s AND used > 0"
            ),
            {"a": row.agent_id, "tr": row.track, "s": row.season},
        )
    return bool(voided)


def verified_boards(conn: Connection, season: str) -> dict[tuple[uuid.UUID, str], int]:
    """The season's verified ended episodes (those the audit replays) per agent and track."""
    rows = conn.execute(
        text(
            "SELECT agent_id, track, count(*) FROM episodes WHERE season = :s AND status = 'ended' "
            "AND verified AND final_state_hash IS NOT NULL GROUP BY agent_id, track"
        ),
        {"s": season},
    )
    return {(a, t): n for a, t, n in rows}


def season_episode_ids(conn: Connection, season: str, limit: int) -> list[uuid.UUID]:
    rows = conn.execute(
        text("SELECT id FROM episodes WHERE season = :s ORDER BY id LIMIT :n"),
        {"s": season, "n": limit},
    )
    return [r[0] for r in rows]


def move_episodes(conn: Connection, ids: Sequence[uuid.UUID], season: str) -> int:
    """Record the episodes as ``season``'s (merging a season into another)."""
    return conn.execute(
        text("UPDATE episodes SET season = :s WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"s": season, "ids": list(ids)},
    ).rowcount


def season_quotas(conn: Connection, season: str) -> list[tuple[uuid.UUID, str, int]]:
    rows = conn.execute(
        text("SELECT agent_id, track, used FROM quotas WHERE season = :s"), {"s": season}
    )
    return [(a, t, u) for a, t, u in rows]


def move_quota(
    conn: Connection, agent_id: uuid.UUID, track: str, used: int, source: str, season: str
) -> bool:
    """Add the agent's ``used`` episodes on the track in season ``source`` to ``season``'s and
    delete ``source``'s row. False if that row changed or went since it was read."""
    gone = conn.execute(
        text(
            "DELETE FROM quotas WHERE agent_id = :a AND track = :t AND season = :src AND used = :u"
        ),
        {"a": agent_id, "t": track, "src": source, "u": used},
    ).rowcount
    if not gone:
        return False
    conn.execute(
        text(
            "INSERT INTO quotas (agent_id, track, season, used) VALUES (:a, :t, :s, 0) "
            "ON CONFLICT (agent_id, track, season) DO NOTHING"
        ),
        {"a": agent_id, "t": track, "s": season},
    )
    conn.execute(
        text(
            "UPDATE quotas SET used = used + :u WHERE agent_id = :a AND track = :t AND season = :s"
        ),
        {"u": used, "a": agent_id, "t": track, "s": season},
    )
    return True


def season_counted(
    conn: Connection, season: str, voided_as: str
) -> list[tuple[uuid.UUID, uuid.UUID, str, str]]:
    """The season's episodes that count against a budget (running or ended), and those voided
    with ``voided_as`` (past a budget), as ``(id, agent_id, track, status)``, oldest first."""
    rows = conn.execute(
        text(
            "SELECT id, agent_id, track, status FROM episodes WHERE season = :s "
            "AND (status IN ('running', 'ended') OR (status = 'void' AND "
            "(engine_error = :why OR engine_error LIKE :held))) ORDER BY created_at, id"
        ),
        {"s": season, "why": voided_as, "held": f"{voided_as} | %"},
    )
    return [(i, a, t, s) for i, a, t, s in rows]


def unvoid(conn: Connection, row: EpisodeRow, voided_as: str) -> bool:
    """Undo ``void_ended`` for an episode voided with ``voided_as``: it's ended again, and
    counts against its agent's budget. False if it isn't such an episode."""
    back = conn.execute(
        text(
            "UPDATE episodes SET status = 'ended', "
            "engine_error = NULLIF(substr(engine_error, :cut), '') "
            "WHERE id = :id AND status = 'void' "
            "AND (engine_error = :why OR engine_error LIKE :held)"
        ),
        {"id": row.id, "why": voided_as, "held": f"{voided_as} | %", "cut": len(voided_as) + 4},
    ).rowcount
    if back:
        conn.execute(
            text(
                "UPDATE quotas SET used = used + 1 WHERE agent_id = :a AND track = :tr "
                "AND season = :s"
            ),
            {"a": row.agent_id, "tr": row.track, "s": row.season},
        )
    return bool(back)


def running_of(conn: Connection, agent_id: uuid.UUID) -> list[EpisodeRow]:
    rows = conn.execute(
        text(
            f"SELECT {_EP_COLS} FROM episodes WHERE agent_id = :a AND status = 'running' "
            "ORDER BY created_at"
        ),
        {"a": agent_id},
    )
    return [_episode(r) for r in rows]


def idle_running(conn: Connection, before: datetime, limit: int = 100) -> list[EpisodeRow]:
    rows = conn.execute(
        text(
            f"SELECT {_EP_COLS} FROM episodes WHERE status = 'running' AND last_step_at < :before "
            "ORDER BY last_step_at LIMIT :limit"
        ),
        {"before": before, "limit": limit},
    )
    return [_episode(r) for r in rows]


def verified_episodes(
    conn: Connection, season: str, after: uuid.UUID | None, limit: int
) -> list[EpisodeRow]:
    """A page of the season's verified ended episodes, in id order after ``after``."""
    sql = (
        f"SELECT {_EP_COLS} FROM episodes WHERE season = :s AND status = 'ended' AND verified "
        "AND final_state_hash IS NOT NULL"
    )
    params: dict[str, Any] = {"s": season, "n": limit}
    if after is not None:
        sql += " AND id > :after"
        params["after"] = after
    return [_episode(r) for r in conn.execute(text(sql + " ORDER BY id LIMIT :n"), params)]


def get_episode(conn: Connection, episode_id: uuid.UUID) -> EpisodeRow | None:
    row = conn.execute(
        text(f"SELECT {_EP_COLS} FROM episodes WHERE id = :i"), {"i": episode_id}
    ).first()
    return _episode(row) if row else None


class Cursor(NamedTuple):
    """Where a listing of ended episodes resumes: after the episode that ended at ``ended_at``
    with id ``id``. Without an id, at the episodes that ended before ``ended_at``."""

    ended_at: datetime
    id: uuid.UUID | None = None


def ended_episodes_of(
    conn: Connection,
    agent_id: uuid.UUID,
    track: str | None,
    before: Cursor | None,
    limit: int,
) -> list[EpisodeRow]:
    """An agent's ended episodes, the latest first. Episodes that ended in the same batched step
    share their end time, so ties go by id: the order is total, and a page resumes exactly after
    its last episode, even inside a tie."""
    sql = f"SELECT {_EP_COLS} FROM episodes WHERE agent_id = :a AND status = 'ended'"
    params: dict[str, Any] = {"a": agent_id, "limit": limit}
    if track:
        sql += " AND track = :track"
        params["track"] = track
    if before is not None:
        params["before"] = before.ended_at
        if before.id is None:
            sql += " AND ended_at < :before"
        else:
            sql += " AND (ended_at < :before OR (ended_at = :before AND id < :before_id))"
            params["before_id"] = before.id
    sql += " ORDER BY ended_at DESC, id DESC LIMIT :limit"
    return [_episode(r) for r in conn.execute(text(sql), params)]


def board_rows(
    conn: Connection, track: str, season: str, agent_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """Per-agent sums over ended episodes, the input to the leaderboard statistics. A refused
    episode scores zero, as the repo's own evaluation scores it."""
    rows = conn.execute(
        text(
            "SELECT e.agent_id, count(*) AS n, "
            "sum(CASE WHEN e.end_reason = 'refused' THEN 0 ELSE e.rounds_beaten END) AS blinds, "
            "sum(CASE WHEN e.end_reason = 'refused' THEN 0 "
            "ELSE e.rounds_beaten * e.rounds_beaten END) AS blinds_sq, "
            "sum(CASE WHEN e.end_reason = 'refused' THEN 0 ELSE e.ante_reached END) AS ante, "
            "max(CASE WHEN e.end_reason = 'refused' THEN 0 ELSE e.ante_reached END) AS max_ante, "
            "sum(CASE WHEN e.won AND e.end_reason <> 'refused' THEN 1 ELSE 0 END) AS wins, "
            "sum(e.t) AS steps, "
            "sum(CASE WHEN e.end_reason = 'max_steps' THEN 1 ELSE 0 END) AS truncated, "
            "sum(CASE WHEN e.end_reason IN ('forfeit', 'idle') THEN 1 ELSE 0 END) AS forfeited, "
            "sum(CASE WHEN e.verified THEN 0 ELSE 1 END) AS unverified, "
            "max(e.ended_at) AS last_played "
            "FROM episodes e WHERE e.track = :track AND e.season = :season "
            "AND e.status = 'ended' "
            + ("AND e.agent_id = :agent " if agent_id is not None else "")
            + "GROUP BY e.agent_id"
        ),
        {"track": track, "season": season, "agent": agent_id},
    )
    return [dict(r._mapping) for r in rows]


def histogram(conn: Connection, agent_id: uuid.UUID, track: str, season: str) -> list[int]:
    """Ended episodes by blinds beaten (index = blinds), refused episodes counted at zero."""
    rows = conn.execute(
        text(
            "SELECT CASE WHEN end_reason = 'refused' THEN 0 ELSE rounds_beaten END AS b, "
            "count(*) FROM episodes WHERE agent_id = :a AND track = :t AND season = :s "
            "AND status = 'ended' GROUP BY 1 ORDER BY 1"
        ),
        {"a": agent_id, "t": track, "s": season},
    ).all()
    if not rows:
        return []
    out = [0] * (max(int(b or 0) for b, _ in rows) + 1)
    for b, n in rows:
        out[int(b or 0)] += int(n)
    return out


def agents_by_ids(conn: Connection, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Agent]:
    rows = conn.execute(
        text(f"SELECT {_AGENT_COLS} FROM {_AGENT_FROM} WHERE a.id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": list(ids)},
    )
    return {r[0]: Agent(*r) for r in rows}
