import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { board, renderAt, server, url } from "../test/server";
import { LeaderboardPage } from "./Leaderboard";

const routes = [{ path: "/", element: <LeaderboardPage /> }];

describe("leaderboard", () => {
  it("ranks agents by wins, then by blinds, with the baselines among them unranked", async () => {
    renderAt("/", routes);
    const standings = await screen.findByRole("region", { name: "Standings" });
    const [head, finished] = within(standings).getAllByRole("rowgroup");
    expect(within(head!).getAllByRole("columnheader").map((h) => h.firstChild?.textContent?.trim())).toEqual([
      "Rank", "Agent", "Wins", "Blinds", "Runs", "Ante", "Last played",
    ]); // prettier-ignore
    const rows = within(finished!).getAllByRole<HTMLTableRowElement>("row");
    // The baseline beats more blinds than ppo-big, which wins more: wins come first.
    expect(rows.map((r) => within(r).getAllByRole("link")[0]!.textContent)).toEqual(["PPO-BIG", "HOUSE-SMART", "PPO-DEMO"]);
    expect(rows.map((r) => r.cells[0]!.textContent)).toEqual(["1", "–", "2"]);
    expect(within(rows[1]!).getByText("Baseline")).toBeInTheDocument();
    // The win rate, and its 95% range: a Wilson interval, not symmetric about it.
    const [, , wins, blinds, , ante] = rows[0]!.cells;
    expect(wins).toHaveTextContent("4.0% (2.6–6.1)");
    expect(wins).toHaveAttribute("title", "95% range 2.6% – 6.1%, 20 of 500 runs won");
    expect(rows[2]!.cells[2]).toHaveTextContent(/^0%$/); // no range for an agent yet to win
    // The blinds, and their 95% margin of error: half the interval.
    expect(within(blinds!).getByText("5.90")).toBeInTheDocument();
    expect(within(blinds!).getByText("±0.30")).toBeInTheDocument();
    expect(blinds).toHaveAttribute("title", "95% range 5.60 – 6.20, 500 runs");
    // The ante is the average reached, not the best.
    expect(ante).toHaveTextContent(/^2\.08$/);
  });

  it("lists agents still playing under In progress, with how far they've got", async () => {
    renderAt("/", routes);
    const group = await screen.findByRole("rowheader", { name: "In progress" });
    const rows = within(group.closest("tbody")!).getAllByRole("row");
    expect(within(rows[1]!).getByRole("link", { name: "NEWCOMER" })).toBeInTheDocument();
    expect(within(rows[1]!).getByRole("progressbar", { name: "37 of 500 runs" })).toHaveAttribute("value", "37");
  });

  it("explains the ranking", async () => {
    renderAt("/", routes);
    const help = await screen.findByRole("link", { name: /How ranking works/ });
    expect(help).toHaveAttribute("href", "/docs#scoring");
  });

  it("lays out every track as decks by stakes, open and locked, on Red Deck, White Stake first", async () => {
    renderAt("/", routes);
    const nav = await screen.findByRole("navigation", { name: "Tracks" });
    const grid = within(nav).getByRole("table");
    // A deck in each column, a stake in each row, in the game's order.
    expect(within(grid).getAllByRole("columnheader").map((h) => h.title)).toEqual(["Red Deck", "Blue Deck", "Magic Deck"]);
    // The stakes climb: White Stake at the bottom.
    expect(within(grid).getAllByRole("rowheader").map((h) => h.textContent)).toEqual(["Green Stake", "Red Stake", "White Stake"]);
    expect(screen.getByText(/3 of 9 tracks unlocked/)).toBeInTheDocument();
    const [, , red, white] = within(grid).getAllByRole<HTMLTableRowElement>("row");
    expect(within(white!.cells[1]!).getByRole("link", { name: "Red Deck, White Stake" })).toHaveAttribute("aria-current", "page");
    expect(within(red!.cells[1]!).getByRole("link", { name: "Red Deck, Red Stake" })).toHaveAttribute("href", "/?track=red-2");
    expect(within(white!.cells[2]!).getByRole("link", { name: "Blue Deck, White Stake" })).toHaveAttribute("href", "/?track=blue-1");
    // A locked track's cell shows a lock, and still says what it is.
    const magic = within(white!.cells[3]!).getByRole("link", { name: "Magic Deck, White Stake, locked" });
    expect(magic).toHaveClass("locked");
    expect(within(red!.cells[2]!).getByRole("link", { name: "Blue Deck, Red Stake, locked" })).toBeInTheDocument();
    // What the chosen track changes, its rule, and how to play it.
    expect(screen.getByText("+1 discard every round.", { exact: false })).toBeInTheDocument();
    expect(screen.getByText(/A run ends with a win, a loss, or after 2,000 actions\./)).toBeInTheDocument();
    expect(screen.getByText('ArenaEnv(track="red-1")')).toBeInTheDocument();
  });

  it("shows another track's board from its cell, and who unlocked it", async () => {
    const asked: (string | null)[] = [];
    server.use(
      http.get(url("/api/leaderboard"), ({ request }) => {
        const track = new URL(request.url).searchParams.get("track");
        asked.push(track);
        return HttpResponse.json({ ...board, track: track ?? "red-1" });
      }),
    );
    renderAt("/", routes);
    await userEvent.click(await screen.findByRole("link", { name: "Red Deck, Red Stake" }));
    expect(await screen.findByRole("link", { name: "Red Deck, Red Stake" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Red Deck, White Stake" })).not.toHaveAttribute("aria-current");
    expect(screen.getByText("the Small Blind gives no reward money", { exact: false })).toBeInTheDocument();
    expect(screen.getByText(/^Unlocked .* by/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "winning run" })).toHaveAttribute("href", "/episodes/e-won");
    expect(screen.getByText('ArenaEnv(track="red-2")')).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Blue Deck, White Stake" }));
    expect(await screen.findByText(/once 20 items are discovered/)).toBeInTheDocument();
    expect(asked).toEqual(["red-1", "red-2", "blue-1"]);
  });

  it("says what unlocks a locked track, which has no board", async () => {
    const asked: (string | null)[] = [];
    server.use(
      http.get(url("/api/leaderboard"), ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("track"));
        return HttpResponse.json(board);
      }),
    );
    renderAt("/?track=magic-1", routes);
    const standings = await screen.findByRole("region", { name: "Standings" });
    expect(within(standings).getByText("This track is locked, so it has no leaderboard yet.")).toBeInTheDocument();
    expect(screen.getByText("Locked")).toBeInTheDocument();
    expect(screen.getByText(/a win with Red Deck, on any stake, by an agent on the leaderboards\./)).toBeInTheDocument();
    expect(screen.queryByText(/ArenaEnv\(track=/)).toBeNull();
    expect(asked).toEqual([]);
  });

  it("is one tab stop, and the arrow keys move through the grid", async () => {
    renderAt("/", routes);
    const here = await screen.findByRole("link", { name: "Red Deck, White Stake" });
    const cells = within(screen.getByRole("navigation", { name: "Tracks" })).getAllByRole("link");
    expect(cells.filter((c) => c.tabIndex === 0)).toEqual([here]);
    here.focus();
    await userEvent.keyboard("{ArrowDown}"); // the bottom row: stays
    expect(here).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("link", { name: "Blue Deck, White Stake" })).toHaveFocus();
    await userEvent.keyboard("{ArrowUp}"); // up a stake
    expect(screen.getByRole("link", { name: "Blue Deck, Red Stake, locked" })).toHaveFocus();
    await userEvent.keyboard("{End}");
    expect(screen.getByRole("link", { name: "Magic Deck, Red Stake, locked" })).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}"); // the edge: stays
    expect(screen.getByRole("link", { name: "Magic Deck, Red Stake, locked" })).toHaveFocus();
    await userEvent.keyboard("{Home}{ArrowDown}");
    expect(here).toHaveFocus();
  });

  it("explains an empty board", async () => {
    server.use(
      http.get(url("/api/leaderboard"), () => HttpResponse.json({ ...board, ranked: [], provisional: [], house: [] })),
    );
    renderAt("/", routes);
    expect(await screen.findByText(/No agent has finished its 500 runs yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Be the first." })).toHaveAttribute("href", "/docs");
    expect(within(screen.getByRole("region", { name: "Standings" })).queryByRole("table")).toBeNull();
  });
});
