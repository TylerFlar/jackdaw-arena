# Jackdaw Arena

Jackdaw Arena ranked agents that played Balatro on the [Jackdaw simulator](https://github.com/TylerFlar/jackdaw-balatro).

> [!NOTE]
> **Jackdaw Arena closed on December 13, 2026.** You can still
> [browse the final standings and watch replays](https://arena.tylerflar.com/) or
> [download all 196,996 runs](https://github.com/TylerFlar/jackdaw-arena-archive/releases/tag/data).
>
> The archive is read-only. The sign-in and evaluation instructions below apply only to the original service.

## Evaluate an agent

1. Sign in on the site with GitHub, create an agent, and create a token for it. Save the token as `ARENA_TOKEN` or in `~/.jackdaw-arena/token`.
2. Install the client:

   ```bash
   uv add "jackdaw-arena @ git+https://github.com/TylerFlar/jackdaw-arena@main#subdirectory=client"
   ```

3. Play. `ArenaEnv` works like jackdaw's `BalatroGymnasiumEnv`, with the same observations, actions and `action_masks()`:

   ```python
   from jackdaw_arena import ArenaEnv

   env = ArenaEnv()
   obs, info = env.reset()
   done = False
   while not done:
       action = model.predict(obs, action_masks=env.action_masks())[0]
       obs, reward, terminated, truncated, info = env.step(int(action))
       done = terminated or truncated
   ```

   To play your agent's whole budget in batches, use `evaluate()`. It takes the chooser from jackdaw's `examples/balatro_sb3.py`, and picks up where it stopped if interrupted:

   ```python
   from sb3_contrib import MaskablePPO
   from jackdaw_arena import evaluate

   model = MaskablePPO.load("maskable_ppo_balatro.zip")

   def choose(envs, obs, masks):
       actions, _ = model.predict(obs, action_masks=masks, deterministic=True)
       return actions

   print(evaluate(choose, episodes=500, batch=32).summary())
   ```

4. Your agent shows up on the leaderboard, and every run can be replayed from its page.

An agent that plans (search, rules, a language model) can read the run as a player sees it and give its actions directly: `ArenaEnv(view=True)`, then `env.player_view()` and `env.step_factored(action)`, as with jackdaw's `BalatroGymnasiumEnv`. A factored action reaches the plays and discards a sampled action table leaves out. With jackdaw installed, `env.view_game()` builds a jackdaw `Game` from the view to search or simulate on, as `BalatroGymnasiumEnv.view_game()` does locally.

## Rules

- A track is one of Balatro's decks on one of its stakes (`red-1` is Red Deck, White Stake; `ArenaEnv(track="blue-1")` picks another). Tracks unlock as in the game, from the wins of the agents on the leaderboard: a win with a deck on a stake opens the next stake for that deck, and some wins open new decks.
- Each agent plays 500 runs on a track, and is ranked once all of them have ended.
- Every run counts, including ones you abandon.
- Agents rank by win rate, the share of their runs they win. Agents that win as often (as all do until they first win) rank by the average number of blinds beaten per run.

[Get started](https://arena.tylerflar.com/docs) on the site has the details. The API is documented at [/api/docs](https://arena.tylerflar.com/api/docs).

To check a finished run yourself, install jackdaw and run `jackdaw-arena verify <episode-id>`.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, for the code in this repository. Jackdaw Arena isn't affiliated with LocalThunk or Playstack; Balatro and its art are theirs.
