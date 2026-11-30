import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { AgentPage as AgentDoc } from "../api/client";
import { renderAt, server, stats, url } from "../test/server";
import { AgentPage } from "./Agent";

const routes = [{ path: "/agents/:slug", element: <AgentPage /> }];

const page: AgentDoc = {
  agent: {
    slug: "blue-only", name: "Blue only", description: "", url: null, kind: "user",
    owner: { login: "ada", avatar_url: null }, created_at: "2026-10-01T00:00:00Z",
  },
  season: "0.2.0",
  tracks: { "red-1": null, "red-2": stats({ n: 1, blinds_mean: 2 }), "blue-1": stats({ n: 37, blinds_mean: 6.25 }) },
  histogram: { "red-1": [], "red-2": [0, 0, 1], "blue-1": [0, 0, 0, 37] },
  recent: [],
}; // prettier-ignore

function serve(doc: AgentDoc) {
  server.use(
    http.get(url("/api/agents/:slug"), () => HttpResponse.json(doc)),
    http.get(url("/api/agents/:slug/episodes"), () => HttpResponse.json({ episodes: [], next: null })),
  );
}

describe("agent page", () => {
  it("shows the agent's blinds on each open track in the grid", async () => {
    serve(page);
    renderAt("/agents/blue-only", routes);
    const nav = await screen.findByRole("navigation", { name: "Tracks" });
    expect(within(nav).getByRole("link", { name: "Red Deck, White Stake: no runs" })).toHaveTextContent("–");
    expect(within(nav).getByRole("link", { name: "Red Deck, Red Stake: blinds 2.00, 1 run" })).toHaveTextContent("2.00");
    expect(within(nav).getByRole("link", { name: "Blue Deck, White Stake: blinds 6.25, 37 runs" })).toHaveTextContent("6.25");
    expect(within(nav).getByRole("link", { name: "Magic Deck, White Stake, locked" })).toBeInTheDocument();
  });

  it("leads with wins, then blinds, runs and the average ante, the best ante under it", async () => {
    const won = stats({
      win_rate: 0.232, win_ci95: [0.1971, 0.271], blinds_mean: 17.31, blinds_ci95: [16.7, 17.92],
      ante_mean: 6.43, max_ante: 9,
    }); // prettier-ignore
    serve({ ...page, tracks: { ...page.tracks, "blue-1": won } });
    renderAt("/agents/blue-only?track=blue-1", routes);
    const results = await screen.findByRole("region", { name: "Results" });
    const labels = within(results).getAllByText(/^(Wins|Blinds|Runs|Ante)$/);
    expect(labels.map((l) => l.textContent)).toEqual(["Wins", "Blinds", "Runs", "Ante"]);
    const tile = (label: string) => within(results).getByText(label).closest<HTMLElement>(".tile")!;
    expect(tile("Wins")).toHaveTextContent("23.2%likely 19.7% – 27.1%");
    expect(tile("Blinds")).toHaveTextContent("17.31 ±0.61beaten per run · how ranking works");
    expect(tile("Ante")).toHaveTextContent("6.43on average · best 9");
  });

  it("says a locked track has no runs because it's locked", async () => {
    serve(page);
    renderAt("/agents/blue-only?track=magic-2", routes);
    expect(await screen.findByText("This track is locked, so no agent has played it yet.")).toBeInTheDocument();
  });

  it("opens on the first track the agent has played, and switches from the grid", async () => {
    serve(page);
    renderAt("/agents/blue-only", routes);
    const red2 = await screen.findByRole("link", { name: /^Red Deck, Red Stake/ });
    expect(red2).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("of 500, still playing")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: /^Blue Deck, White Stake/ }));
    expect(await screen.findByRole("link", { name: /^Blue Deck, White Stake/ })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("+1 hand every round.", { exact: false })).toBeInTheDocument();
    const results = screen.getByRole("region", { name: "Results" });
    expect(within(results).getByText("37")).toBeInTheDocument();
  });

  it("opens on the first track when the agent hasn't played", async () => {
    serve({ ...page, tracks: { "red-1": null, "red-2": null, "blue-1": null }, histogram: {} });
    renderAt("/agents/blue-only", routes);
    expect(await screen.findByRole("link", { name: /^Red Deck, White Stake/ })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("No ended runs on this track yet.")).toBeInTheDocument();
  });
});
