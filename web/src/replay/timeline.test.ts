import { describe, expect, it } from "vitest";
import type { DiscardEvent, ReplayFrame } from "../api/client";
import fixtures from "./fixtures.json";
import { locate, sceneOf, ZONES } from "./scene";
import { atRest, buildTimeline, discardPopups, type Beat } from "./timeline";

// Real frames from jackdaw's smart agent on seed SAMPLE42 (api/src/arena/engine/replay.py):
// each entry is a frame and the one its action leads to.
const pairs = fixtures as unknown as Record<string, [ReplayFrame, ReplayFrame]>;
const timeline = (name: string): [Beat[], ReplayFrame, ReplayFrame] => {
  const [prev, next] = pairs[name]!;
  return [buildTimeline(prev, next), prev, next];
};

describe("timelines", () => {
  it("end on the next frame's scene, whatever the action", () => {
    for (const [prev, next] of Object.values(pairs)) {
      const beats = buildTimeline(prev, next);
      expect(atRest(beats.at(-1)!.scene)).toEqual(sceneOf(next));
      expect(beats.every((b) => b.ms > 0)).toBe(true);
    }
  });

  it("play a hand: into play, every event in turn, the total, then the score", () => {
    const [beats, prev, next] = timeline("play");
    const play = prev.outcome!.play!;
    // The played cards leave the hand for the play area, in play order.
    const inPlay = beats.find((b) => b.scene.zones.play.length > 0)!.scene;
    expect(inPlay.zones.play.map((s) => s.card.id)).toEqual(play.played);
    expect(inPlay.zones.hand.some((s) => play.played.includes(s.card.id))).toBe(false);
    // The sidebar follows each event's running chips and mult.
    const shown = beats.filter((b) => b.scene.hud.hand).map((b) => [b.scene.hud.hand!.chips, b.scene.hud.hand!.mult]);
    expect(shown).toEqual(expect.arrayContaining(play.events.map((e) => [e.hand_chips, e.hand_mult])));
    // A joker's effect pops up on the joker, and the scoring cards lift.
    const joker = play.events.find((e) => e.kind === "joker")!;
    const jokerBeat = beats.find((b) => b.scene.popups.some((p) => p.card === joker.card && p.tone === "mult"))!;
    expect(jokerBeat.scene.popups).toMatchObject([{ card: joker.card, text: `+${joker.mult} Mult`, tone: "mult" }]);
    expect(jokerBeat.scene.zones.play.filter((s) => s.raised).map((s) => s.card.id)).toEqual(play.scoring);
    // The total, then the round's score.
    expect(beats.some((b) => b.scene.banner === `${play.hand}: ${next.last_score!.total}`)).toBe(true);
    // Then the played cards fade out, and the next frame has none in play.
    expect(beats.at(-2)!.scene.zones.play.every((s) => s.leaving)).toBe(true);
    expect(beats.at(-2)!.scene.hud.score).toBe(next.chips);
    expect(beats.at(-1)!.scene.zones.play).toEqual([]);
    // Cards come in only when the moment before didn't show them. This play wins the round,
    // so the rest of the hand leaves with the played cards.
    const before = new Set(ZONES.flatMap((z) => beats.at(-2)!.scene.zones[z].map((s) => s.card.id)));
    for (const zone of ZONES) {
      for (const s of beats.at(-1)!.scene.zones[zone]) expect(Boolean(s.entering)).toBe(!before.has(s.card.id));
    }
    expect(next.phase).toBe("round_eval");
    expect(beats.at(-2)!.scene.zones.hand.every((s) => s.leaving)).toBe(true);
  });

  it("discard: the chosen cards lift, then leave", () => {
    const [beats, prev] = timeline("discard");
    const chosen = (prev.action![1] as number[]).map((i) => prev.hand[i]!.id);
    expect(beats[0]!.scene.zones.hand.filter((s) => s.raised).map((s) => s.card.id)).toEqual(chosen);
    const gone = beats[1]!.scene.zones.hand.filter((s) => s.leaving).map((s) => s.card.id);
    expect(gone).toEqual(chosen);
    expect(beats[2]!.scene.zones.hand.some((s) => chosen.includes(s.card.id))).toBe(false);
  });

  it("cash out, buy, and a planet: a banner or the card moving", () => {
    const [cash, prev] = timeline("cash_out");
    expect(cash.some((b) => b.scene.banner === `Cash out $${prev.outcome!.cash_out}`)).toBe(true);
    const [buy, shop, after] = timeline("buy");
    const bought = shop.shop.cards[shop.action![1] as number]!.id;
    expect(buy[0]!.scene.zones.shop.find((s) => s.card.id === bought)).toMatchObject({ raised: true, active: true });
    expect(locate(sceneOf(after), bought)?.zone).toMatch(/jokers|consumables/);
    const [planet, used] = timeline("level_up");
    const up = used.outcome!.level_ups![0]!;
    expect(planet.some((b) => b.scene.banner?.includes(`${up.hand} level ${up.level}`))).toBe(true);
  });

  it("discard with a Trading Card: $3 on the joker, then the card dissolves rather than drops", () => {
    const [beats, prev] = timeline("trading_card");
    const [pay, gone] = prev.outcome!.discard!.events;
    const trading = prev.jokers.find((j) => j.key === "j_trading")!.id;
    expect(pay).toMatchObject({ kind: "joker", card: trading, dollars: 3 });
    const paid = beats.find((b) => b.scene.popups.length)!;
    expect(paid.scene.popups).toMatchObject([{ card: trading, text: "$3", tone: "money" }]);
    expect(paid.scene.zones.jokers.find((s) => s.card.id === trading)?.active).toBe(true);
    // The card goes out of the run where it is, not to the discard pile.
    const dissolving = beats.map((b) => b.scene.zones.hand.find((s) => s.card.id === gone!.card)?.leaving).filter(Boolean);
    expect(dissolving.length).toBeGreaterThan(0);
    expect(new Set(dissolving)).toEqual(new Set(["dissolve"]));
  });

  it("play face-down cards: they turn over as they go into the play area", () => {
    const [beats, prev] = timeline("face_down_play");
    const down = prev.hand.filter((c) => c.face_down).map((c) => c.id);
    const revealed = prev.outcome!.play!.revealed!;
    expect(revealed.map((c) => c.id).sort()).toEqual(down.filter((id) => prev.outcome!.play!.played.includes(id)).sort());
    const inPlay = beats.find((b) => b.scene.zones.play.length > 0)!.scene.zones.play;
    expect(inPlay.every((s) => !s.card.face_down)).toBe(true);
    expect(inPlay.filter((s) => down.includes(s.card.id)).map((s) => s.card.front)).toEqual(revealed.map((c) => c.front));
  });

  it("pop a message again when it comes twice in a row, as Baseball Card's X1.5 does", () => {
    // Baseball Card boosts each Uncommon joker in turn: the same message on the same card, twice.
    const [prev, next] = pairs.play!;
    const play = prev.outcome!.play!;
    const by = prev.jokers[0]!.id;
    const x = (m: number) => ({ ...play.events.at(-1)!, kind: "joker", card: by, target: null, chips: null, mult: null, x_mult: 1.5, hand_mult: m }); // prettier-ignore
    const last = Number(play.events.at(-1)!.hand_mult);
    const twice = { ...play, events: [...play.events, x(last * 1.5), x(last * 2.25)] };
    const beats = buildTimeline({ ...prev, outcome: { ...prev.outcome!, play: twice } }, next);
    const pops = beats.flatMap((b) => b.scene.popups.filter((p) => p.card === by && p.text === "X1.5"));
    expect(pops).toHaveLength(2);
    expect(pops[0]!.at).not.toBe(pops[1]!.at);
  });

  it("word a discard's messages as the game does", () => {
    const ev = (over: Partial<DiscardEvent>): DiscardEvent => ({
      kind: "joker", card: 1, target: null, dollars: null, mult: null, x_mult: null, note: null, shattered: false, ...over,
    }); // prettier-ignore
    const text = (over: Partial<DiscardEvent>) => discardPopups(ev(over)).map((p) => p.text);
    expect(text({ dollars: 5 })).toEqual(["$5"]);
    expect(text({ mult: -1 })).toEqual(["-1 Mult"]);
    expect(text({ x_mult: 1.5 })).toEqual(["X1.5 Mult"]);
    expect(text({ x_mult: -0.01 })).toEqual(["-X0.01 Mult"]);
    expect(text({ note: "upgrade" })).toEqual(["Upgrade!"]);
    expect(text({ note: "eaten" })).toEqual(["Eaten!"]);
    expect(discardPopups(ev({ kind: "seal", note: "plus_tarot" }))).toEqual([{ card: 1, text: "+1 Tarot", tone: "tarot" }]);
  });

  it("give every card one place at a time", () => {
    for (const [prev, next] of Object.values(pairs)) {
      for (const { scene } of buildTimeline(prev, next)) {
        const seen = ZONES.flatMap((z) => scene.zones[z].map((s) => s.card.id));
        expect(new Set(seen).size).toBe(seen.length);
      }
    }
  });
});
