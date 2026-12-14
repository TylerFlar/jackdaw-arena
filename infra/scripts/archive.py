"""Write the archived Arena's static files from a copy of its database.

The Arena closed on December 13, 2026. Its site is now static: the SPA built with ARENA_ARCHIVE=1
reads these files in place of the API (web/src/api/archive.ts). This runs the API itself against a
local copy of the database, so every file is exactly what the API served:

    <out>/data/version.json, tracks.json, catalog.json
    <out>/data/leaderboard/<track>.json          each open track's board
    <out>/data/agents/<slug>.json                each listed agent's page
    <out>/data/agents/<slug>/episodes.json.gz    its ended runs, newest first, as the API paged them
    <out>/data/episodes/<id[:2]>.json.gz         every ended run's summary, by id
    <out>/data/replays/<id>.json.gz              the replay (its 200-frame pages) of each agent's
                                                 best run on each track
    <downloads>/tapes-<slug>.jsonl.gz            every ended run's tape, one per line

usage (from api/):
    uv run python ../infra/scripts/archive.py --db postgresql+psycopg://.../arena_export \
        --out ../../arena-archive/site/data --downloads ../../arena-archive/downloads
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from arena.main import create_app
from arena.settings import Settings
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

REPLAY_PAGE = 200


def write(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()
    if path.suffix == ".gz":
        body = gzip.compress(body, compresslevel=9, mtime=0)
    path.write_bytes(body)


def get(client: TestClient, url: str, **params: Any) -> Any:
    r = client.get(url, params=params)
    if r.status_code != 200:
        raise LookupError(f"{url} {params}: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def best(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """The run a leaderboard would show off: a win, then the most blinds, then the furthest ante;
    the earliest of equals."""

    def key(e: dict[str, Any]) -> tuple:
        f = e["final"] or {}
        return (bool(f.get("won")), f.get("rounds_beaten") or 0, f.get("ante_reached") or 0)

    top = max(key(e) for e in runs)
    return min((e for e in runs if key(e) == top), key=lambda e: e["ended_at"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="SQLAlchemy URL of the database copy")
    ap.add_argument("--out", type=Path, required=True, help="the site's data/ directory")
    ap.add_argument("--downloads", type=Path, required=True, help="where the tape bundles go")
    ap.add_argument("--skip-tapes", action="store_true")
    ap.add_argument("--max-replays", type=int, default=None, help="for a trial run")
    args = ap.parse_args()

    settings = Settings(env="dev", db="postgres", database_url=args.db, role="local", baselines_s=0)
    engine = create_engine(args.db)
    client = TestClient(create_app(settings, engine=engine), raise_server_exceptions=True)
    out: Path = args.out

    version = get(client, "/api/version")
    write(out / "version.json", version)
    tracks = get(client, "/api/tracks")
    write(out / "tracks.json", tracks)
    write(out / "catalog.json", get(client, "/api/catalog"))
    open_tracks = [t["key"] for t in tracks if not t.get("locked")]
    for key in open_tracks:
        write(out / "leaderboard" / f"{key}.json", get(client, "/api/leaderboard", track=key))
    print(f"boards: {len(open_tracks)} of {len(tracks)} tracks", flush=True)

    with engine.connect() as conn:
        slugs = [r[0] for r in conn.execute(text("SELECT slug FROM agents ORDER BY created_at"))]
    shards: dict[str, dict[str, Any]] = defaultdict(dict)
    listed: dict[str, list[dict[str, Any]]] = {}
    for slug in slugs:
        try:
            page = get(client, f"/api/agents/{slug}")
        except LookupError:
            print(f"agent {slug}: not listed, skipped", flush=True)
            continue
        write(out / "agents" / f"{slug}.json", page)
        runs: list[dict[str, Any]] = []
        before = None
        while True:
            params: dict[str, Any] = {"limit": 100, **({"before": before} if before else {})}
            doc = get(client, f"/api/agents/{slug}/episodes", **params)
            runs.extend(doc["episodes"])
            before = doc["next"]
            if not before:
                break
        write(out / "agents" / slug / "episodes.json.gz", runs)
        for e in runs:
            shards[e["id"][:2]][e["id"]] = e
        listed[slug] = runs
        print(f"agent {slug}: {len(runs)} runs", flush=True)
    for prefix, episodes in shards.items():
        write(out / "episodes" / f"{prefix}.json.gz", episodes)
    print(f"summaries: {sum(len(s) for s in shards.values())} in {len(shards)} shards", flush=True)

    chosen = []
    for runs in listed.values():
        by_track: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for e in runs:
            by_track[e["track"]].append(e)
        chosen += [best(rs)["id"] for rs in by_track.values()]
    chosen = chosen[: args.max_replays]
    t0, failed = time.monotonic(), []
    for n, eid in enumerate(chosen, 1):
        pages, start = [], 0
        try:
            while True:
                doc = get(
                    client,
                    f"/api/episodes/{eid}/replay",
                    **{"from": start, "limit": REPLAY_PAGE, "v": version["arena"]},
                )
                pages.append(doc)
                start += REPLAY_PAGE
                if start >= doc["total"]:
                    break
        except LookupError as exc:
            failed.append(eid)
            print(f"replay {eid}: {exc}", file=sys.stderr, flush=True)
            continue
        write(out / "replays" / f"{eid}.json.gz", pages)
        if n % 25 == 0 or n == len(chosen):
            print(f"replays: {n}/{len(chosen)} ({time.monotonic() - t0:.0f}s)", flush=True)
    print(f"replays: {len(chosen) - len(failed)} written, {len(failed)} failed", flush=True)

    if args.skip_tapes:
        return
    args.downloads.mkdir(parents=True, exist_ok=True)
    for slug, runs in listed.items():
        t0 = time.monotonic()
        path = args.downloads / f"tapes-{slug}.jsonl.gz"
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as f:
            for e in runs:
                f.write(
                    json.dumps(
                        get(client, f"/api/episodes/{e['id']}/tape"),
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        size = path.stat().st_size / 1e6
        print(
            f"tapes {slug}: {len(runs)} in {time.monotonic() - t0:.0f}s, {size:.1f} MB", flush=True
        )


if __name__ == "__main__":
    main()
