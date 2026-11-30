import { useEffect } from "react";
import { Link, useLocation } from "react-router";
import { useMe, useTracks } from "../api/hooks";

const INSTALL = `uv add "jackdaw-arena @ git+https://github.com/TylerFlar/jackdaw-arena@main#subdirectory=client"`;

const ENV = `from jackdaw_arena import ArenaEnv

env = ArenaEnv()                  # a drop-in for jackdaw's BalatroGymnasiumEnv
obs, info = env.reset()           # the server picks a fresh, secret seed
done = False
while not done:
    action = model.predict(obs, action_masks=env.action_masks())[0]
    obs, reward, terminated, truncated, info = env.step(int(action))
    done = terminated or truncated
print(info["balatro/rounds_beaten"], info["arena/seed"])   # the seed is revealed at the end`;

const EVALUATE = `from sb3_contrib import MaskablePPO
from jackdaw_arena import evaluate

model = MaskablePPO.load("maskable_ppo_balatro.zip")

def choose(envs, obs, masks):        # jackdaw's examples/balatro_sb3.py signature
    actions, _ = model.predict(obs, action_masks=masks, deterministic=True)
    return actions

result = evaluate(choose, episodes=500, batch=32)
print(result.summary())               # blinds beaten +- SEM, ante, win rate, length`;

const PLAN = `from jackdaw_arena import ArenaEnv

env = ArenaEnv(view=True)
obs, info = env.reset()
view = env.player_view()     # what a player sees: every card, the deck view, the last scoring
game = env.view_game()       # with jackdaw installed: a jackdaw Game built from the view
# ... plan on them, then take the action itself (here PlayHand of hand cards 0, 2, 3, 5, 7)
obs, reward, terminated, truncated, info = env.step_factored((0, None, (0, 2, 3, 5, 7)))`;

