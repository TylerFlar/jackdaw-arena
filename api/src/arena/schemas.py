"""Request and response models. They define the OpenAPI document, which the web app's TypeScript
types are generated from."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_serializer

# --- agent protocol ----------------------------------------------------------------------------


class Reward(BaseModel):
    kind: Literal["sparse", "blind_progress", "shaped"] = "sparse"
    weights: dict[str, float] | None = Field(
        None, description="ShapedReward weights to override (shaped only)"
    )


class EpisodeCreate(BaseModel):
    track: str = "red-1"
    keys: list[uuid.UUID] = Field(
        min_length=1,
        max_length=64,
        description="One idempotency key per episode: resending a key returns its episode",
    )
    reward: Reward = Reward()
    view: bool = Field(False, description="return each running episode's player view")


PlayerView = dict[str, Any]
"""jackdaw's player view (``jackdaw.player_view/1``): what a player sees, as structured data,
with no hidden information. jackdaw's ``docs/api.md`` ("What a player sees") documents it."""

_VIEW_DESCRIPTION = (
    "what a player sees now (jackdaw.player_view/1, as jackdaw's Game.player_view): every card "
    "a player can see, face-down cards by id and place only unless the player has seen them, "
    "the deck as the deck view shows it, and the last hand's scoring events; when asked for"
)


class Final(BaseModel):
    """How an episode ended. The seeds are revealed once it has."""

    end_reason: str = Field(
        description="won, lost, max_steps, refused, not_ported, engine_error, forfeit, idle; or "
        "release: void, as the jackdaw release now serving would have read the episode's "
        "actions differently. A void episode has no result (null), counts nowhere, and went "
        "back to the agent's budget"
    )
    won: bool | None
    ante_reached: int | None
    rounds_beaten: int | None
    length: int
    seed: str
    rng_seed: int
    final_state_hash: str | None
    verified: bool | None
    refused: str | None = None
    not_ported: str | None = None

    @field_serializer("rng_seed")
    def _rng_seed(self, v: int) -> str:
        return str(v)  # a 63-bit integer doesn't survive a JavaScript number


class EpisodeState(BaseModel):
    id: uuid.UUID
    key: uuid.UUID
    status: str = Field(description="running, ended, or void (see Final.end_reason)")
    t: int
    obs: str | None = Field(description="base64 of 614 little-endian float32 values")
    n_actions: int = Field(description="the first n of the Discrete(500) actions are legal")
    final: Final | None = None
    view: PlayerView | None = Field(None, description=_VIEW_DESCRIPTION)


class EpisodesCreated(BaseModel):
    episodes: list[EpisodeState]


class FactoredAction(BaseModel):
    """An action of jackdaw's factored space (``FactoredAction``), given instead of an index:
    any action the episode's env offers, one its action table holds or would hold if it held
    every legal action instead of a sample. Card selections list hand indices in ascending
    order, as the table does."""

    action_type: int = Field(ge=0, le=22, description="jackdaw's ActionType, 0-22")
    entity_target: int | None = Field(None, ge=0, lt=65535)
    card_target: list[Annotated[int, Field(ge=0, lt=65535)]] | None = Field(None, max_length=16)


Action = Annotated[int, Field(ge=0, lt=65536)] | FactoredAction


class LastStep(BaseModel):
    t: int
    action: Action
    reward: float
    terminated: bool
    truncated: bool


class EpisodeResume(EpisodeState):
    last: LastStep | None = None


class StepItem(BaseModel):
    id: uuid.UUID
    t: int = Field(ge=0, description="the episode's step count before this action")
    action: Action = Field(
        description="an index into the step's action table, or a factored action the env offers"
    )


class StepRequest(BaseModel):
    steps: list[StepItem] = Field(min_length=1, max_length=256)
    view: bool = Field(False, description="return each stepped episode's player view")


class StepOutcome(BaseModel):
    id: uuid.UUID
    ok: bool
    t: int | None = None
    obs: str | None = None
    n_actions: int | None = None
    reward: float | None = None
    terminated: bool | None = None
    truncated: bool | None = None
    final: Final | None = None
    view: PlayerView | None = Field(None, description=_VIEW_DESCRIPTION)
    error: Literal["conflict", "illegal_action", "ended", "not_found"] | None = None


class StepResponse(BaseModel):
    results: list[StepOutcome]


class RunningEpisode(BaseModel):
    id: uuid.UUID
    key: uuid.UUID
    t: int
    track: str


class AgentMe(BaseModel):
    agent: str
    name: str
    owner: str | None
    running: int
    used: dict[str, int] = Field(description="episodes started per track this season")
    season: str


class Error(BaseModel):
    error: str
    message: str
    detail: Any = None


