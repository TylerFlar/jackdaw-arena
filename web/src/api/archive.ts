import type { EpisodeSummary, ReplayDoc } from "./client";

/** The archived site. The Arena closed on December 13, 2026, and its public pages now read the
 * static files infra/scripts/archive.py wrote from the database, in place of the API: built with
 * ARENA_ARCHIVE=1 (vite.config.ts). */
export const ARCHIVE: boolean = __ARENA_ARCHIVE__;

export const ARCHIVE_DOWNLOADS = "https://github.com/TylerFlar/jackdaw-arena-archive/releases/tag/data";

export const CLOSED_MESSAGE =
  "Jackdaw Arena is closed: this archive has its leaderboards, agents and runs, but no longer plays.";

class Missing extends Error {}

const loaded = new Map<string, Promise<unknown>>();

/** A file under /data/, parsed; a .gz one is decompressed here, since a static host serves it as
 * it is. Each is fetched once. */
function load<T>(path: string): Promise<T> {
  let p = loaded.get(path);
  if (!p) {
    p = (async () => {
      const r = await globalThis.fetch(`/data/${path}`);
      if (r.status === 404) throw new Missing(path);
      if (!r.ok || !r.body) throw new Error(`/data/${path}: HTTP ${r.status}`);
      if (!path.endsWith(".gz")) return r.json();
      return new Response(r.body.pipeThrough(new DecompressionStream("gzip"))).json();
    })();
    loaded.set(path, p);
    p.catch(() => loaded.delete(path));
  }
  return p as Promise<T>;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function notFound(message: string, error = "not_found"): Response {
  return json({ error, message }, 404);
}

const UUID = "([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})";

async function route(url: URL): Promise<Response> {
  const path = url.pathname;
  const q = url.searchParams;
  let m: RegExpMatchArray | null;

  if (path === "/auth/session") return json({ user: null });
  if (path === "/auth/providers") return json([]);
  if (path === "/api/version") return json(await load("version.json"));
  if (path === "/api/tracks") return json(await load("tracks.json"));
  if (path === "/api/catalog") return json(await load("catalog.json"));
  if (path === "/api/leaderboard") {
    return json(await load(`leaderboard/${encodeURIComponent(q.get("track") ?? "red-1")}.json`));
  }
  if ((m = path.match(/^\/api\/agents\/([^/]+)$/))) return json(await load(`agents/${m[1]}.json`));
  if ((m = path.match(/^\/api\/agents\/([^/]+)\/episodes$/))) {
    // An agent's ended runs, newest first, as the API paged them; the cursor is an offset.
    const all = await load<EpisodeSummary[]>(`agents/${m[1]}/episodes.json.gz`);
    const track = q.get("track");
    const runs = track ? all.filter((e) => e.track === track) : all;
    const start = Math.max(0, Number(q.get("before") ?? 0) || 0);
    const limit = Math.min(100, Math.max(1, Number(q.get("limit") ?? 20) || 20));
    const end = start + limit;
    return json({ episodes: runs.slice(start, end), next: end < runs.length ? String(end) : null });
  }
  if ((m = path.match(new RegExp(`^/api/episodes/${UUID}$`)))) {
    const id = m[1]!;
    const shard = await load<Record<string, EpisodeSummary>>(`episodes/${id.slice(0, 2)}.json.gz`);
    return shard[id] ? json(shard[id]) : notFound("no such episode");
  }
  if ((m = path.match(new RegExp(`^/api/episodes/${UUID}/replay$`)))) {
    let pages: ReplayDoc[];
    try {
      pages = await load<ReplayDoc[]>(`replays/${m[1]}.json.gz`);
    } catch (e) {
      if (e instanceof Missing) return notFound("This run's replay isn't in the archive.", "not_archived");
      throw e;
    }
    const start = Number(q.get("from") ?? 0);
    const page = pages.find((p) => p.start === start);
    return page ? json(page) : notFound("no such page of the replay");
  }
  return notFound(CLOSED_MESSAGE, "closed");
}

/** The API, answered from the archive's files. Anything that would change something is refused:
 * the Arena no longer plays. */
export async function archiveFetch(request: Request): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") {
    return json({ error: "closed", message: CLOSED_MESSAGE }, 410);
  }
  try {
    return await route(new URL(request.url));
  } catch (e) {
    if (e instanceof Missing) return notFound("That isn't in the archive.");
    throw e;
  }
}
