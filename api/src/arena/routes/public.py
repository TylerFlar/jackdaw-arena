"""The public read API behind the website. No cookies are read here, so CloudFront can cache
every response. Ended episodes are immutable."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import TypeAdapter

from arena import schemas
from arena.db import repo
from arena.engine.catalog import catalog
from arena.engine.frames import frames
from arena.engine.live import step_json
from arena.engine.replay import replay
from arena.engine.spec import ENGINE_VERSION, SEASON, replayable, season_of
from arena.services.episodes import final_of
from arena.services.leaderboard import agent_summary, agent_tracks, leaderboard
from arena.services.unlocks import requirement

router = APIRouter(prefix="/api", tags=["public"])

IMMUTABLE = "public, max-age=31536000, immutable"


def _cache(response: Response, seconds: int) -> None:
    """Cache at the edge (CloudFront) for ``seconds``, but not in browsers: a researcher who just
    finished a run should see it on the next page load, not a minute later."""
    response.headers["Cache-Control"] = f"public, max-age=0, s-maxage={seconds}"


def visible(agent: repo.Agent | None) -> bool:
    return agent is not None and not agent.hidden and not agent.unlisted


def episode_summary(row: repo.EpisodeRow, slug: str) -> dict[str, Any]:
    return {
        "id": row.id, "agent": slug, "track": row.track, "season": row.season,
        "status": row.status, "t": row.t, "created_at": row.created_at, "ended_at": row.ended_at,
        "final": final_of(row) if row.status == "ended" else None,
        # Rows from before the column was added were recorded with their season's first release.
        "engine_version": row.engine_version or row.season,
    }  # fmt: skip


def tape_document(row: repo.EpisodeRow) -> dict[str, Any]:
    """Everything needed to re-verify an ended episode with jackdaw alone."""
    return {
        "format": "jackdaw-arena.tape/1", "id": str(row.id),
        # Rows from before the column was added were recorded with their season's first release.
        "engine_version": row.engine_version or row.season,
        "action_version": row.action_version, "track": row.track, "back": row.back,
        "stake": row.stake, "seed": row.seed, "rng_seed": str(row.rng_seed),
        "max_steps": row.max_steps, "end_on_win": row.end_on_win,
        "max_free_moves": row.max_free_moves, "reward": row.reward_kind,
        "indices": [step_json(a) for a in row.steps], "tape": row.tape or [],
        "attempted": row.attempted,
        "final_state_hash": row.final_state_hash, "verified": row.verified,
        "end_reason": row.end_reason,
    }  # fmt: skip


async def frames_document(
    row: repo.EpisodeRow, start: int, limit: int, build: Any = frames
) -> dict[str, Any]:
    """Frames of an ended episode, from ``frames`` or ``replay``."""
    if not replayable(row.season):
        raise HTTPException(409, f"replays of season {row.season} episodes aren't served yet")
    tape = row.tape or []
    # Replaying is CPU work: keep it off the event loop.
    out = await anyio.to_thread.run_sync(build, row.spec, tape, start, limit)
    return {"total": len(tape) + 1, "start": start, "frames": out}


@router.get("/tracks", response_model=list[schemas.TrackInfo])
def tracks(request: Request, response: Response) -> list[dict[str, Any]]:
    """Every deck on every stake, in the game's order (by deck, then by stake): the open tracks,
    and the locked ones with what opens them. They unlock as the game unlocks decks and stakes,
    from the wins of the agents on the boards."""
    with request.app.state.engine.connect() as conn:
        listed = repo.listed_tracks(conn)
        by = repo.episode_agents(conn, [t.unlocked_by for t in listed if t.unlocked_by])
    out = [track_document(t, by) for t in listed]
    _cache(response, 60)
    return out


def track_document(t: repo.Track, by: dict[uuid.UUID, repo.Agent]) -> dict[str, Any]:
    agent = by.get(t.unlocked_by) if t.unlocked_by else None
    return {
        **t.public(),
        "locked": bool(t.locked),
        "unlock": requirement(t.back, t.stake),
        "unlocked_at": t.unlocked_at,
        "unlocked_by": (
            {"episode": t.unlocked_by, "agent": agent_summary(agent)}
            if agent is not None and visible(agent)
            else None
        ),
    }


@router.get("/leaderboard", response_model=schemas.Leaderboard)
def get_leaderboard(
    request: Request, response: Response, track: str = "red-1", season: str = SEASON
) -> dict[str, Any]:
    """A track's board. `ranked` holds the agents that have played their whole budget, by win
    rate, then by mean blinds beaten (so agents yet to win go by blinds), then by slug;
    `provisional` the agents still playing, by runs played; `house` the baselines, never ranked,
    in the same order as `ranked`."""
    with request.app.state.engine.connect() as conn:
        t = repo.get_track(conn, track)
        if t is not None and t.locked:
            raise HTTPException(404, f"track {track!r} is locked, so it has no leaderboard yet")
        if t is None or not t.active:  # a retired track is gone, as from /api/tracks
            raise HTTPException(404, f"no track {track!r}")
        board = leaderboard(conn, t, season_of(season))  # a merged season: its own
    _cache(response, 60)
    return board


@router.get("/agents/{slug}", response_model=schemas.AgentPage)
def agent_page(request: Request, response: Response, slug: str) -> dict[str, Any]:
    with request.app.state.engine.connect() as conn:
        agent = repo.agent_by_slug(conn, slug)
        if not visible(agent):
            raise HTTPException(404, "no such agent")
        assert agent is not None
        page = agent_document(conn, agent)
    _cache(response, 60)
    return page


def agent_document(conn: Any, agent: repo.Agent) -> dict[str, Any]:
    stats, hist = agent_tracks(conn, agent.id, repo.list_tracks(conn), SEASON)
    recent = repo.ended_episodes_of(conn, agent.id, None, None, 10)
    return {
        "agent": agent_summary(agent),
        "season": SEASON,
        "tracks": stats,
        "histogram": hist,
        "recent": [episode_summary(r, agent.slug) for r in recent],
    }


def page_cursor(row: repo.EpisodeRow) -> str:
    """The ``next`` cursor: the page's last episode, as its end time in UTC (ending in Z), "_" and
    its id. The time alone isn't enough: the episodes that end in one batched step share it, and
    a page that ended inside such a tie skipped the rest of it. Nothing in the cursor needs
    escaping in a URL: a "+00:00" offset would, since an unescaped "+" arrives as a space."""
    assert row.ended_at is not None
    return f"{row.ended_at.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}_{row.id}"


_TIME: TypeAdapter[datetime] = TypeAdapter(datetime)


def before_cursor(
    before: Annotated[
        str | None,
        Query(
            description="the previous page's `next`: the episodes listed after it. A time alone "
            "gives the episodes that ended before it."
        ),
    ] = None,
) -> repo.Cursor | None:
    """``before`` on the episode listings: a page's ``next``, or a time alone, as the cursors were
    until 0.2.0. Anything else is the client's error, a 422 like any bad parameter's."""
    if before is None:
        return None
    time, tie, eid = before.partition("_")
    try:
        return repo.Cursor(_TIME.validate_python(time), uuid.UUID(eid) if tie else None)
    except ValueError as exc:  # pydantic's ValidationError is one too
        raise RequestValidationError(
            [{"type": "value_error", "loc": ("query", "before"),
              "msg": "not a page's cursor or a time", "input": before}]
        ) from exc  # fmt: skip


#: ``before`` on the episode listings, parsed.
Before = Annotated[repo.Cursor | None, Depends(before_cursor)]


def episode_page(conn: Any, agent: repo.Agent, track: str | None, before: repo.Cursor | None,
                 limit: int) -> dict[str, Any]:  # fmt: skip
    rows = repo.ended_episodes_of(conn, agent.id, track, before, limit + 1)
    page, more = rows[:limit], len(rows) > limit
    return {
        "episodes": [episode_summary(r, agent.slug) for r in page],
        "next": page_cursor(page[-1]) if more and page[-1].ended_at else None,
    }


@router.get("/agents/{slug}/episodes", response_model=schemas.EpisodePage)
def agent_episodes(
    request: Request,
    response: Response,
    slug: str,
    before: Before,
    track: str | None = None,
    limit: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    with request.app.state.engine.connect() as conn:
        agent = repo.agent_by_slug(conn, slug)
        if not visible(agent):
            raise HTTPException(404, "no such agent")
        assert agent is not None
        page = episode_page(conn, agent, track, before, limit)
    _cache(response, 30)
    return page


def _public_episode(request: Request, episode_id: uuid.UUID) -> tuple[repo.EpisodeRow, repo.Agent]:
    with request.app.state.engine.connect() as conn:
        row = repo.get_episode(conn, episode_id)
        agent = repo.agent_by_id(conn, row.agent_id) if row else None
    if row is None or not visible(agent) or row.status == "void":
        raise HTTPException(404, "no such episode")
    assert agent is not None
    return row, agent


@router.get("/episodes/{episode_id}", response_model=schemas.EpisodeSummary)
def episode(request: Request, response: Response, episode_id: uuid.UUID) -> dict[str, Any]:
    row, agent = _public_episode(request, episode_id)
    if row.status == "ended":
        response.headers["Cache-Control"] = IMMUTABLE
    else:
        _cache(response, 5)
    return episode_summary(row, agent.slug)


@router.get("/episodes/{episode_id}/frames", response_model=schemas.FramesDoc)
async def episode_frames(
    request: Request,
    response: Response,
    episode_id: uuid.UUID,
    start: int = Query(0, ge=0, alias="from"),
    limit: int = Query(200, ge=1, le=200),
) -> dict[str, Any]:
    row, _ = await anyio.to_thread.run_sync(_public_episode, request, episode_id)
    if row.status != "ended":
        raise HTTPException(404, "replays open once the episode has ended")
    doc = await frames_document(row, start, limit)
    response.headers["Cache-Control"] = IMMUTABLE
    return doc


@router.get("/episodes/{episode_id}/replay", response_model=schemas.ReplayDoc)
async def episode_replay(
    request: Request,
    response: Response,
    episode_id: uuid.UUID,
    start: int = Query(0, ge=0, alias="from"),
    limit: int = Query(200, ge=1, le=200),
    v: str | None = Query(
        None,
        description="the site's release: frames are cached for good, so a release that builds "
        "them differently asks for them by its own",
    ),
) -> dict[str, Any]:
    """The frames with every card's id and each action's outcome: a play's scoring events,
    a cash out's money, changed hand levels."""
    row, _ = await anyio.to_thread.run_sync(_public_episode, request, episode_id)
    if row.status != "ended":
        raise HTTPException(404, "replays open once the episode has ended")
    doc = await frames_document(row, start, limit, replay)
    response.headers["Cache-Control"] = IMMUTABLE
    return doc


@router.get("/episodes/{episode_id}/tape", response_model=schemas.TapeDoc)
def episode_tape(request: Request, response: Response, episode_id: uuid.UUID) -> dict[str, Any]:
    row, _ = _public_episode(request, episode_id)
    if row.status != "ended":
        raise HTTPException(404, "the tape is published once the episode has ended")
    response.headers["Cache-Control"] = IMMUTABLE
    return tape_document(row)


@router.get("/catalog", response_model=schemas.Catalog)
def get_catalog(response: Response) -> dict[str, Any]:
    # A day at the edge, where each release invalidates it; minutes in browsers.
    response.headers["Cache-Control"] = "public, max-age=300, s-maxage=86400"
    return {"engine_version": ENGINE_VERSION, **catalog()}
