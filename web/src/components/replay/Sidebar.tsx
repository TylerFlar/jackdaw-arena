import { motion } from "motion/react";
import type { CSSProperties } from "react";
import { useNames } from "../../api/catalog";
import { Icon } from "../../art/Icon";
import { toFloat, type Num, type Scene } from "../../replay/scene";
import { gameNum, luaNum } from "../../lib/format";
import { dollarSigns } from "./Screens";

const TITLES: Record<string, string> = {
  blind_select: "Choose your next blind",
  shop: "Shop",
  pack_opening: "Pack",
  round_eval: "Round won",
  game_over: "Game over",
};

/** A number that pops when it changes. */
function Pop({ value, className }: { value: Num; className?: string }) {
  return (
    <motion.span key={String(value)} className={className} initial={{ scale: 1.25 }} animate={{ scale: 1 }}>
      {gameNum(value)}
    </motion.span>
  );
}

/** How hard the hand burns, 0 to 1: the game sets its chips and mult on fire once the hand
 * alone, chips times mult, reaches the blind's score, and the bigger the hand, the higher the
 * flames (`flame_handler`: log5 of the score, less 2, up to 10). */
export function heat(chips: Num, mult: Num, target: Num | null | undefined): number {
  const need = target == null ? 0 : toFloat(target);
  const score = toFloat(chips) * toFloat(mult);
  if (!(need > 0) || !(score >= need)) return 0;
  const intensity = Number.isFinite(score) ? Math.log(score) / Math.log(5) - 2 : 10;
  return intensity < 0.1 ? 0 : Math.min(10, intensity) / 10;
}

/** Flames over the chips or the mult box. */
function Flames() {
  return (
    <span className="flames" aria-hidden="true">
      <i />
      <i />
      <i />
      <i />
      <i />
    </span>
  );
}

/** The run's numbers, as Balatro's left column shows them. */
export function Sidebar({ scene }: { scene: Scene }) {
  const names = useNames();
  const { hud, frame: f } = scene;
  const blind = f.blind?.key ? f.blind : null;
  const reward = Number(blind?.dollars) || 0;
  const fire = hud.hand ? heat(hud.hand.chips, hud.hand.mult, blind?.chips) : 0;
  return (
    <aside className="hud" aria-label="Run">
      <div className="hud-box hud-blind">
        {blind ? (
          <>
            <Icon atlas="blinds" entry={names.info(blind.key)} />
            <div>
              <strong>{blind.name}</strong>
              <span>
                Score at least <b className="target">{gameNum(blind.chips)}</b>
              </span>
              {/* The stake took the reward (from Red Stake on, the Small Blind's): "No Reward". */}
              <span className={reward > 0 ? "reward" : "reward none"}>
                {reward > 0 ? `Reward ${dollarSigns(Math.min(reward, 8))}` : "No reward"}
              </span>
            </div>
          </>
        ) : (
          <strong>{TITLES[scene.phase] ?? "Blind"}</strong>
        )}
      </div>
      <div className="hud-box hud-score">
        <span className="k">Round score</span>
        <Pop value={hud.score} className="score-n" />
      </div>
      <div
        className={fire ? "hud-box hud-hand on-fire" : "hud-box hud-hand"}
        style={fire ? ({ "--heat": fire.toFixed(3) } as CSSProperties) : undefined}
      >
        <span className="hand-name">
          {hud.hand ? hud.hand.name : " "}
          {hud.hand && <small> lvl.{luaNum(hud.hand.level)}</small>}
        </span>
        <span className="chips-mult">
          <span className="burn chips-burn">
            {fire > 0 && <Flames />}
            <Pop value={hud.hand?.chips ?? 0} className="chips" />
          </span>
          <span className="times">X</span>
          <span className="burn mult-burn">
            {fire > 0 && <Flames />}
            <Pop value={hud.hand?.mult ?? 0} className="mult" />
          </span>
        </span>
      </div>
      <div className="hud-pair">
        <div className="hud-box">
          <span className="k">Hands</span>
          <Pop value={hud.hands} className="hands" />
        </div>
        <div className="hud-box">
          <span className="k">Discards</span>
          <Pop value={hud.discards} className="discards" />
        </div>
      </div>
      <div className="hud-box hud-money">
        <Pop value={`$${hud.dollars}`} className="money" />
      </div>
      <div className="hud-pair">
        <div className="hud-box">
          <span className="k">Ante</span>
          <b>{hud.ante}/8</b>
        </div>
        <div className="hud-box">
          <span className="k">Round</span>
          <b>{hud.round}</b>
        </div>
      </div>
      {f.tags.length > 0 && (
        <div className="hud-tags" aria-label="Tags">
          {f.tags.map((t, k) => (
            <span key={k} title={t.name}>
              <Icon atlas="tags" entry={names.info(t.key)} />
            </span>
          ))}
        </div>
      )}
    </aside>
  );
}
