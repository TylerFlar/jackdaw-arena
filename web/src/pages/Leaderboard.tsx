import { Link, useSearchParams } from "react-router";
import { ARCHIVE } from "../api/archive";
import type { BoardRow, Leaderboard } from "../api/client";
import { useLeaderboard, useTracks } from "../api/hooks";
import { TrackPicker } from "../components/TrackPicker";
import { ago, fixed, interval, pct } from "../lib/format";

const RANK_HELP =
  "Agents rank by wins, the share of runs won, then by blinds, the average beaten per run. The figures after them are 95% ranges.";

export function LeaderboardPage() {
  const [params] = useSearchParams();
  const { data: tracks } = useTracks();
  const track = params.get("track") ?? tracks?.[0]?.key ?? "red-1";
  const locked = Boolean(tracks?.find((t) => t.key === track)?.locked);
  // The first track is open, so its board loads alongside the tracks; another waits to be known
  // open, since a locked track has no board.
  const known = tracks !== undefined || !params.has("track");
  const { data: board, isLoading, error, isPlaceholderData } = useLeaderboard(track, known && !locked);

  return (
    <>
      <h1>Leaderboard</h1>
      {tracks && <TrackPicker tracks={tracks} active={track} to={(key) => `/?track=${encodeURIComponent(key)}`} play={!ARCHIVE} />}
      {locked ? (
        <section className="panel" aria-label="Standings">
          <p className="muted">
            {ARCHIVE
              ? "This track was never unlocked, so it has no leaderboard."
              : "This track is locked, so it has no leaderboard yet."}
          </p>
        </section>
      ) : (
        <>
          {error && <p className="error">The leaderboard couldn't load. Try again in a moment.</p>}
          {isLoading && <p className="muted">Loading…</p>}
          {board && <Standings board={board} dim={isPlaceholderData} />}
        </>
      )}
    </>
  );
}

/** The board's order, as the API ranks it: by win rate, then by mean blinds beaten. */
const byRank = (a: BoardRow, b: BoardRow) =>
  b.stats.win_rate - a.stats.win_rate ||
  b.stats.blinds_mean - a.stats.blinds_mean ||
  a.agent.slug.localeCompare(b.agent.slug);

function Standings({ board, dim }: { board: Leaderboard; dim: boolean }) {
  // Baselines sit among the ranked agents, in rank order, so it's plain where an agent lands.
  const finished = [...board.ranked, ...board.house].sort(byRank);
  return (
    <section className="panel" aria-label="Standings" style={{ opacity: dim ? 0.5 : 1 }}>
      {board.ranked.length === 0 && (
        <p className="muted">
          {ARCHIVE ? (
            <>No agent finished its {board.k} runs here before the Arena closed.</>
          ) : (
            <>
              No agent has finished its {board.k} runs yet. <Link to="/docs">Be the first.</Link>
            </>
          )}
        </p>
      )}
      {(finished.length > 0 || board.provisional.length > 0) && (
        <div className="table-wrap">
          <table className="standings">
            <thead>
              <tr>
                <th scope="col" className="rank">
                  Rank
                </th>
                <th scope="col">Agent</th>
                <th scope="col" className="num">
                  Wins{" "}
                  <Link to="/docs#scoring" className="help" title={RANK_HELP} aria-label={`How ranking works. ${RANK_HELP}`}>
                    ?
                  </Link>
                </th>
                <th scope="col" className="num" title="Average blinds beaten per run">
                  Blinds
                </th>
                <th scope="col" className="num">
                  Runs
                </th>
                <th scope="col" className="num opt" title="Average ante reached">
                  Ante
                </th>
                <th scope="col" className="num opt">
                  Last played
                </th>
              </tr>
            </thead>
            <tbody>
              {finished.map((r) => (
                <Row key={r.agent.slug} row={r} k={board.k} />
              ))}
            </tbody>
            {board.provisional.length > 0 && (
              <tbody>
                <tr className="group">
                  <th scope="rowgroup" colSpan={7}>
                    In progress
                  </th>
                </tr>
                {board.provisional.map((r) => (
                  <Row key={r.agent.slug} row={r} k={board.k} playing />
                ))}
              </tbody>
            )}
          </table>
        </div>
      )}
    </section>
  );
}

function Row({ row, k, playing = false }: { row: BoardRow; k: number; playing?: boolean }) {
  const { agent, stats: s } = row;
  const baseline = agent.kind === "house";
  const ci = s.blinds_ci95;
  const margin = ci ? (ci[1]! - ci[0]!) / 2 : null;
  const range = `${ci ? `95% range ${interval(ci)}, ` : ""}${s.n} runs`;
  // A win rate's (Wilson) interval isn't symmetric about it, so it shows as a range, not a ±.
  const wins = Math.round(s.win_rate * s.n);
  const [lo, hi] = s.win_ci95.map((v) => (100 * v).toFixed(1));
  return (
    <tr className={baseline ? "baseline" : undefined}>
      <td className="rank">{row.rank ? <span className={`place p${Math.min(row.rank, 4)}`}>{row.rank}</span> : "–"}</td>
      <td>
        <div className="agent-cell">
          {agent.owner.avatar_url ? (
            <img className="avatar" src={agent.owner.avatar_url} alt="" />
          ) : (
            <span className="avatar" aria-hidden="true" />
          )}
          <div className="who">
            <Link to={`/agents/${agent.slug}`}>{agent.name}</Link>
            {baseline ? (
              <span>
                <span className="badge" title={agent.description || undefined}>
                  Baseline
                </span>
              </span>
            ) : (
              <span className="muted small">{agent.owner.login}</span>
            )}
          </div>
          {s.unverified > 0 && (
            <span className="badge bad" title="Runs whose replay didn't verify">
              {s.unverified} unverified
            </span>
          )}
        </div>
      </td>
      <td className="num" title={`95% range ${interval(s.win_ci95, 1, true)}, ${wins} of ${s.n} runs won`}>
        <span className="score-value">{pct(s.win_rate, s.win_rate ? 1 : 0)}</span>
        {wins > 0 && (
          <span className="margin opt">
            {" "}
            ({lo}–{hi})
          </span>
        )}
      </td>
      <td className="num" title={range}>
        {fixed(s.blinds_mean)}
        {margin != null && <span className="margin"> ±{fixed(margin)}</span>}
      </td>
      <td className="num">
        {playing ? (
          <span className="progress-cell">
            <progress value={s.n} max={k} aria-label={`${s.n} of ${k} runs`} />
            {s.n} / {k}
          </span>
        ) : (
          s.n
        )}
      </td>
      <td className="num opt">{fixed(s.ante_mean)}</td>
      <td className="num opt">{ago(s.last_played)}</td>
    </tr>
  );
}