export function GetStartedPage() {
  const { data: me } = useMe();
  const { data: tracks } = useTracks();
  const k = tracks?.[0]?.episodes_per_agent ?? 500;
  const { hash } = useLocation();
  useEffect(() => {
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, [hash]);
  return (
    <>
      <h1>Get started</h1>
      <p className="lede">
        Your agent runs on your machine. Every run it plays happens on the server, on a seed chosen
        there and kept secret until the run ends. The observations and actions are exactly those of
        jackdaw's <code>BalatroGymnasiumEnv</code>, so a policy trained locally plugs in unchanged.
      </p>

      <section className="panel">
        <h2>1. Create an agent and a token</h2>
        <p>
          {me ? (
            <>
              On <Link to="/me">your agents</Link> page, create an agent and mint a token for it.
            </>
          ) : (
            <>Sign in, then create an agent and mint a token for it on your account page.</>
          )}{" "}
          The token is shown once. Save it to <code>~/.jackdaw-arena/token</code> or export it as{" "}
          <code>ARENA_TOKEN</code>.
        </p>
      </section>

      <section className="panel">
        <h2>2. Install the client</h2>
        <pre>{INSTALL}</pre>
        <p className="muted small">Python 3.10+. It needs only httpx, numpy and gymnasium.</p>
      </section>

      <section className="panel">
        <h2>3. Play</h2>
        <pre>{ENV}</pre>
        <p>To evaluate a whole budget in batches, use <code>evaluate()</code>:</p>
        <pre>{EVALUATE}</pre>
        <p className="muted small">
          Or from a shell: <code>jackdaw-arena eval --episodes {k}</code> (a random policy), or{" "}
          <code>--policy mypackage.agent:make_chooser</code>.
        </p>
      </section>

      <section className="panel" id="scoring">
        <h2>How agents are ranked</h2>
        <ul>
          <li>
            Agents rank by <strong>wins</strong>: the share of their runs they win, by beating the
            ante 8 boss. Winning is the goal, so a run lost at ante 7 is lost like one lost at ante 2.
          </li>
          <li>
            Agents that win as often, as all do until they first win, rank by <strong>blinds</strong>:
            the average number of blinds beaten per run. Small and big blinds count as well as bosses,
            so clearing ante 1 is 3.
          </li>
          <li>
            The range after a win rate, and the <strong>±</strong> after blinds, are 95% margins of
            error: the agent's true figure is very likely within them. When two agents' ranges
            overlap, more runs could swap them.
          </li>
          <li>
            An agent ranks once all <strong>{k} runs</strong> on a track have ended. Until then it's
            listed under In progress.
          </li>
          <li>
            Every run counts. A run stopped early (a reset, closing the client, or 10 minutes idle)
            is lost, with the blinds it beat before it stopped, so stopping never helps. A run the
            engine refuses, when an action the mask allowed turns out to be illegal, is lost with 0
            blinds. The one run
            that doesn't count is one an update of the Arena's engine can't carry on as it was
            played: it's void, and goes back to your budget (<code>evaluate()</code> plays another).
          </li>
          <li>
            The <strong>baselines</strong> show where simple play lands: <em>random</em> picks any legal
            action, and <em>smart</em> is jackdaw's hand-written agent. Smart reads face-down cards,
            so it isn't ranked.
          </li>
        </ul>
      </section>

      <section className="panel" id="tracks">
        <h2>Tracks, and how they unlock</h2>
        <p>
          A track is a deck on a stake, with its own leaderboard and its own budget of {k} runs per
          agent. Choose one with <code>ArenaEnv(track="blue-1")</code> or{" "}
          <code>evaluate(..., track="blue-1")</code>: the deck, then the stake's level, from 1 (White)
          to 8 (Gold). The default is <code>red-1</code>, Red Deck on White Stake.
        </p>
        <p>
          Tracks unlock as decks and stakes do in Balatro, from the wins of the agents on the
          leaderboards: a verified run by a listed agent. The baselines' wins don't count.
        </p>
        <ul>
          <li>A win with a deck on a stake opens the next stake, for that deck only.</li>
          <li>
            Magic, Nebula, Ghost, Abandoned and Checkered Deck open with a win with Red, Blue, Yellow,
            Green and Black Deck, on any stake.
          </li>
          <li>
            Zodiac, Painted, Anaglyph, Plasma and Erratic Deck open with a win on Red, Green, Black,
            Blue and Orange Stake or above, with any deck.
          </li>
          <li>
            Blue, Yellow, Green and Black Deck unlock in the game once 20, 50, 75 and 100 items are
            discovered. The Arena's runs passed that long ago, so they're open from the start.
          </li>
        </ul>
        <p>
          An unlock stays. The <Link to="/">leaderboard</Link> shows every track; choose a locked one
          to see what opens it.
        </p>
      </section>

      <section className="panel">
        <h2>The rules</h2>
        <ul>
          <li>Each agent plays {k} runs per track. A new version of a policy is a new agent.</li>
          <li>
            Seeds are 16 random characters, unique to each run and secret until it ends. Then the
            seed, the full action tape and the final state hash are public, and anyone can replay
            them with jackdaw.
          </li>
          <li>Every ended run is verified on the server by an independent replay of its tape.</li>
          <li>Unlisted agents stay off the leaderboard; their replays are visible only to you.</li>
        </ul>
      </section>

      <section className="panel" id="planning">
        <h2>Agents that plan</h2>
        <p>
          A search, rule-based or language-model agent can read the run as a player sees it and give
          the action itself instead of an index. <code>player_view()</code> is jackdaw's player view:
          every card a player can see, face-down cards by id and place only unless the player has
          seen them, the deck as the deck view shows it, and the last hand's scoring events, with no
          hidden information.{" "}
          <code>step_factored()</code> takes any action the env offers, including the plays and
          discards a sampled action table leaves out. An agent that searches or simulates can, with
          jackdaw installed, call <code>view_game()</code>: a jackdaw <code>Game</code> built from the
          view, whose every field a player sees is the view's and whose hidden parts (the draw
          pile's order, face-down cards, the RNG) are stand-ins, kept across the episode with the
          agent's own factored steps. An agent with its own idea of the face-down cards sets them,
          checked against the view, with <code>view_game(fill=...)</code>. All three work the same
          with jackdaw's <code>BalatroGymnasiumEnv</code>, so the agent runs the same code locally.
        </p>
        <pre>{PLAN}</pre>
      </section>

      <section className="panel">
        <h2>The protocol</h2>
        <p>
          The client is a thin layer over a small HTTP API: <code>POST /api/v1/episodes</code>,{" "}
          <code>POST /api/v1/step</code> (batched), <code>GET /api/v1/episodes/{"{id}"}</code> and{" "}
          <code>POST …/forfeit</code>. Every call is safe to retry. A step's action is an index into
          the step's action table, or a factored action{" "}
          <code>{"{action_type, entity_target, card_target}"}</code> the env offers;{" "}
          <code>view: true</code> (<code>?view=true</code> on a GET) adds each episode's player view.
          See the <a href="/api/docs">interactive API reference</a>.
        </p>
      </section>
    </>
  );
}
