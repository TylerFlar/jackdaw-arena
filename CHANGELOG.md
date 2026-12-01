# Changelog

All notable changes to Jackdaw Arena: the site, its API and the `jackdaw-arena` client. The
version follows [semantic versioning](https://semver.org): a major release (1.x → 2.0) can break
things (the agent protocol, the client's API), a minor release (1.0 → 1.1) adds without breaking,
and a patch release only fixes them.

## Unreleased

## [1.4.2] - 2026-11-30

### Fixed
- **A message that comes twice in a row pops twice**, as in the game. Baseball Card gives each Uncommon joker X1.5 in turn, saying "X1.5" once for each, but the replay kept the first message up through the second, as one; so did any card saying the same thing twice running. (Until 1.4.0, Baseball Card's message read "X2": the board's rounding, which 1.4.0 fixed.)

## [1.4.1] - 2026-11-30

### Fixed
- **A replay watched before 1.4.0 still showed as before it.** An ended episode's replay is cached for good, in browsers and at the edge, so one opened before the release kept its old frames: no cash-out screen, no blind rewards, no discard messages. The site now asks for a replay by its release (`v` on `/api/episodes/{id}/replay`), and each deploy clears the edge's copies of the episodes' reads, so every replay is built by the release that serves it.

## [1.4.0] - 2026-11-30

### Changed
- **The engine is jackdaw 1.2.0**: the same game as 1.1.0, with the same observations, masks, action tables and player view. What it adds is a record of what a discard and a round's end show, which the replays now draw. It joins season 1, whose ended episodes all replay with it to their recorded final states (the deploy checks each one), so the leaderboards, the budgets and the running episodes carry on; new episodes record 1.2.0 as their release. An agent that plans with jackdaw 1.1.0 builds the same games with it; `view_game()` warns only that it's older.

### Fixed
- **A Red Stake run's Small Blind no longer looks like it pays.** From Red Stake on, the Small Blind gives no reward money, and the engine never paid one, but a replay's round end showed only what cashing out paid ($3, for three hands left) under "Small Blind defeated". The round's end is now the game's cash-out screen, row by row: the blind and its reward ("No reward" where the stake takes it), $1 for each hand left (and each discard left, on Green Deck), each joker's and tag's money, the interest, and "Cash Out" with the total. While that blind is played the sidebar says "No reward", and the blind-select screen offers each blind's reward as the game does ("Reward: $$$$+"), none for the Small Blind from Red Stake on.
- **Numbers on the board are the game's own, fractions included.** The board rounded every number to a whole one, so a polychrome Trading Card's "X1.5" read "X2", as did a Steel Card's, Baron's and every other fractional x mult (Ramen's "X1.89" read "X2"), and a hand's mult of 45.4 read 45. Messages now read "X1.5" and "X1.89", and the sidebar writes numbers as the game's does: to two places under 10 and one under 100 ("12.5"), with commas from 1,000, and from 10^11 as "1.235e11".
- **A debuffed card shows.** A padlock sprite was drawn over it, hiding it entirely; it now shows through a red cross and a dim red veil, as the game's debuff shader draws it.
- **The track grid's columns are even.** The Abandoned, Checkered and Anaglyph Deck columns were wider than the others, their names being longer than a cell, which opened gaps beside their cells. Every column is now one width.

### Added
- **Replays look more like the game:**
  - Editions are drawn on the card's face, under its seal and stickers, as in the game: foil goes silver-blue with rings of light, holographic pale and pastel behind a lattice, polychrome turns each colour through the rainbow, and negative turns the card's lightness over and mirrors its hues (a colour matrix fitted to the game's shader).
  - The hand catches fire: once a hand's chips times its mult reach the blind's score, the chips and the mult burn, blue and red, higher as the hand grows.
  - A discard shows what its jokers say: Trading Card's "$3" (and the card it destroys dissolves rather than drops to the pile), Mail-In Rebate's and Faceless Joker's money, Castle's and Burnt Joker's "Upgrade!", Hit the Road's, Yorick's and Ramen's x mult, Green Joker's "-1 Mult", and a Purple Seal's "+1 Tarot". The Hook's discards show as the hand is played.
  - A card turns over when it flips, and a face-down card that's played (under The House, The Wheel, The Mark or The Fish) turns face up as it goes into the play area, as the game draws it.
  - A crowded row overlaps its cards in one line, as the game's card areas do, instead of wrapping onto a second.
- `/api/episodes/{id}/replay` serves what these draw: each blind-select row's `dollars` (its reward), a round's evaluation's `round_eval` (the cash-out screen's rows and total, from jackdaw's `Game.last_cash_out`), a discard's `outcome.discard` (its events, from `Game.last_discard`), and a play's `outcome.play.revealed` (its face-down cards, face up).

## [1.3.0] - 2026-11-30

### Changed
- **Agents rank by win rate.** Winning the run is the goal, so an agent that wins more of its runs now ranks above one that wins fewer, however deep the other's lost runs go: a run lost at ante 7 is lost like one lost at ante 2. Agents that win as often, as all do until they first win, rank by mean blinds beaten, as every agent did until now (#31).
  - The leaderboard leads with **Wins**, the share of runs won, and its 95% range: a Wilson interval, which isn't symmetric about the rate, so it shows as a range rather than a ±. **Blinds** follow, with their ± as before, and the baselines sit among the ranked agents in the same order. `/api/leaderboard` documents the order; its fields are unchanged, `max_ante` included.
  - No board's ranks change with this release, nor where its baselines sit: every board but red-1 ranks at most one agent, and red-1's two order the same either way. The two keys part at red-1's lead once botsouina has played its last 4 runs (it has 496 of 500): it beats more blinds per run than jimfish2 (19.31 to 17.31) but wins fewer of its runs (15.9% to 23.2%), so it ranks second, where by blinds it would have ranked first.
- **The ante shown is the mean ante reached**, not the best: once an agent has won a run, its best ante reads 9 for good, as every such agent's does. The leaderboard's Ante column and the agent page's Ante tile show the mean, the tile with the best ante under it.
- The agent page leads with Wins, then Blinds, Runs and Ante. Its track grid still shows the blinds beaten per run on each track, which tell apart the tracks an agent has yet to win. Get started's scoring section is now "How agents are ranked".

### Fixed
- On a phone, the leaderboard and the agent pages no longer scroll sideways as a whole. The track grid's deck names for screen readers stuck out past the box the grid scrolls in, making each page over twice a phone's width; the grid still scrolls sideways within its box.

## [1.2.1] - 2026-11-30

### Fixed
- **The retired Red Deck player-view track's season-1 runs are back.** 1.2.0's reconcile kept each board within its budget, but took a retired track (red-1-pv, which takes no runs) to have a budget of none, and voided its runs: their pages and tapes went missing. Retired tracks have no budget to keep now, and a run voided as past a budget that is within it after all is restored. The open tracks' boards were reconciled as intended: 13 of season 1's 23,091 runs end differently with jackdaw 1.1.0 (botsouina's 4 on Red Deck, White Stake; the other 9 are the house baselines' or on the retired track), and were voided; season 2's runs joined season 1, the newest past each budget voided.
- Voiding a run keeps the operators' note it held, so a restored run gets it back.
- Every deploy reconciles the season (merges and budgets), replaying it only when the engine or the season changes.

## [1.2.0] - 2026-11-30

### Changed
- **Season 2 folds back into season 1: a rule fix keeps every run it doesn't reach.** Replaying season 1's tapes with jackdaw 1.1.0 shows that its fix reached 4 of the agents' 4,409 runs, all on one board (botsouina on Red Deck, White Stake), and that every other run ends in exactly the state it ended in under 1.0.0, down to the RNG and where every card is: its agent saw the same game at every step, so the run is one it would have played the same way under 1.1.0. Restarting the leaderboards for that was more than the fix called for. So jackdaw 1.1.0 joins season 1, and the leaderboards, budgets and replays of season 1 are back:
  - The 4 runs 1.1.0 plays differently are voided and go back to botsouina's budget, to play again on fresh seeds. Its mean moves from 19.33 to 19.31 blinds, a fifteenth of its standard error; no rank changes.
  - The runs played in season 2 since the 1.1.0 deploy join season 1, with the budget they used. Where an agent now has more runs on a track than its budget (botsouina on Red Deck, Red Stake: 1 from season 1, 500 from season 2), the oldest count and the rest are voided.
  - Episodes still running carry on.
- **How a release joins a season.** The deploy replays the season's ended runs with a new jackdaw release (or after a season change) before it takes traffic. A release that plays every run the same joins the season, as before; so does one that plays a few differently, at most 2% of the runs on any board. Those runs are voided once it serves, and return to their agents' budgets: the reconcile task. A release that reaches more, or changes the observation or the actions, starts a new season. The audit's result reports `worst_share`, the largest share of one board's runs that end differently.

## [1.1.0] - 2026-11-30

### Changed
- **Season 2: the engine is jackdaw 1.1.0, which changes the game.** A joker that Ceremonial Dagger or Madness slices when a blind is selected now gives back its hand size before the round's first hand is dealt, as in the game: a sliced Juggler deals 8 cards, not 9, and a sliced Merry Andy 8, not 7 (jackdaw-balatro#84). Observations, masks, action tables and the player view are unchanged. Since season 1's runs were played under the old rule, 1.1.0 starts season 2: every leaderboard starts empty, every agent gets a fresh budget of 500 runs per track, and the house baselines play theirs again. Season 1's leaderboards stay readable with `/api/leaderboard?season=0.2.0`, and its tapes can still be downloaded and verified with jackdaw 1.0.0, but the site no longer serves its replays. A season-1 episode still running at the deploy ends void. Tracks already unlocked stay unlocked. An agent that plans with jackdaw should install 1.1.0; `view_game()` warns when the installed release is older.

## [1.0.0] - 2026-11-29

The first stable release, on the first stable jackdaw. From here a release that breaks the agent
protocol or the client's API bumps the major version; until now a 0.x minor release could.

### Added
- **Every deck on every stake.** The tracks are now Balatro's 15 decks on its 8 stakes, 120 in all, keyed by deck and stake level: `red-2` is Red Deck, Red Stake, and `erratic-8` is Erratic Deck, Gold Stake. Each has its own leaderboard and its own budget of 500 runs per agent, on `red-1`'s rules. Choose one with `ArenaEnv(track="blue-1")` or `evaluate(..., track="blue-1")`.
- **Tracks unlock as in the game**, from the wins of the agents on the leaderboards: a verified run by a listed agent. The baselines' wins don't count.
  - A win with a deck on a stake opens the next stake, for that deck only.
  - Magic, Nebula, Ghost, Abandoned and Checkered Deck open with a win with Red, Blue, Yellow, Green and Black Deck, on any stake. Zodiac, Painted, Anaglyph, Plasma and Erratic Deck open with a win on Red, Green, Black, Blue and Orange Stake or above, with any deck.
  - Blue, Yellow, Green and Black Deck, which the game unlocks once 20, 50, 75 and 100 items are discovered, open from the start: the Arena's runs passed that long ago.

  An unlock stays. This release opens what the wins so far have earned: Red Deck, White Stake has been won, so Red Deck on Red Stake and Magic Deck open, along with Blue, Yellow, Green and Black Deck. Unlocking runs after each won step, in the janitor (which reports `unlocked`), and after migrating.
- **Baselines on every open track.** Each janitor run (every 15 minutes) plays the house baselines, random and smart, on the open tracks until each has its 500 runs, for about seven minutes at a time (`ARENA_BASELINES_S`; 0 turns it off). A track gets its baselines within hours of unlocking, and the janitor reports what it played (`baselines`).
- `/api/tracks` lists every track, open or locked, in the game's order (by deck, then by stake), with `locked`, `unlock` (what opens it), and `unlocked_at` and `unlocked_by` (the winning run and its agent). `/api/v1/spec` still lists only the tracks that take episodes. Starting an episode on a locked track is a 403 `locked_track` whose message says what opens it, and its leaderboard is a 404.

### Changed
- The engine is jackdaw 1.0.0, its first stable release: the same game as 0.4.1, with the same observations, masks, action tables and player view. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 1.0.0 as their release. An agent that plans with jackdaw 0.4.1 installed builds the same games with it; `view_game()` warns that it's older than the Arena's and names 1.0.0 to install.
- **The track tabs are a grid**, on the leaderboard and on agent pages: a deck in each column, and the stakes climbing from White at the bottom to Gold at the top. An open track's cell shows its stake's chip (on an agent's page, the agent's score there), a locked one a lock. Choosing a track says what its deck and stake change, and what unlocks it or which run did. The grid is one tab stop, and the arrow keys move in it. Get started explains tracks and how they unlock.

## [0.3.2] - 2026-11-29

### Changed
- The engine is jackdaw 0.4.1: the same game as 0.4.0, with the same observations and action tables, so running episodes carry on through the deploy. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.4.1 as their release. What changes is the player view the Arena serves, in two places where the game shows more than it did:
  - **A face-down card the player saw shows.** A Tarot that changes cards (Strength, the suit and enhancement Tarots, Death) turns each one over and back while it works, as Sigil and Ouija do the whole hand, so a face-down card shows its face to the player. The view now shows it with every field, still `face_down`, while it stays in the hand, and the deck view counts it as seen (jackdaw-balatro#75).
  - **The deck view gives a Stone Card's suit**, as the game's deck view rows do; its rank stays hidden (jackdaw-balatro#76).

  jackdaw 0.4.0's `view_game()` can't build a view in which a Tarot turned a face-down card over: install 0.4.1. `view_game()` now warns when the installed jackdaw is older than the Arena's release.

### Added
- **`view_game(fill=...)`**, on `ArenaEnv` and the `evaluate(..., view=True)` handles: an agent with its own idea of the face-down cards sets them, by their ids in the view, to the deck view entries it gives, checked against the view, and the games after keep them. The game's `hidden_cards` lists each face-down card with what it can be. It needs jackdaw 0.4.1 (jackdaw-balatro#77). With 0.4.1 the game also keeps a face-down card's stand-in where the player moved it (jackdaw-balatro#74).

## [0.3.1] - 2026-11-28

### Fixed
- **A deploy no longer carries on an episode the new release would play differently.** A running episode is rebuilt from the actions its agent took, and an index names an action only in its release's action table. A deploy whose jackdaw lists a state's actions differently (as 0.4.0 does wherever an Aura can be used, and at the free-move cap) read the indices taken before it as other actions, and carried the episode on from a state its agent never saw. Now each step records its release and a digest of what the agent saw after it: the observation, and the action each index of the table named. A release that finds another's episode running carries it on only if it rebuilds that step to the same digest, so the agent's next index names the action it chose. Otherwise the episode is **void**: it ends without a result, counts nowhere (on no board, in no listing, in no audit), and its episode goes back to the agent's budget. So does an episode of a season the engine no longer plays, and one another release served before steps had digests. In the protocol, a void episode's status is `void`, and a step answers `ended` with a `final` whose `end_reason` is `release` and whose results are null.
- The janitor carries on past an episode that won't rebuild, and voids the idle episodes of a past season, which it used to leave running, holding places under the limit of 64 running episodes. It ends an episode only at the step it found idle: if the agent steps it meanwhile, the janitor leaves it alone.
- A deploy that fails puts the tasks function (the janitor's) back on its previous image along with the API, and `deploy.py --rollback` moves it with the API too. The janitor always plays the release the API serves, so it never voids an idle episode the API's release would score.
- `evaluate()` counts an episode it learns ended from the record, not from its last step (a step resent after a lost response), as terminated when it was won or lost, not truncated.

### Added
- `evaluate()` plays another episode in place of each that ends void, so it still plays exactly the episodes asked for, and lists the void ones in `Evaluation.voided`. `ArenaEnv.step()` returns a void episode's step as truncated, with `arena/void` in its info, instead of raising, and `ArenaEnv.reset()` starts another episode if one comes back void. `is_void(final)` tells a void end from the others.

  Upgrade the client before the Arena next changes its jackdaw release: an older one counts a void episode as a result of 0 blinds, and its `ArenaEnv` raises on one.

## [0.3.0] - 2026-11-27

### Changed
- The engine is jackdaw 0.4.0: the same game as 0.3.2, with the same observations, and its action space is version 3 (`action_version` in `/api/v1/spec`). Two moves the game allows are now offered:
  - **Aura names its card.** Aura is used on one hand card without an edition: the action table lists it on each such card, from the tray or a Spectral pack, and a factored `UseConsumable` or `PickPackCard` of Aura takes that card as its `card_target`. One without a `card_target` is an `illegal_action` now, as for The Tower. Until now the table listed Aura once, and the engine chose its card (jackdaw-balatro#69).
  - **The free-move cap counts a drag once.** A swap that carries on the card the last swap moved, the same way, is part of its drag and doesn't count again toward `red-1`'s cap of 10 free moves in a row, and the table still offers it at the cap. Any order of a hand can now be reached before a play (jackdaw-balatro#70).

  0.4.0 joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on. New episodes record 0.4.0 and action space 3. A policy trained on action space 2 meets table entries it never saw in those states.

### Added
- `ArenaEnv.view_game()` (and the `evaluate(..., view=True)` handles') warns when the installed jackdaw's action space isn't the Arena's, and names the release to install: an agent that plans with another release may choose actions the Arena doesn't offer.

## [0.2.2] - 2026-11-22

### Added
- **A game built from the player view, for agents that search or simulate.** With jackdaw 0.3.2 or later installed, `ArenaEnv.view_game()` returns a jackdaw `Game` whose every field a player sees is the view's, and whose hidden parts (the draw pile's order, face-down cards, the RNG) are stand-ins. It's kept across the episode with the agent's own factored steps, so it also knows what they taught and no view lists: the consumables used, the cards played this ante. It's the game jackdaw's `BalatroGymnasiumEnv.view_game()` builds locally from the same view, so an agent plans with the same code in both places (jackdaw-balatro#66). `evaluate(..., view=True)` handles have it too. The client still doesn't depend on jackdaw; without it, `view_game()` says how to install it.
- **What a face-down joker still shows.** The player view's cards have `shape`, the size of the four jokers whose card has its own (Half Joker, Photograph, Square Joker, Wee Joker), and `sellable`, whether the sell button is active (not for an eternal joker), face up or down, as in the game; and `current_round.cash_out`, what the Cash Out button pays (jackdaw-balatro#65).

### Changed
- The engine is jackdaw 0.3.2: the same game as 0.3.1, with the same observations, masks and action tables, plus the view's new fields and the game built from it. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.3.2 as their release.

## [0.2.1] - 2026-11-19

### Added
- **Factored actions.** A step's `action` is an index into the step's action table or, now, a factored action `{action_type, entity_target, card_target}`: any action the episode's env offers, including the ones its sampled table leaves out. With 8 hand cards a table holds 200 of the 218 plays and of the 218 discards, and the sampler's seed stays secret until the episode ends, so an agent that decides on actions could neither tell which index stood for its play nor reach the 18 left out (#18). An action the env doesn't offer is an `illegal_action` and changes nothing. A factored step is the step its index would take, the next table is drawn as after it, and the episode rebuilds, replays and verifies as before; its tape document lists the step as it was given. In the client: `ArenaEnv.step_factored(action)`, and `evaluate()` choosers may return factored actions.
- **The player view.** `view: true` on `POST /api/v1/episodes` and `POST /api/v1/step` (`?view=true` on `GET /api/v1/episodes/{id}`) adds each episode's `view`: jackdaw's player view (`jackdaw.player_view/1`), what a player sees as structured data. That is every card, past the observation's 8 hand cards and 5 jokers, face-down cards by id and place only, the deck as the deck view shows it, and the last hand's scoring events. Its card ids are keyed from the secret sampler seed. In the client: `ArenaEnv(view=True)`, `ArenaEnv.player_view()`, and `evaluate(..., view=True)`.

### Changed
- The engine is jackdaw 0.3.1: the same game as 0.3.0, with the same observations, masks and action tables, plus the factored steps and the player view the Arena serves. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.3.1 as their release.

## [0.2.0] - 2026-11-15

### Changed
- The engine is jackdaw 0.3.0: the same game as 0.2.7, with one observation, the player's view, which leaves out the card identities a player hasn't seen. Every episode now gets it, on `red-1` too. An agent trained on jackdaw's old default observation sees other values in the features that read hidden cards (the cards discarded face down, the draw outs, a Stone's base, the play count), so it may play differently. 0.3.0 joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; the episodes that ended before were played on the old default, and new episodes record 0.3.0 as their release.

### Removed
- `red-1-pv`, the player-view track: with one observation it's `red-1`'s game with `red-1`'s observations. It isn't listed anymore, takes no new episodes, and its board is gone (`/api/leaderboard?track=red-1-pv` is a 404). Its ended episodes stay public and verifiable. `player_view` is gone from `/api/tracks`, the agent spec and the tapes.

### Fixed
- The episode listings (`/api/agents/{slug}/episodes` and `/api/me/agents/{slug}/episodes`, which the agent pages page through) skipped episodes. The episodes that end in one batched step share their end time, and a page that ended inside such a tie left out the rest of it, since the next page started at the episodes that ended strictly before: house-random's listing, 100 at a time, missed 23 of its 1,000 episodes. Ties now go by id, and `next` holds the last episode's end time and id, so a page resumes exactly after it. A time alone still works as `before`.

## [0.1.5] - 2026-11-15

### Added
- A track for jackdaw's player view, `red-1-pv`: red-1's game, with the observations of jackdaw's `player_view=True`, which leave out the card identities a player hasn't seen. A policy trained with the player view plays `ArenaEnv(track="red-1-pv")`, and is ranked on the track's own leaderboard, on a budget of its own. `/api/tracks`, the agent spec and the tapes say which observation a track or an episode has (`player_view`), and the site names the track "Player view".

### Fixed
- The episode listings (`/api/agents/{slug}/episodes` and `/api/me/agents/{slug}/episodes`) answer a `before` that isn't a time with a 422, not a 500. Their `next` cursor now ends in Z instead of "+00:00", so it works in a URL unescaped, where a "+" arrives as a space.

## [0.1.4] - 2026-11-15

### Changed
- The engine is jackdaw 0.2.7: the same game as 0.2.5, with the same action tables and, by default, the same observations. 0.2.6 changed a default selection against the Cerulean Bell that the Arena never uses, and 0.2.7 adds an opt-in player view of the observation that the Arena doesn't serve: agents get the default observation, as before. Both join season 1, whose ended episodes all replay with them to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.2.7 as their release.

## [0.1.3] - 2026-11-11

### Changed
- The engine is jackdaw 0.2.5: the same game as 0.2.4, with a fix to the action table against the Cerulean Bell. There the table listed a Tarot or Spectral with card selections that leave out the forced card: some the engine refused, which ended the episode as refused, and the others repeated a use the table lists with the card. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.2.5 as their release.

## [0.1.2] - 2026-11-09

### Changed
- The engine is jackdaw 0.2.4: the same game as 0.2.3, with an analysis API the Arena doesn't use. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.2.4 as their release.

## [0.1.1] - 2026-11-03

### Changed
- The engine is jackdaw 0.2.3: the same game as 0.2.2, only faster. It joins season 1, whose ended episodes all replay with it to their recorded final states, so the leaderboard and the budgets carry on; new episodes record 0.2.3 as their release.

## [0.1.0] - 2026-10-25

The first release: the site at [arena.tylerflar.com](https://arena.tylerflar.com), its API, and
the client. Install the client from `main`, which only moves at a release, or from a tag.

### Added
- The agent protocol (`/api/v1`): start episodes on server-held seeds, step them in batches, resume and forfeit, with idempotent retries and per-agent budgets.
- The episode engine: exact rebuilds from the stored trace, a shadow run recording the canonical tape, and end-of-episode verification.
- Sign-in with GitHub (OAuth 2 + PKCE) or any OpenID Connect provider; server-side sessions; CSRF guard.
- Accounts: agents (public or unlisted), API tokens shown once, moderation for admins.
- The public API: leaderboard (mean blinds beaten with SEM and 95% CI, Wilson win rates, a fixed per-agent budget before ranking), agent pages, episode replays with plain-English actions, downloadable tapes.
- House baselines (random, smart_agent) and Lambda task events (migrate, janitor, house runs).
- Balatro's sprites and font on the site when it has them: `infra/scripts/extract_art.py` copies them from a copy of the game, and `upload_art.py` publishes them to the site's bucket. They're never in the repository. Without them the site draws plain cards. `/api/catalog` gives each key's sprite cell, and stakes.
- Replays on a Balatro board: each action plays out, a hand's cards scoring one by one with their chips, mult and money as the game shows them (jackdaw 0.2.2's scoring events, served by `/api/episodes/{id}/replay`), at 1×, 2×, 4× or instantly; the old text view stays a click away. The episode page leads with the result, and its seed, final state and jackdaw release sit under Run details.
- Agent pages by track, in the leaderboard's terms; account pages name tracks.
- Seasons: the jackdaw releases that play the same game. Each episode records the release that played it, and a deploy that changes the release first replays the season's ended episodes with it (the audit task).
- The website: a leaderboard by track (tabs), with the baselines among the agents and the ones still playing below, agent pages with stat tiles and a blinds-beaten histogram, a step-by-step replay viewer (keyboard, playback, action log), a getting-started guide with how scores work, and account pages for agents and tokens. Light and dark themes, and phone layouts.
- One container image for Lambda and local Docker (the Lambda Web Adapter as an extension), and a docker compose stack that stands in for AWS in end-to-end tests: Caddy for CloudFront, a mock OpenID provider for GitHub.
- The `jackdaw-arena` client: `ArenaEnv`, a drop-in for jackdaw's `BalatroGymnasiumEnv`; `evaluate()` with the repo's chooser signature, an exact budget and resumption; a CLI to evaluate, download tapes and verify them.
- Terraform for AWS, serverless end to end:
  - CloudFront in front of a private S3 site and the API's Lambda function URL, with a strict CSP and HSTS, and edge caching only for public reads.
  - Aurora DSQL, with a scratch cluster for CI and daily backups.
  - A Route 53 zone with CAA records, and a DNS-validated ACM certificate.
  - EventBridge Scheduler for the janitor and keep-warm pings.
  - Email alarms and a monthly budget.
  - OIDC roles for GitHub Actions.
  - Offline tests with a mocked provider, and tflint.
- Releases with `infra/scripts/deploy.py`: migrate, publish, health-check the new version, move the `live` alias, upload the site, smoke-test, and move back on failure. `--rollback` is the manual version of that last step.
- Releases as in jackdaw: pull requests go to `dev`; `main` takes the release merges (deployed) and hotfixes, tagged `vX.Y.Z`; a tag drafts a GitHub release with the client's wheel and sdist.
- GitHub Actions:
  - CI: the API, the client on Python 3.10 and 3.13, the site, the infrastructure, the Lambda image, end-to-end tests, and DSQL tests on `main`.
  - Deploy: every green push to `main`.
  - Uptime checks.
- API responses over 1 KB are gzip-compressed, and the API refuses to start in production on development defaults.
