import { useEffect, useRef, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { useNames } from "../api/catalog";
import type { TrackInfo } from "../api/client";
import { Icon } from "../art/Icon";
import { ago } from "../lib/format";

/** What each deck changes, as the game's deck select says it. */
const DECKS: Record<string, string> = {
  b_red: "+1 discard every round",
  b_blue: "+1 hand every round",
  b_yellow: "start with an extra $10",
  b_green: "$2 per hand and $1 per discard left at the end of each round, and no interest",
  b_black: "+1 Joker slot, and −1 hand every round",
  b_magic: "start with the Crystal Ball voucher and 2 copies of The Fool",
  b_nebula: "start with the Telescope voucher, and −1 consumable slot",
  b_ghost: "Spectral cards may appear in the shop, and start with a Hex",
  b_abandoned: "no face cards in the deck",
  b_checkered: "start with 26 Spades and 26 Hearts",
  b_zodiac: "start with Tarot Merchant, Planet Merchant and Overstock",
  b_painted: "+2 hand size, and −1 Joker slot",
  b_anaglyph: "a Double Tag after each Boss Blind",
  b_plasma: "chips and mult are balanced when a hand scores, and blinds are twice the size",
  b_erratic: "every rank and suit in the deck is random",
};

/** What each stake adds to the ones below it, as the game's stake select says it. */
const STAKES: Record<number, string> = {
  1: "the base game",
  2: "the Small Blind gives no reward money",
  3: "the required score grows faster each ante",
  4: "the shop can have Eternal Jokers",
  5: "−1 discard",
  6: "the required score grows faster each ante",
  7: "the shop can have Perishable Jokers",
  8: "the shop can have Rental Jokers",
};

/** A track's deck and stake as the game names them, else from the track's own name. */
function useParts() {
  const names = useNames();
  return (t: TrackInfo) => {
    const [deck, stake] = t.name.split(", ");
    return {
      deck: names.info(t.back)?.name ?? deck ?? t.back,
      stake: names.stake(t.stake)?.name ?? stake ?? `Stake ${t.stake}`,
    };
  };
}

/** "Red Deck · White Stake": a track by its deck and stake, as the game names them. */
export function useTrackLabel() {
  const names = useNames();
  return (t: TrackInfo) => {
    const deck = names.info(t.back)?.name;
    const stake = names.stake(t.stake)?.name;
    return deck && stake ? `${deck} · ${stake}` : t.name;
  };
}

/** A track's deck, its stake's chip and its name, in a line. */
export function TrackLabel({ track }: { track: TrackInfo }) {
  const names = useNames();
  const label = useTrackLabel();
  return (
    <span className="track-label">
      <Icon atlas="centers" entry={names.info(track.back)} />
      <Icon atlas="stakes" entry={names.stake(track.stake)} />
      {label(track)}
    </span>
  );
}

/** What an open track's cell shows: ``value``, and ``label`` after the track's name for a
 * screen reader. */
export type TrackCell = { value: ReactNode; label?: string };

const chipCell = (t: TrackInfo): TrackCell => ({ value: <span className="stake-dot" data-stake={t.stake} /> });

const KEYS: Record<string, [number, number]> = {
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
  ArrowUp: [-1, 0],
  ArrowDown: [1, 0],
};

/**
 * Every track as the game lays out decks and stakes: a deck in each column, a stake in each row
 * (climbing from White Stake at the bottom to Gold Stake at the top), and in each cell a link to its
 * track (so the track is in the URL). A locked track's cell shows a
 * lock, and choosing it says what unlocks it. The grid is one tab stop: the arrow keys move in it.
 * Under it, what the chosen track's deck and stake change.
 */
export function TrackPicker({
  tracks,
  active,
  to,
  cell = chipCell,
  play = false,
}: {
  tracks: TrackInfo[];
  active: string;
  to: (key: string) => string;
  /** What an open track's cell shows: its stake's chip unless given. */
  cell?: (t: TrackInfo) => TrackCell;
  /** Say how to play the chosen track from the client. */
  play?: boolean;
}) {
  const names = useNames();
  const parts = useParts();
  const wrap = useRef<HTMLDivElement>(null);
  // /api/tracks lists them in the game's order: by deck, then by stake. The stakes climb: White
  // Stake at the bottom, Gold Stake at the top.
  const decks = [...new Set(tracks.map((t) => t.back))];
  const stakes = [...new Set(tracks.map((t) => t.stake))].sort((a, b) => b - a);
  const at = (back: string, stake: number) => tracks.find((t) => t.back === back && t.stake === stake);
  const current = tracks.find((t) => t.key === active);
  const focusable = current?.key ?? tracks.find((t) => !t.locked)?.key;
  const open = tracks.filter((t) => !t.locked).length;

  // Bring the chosen cell into view when the grid scrolls sideways (a phone).
  useEffect(() => {
    const box = wrap.current;
    const el = box?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!box || !el) return;
    const b = box.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    if (r.left < b.left || r.right > b.right) box.scrollLeft += r.left + r.width / 2 - (b.left + b.width / 2);
  }, [active]);

  const move = (e: KeyboardEvent<HTMLTableElement>) => {
    const from = (e.target as HTMLElement).closest<HTMLElement>("[data-at]")?.dataset.at;
    if (!from) return;
    const [row, col] = from.split(",").map(Number) as [number, number];
    let next: [number, number] | undefined;
    if (e.key in KEYS) next = [row + KEYS[e.key]![0], col + KEYS[e.key]![1]];
    else if (e.key === "Home") next = [row, 0];
    else if (e.key === "End") next = [row, decks.length - 1];
    const el = next && e.currentTarget.querySelector<HTMLElement>(`[data-at="${next[0]},${next[1]}"]`);
    if (!el) return;
    e.preventDefault();
    el.focus();
  };

  return (
    <div className="track-picker">
      <p className="muted small track-progress">
        {open} of {tracks.length} {tracks.length === 1 ? "track" : "tracks"} unlocked. A win opens the next
        stake for its deck, as in the game. <Link to="/docs#tracks">How tracks unlock</Link>
      </p>
      <nav aria-label="Tracks">
        <div className="table-wrap" ref={wrap}>
          <table className="track-grid" onKeyDown={move}>
            <thead>
              <tr>
                <td className="corner" />
                {decks.map((back) => {
                  const deck = parts(tracks.find((t) => t.back === back)!).deck;
                  return (
                    <th key={back} scope="col" title={deck}>
                      <span className="head">
                        <Icon atlas="centers" entry={names.info(back)} />
                        <span aria-hidden="true">{deck.replace(/ Deck$/, "")}</span>
                        <span className="sr-only">{deck}</span>
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {stakes.map((s, row) => (
                <tr key={s}>
                  <th scope="row">
                    <span className="head">
                      <Icon atlas="stakes" entry={names.stake(s)} />
                      {parts(tracks.find((t) => t.stake === s)!).stake}
                    </span>
                  </th>
                  {decks.map((back, col) => {
                    const t = at(back, s);
                    if (!t) return <td key={back} />;
                    const { deck, stake } = parts(t);
                    const c = t.locked ? null : cell(t);
                    const name = `${deck}, ${stake}`;
                    return (
                      <td key={back}>
                        <Link
                          to={to(t.key)}
                          className={t.locked ? "track-cell locked" : "track-cell"}
                          data-at={`${row},${col}`}
                          tabIndex={t.key === focusable ? 0 : -1}
                          title={t.locked ? `${name}: locked` : name}
                          aria-label={t.locked ? `${name}, locked` : `${name}${c?.label ? `: ${c.label}` : ""}`}
                          aria-current={t.key === active ? "page" : undefined}
                        >
                          {c ? c.value : <Lock />}
                        </Link>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </nav>
      {current && <TrackSummary track={current} play={play} />}
    </div>
  );
}

function TrackSummary({ track, play }: { track: TrackInfo; play: boolean }) {
  const parts = useParts();
  const { deck, stake } = parts(track);
  const deckDoes = DECKS[track.back];
  const stakeDoes = STAKES[track.stake];
  const by = track.unlocked_by;
  return (
    <div className="track-summary">
      <p className="track-title">
        <TrackLabel track={track} />
        {track.locked && (
          <span className="badge locked-badge">
            <Lock /> Locked
          </span>
        )}
      </p>
      {(deckDoes || stakeDoes) && (
        <p className="small">
          {deckDoes && (
            <>
              <strong>{deck}:</strong> {deckDoes}.{" "}
            </>
          )}
          {stakeDoes && (
            <>
              <strong>{stake}:</strong> {stakeDoes}
              {track.stake > 2 ? ", with every stake below it" : ""}.
            </>
          )}
        </p>
      )}
      {track.locked ? (
        track.unlock && (
          <p className="small">
            <strong>To unlock:</strong> {track.unlock.replace(/^A /, "a ").replace(/\.$/, "")}, by an agent on
            the leaderboards.
          </p>
        )
      ) : by ? (
        <p className="small muted">
          Unlocked {track.unlocked_at ? `${ago(track.unlocked_at)} ` : ""}by{" "}
          <Link to={`/agents/${by.agent.slug}`}>{by.agent.name}</Link>'s{" "}
          <Link to={`/episodes/${by.episode}`}>winning run</Link>.
        </p>
      ) : (
        track.unlock && track.unlock !== "Open from the start." && <p className="small muted">{track.unlock}</p>
      )}
      {!track.locked && (
        <p className="muted small">
          {runRule(track)}
          {play && (
            <>
              {" "}
              Play it with <code>ArenaEnv(track="{track.key}")</code>.
            </>
          )}
        </p>
      )}
    </div>
  );
}

function Lock() {
  return (
    <svg className="lock" aria-hidden="true" viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
      <path d="M8 1a3.5 3.5 0 0 0-3.5 3.5V7H4a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V8a1 1 0 0 0-1-1h-.5V4.5A3.5 3.5 0 0 0 8 1Zm2 6H6V4.5a2 2 0 1 1 4 0V7Z" />
    </svg>
  );
}

/** The track's rule, in a line. */
export function runRule(t: TrackInfo): string {
  const steps = t.max_steps.toLocaleString("en");
  return t.end_on_win
    ? `A run ends with a win, a loss, or after ${steps} actions.`
    : `A run ends with a loss or after ${steps} actions.`;
}
