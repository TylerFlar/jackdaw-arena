import { useNames } from "../../api/catalog";
import type { CashOutRow, ReplayFrame } from "../../api/client";
import { Icon } from "../../art/Icon";
import { gameNum, luaNum } from "../../lib/format";

const STATUS: Record<string, string> = {
  SELECT: "Up next",
  CURRENT: "Playing",
  UPCOMING: "Upcoming",
  DEFEATED: "Defeated",
  SKIPPED: "Skipped",
};

/** "$$$": a reward as the game writes it, one sign a dollar, or "$12" past ten. */
export function dollarSigns(n: number): string {
  return n > 10 ? `$${luaNum(n)}` : "$".repeat(Math.max(0, Math.round(n)));
}

/** The blind-select screen: small, big and boss blinds with their targets, rewards and skip
 * tags. A blind whose reward the stake takes away (from Red Stake on, the Small Blind's) shows
 * none, as in the game. */
export function BlindChoices({ frame }: { frame: ReplayFrame }) {
  const names = useNames();
  return (
    <div className="blind-choices">
      {(["small", "big", "boss"] as const).map((slot) => {
        const b = frame.blinds?.[slot];
        if (!b) return null;
        const reward = b.dollars == null ? null : Number(b.dollars);
        return (
          <div key={slot} className={`blind-choice ${(b.status ?? "").toLowerCase()}`}>
            <span className="status">{STATUS[b.status ?? ""] ?? b.status}</span>
            <Icon atlas="blinds" entry={b.key ? names.info(b.key) : undefined} />
            <strong>{b.name}</strong>
            <span>
              Score at least <b className="target">{gameNum(b.score)}</b>
            </span>
            {reward != null && reward > 0 && (
              <span className="reward">
                Reward: <b>{dollarSigns(reward)}+</b>
              </span>
            )}
            {b.tag && (
              <span className="skip">
                or skip for <Icon atlas="tags" entry={b.tag_key ? names.info(b.tag_key) : undefined} /> {b.tag}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** The blind just beaten. By the round's end the run's blind is cleared, but the blind row
 * still has the round: it's the last one defeated. */
export function beatenBlind(frame: ReplayFrame): string | null {
  if (frame.blind?.key) return frame.blind.name;
  const row = frame.blinds ?? {};
  const beaten = (["small", "big", "boss"] as const).filter((slot) => row[slot]?.status === "DEFEATED");
  return beaten.length ? (row[beaten.at(-1)!]?.name ?? null) : null;
}

/** The round's end, as the game's cash-out screen lists it: the blind beaten and its reward,
 * the money for the hands and discards left, each joker's and tag's, the interest, and what
 * Cash Out pays in all. */
export function RoundEval({ frame }: { frame: ReplayFrame }) {
  const names = useNames();
  const cash = frame.round_eval;
  const beaten = beatenBlind(frame);
  if (!cash) {
    const paid = frame.outcome?.cash_out;
    return (
      <div className="screen round-eval">
        <h3>{beaten ? `${beaten} defeated` : "Round won"}</h3>
        <p>Score {gameNum(frame.chips)}</p>
        {paid != null && <p className="money">Cash out ${luaNum(paid)}</p>}
      </div>
    );
  }
  const joker = (id: number | null | undefined) => {
    const card = frame.jokers.find((c) => c.id === id);
    return card?.key ? names.name(card.key) : "Joker";
  };
  const what = (r: CashOutRow) => {
    switch (r.kind) {
      case "blind": {
        const name = r.blind ? names.name(r.blind) : (beaten ?? "Blind");
        return (
          <>
            <Icon atlas="blinds" entry={r.blind ? names.info(r.blind) : undefined} />
            <span className="what">
              {r.saved ? (
                <span className="saved">Saved by Mr. Bones</span>
              ) : (
                <>
                  <span className="sr-only">{name}: </span>
                  Score at least <b className="target">{gameNum(r.chips ?? 0)}</b>
                </>
              )}
            </span>
          </>
        );
      }
      case "hands":
      case "discards":
        return (
          <span className="what">
            <b className={r.kind === "hands" ? "hands-n" : "discards-n"}>{luaNum(r.count ?? 0)}</b> Remaining{" "}
            {r.kind === "hands" ? "Hands" : "Discards"} (${luaNum(r.per ?? 1)} each)
          </span>
        );
      case "joker":
        return <span className="what joker-name">{joker(r.card)}</span>;
      case "tag":
        return (
          <>
            <Icon atlas="tags" entry={r.tag ? names.info(r.tag) : undefined} />
            <span className="what">{r.tag ? names.name(r.tag) : "Tag"}</span>
          </>
        );
      case "interest":
        return (
          <span className="what">
            <b className="money-n">{luaNum(r.dollars)}</b> {luaNum(r.per ?? 1)} interest per $5 ({luaNum(r.max ?? 5)} max)
          </span>
        );
      default:
        return <span className="what">{r.kind}</span>;
    }
  };
  return (
    <div className="screen round-eval cash-out">
      <h3>{beaten ? `${beaten} defeated` : "Round won"}</h3>
      <ul className="cash-rows" aria-label="Cash out">
        {cash.rows.map((r, k) => {
          const dollars = Number(r.dollars);
          return (
            <li key={k} className={`cash-row row-${r.kind}`}>
              {what(r)}
              <span className="paid" aria-label={`$${luaNum(dollars)}`}>
                {dollars > 0 ? dollarSigns(dollars) : r.kind === "blind" && !r.saved ? <span className="none">No reward</span> : ""}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="cash-total">Cash Out: ${luaNum(cash.total)}</p>
    </div>
  );
}

export function GameOver({ frame }: { frame: ReplayFrame }) {
  return (
    <div className="screen game-over">
      <h3>Game over</h3>
      <p>
        Ante {frame.ante} · Round {frame.round}
      </p>
    </div>
  );
}