# --- public site -------------------------------------------------------------------------------


class Owner(BaseModel):
    login: str | None
    avatar_url: str | None


class AgentSummary(BaseModel):
    slug: str
    name: str
    description: str
    url: str | None
    kind: str
    owner: Owner
    created_at: datetime


class Stats(BaseModel):
    n: int
    blinds_mean: float
    blinds_sem: float | None
    blinds_ci95: list[float] | None = Field(description="95% interval [low, high]")
    ante_mean: float
    max_ante: int
    win_rate: float
    win_ci95: list[float] = Field(description="Wilson 95% interval [low, high]")
    length_mean: float
    truncated: float
    forfeited: float
    unverified: int
    last_played: datetime | None = Field(None, description="when its latest run ended")


class BoardRow(BaseModel):
    rank: int | None
    agent: AgentSummary
    stats: Stats


class Leaderboard(BaseModel):
    track: str
    season: str
    k: int
    ranked: list[BoardRow]
    provisional: list[BoardRow]
    house: list[BoardRow]


class UnlockedBy(BaseModel):
    episode: uuid.UUID = Field(description="the won run that unlocked the track")
    agent: AgentSummary


class TrackInfo(BaseModel):
    key: str
    name: str
    back: str
    stake: int
    max_steps: int
    end_on_win: bool
    max_free_moves: int | None
    episodes_per_agent: int
    locked: bool = Field(
        False, description="locked tracks take no episodes yet and have no leaderboard"
    )
    unlock: str | None = Field(
        None,
        description="what opens the track, as the game unlocks its deck and stake: a win with "
        "the deck on the stake below, or the deck's own condition",
    )
    unlocked_at: datetime | None = Field(
        None, description="when a win opened it; null for a track open from the start"
    )
    unlocked_by: UnlockedBy | None = Field(
        None, description="the win that opened it, while its agent is listed"
    )


class EpisodeSummary(BaseModel):
    id: uuid.UUID
    agent: str
    track: str
    season: str
    status: str
    t: int
    created_at: datetime
    ended_at: datetime | None
    final: Final | None = None
    engine_version: str = Field(description="the jackdaw release that played it")


class AgentPage(BaseModel):
    agent: AgentSummary
    season: str
    tracks: dict[str, Stats | None]
    histogram: dict[str, list[int]] = Field(description="episodes by blinds beaten, per track")
    recent: list[EpisodeSummary]


class EpisodePage(BaseModel):
    episodes: list[EpisodeSummary]
    next: str | None = Field(
        None,
        description="cursor for the next page: pass it as `before` (the last episode's end time "
        "in UTC, then its id; nothing in it needs escaping in a URL)",
    )


# --- replays -----------------------------------------------------------------------------------

Num = float | str
"""A game number. Balatro scores can overflow to infinity, which JSON can't carry: those come as
strings (``"inf"``)."""


class CardModel(BaseModel):
    face_down: bool
    key: str | None
    front: str | None
    suit: str | None
    rank: str | None
    edition: str | None
    seal: str | None
    debuff: bool
    cost: Num | None
    sell_cost: Num | None
    eternal: bool
    perishable: bool
    rental: bool


class BlindModel(BaseModel):
    key: str
    name: str
    chips: Num
    boss: bool
    disabled: bool
    dollars: Num


class BlindChoice(BaseModel):
    name: str | None
    status: str | None
    score: Num | None
    tag: str | None


class ShopModel(BaseModel):
    cards: list[CardModel]
    vouchers: list[CardModel]
    boosters: list[CardModel]


class TagModel(BaseModel):
    key: str
    name: str


class ScoreModel(BaseModel):
    hand_type: str
    chips: Num
    mult: Num
    total: Num
    debuffed: bool


class Frame(BaseModel):
    i: int
    phase: str
    ante: int
    round: int
    dollars: int
    chips: Num
    hands_left: int
    discards_left: int
    blind: BlindModel | None
    blinds: dict[str, BlindChoice] | None
    hand: list[CardModel]
    jokers: list[CardModel]
    consumables: list[CardModel]
    shop: ShopModel
    pack: list[CardModel]
    tags: list[TagModel]
    last_score: ScoreModel | None
    deck_size: int
    discard_size: int
    action: list[Any] | None = Field(description="the tape action taken here; null at the end")
    description: str | None


class FramesDoc(BaseModel):
    total: int
    start: int
    frames: list[Frame]


# --- replay v2: cards with identities, and each action's outcome ----------------------------


class ReplayCard(CardModel):
    id: int = Field(description="the card's sort id: the same card from area to area")


class ReplayBlindChoice(BlindChoice):
    key: str | None
    tag_key: str | None = Field(description="the skip tag's key")


