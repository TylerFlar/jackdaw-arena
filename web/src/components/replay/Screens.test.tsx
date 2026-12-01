import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { describe, expect, it } from "vitest";
import type { ReplayFrame } from "../../api/client";
import fixtures from "../../replay/fixtures.json";
import { sceneOf } from "../../replay/scene";
import { beatenBlind, BlindChoices, dollarSigns, RoundEval } from "./Screens";
import { heat, Sidebar } from "./Sidebar";

const pairs = fixtures as unknown as Record<string, [ReplayFrame, ReplayFrame]>;
// A real round's end (src/replay/fixtures.json): the run's blind is cleared by then.
const end = pairs.cash_out![0];
// Red Stake's Small Blind, played and beaten: it pays no reward.
const [redSmall, redEnd] = pairs.small_blind_red_stake!;

function show(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("the round's end", () => {
  it("names the blind just beaten from the blind row", () => {
    expect(end.phase).toBe("round_eval");
    expect(end.blind).toBeNull();
    expect(beatenBlind(end)).toBe("Small Blind");
    // After the boss, the whole row is defeated: the boss is the one just beaten.
    const row = end.blinds!;
    const all = { small: row.small!, big: { ...row.big!, status: "DEFEATED" }, boss: { ...row.boss!, status: "DEFEATED" } };
    expect(beatenBlind({ ...end, blinds: all })).toBe(row.boss!.name);
  });

  it("lists what cashing out pays, row by row, as the game's screen does", () => {
    show(<RoundEval frame={end} />);
    expect(screen.getByRole("heading", { name: "Small Blind defeated" })).toBeInTheDocument();
    const rows = within(screen.getByRole("list", { name: "Cash out" })).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Score at least 300");
    expect(rows[0]).toHaveTextContent("$$$");
    expect(rows[1]).toHaveTextContent("2 Remaining Hands ($1 each)");
    expect(rows[1]).toHaveTextContent("$$");
    expect(screen.getByText(`Cash Out: $${end.outcome!.cash_out}`)).toBeInTheDocument();
  });

  it("shows Red Stake's Small Blind paying nothing: the money is the hands left", () => {
    show(<RoundEval frame={redEnd} />);
    const [blind, hands] = within(screen.getByRole("list", { name: "Cash out" })).getAllByRole("listitem");
    expect(blind).toHaveTextContent("No reward");
    expect(blind).not.toHaveTextContent("$");
    expect(hands).toHaveTextContent("3 Remaining Hands ($1 each)");
    expect(screen.getByText("Cash Out: $3")).toBeInTheDocument();
  });

  it("falls back to the total for a frame without the screen's rows", () => {
    show(<RoundEval frame={{ ...end, round_eval: null }} />);
    expect(screen.getByText(`Cash out $${end.outcome!.cash_out}`)).toBeInTheDocument();
  });
});

describe("rewards", () => {
  it("offer each blind's reward, but none for a blind the stake takes it from", () => {
    const { container } = show(<BlindChoices frame={redSmall} />);
    const [small, big, boss] = container.querySelectorAll(".blind-choice");
    expect(small).not.toHaveTextContent("Reward");
    expect(big).toHaveTextContent("Reward: $$$$+");
    expect(boss).toHaveTextContent("Reward: $$$$$+");
  });

  it("read No reward on the sidebar while that blind is played", () => {
    show(<Sidebar scene={sceneOf(redSmall)} />);
    expect(screen.getByText("No reward")).toBeInTheDocument();
    show(<Sidebar scene={sceneOf(pairs.discard![0])} />);
    expect(screen.getByText("Reward $$$")).toBeInTheDocument();
  });

  it("write dollars as the game does", () => {
    expect(dollarSigns(3)).toBe("$$$");
    expect(dollarSigns(0)).toBe("");
    expect(dollarSigns(25)).toBe("$25");
  });
});

describe("the hand's flames", () => {
  it("burn once the hand alone reaches the blind's score, higher as it grows", () => {
    expect(heat(70, 4, 300)).toBe(0);
    expect(heat(80, 4, 300)).toBeGreaterThan(0);
    expect(heat(80, 4, 300)).toBeCloseTo((Math.log(320) / Math.log(5) - 2) / 10);
    expect(heat(1000, 1000, 300)).toBeGreaterThan(heat(80, 4, 300));
    expect(heat("inf", 2, 300)).toBe(1);
    expect(heat(80, 4, null)).toBe(0);
  });

  it("show on the sidebar as the hand scores", () => {
    const scene = sceneOf(redSmall);
    const { container } = show(
      <Sidebar scene={{ ...scene, hud: { ...scene.hud, hand: { name: "Full House", level: 1, chips: 90, mult: 4 } } }} />,
    );
    expect(container.querySelector(".hud-hand")).toHaveClass("on-fire");
    expect(container.querySelectorAll(".flames")).toHaveLength(2);
  });
});