class ReplayShop(BaseModel):
    cards: list[ReplayCard]
    vouchers: list[ReplayCard]
    boosters: list[ReplayCard]


class ReplayScore(ScoreModel):
    dollars: Num = Field(description="the money the hand paid as it scored")


class Limits(BaseModel):
    hand: int
    jokers: int
    consumables: int


class PackInfo(BaseModel):
    kind: str = Field(description="Arcana, Celestial, Spectral, Standard or Buffoon")
    choices: int = Field(description="cards still to take")


class ScoreEventModel(BaseModel):
    """One step of a hand's scoring: jackdaw's ``ScoreEvent`` (its docs/api.md)."""

    kind: str
    card: int | None = Field(description="the card it belongs to, where the game shows it")
    target: int | None = Field(description="the card it happens to, when another one")
    chips: Num | None = Field(description="chips added")
    mult: Num | None = Field(description="mult added")
    x_mult: Num | None = Field(description="mult multiplied")
    dollars: Num | None = Field(description="money paid")
    level: Num | None
    swap: bool
    shattered: bool
    hand_chips: Num = Field(description="the hand's chips after the event")
    hand_mult: Num = Field(description="the hand's mult after the event")


class PlayOutcome(BaseModel):
    hand: str
    level: Num = Field(description="the hand's level when played, before any level-up")
    played: list[int] = Field(description="the played cards' ids, in play order")
    scoring: list[int] = Field(description="the ids of the played cards that score")
    events: list[ScoreEventModel]


class LevelUp(BaseModel):
    hand: str
    level: Num
    chips: Num
    mult: Num


class Outcome(BaseModel):
    """What a frame's action did."""

    play: PlayOutcome | None = None
    cash_out: Num | None = Field(None, description="the money the cash out paid")
    level_ups: list[LevelUp] | None = Field(None, description="hands whose level changed")


class ReplayFrame(BaseModel):
    i: int
    phase: str
    ante: int
    round: int
    dollars: int
    chips: Num
    hands_left: int
    discards_left: int
    blind: BlindModel | None
    blinds: dict[str, ReplayBlindChoice] | None
    hand: list[ReplayCard]
    jokers: list[ReplayCard]
    consumables: list[ReplayCard]
    shop: ReplayShop
    pack: list[ReplayCard]
    pack_info: PackInfo | None
    tags: list[TagModel]
    last_score: ReplayScore | None
    limits: Limits
    reroll_cost: Num
    deck_size: int
    discard_size: int
    action: list[Any] | None = Field(description="the tape action taken here; null at the end")
    description: str | None
    outcome: Outcome | None


class ReplayDoc(BaseModel):
    total: int
    start: int
    frames: list[ReplayFrame]


class TapeDoc(BaseModel):
    format: str
    id: str
    engine_version: str
    action_version: int
    track: str
    back: str
    stake: int
    seed: str
    rng_seed: str
    max_steps: int
    end_on_win: bool
    max_free_moves: int | None
    reward: str
    indices: list[int | FactoredAction] = Field(
        description="the agent's steps: table indices, or factored actions"
    )
    tape: list[list[Any]]
    attempted: Any = None
    final_state_hash: str | None
    verified: bool | None
    end_reason: str | None


class CatalogEntry(BaseModel):
    name: str
    set: str | None = None
    rarity: int | None = None
    boss: bool | None = None
    pos: list[int] | None = Field(None, description="the sprite's cell in its atlas, [x, y]")
    soul: list[int] | None = Field(
        None, description="the cell of a floating layer drawn over it (legendary jokers)"
    )


class Catalog(BaseModel):
    engine_version: str
    centers: dict[str, CatalogEntry]
    blinds: dict[str, CatalogEntry]
    tags: dict[str, CatalogEntry]
    stakes: dict[str, CatalogEntry] = Field(description="by stake level, 1 (White) to 8 (Gold)")


# --- account -----------------------------------------------------------------------------------


class UserInfo(BaseModel):
    login: str
    name: str | None
    avatar_url: str | None
    is_admin: bool


class TokenInfo(BaseModel):
    id: uuid.UUID
    prefix: str
    label: str
    created_at: datetime
    last_used_at: datetime | None


class MyAgent(AgentSummary):
    unlisted: bool
    hidden: bool
    tokens: list[TokenInfo]
    used: dict[str, int]


class MeDoc(BaseModel):
    user: UserInfo
    agents: list[MyAgent]
    limits: dict[str, int]


class NewToken(BaseModel):
    id: uuid.UUID
    token: str = Field(description="shown once: store it now")
    prefix: str
    label: str


class Provider(BaseModel):
    id: str
    name: str


class Session(BaseModel):
    user: UserInfo | None
