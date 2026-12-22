"""Hidden gold (estimator 3): what each player earned and holds; the game shows yours only.

The game gives the gold of the player on this machine (`activePlayer.currentGold`) and nobody
else's. Everyone else's is estimated in two parts.

- **An income model**, from what the game does show: the starting gold, passive gold by the clock,
  gold for each creep at the rate of when it died, kill and assist gold with the bounties the feed
  implies, turret, inhibitor and Baron gold, and the support item's quest gold. Its numbers are
  this season's, from the patch notes (`GoldRules`); those no source confirmed are marked, and the
  scoring harness checks every one against the timelines of recorded games.
- **A filter** (`GoldTracker`) that corrects the model with what the inventory proves. Total gold
  is a normal estimate with a spread, carried forward by the model's income and widened by how
  unsure each kind of income is. Nobody owns more than they earned, so the inventory's worth, with
  what was drunk, placed or lost on a sale, is a floor. A shopping trip that ends leaves little in
  hand, so its end is a measurement, total gold about the inventory's worth plus a small
  leftover, which is weighed against the model's estimate as a Kalman filter weighs one. A support
  item that reaches the next stage of its quest pins the quest's gold at that moment.

The model is tuned live on your own exact gold. Gold per creep is the same for every laner, and
for every jungler, and is the model's least sure number: the gold your own creeps must have paid,
everything else counted, corrects it for every player of your kind.
"""

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from leagueasymode.game_state import (
    SMITE_SPELL_ID,
    GameEvent,
    GameSnapshot,
    ScoreboardItem,
    ScoreboardPlayer,
)
from leagueasymode.inference.objectives import (
    BARON_KILL_EVENT,
    DRAGON_KILL_EVENT,
    ELDER_DRAGON_TYPE,
    INHIBITOR_KILLED_EVENT,
)
from leagueasymode.inference.structure_names import read_inhibitor_name, read_turret_name
from leagueasymode.overlay_state import GoldEstimate, PlayerCard, TeamGold
from leagueasymode.patch_data import CONSUMABLE_CATEGORY, ItemCatalog

# A player by team and champion alias, lower-cased, as the players' records are keyed; the
# second and later players of a champion a team has twice by "<alias>#<place>" (`player_key`).
type PlayerKey = tuple[str, str]
type CreepKind = Literal["lane", "jungle"]
# Gold per second, each rate from its game time in seconds until the next one's.
type GoldRates = tuple[tuple[float, float], ...]

CHAMPION_KILL_EVENT: Final = "ChampionKill"
TURRET_KILLED_EVENT: Final = "TurretKilled"
OUTER_TURRET_TIER: Final = "outer"
OTHER_TEAM: Final = {"ORDER": "CHAOS", "CHAOS": "ORDER"}
# Between a champion's alias and a player's place among their team's players on that champion.
SAME_CHAMPION_SEPARATOR: Final = "#"
# The support item's quest: World Atlas, Runic Compass, then Bounty of Worlds and the item it
# becomes, by their ids of the 2024 season. An item built from Bounty of Worlds is the last stage
# too, so that a new support item is known by its recipe.
WORLD_ATLAS_ID: Final = 3865
BOUNTY_OF_WORLDS_ID: Final = 3867
SUPPORT_QUEST_STAGE_BY_ITEM_ID: Final[Mapping[int, int]] = {
    3865: 1,
    3866: 2,
    3867: 3,
    3869: 3,
    3870: 3,
    3871: 3,
    3876: 3,
    3877: 3,
}
SECOND_SUPPORT_QUEST_STAGE: Final = 2
LAST_SUPPORT_QUEST_STAGE: Final = 3
# What the catalog calls the pet a jungler buys at the start, and the items made to start a lane.
JUNGLE_PET_CATEGORY: Final = "Jungle"
LANE_ITEM_CATEGORY: Final = "Lane"
# A band holds the truth about 4 times in 5: this many standard deviations each side.
BAND_STANDARD_DEVIATIONS: Final = NormalDist().inv_cdf(0.9)
# A game time this much earlier than the last one seen is a new game's.
NEW_GAME_SLACK_SECONDS: Final = 5.0


class GoldRules(BaseModel):
    """The season's gold numbers, and how unsure the model is of each kind of income.

    Read off the owner's recordings of patches 16.20 to 16.22: the player's own gold, which is
    exact twice a second in each of the five full Rift games, and the match timelines of 529 past
    games of standard Rift, none of them one of those five.

    `tuning.json`'s "gold".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    starting_gold: float = 500.0
    # The same all game: the raises at 15:00 and 25:00 of the patch notes are in no recording.
    passive_gold_rates: GoldRates = ((65.0, 2.04),)
    # A creep's average gold: melee 20 and ranged 14 all game, a cannon 50 growing to 98, and more
    # cannons from 15:00 and again from 25:00.
    lane_gold_per_creep: GoldRates = ((0.0, 20.0), (900.0, 21.5), (1500.0, 25.0))
    # What the jungle's camps pay for each point of creep score they give.
    jungle_gold_per_creep: GoldRates = ((0.0, 22.7), (480.0, 23.6), (900.0, 24.6), (1500.0, 26.0))
    # A kill pays 300 up to level 6, then 10 more a level, to 420 at 18; the game's first pays 100
    # more.
    base_bounty_gold: float = 300.0
    base_bounty_last_flat_level: int = 6
    base_bounty_gold_per_level: float = 10.0
    first_blood_gold: float = 100.0
    # What a victim is worth less after one death without a kill or an assist since, after two,
    # and so on; the last for any more.
    repeated_death_gold_losses: tuple[float, ...] = (0.0, 30.0, 85.0, 125.0, 150.0, 180.0)
    # A bounty of 1 gold for every 3 earned from kills and assists since the last death, less the
    # first 100. Unconfirmed: its cap. Nobody whose team is behind carries one: over 10,626 kills
    # it is paid in proportion to the team's lead, in full from about this much. Paid whatever the
    # lead, it made a player's gold worse than no bounty at all.
    bounty_gold_per_gold_earned: float = 1 / 3
    unapplied_bounty_gold: float = 100.0
    max_bounty_gold: float = 700.0
    full_bounty_team_lead_gold: float = 2000.0
    # The assisters share half the base bounty; none of the bounty above it.
    assist_share: float = 0.5
    # (tier, gold to each of the destroying team, gold shared by the champions that took it).
    turret_gold: tuple[tuple[str, float, float], ...] = (
        ("outer", 50.0, 700.0),
        ("inner", 25.0, 500.0),
        ("inhibitor", 25.0, 400.0),
        ("nexus", 50.0, 0.0),
    )
    # An outer turret's plates, 120 gold each, fall at 14:00. The feed never shows one taken, and
    # who takes the turret has mostly taken them, so until then they are in its shared gold.
    plates_fall_at_seconds: float = 840.0
    outer_turret_shared_gold_without_plates: float = 250.0
    # Gold shared by the champions that take an inhibitor, and Baron's and the Elder Dragon's to
    # each of the team that kills it. No other epic monster pays gold.
    inhibitor_gold: float = 150.0
    baron_gold: float = 150.0
    elder_dragon_gold: float = 150.0
    # Unconfirmed: the gold each of the quest's first two stages takes (sources give 400 or 500,
    # and 800 or 1000), how fast a support earns it, what the finished item pays, and what each
    # stage is worth when the catalog does not say what World Atlas cost.
    support_quest_stage_gold: tuple[float, float] = (400.0, 800.0)
    support_quest_starts_at_seconds: float = 90.0
    support_quest_gold_per_second: float = 0.75
    support_item_gold_per_second: float = 0.5
    support_quest_item_gold: float = 400.0
    # After a shopping trip, the gold left in hand: about even from 0 to 600.
    leftover_mean_gold: float = 300.0
    leftover_standard_deviation_gold: float = 175.0
    # A shopping trip buys at least this much, and ends when nothing more is bought for this long.
    shopping_trip_min_gold: float = 300.0
    shopping_trip_end_seconds: float = 5.0
    # A sale gives back 70% of the price; a starter item's 40%: one of the lane's items that cost
    # no more than this (a Doran's Shield and a Refillable Potion in the recordings, where a 950
    # gold lane item gave 70%).
    sale_loss_share: float = 0.3
    starter_sale_loss_share: float = 0.6
    starter_item_max_price: float = 450.0
    # How unsure each kind of income is, as a share of it, and the income the model does not see
    # (turret plates among it), in gold per second from 1:30.
    creep_gold_uncertainty: float = 0.12
    champion_gold_uncertainty: float = 0.25
    objective_gold_uncertainty: float = 0.3
    quest_gold_uncertainty: float = 0.3
    unseen_gold_per_second: float = 0.15
    unseen_gold_starts_at_seconds: float = 90.0
    # Your own creep gold weighs 1 against the model's 1 for each this much of it, and the tuning
    # stays within these bounds.
    tuning_gold_per_weight: float = 1000.0
    tuning_bounds: tuple[float, float] = (0.75, 1.33)
    # The band, as wide as the uncertainties above give, is widened by this much: measured on the
    # owner's three Rift recordings of 2026-10-29 (20-04-25Z, 04-00-16Z, 19-57-44Z), where it held
    # the truth 63% of 35 player-minutes; 1.7 is the 80th percentile of the error over the band,
    # so that it holds the truth 4 times in 5. Provisional on so few games: measure again as more
    # Rift games are recorded.
    band_width_scale: float = 1.7


GOLD_RULES: Final = GoldRules()


@dataclass(frozen=True)
class FeedGold:
    """What a player earned from the feed: kills and assists, and objectives."""

    champion_gold: float = 0.0
    objective_gold: float = 0.0


NO_FEED_GOLD: Final = FeedGold()


@dataclass
class _FeedLedger:
    """What the feed has paid so far, and what the next kill's worth depends on."""

    champion_gold: defaultdict[PlayerKey, float] = field(default_factory=lambda: defaultdict(float))
    objective_gold: defaultdict[PlayerKey, float] = field(
        default_factory=lambda: defaultdict(float)
    )
    # Since each player's last death, from kills and assists.
    earned_since_death: defaultdict[PlayerKey, float] = field(
        default_factory=lambda: defaultdict(float)
    )
    # Each player's deaths in a row without a kill or an assist between them.
    deaths_in_a_row: Counter[PlayerKey] = field(default_factory=Counter)
    team_gold: defaultdict[str, float] = field(default_factory=lambda: defaultdict(float))
    is_first_blood_paid: bool = False

    def pay_for_champions(self, key: PlayerKey, gold: float) -> None:
        """Take in what a kill paid its killer or an assister.

        Args:
            key: The player paid.
            gold: The gold.
        """
        self.champion_gold[key] += gold
        self.earned_since_death[key] += gold
        self.team_gold[key[0]] += gold
        self.deaths_in_a_row[key] = 0
        self.is_first_blood_paid = True

    def pay_for_objectives(self, key: PlayerKey, gold: float) -> None:
        """Take in what an objective paid a player.

        Args:
            key: The player paid.
            gold: The gold.
        """
        self.objective_gold[key] += gold
        self.team_gold[key[0]] += gold

    def count_death(self, key: PlayerKey) -> None:
        """Take in a player's death.

        Args:
            key: The player.
        """
        self.earned_since_death[key] = 0.0
        self.deaths_in_a_row[key] += 1

    def team_lead(self, team: str) -> float:
        """Return how far a team leads by what the feed paid.

        Args:
            team: The team.

        Returns:
            The gold; below 0 when it is behind.
        """
        return self.team_gold[team] - self.team_gold[OTHER_TEAM[team]]


@dataclass(frozen=True)
class Income:
    """What a player has earned, by kind, besides the starting gold; creep gold untuned."""

    passive_gold: float = 0.0
    creep_gold: float = 0.0
    champion_gold: float = 0.0
    objective_gold: float = 0.0
    quest_gold: float = 0.0


@dataclass(frozen=True)
class _Anchor:
    """The last moment a player's total gold was estimated afresh, and their income then."""

    game_time_seconds: float
    mean_gold: float
    variance: float
    income: Income


@dataclass
class _PlayerGold:
    """What the tracker remembers of one player between answers."""

    anchor: _Anchor
    inventory: Counter[int]
    items_by_id: dict[int, ScoreboardItem]
    inventory_worth: float
    quest_stage: int
    observed_at_seconds: float = 0.0
    creep_score: int = 0
    creep_gold: float = 0.0
    # What was bought and is no longer owned (drunk, placed, grown up, or lost on a sale), less
    # what is owned and was never paid for, as a rune's boots are.
    spent_beyond_inventory_gold: float = 0.0
    # The inventory's worth before the shopping trip under way, if one is.
    shopping_trip_start_worth: float | None = None
    last_purchase_seconds: float = 0.0
    # The game time and quest gold of the last quest stage seen reached.
    quest_pin: tuple[float, float] | None = None
    creep_kind: CreepKind = "lane"
    # Whether the anchor is the exact gold of the player on this machine.
    is_exact_gold_known: bool = False


def passive_gold(game_time_seconds: float, rules: GoldRules = GOLD_RULES) -> float:
    """Return the passive gold every player has earned by a moment of the game.

    Args:
        game_time_seconds: The moment.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    return _gold_until(rules.passive_gold_rates, game_time_seconds)


def gold_per_creep(
    creep_kind: CreepKind, game_time_seconds: float, rules: GoldRules = GOLD_RULES
) -> float:
    """Return what one point of creep score pays at a moment of the game, untuned.

    Args:
        creep_kind: "lane" for lane creeps, "jungle" for the jungle's camps.
        game_time_seconds: The moment.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    rates = rules.jungle_gold_per_creep if creep_kind == "jungle" else rules.lane_gold_per_creep
    return next((rate for start, rate in reversed(rates) if game_time_seconds >= start), 0.0)


def base_bounty_gold(level: int, rules: GoldRules = GOLD_RULES) -> float:
    """Return what killing a champion of a level pays, before any bounty.

    Args:
        level: The champion's level.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    levels_above_flat = max(0, level - rules.base_bounty_last_flat_level)
    return rules.base_bounty_gold + rules.base_bounty_gold_per_level * levels_above_flat


def player_key(player: ScoreboardPlayer) -> PlayerKey:
    """Return the key a player is known by: their team and champion alias, lower-cased.

    Two players of one team on the same champion (One for All, Practice Tool bots) stay two: the
    first on the scoreboard keeps the plain key, which the client's records use too, and the
    second is "zed#2", the third "zed#3".

    Args:
        player: The player, as a snapshot holds them.

    Returns:
        The key.
    """
    alias = player.champion_alias().lower()
    if player.same_champion_place == 1:
        return (player.team, alias)
    return (player.team, f"{alias}{SAME_CHAMPION_SEPARATOR}{player.same_champion_place}")


def creep_kind_of(player: ScoreboardPlayer) -> CreepKind:
    """Return which creeps pay a player: the jungle's for one with Smite, the lane's otherwise.

    Smite is Smite under every name the game gives it as the jungle pet evolves, so a jungler
    stays one for the whole game.

    Args:
        player: The player.

    Returns:
        "jungle" or "lane".
    """
    spells = player.summoner_spells
    has_smite = SMITE_SPELL_ID in {spells.first.base_spell_id(), spells.second.base_spell_id()}
    return "jungle" if has_smite else "lane"


def feed_gold(
    snapshot: GameSnapshot,
    rules: GoldRules = GOLD_RULES,
    victim_levels: Mapping[int, int] | None = None,
) -> dict[PlayerKey, FeedGold]:
    """Return what each player earned from the feed: kills and assists, and objectives.

    A kill pays the base bounty of the victim's level, less when they keep dying, and the bounty
    they had built from kills and assists since their last death, as far as their team leads.

    Args:
        snapshot: The game's state.
        rules: The gold numbers.
        victim_levels: The victim's level at each kill seen as it happened, by the kill's id in
            the feed; the level now stands in for a kill that is not there.

    Returns:
        The gold by player; a player who earned none from the feed is left out.
    """
    ledger = _FeedLedger()
    for event in snapshot.event_list.events:
        if event.event_name == CHAMPION_KILL_EVENT:
            victim = snapshot.player_named(event.victim_name)
            if victim is None:
                continue
            victim_level = (victim_levels or {}).get(event.event_id, victim.level)
            payments = _kill_payments(
                event, snapshot, victim, victim_level=victim_level, ledger=ledger, rules=rules
            )
            for key, gold in payments:
                ledger.pay_for_champions(key, gold)
            ledger.count_death(player_key(victim))
        else:
            for key, gold in _objective_payments(event, snapshot, rules):
                ledger.pay_for_objectives(key, gold)
    return {
        key: FeedGold(
            champion_gold=ledger.champion_gold[key], objective_gold=ledger.objective_gold[key]
        )
        for key in ledger.champion_gold.keys() | ledger.objective_gold.keys()
    }


def inventory_worth(
    items: Iterable[ScoreboardItem], item_catalog: ItemCatalog | None, rules: GoldRules = GOLD_RULES
) -> float:
    """Return what an inventory cost, each stage of the support item at World Atlas's price.

    Args:
        items: The inventory.
        item_catalog: The patch's items; None while unknown, when the scoreboard's prices are used.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    return sum(_item_price(item, item_catalog, rules) * item.count for item in items)


def support_quest_stage(items: Iterable[ScoreboardItem], item_catalog: ItemCatalog | None) -> int:
    """Return how far the support item in an inventory is in its quest.

    Args:
        items: The inventory.
        item_catalog: The patch's items; None while unknown.

    Returns:
        1 for World Atlas, 2 for Runic Compass, 3 once the quest is done; 0 without the item.
    """
    return max((_support_quest_stage_of(item.item_id, item_catalog) for item in items), default=0)


def chance_of_affording(estimate: GoldEstimate, cost_gold: float) -> float:
    """Return the chance that a player holds at least some gold unspent.

    Args:
        estimate: The player's gold.
        cost_gold: The gold, such as the rest of an item's price.

    Returns:
        The chance, from 0 to 1; 0 or 1 when the gold is exact.
    """
    if estimate.band_gold <= 0:
        return 1.0 if estimate.unspent_gold >= cost_gold else 0.0
    standard_deviation_gold = estimate.band_gold / BAND_STANDARD_DEVIATIONS
    return 1.0 - NormalDist(estimate.unspent_gold, standard_deviation_gold).cdf(cost_gold)


def team_gold(cards: list[PlayerCard]) -> TeamGold | None:
    """Return what each team has earned, or None while any player's gold is unknown.

    Args:
        cards: Every player's card.

    Returns:
        Each team's total gold, and the band of the lead: the players' bands in quadrature.
    """
    return _team_gold([(card.side, card.gold) for card in cards])


def team_gold_of(
    snapshot: GameSnapshot, gold_estimates: Mapping[PlayerKey, GoldEstimate]
) -> TeamGold | None:
    """Return what each team has earned, from each player's estimate by key.

    Args:
        snapshot: The game's state.
        gold_estimates: Each player's gold, by key.

    Returns:
        Each team's total gold and the band of the lead, or None while any player's is unknown.
    """
    ally_team = snapshot.ally_team()
    return _team_gold(
        [
            (
                "ally" if player.team == ally_team else "enemy",
                gold_estimates.get(player_key(player)),
            )
            for player in snapshot.players
        ]
    )


def _team_gold(sided_golds: list[tuple[str, GoldEstimate | None]]) -> TeamGold | None:
    """Return what each team has earned, or None while any player's gold is unknown.

    Args:
        sided_golds: Each player's side, "ally" or "enemy", and gold.

    Returns:
        Each team's total gold, and the band of the lead: the players' bands in quadrature.
    """
    known_golds = [(side, gold) for side, gold in sided_golds if gold is not None]
    if not sided_golds or len(known_golds) != len(sided_golds):
        return None
    return TeamGold(
        ally_total_gold=sum(gold.total_gold for side, gold in known_golds if side == "ally"),
        enemy_total_gold=sum(gold.total_gold for side, gold in known_golds if side == "enemy"),
        lead_band_gold=round(math.sqrt(sum(gold.band_gold**2 for _, gold in known_golds))),
    )


class GoldTracker:
    """Follows every player's gold through a game, one answer of the game's API after another.

    A game time well before the last one seen starts a new game, and the tracker over.
    """

    def __init__(self, rules: GoldRules = GOLD_RULES) -> None:
        """Start with no game.

        Args:
            rules: The gold numbers.
        """
        self.rules: Final = rules
        self._players: Final[dict[PlayerKey, _PlayerGold]] = {}
        self._creep_tuning: Final[dict[CreepKind, float]] = {"lane": 1.0, "jungle": 1.0}
        self._last_game_time_seconds = 0.0
        # Each kill's victim's level when the kill was first seen, by its id in the feed.
        self._victim_levels: Final[dict[int, int]] = {}
        # The catalog the inventories' worth was last worked out with.
        self._last_item_catalog: ItemCatalog | None = None

    def update(
        self, snapshot: GameSnapshot, item_catalog: ItemCatalog | None
    ) -> dict[PlayerKey, GoldEstimate]:
        """Take in one answer of the game's API, and return every player's gold.

        Args:
            snapshot: The game's state.
            item_catalog: The patch's items, for prices and recipes; None while unknown.

        Returns:
            Each player's gold, by key; the player on this machine's is exact.
        """
        game_time_seconds = snapshot.game_data.game_time_seconds
        if game_time_seconds < self._last_game_time_seconds - NEW_GAME_SLACK_SECONDS:
            self._players.clear()
            self._victim_levels.clear()
            self._creep_tuning.update({"lane": 1.0, "jungle": 1.0})
        self._last_game_time_seconds = game_time_seconds
        # A rise in an inventory's worth is a purchase only between two answers priced by the
        # same catalog: without one the scoreboard's prices are the combine costs, and the
        # catalog's arrival raises every inventory's worth at once, which is no shopping trip.
        are_prices_comparable = item_catalog is not None and item_catalog is self._last_item_catalog
        self._last_item_catalog = item_catalog
        self._note_victim_levels(snapshot)
        gold_from_feed = feed_gold(snapshot, self.rules, self._victim_levels)
        incomes: dict[PlayerKey, Income] = {}
        for player in snapshot.players:
            key = player_key(player)
            incomes[key] = self._observe(
                player,
                game_time_seconds,
                gold_from_feed.get(key, NO_FEED_GOLD),
                item_catalog,
                are_prices_comparable=are_prices_comparable,
            )
        own_key = next(
            (
                player_key(player)
                for player in snapshot.players
                if snapshot.is_active_player(player)
            ),
            None,
        )
        if own_key is not None and snapshot.active_player is not None:
            self._take_exact_gold(
                own_key,
                incomes[own_key],
                snapshot.active_player.current_gold,
                game_time_seconds,
                are_prices_comparable=are_prices_comparable,
            )
        return {
            key: self._estimate(
                self._players[key], income, game_time_seconds, is_exact=key == own_key
            )
            for key, income in incomes.items()
        }

    def _note_victim_levels(self, snapshot: GameSnapshot) -> None:
        """Remember the level of each new kill's victim, which the scoreboard shows only now.

        Args:
            snapshot: The game's state.
        """
        for event in snapshot.event_list.events:
            if event.event_name != CHAMPION_KILL_EVENT or event.event_id in self._victim_levels:
                continue
            victim = snapshot.player_named(event.victim_name)
            if victim is not None:
                self._victim_levels[event.event_id] = victim.level

    def _observe(
        self,
        player: ScoreboardPlayer,
        game_time_seconds: float,
        gold_from_feed: FeedGold,
        item_catalog: ItemCatalog | None,
        *,
        are_prices_comparable: bool,
    ) -> Income:
        """Take in what the scoreboard shows of one player, and return their income.

        Args:
            player: The player.
            game_time_seconds: The game's clock.
            gold_from_feed: What they earned from the feed.
            item_catalog: The patch's items; None while unknown.
            are_prices_comparable: Whether this answer and the last were priced by the same
                catalog, so that a rise in the inventory's worth is a purchase.

        Returns:
            Their income so far.
        """
        inventory = _inventory_counts(player.items)
        worth = inventory_worth(player.items, item_catalog, self.rules)
        stage = support_quest_stage(player.items, item_catalog)
        state = self._players.setdefault(
            player_key(player),
            _PlayerGold(
                anchor=_Anchor(0.0, self.rules.starting_gold, 0.0, Income()),
                inventory=inventory,
                items_by_id={item.item_id: item for item in player.items},
                inventory_worth=worth,
                quest_stage=stage,
            ),
        )
        state.creep_kind = creep_kind_of(player)
        self._count_creeps(state, player.scores.creep_score, game_time_seconds)
        self._follow_the_inventory(
            state,
            player,
            inventory=inventory,
            worth=worth,
            game_time_seconds=game_time_seconds,
            item_catalog=item_catalog,
            are_prices_comparable=are_prices_comparable,
        )
        if state.quest_stage >= 1 and stage > state.quest_stage:
            state.quest_pin = (game_time_seconds, self._quest_gold_to_reach(stage))
        state.quest_stage = stage
        state.observed_at_seconds = game_time_seconds
        return Income(
            passive_gold=passive_gold(game_time_seconds, self.rules),
            creep_gold=state.creep_gold,
            champion_gold=gold_from_feed.champion_gold,
            objective_gold=gold_from_feed.objective_gold,
            quest_gold=self._quest_gold(state, game_time_seconds),
        )

    def _count_creeps(self, state: _PlayerGold, creep_score: int, game_time_seconds: float) -> None:
        """Add the creeps killed since the last answer, at the rate halfway between the two.

        Args:
            state: The player's state.
            creep_score: Their creep score now.
            game_time_seconds: The game's clock.
        """
        new_creep_count = creep_score - state.creep_score
        if new_creep_count <= 0:
            return
        halfway_seconds = (state.observed_at_seconds + game_time_seconds) / 2
        state.creep_gold += new_creep_count * gold_per_creep(
            state.creep_kind, halfway_seconds, self.rules
        )
        state.creep_score = creep_score

    def _follow_the_inventory(
        self,
        state: _PlayerGold,
        player: ScoreboardPlayer,
        *,
        inventory: Counter[int],
        worth: float,
        game_time_seconds: float,
        item_catalog: ItemCatalog | None,
        are_prices_comparable: bool,
    ) -> None:
        """Count what left the inventory since the last answer, and follow a shopping trip.

        Without the patch's catalog, and on the answer it arrives with, no shopping trip is
        followed, and one under way is dropped: its start was priced otherwise.

        Args:
            state: The player's state.
            player: The player.
            inventory: Their inventory's counts by item id now.
            worth: What their inventory cost.
            game_time_seconds: The game's clock.
            item_catalog: The patch's items; None while unknown.
            are_prices_comparable: Whether this answer and the last were priced by the same
                catalog.
        """
        vanished = state.inventory - inventory
        arrived = inventory - state.inventory
        items_by_id = {item.item_id: item for item in player.items}
        state.spent_beyond_inventory_gold += sum(
            self._cost_of_losing(state.items_by_id[item_id], item_catalog, bool(arrived)) * count
            for item_id, count in vanished.items()
            if item_id in state.items_by_id
        )
        if not vanished:
            state.spent_beyond_inventory_gold -= sum(
                _item_price(items_by_id[item_id], item_catalog, self.rules) * count
                for item_id, count in arrived.items()
                if _is_given(items_by_id[item_id], item_catalog)
            )
        if not are_prices_comparable:
            state.shopping_trip_start_worth = None
        elif worth > state.inventory_worth:
            if state.shopping_trip_start_worth is None:
                state.shopping_trip_start_worth = state.inventory_worth
            state.last_purchase_seconds = game_time_seconds
        state.inventory = inventory
        state.items_by_id = items_by_id
        state.inventory_worth = worth

    def _cost_of_losing(
        self, item: ScoreboardItem, item_catalog: ItemCatalog | None, is_anything_new: bool
    ) -> float:
        """Return what an item that left the inventory cost beyond its worth there.

        Args:
            item: The item.
            item_catalog: The patch's items; None while unknown.
            is_anything_new: Whether another item came at the same time, which it went into.

        Returns:
            Its whole price when used up, as a grown jungle pet is; nothing when it went into a
            new item; the share a sale does not give back otherwise.
        """
        price = _item_price(item, item_catalog, self.rules)
        if _is_consumable(item, item_catalog):
            return price
        if is_anything_new:
            return 0.0
        categories = _categories(item, item_catalog)
        if JUNGLE_PET_CATEGORY in categories or _is_given(item, item_catalog):
            return price
        is_starter_item = (
            LANE_ITEM_CATEGORY in categories and price <= self.rules.starter_item_max_price
        )
        loss_share = (
            self.rules.starter_sale_loss_share if is_starter_item else self.rules.sale_loss_share
        )
        return loss_share * price

    def _quest_gold_to_reach(self, stage: int) -> float:
        """Return the quest gold a support item has earned when it reaches a stage.

        Args:
            stage: The stage, 2 or more.

        Returns:
            The gold.
        """
        first_stage_gold, second_stage_gold = self.rules.support_quest_stage_gold
        if stage == SECOND_SUPPORT_QUEST_STAGE:
            return first_stage_gold
        return first_stage_gold + second_stage_gold

    def _quest_gold(self, state: _PlayerGold, game_time_seconds: float) -> float:
        """Return what a player's support item has earned, within its stage's thresholds.

        Args:
            state: The player's state.
            game_time_seconds: The game's clock.

        Returns:
            The gold; 0 without the item.
        """
        rules = self.rules
        first_stage_gold, second_stage_gold = rules.support_quest_stage_gold
        whole_quest_gold = first_stage_gold + second_stage_gold
        pin = state.quest_pin
        if state.quest_stage == 0:
            return 0.0
        if state.quest_stage >= LAST_SUPPORT_QUEST_STAGE:
            done_at_seconds = (
                pin[0]
                if pin is not None and pin[1] >= whole_quest_gold
                else rules.support_quest_starts_at_seconds
                + whole_quest_gold / rules.support_quest_gold_per_second
            )
            return whole_quest_gold + rules.support_item_gold_per_second * max(
                0.0, game_time_seconds - done_at_seconds
            )
        quest_seconds = max(0.0, game_time_seconds - rules.support_quest_starts_at_seconds)
        pinned_seconds = pin[0] - rules.support_quest_starts_at_seconds if pin is not None else 0.0
        rate = (
            pin[1] / pinned_seconds
            if pin is not None and pinned_seconds > 0
            else rules.support_quest_gold_per_second
        )
        stage_floor, stage_ceiling = (
            (0.0, first_stage_gold)
            if state.quest_stage == 1
            else (first_stage_gold, whole_quest_gold)
        )
        return min(max(rate * quest_seconds, stage_floor), stage_ceiling)

    def _take_exact_gold(
        self,
        key: PlayerKey,
        income: Income,
        current_gold: float,
        game_time_seconds: float,
        *,
        are_prices_comparable: bool,
    ) -> None:
        """Pin the player on this machine to their exact gold, and tune creep gold by it.

        Nobody loses gold they earned, so when their gold in hand and what they own come to less
        than the answer before, the rest went on what the inventory never showed: an elixir drunk
        in the shop.

        Args:
            key: Their key.
            income: Their modelled income.
            current_gold: Their gold in hand, as the game gives it.
            game_time_seconds: The game's clock.
            are_prices_comparable: Whether this answer and the last were priced by the same
                catalog, so that a fall is gold spent.
        """
        state = self._players[key]
        shown_gold = current_gold + state.inventory_worth + state.spent_beyond_inventory_gold
        if are_prices_comparable and state.is_exact_gold_known:
            state.spent_beyond_inventory_gold += max(0.0, state.anchor.mean_gold - shown_gold)
        state.is_exact_gold_known = True
        total_gold = current_gold + state.inventory_worth + state.spent_beyond_inventory_gold
        state.anchor = _Anchor(game_time_seconds, total_gold, 0.0, income)
        if income.creep_gold <= 0:
            return
        other_gold = (
            self.rules.starting_gold
            + income.passive_gold
            + income.champion_gold
            + income.objective_gold
            + income.quest_gold
        )
        observed_ratio = (total_gold - other_gold) / income.creep_gold
        weight = income.creep_gold / self.rules.tuning_gold_per_weight
        lowest_tuning, highest_tuning = self.rules.tuning_bounds
        tuning = (1.0 + weight * observed_ratio) / (1.0 + weight)
        self._creep_tuning[state.creep_kind] = min(max(tuning, lowest_tuning), highest_tuning)

    def _estimate(
        self, state: _PlayerGold, income: Income, game_time_seconds: float, *, is_exact: bool
    ) -> GoldEstimate:
        """Return a player's gold, after the measurements this answer brings.

        Args:
            state: The player's state.
            income: Their income so far.
            game_time_seconds: The game's clock.
            is_exact: Whether the player is the one on this machine, pinned to their exact gold.

        Returns:
            Their gold.
        """
        owned_gold = state.inventory_worth + state.spent_beyond_inventory_gold
        if is_exact:
            return GoldEstimate(
                source="exact",
                total_gold=round(state.anchor.mean_gold),
                unspent_gold=round(state.anchor.mean_gold - owned_gold),
                band_gold=0,
            )
        modelled_mean, modelled_variance = self._carried_forward(state, income, game_time_seconds)
        measured_mean, measured_variance = self._after_a_shopping_trip(
            state, modelled_mean, modelled_variance, game_time_seconds
        )
        floored_mean = max(measured_mean, owned_gold)
        if (floored_mean, measured_variance) != (modelled_mean, modelled_variance):
            state.anchor = _Anchor(game_time_seconds, floored_mean, measured_variance, income)
        return GoldEstimate(
            source="estimate",
            total_gold=round(floored_mean),
            unspent_gold=round(floored_mean - owned_gold),
            band_gold=round(
                self.rules.band_width_scale
                * BAND_STANDARD_DEVIATIONS
                * math.sqrt(measured_variance)
            ),
        )

    def _carried_forward(
        self, state: _PlayerGold, income: Income, game_time_seconds: float
    ) -> tuple[float, float]:
        """Return the anchor's estimate carried forward by the income since, and its variance.

        Args:
            state: The player's state.
            income: Their income so far.
            game_time_seconds: The game's clock.

        Returns:
            The mean and variance of their total gold.
        """
        rules = self.rules
        anchor = state.anchor
        tuning = self._creep_tuning[state.creep_kind]
        creep_gold = tuning * (income.creep_gold - anchor.income.creep_gold)
        champion_gold = income.champion_gold - anchor.income.champion_gold
        objective_gold = income.objective_gold - anchor.income.objective_gold
        quest_gold = income.quest_gold - anchor.income.quest_gold
        passive_gold_since = income.passive_gold - anchor.income.passive_gold
        unseen_seconds = max(0.0, game_time_seconds - rules.unseen_gold_starts_at_seconds) - max(
            0.0, anchor.game_time_seconds - rules.unseen_gold_starts_at_seconds
        )
        mean_gold = (
            anchor.mean_gold
            + passive_gold_since
            + creep_gold
            + champion_gold
            + objective_gold
            + quest_gold
        )
        variance = (
            anchor.variance
            + (rules.creep_gold_uncertainty * creep_gold) ** 2
            + (rules.champion_gold_uncertainty * champion_gold) ** 2
            + (rules.objective_gold_uncertainty * objective_gold) ** 2
            + (rules.quest_gold_uncertainty * quest_gold) ** 2
            + (rules.unseen_gold_per_second * unseen_seconds) ** 2
        )
        return mean_gold, variance

    def _after_a_shopping_trip(
        self, state: _PlayerGold, mean_gold: float, variance: float, game_time_seconds: float
    ) -> tuple[float, float]:
        """Weigh the end of a shopping trip, if one just ended, against the model's estimate.

        Args:
            state: The player's state.
            mean_gold: The model's estimate of their total gold.
            variance: Its variance.
            game_time_seconds: The game's clock.

        Returns:
            The estimate and its variance after the measurement; unchanged without one.
        """
        rules = self.rules
        trip_start_worth = state.shopping_trip_start_worth
        is_trip_over = (
            trip_start_worth is not None
            and game_time_seconds - state.last_purchase_seconds >= rules.shopping_trip_end_seconds
        )
        if trip_start_worth is None or not is_trip_over:
            return mean_gold, variance
        state.shopping_trip_start_worth = None
        if state.inventory_worth - trip_start_worth < rules.shopping_trip_min_gold:
            return mean_gold, variance
        measured_gold = (
            state.inventory_worth + state.spent_beyond_inventory_gold + rules.leftover_mean_gold
        )
        measurement_variance = rules.leftover_standard_deviation_gold**2
        gain = variance / (variance + measurement_variance)
        return mean_gold + gain * (measured_gold - mean_gold), (1.0 - gain) * variance


def _gold_until(rates: GoldRates, game_time_seconds: float) -> float:
    """Return the gold a schedule of rates has paid by a moment.

    Args:
        rates: Each rate in gold per second, from its game time until the next one's.
        game_time_seconds: The moment.

    Returns:
        The gold.
    """
    ends_seconds = [start for start, _ in rates[1:]] + [math.inf]
    return sum(
        rate * max(0.0, min(game_time_seconds, end_seconds) - start)
        for (start, rate), end_seconds in zip(rates, ends_seconds, strict=True)
    )


def _kill_payments(
    event: GameEvent,
    snapshot: GameSnapshot,
    victim: ScoreboardPlayer,
    *,
    victim_level: int,
    ledger: _FeedLedger,
    rules: GoldRules,
) -> list[tuple[PlayerKey, float]]:
    """Return who a kill paid, and how much.

    Args:
        event: The kill.
        snapshot: The game's state.
        victim: The champion killed.
        victim_level: Their level then.
        ledger: What the feed paid before this kill.
        rules: The gold numbers.

    Returns:
        The killer's gold, unless a minion, a turret or a monster killed, and each assister's.
    """
    victim_key = player_key(victim)
    base_gold = base_bounty_gold(victim_level, rules)
    losses = rules.repeated_death_gold_losses
    repeated_death_loss = losses[min(ledger.deaths_in_a_row[victim_key], len(losses) - 1)]
    built_bounty_gold = (
        ledger.earned_since_death[victim_key] * rules.bounty_gold_per_gold_earned
        - rules.unapplied_bounty_gold
    )
    lead_share = ledger.team_lead(victim.team) / rules.full_bounty_team_lead_gold
    kill_gold = (
        base_gold
        - repeated_death_loss
        + min(max(built_bounty_gold, 0.0), rules.max_bounty_gold) * min(max(lead_share, 0.0), 1.0)
        + (0.0 if ledger.is_first_blood_paid else rules.first_blood_gold)
    )
    killer = snapshot.player_named(event.killer_name)
    assisters = [
        assister
        for assister in (snapshot.player_named(name) for name in event.assister_names)
        if assister is not None and assister.team != victim.team
    ]
    killer_payments = (
        [(player_key(killer), kill_gold)]
        if killer is not None and killer.team != victim.team
        else []
    )
    assist_gold = base_gold * rules.assist_share / len(assisters) if assisters else 0.0
    return [*killer_payments, *((player_key(assister), assist_gold) for assister in assisters)]


def _objective_payments(
    event: GameEvent, snapshot: GameSnapshot, rules: GoldRules
) -> list[tuple[PlayerKey, float]]:
    """Return who an objective paid, and how much.

    Args:
        event: An entry of the feed.
        snapshot: The game's state.
        rules: The gold numbers.

    Returns:
        The payments; none for an entry that pays nobody.
    """
    if event.event_name == TURRET_KILLED_EVENT:
        return _turret_payments(event, snapshot, rules)
    if event.event_name == INHIBITOR_KILLED_EVENT:
        inhibitor = read_inhibitor_name(event.inhibitor_killed_name)
        if inhibitor is None:
            return []
        destroying_team = OTHER_TEAM[inhibitor.team]
        return _shared_payments(event, snapshot, destroying_team, rules.inhibitor_gold)
    epic_monster_gold = (
        rules.baron_gold
        if event.event_name == BARON_KILL_EVENT
        else rules.elder_dragon_gold
        if event.event_name == DRAGON_KILL_EVENT and event.dragon_type == ELDER_DRAGON_TYPE
        else 0.0
    )
    killer = snapshot.player_named(event.killer_name) if epic_monster_gold > 0 else None
    return _team_payments(snapshot, killer.team, epic_monster_gold) if killer else []


def _turret_payments(
    event: GameEvent, snapshot: GameSnapshot, rules: GoldRules
) -> list[tuple[PlayerKey, float]]:
    """Return who a turret paid: its destroyers each, and those who took it a share.

    Args:
        event: The turret's destruction.
        snapshot: The game's state.
        rules: The gold numbers.

    Returns:
        The payments; none for a turret whose name is not understood.
    """
    turret = read_turret_name(event.turret_killed_name)
    if turret is None:
        return []
    tier_gold = next(
        (
            (gold_each, gold_to_share)
            for name, gold_each, gold_to_share in rules.turret_gold
            if name == turret.tier
        ),
        None,
    )
    if tier_gold is None:
        return []
    destroying_team = OTHER_TEAM[turret.team]
    team_gold_each, shared_gold = tier_gold
    are_plates_gone = event.event_time_seconds >= rules.plates_fall_at_seconds
    return [
        *_team_payments(snapshot, destroying_team, team_gold_each),
        *_shared_payments(
            event,
            snapshot,
            destroying_team,
            rules.outer_turret_shared_gold_without_plates
            if turret.tier == OUTER_TURRET_TIER and are_plates_gone
            else shared_gold,
        ),
    ]


def _team_payments(
    snapshot: GameSnapshot, team: str, gold_each: float
) -> list[tuple[PlayerKey, float]]:
    """Return the same gold to every player of a team.

    Args:
        snapshot: The game's state.
        team: The team.
        gold_each: The gold.

    Returns:
        The payments.
    """
    return [(player_key(player), gold_each) for player in snapshot.players if player.team == team]


def _shared_payments(
    event: GameEvent, snapshot: GameSnapshot, team: str, shared_gold: float
) -> list[tuple[PlayerKey, float]]:
    """Return gold shared by the champions of a team that the feed credits with an objective.

    Args:
        event: The objective's entry: its killer and assisters.
        snapshot: The game's state.
        team: The team that took it.
        shared_gold: The gold.

    Returns:
        The payments; none when no champion of the team is credited.
    """
    credited_names = [event.killer_name, *event.assister_names]
    takers = {
        player_key(player): player
        for player in (snapshot.player_named(name) for name in credited_names)
        if player is not None and player.team == team
    }
    return [(key, shared_gold / len(takers)) for key in takers]


def _inventory_counts(items: Iterable[ScoreboardItem]) -> Counter[int]:
    """Return how many of each item an inventory holds.

    Args:
        items: The inventory.

    Returns:
        The counts by item id.
    """
    counts: Counter[int] = Counter()
    for item in items:
        counts[item.item_id] += item.count
    return counts


def _support_quest_stage_of(item_id: int, item_catalog: ItemCatalog | None) -> int:
    """Return the quest stage an item is, or 0 for any other item.

    Args:
        item_id: The item.
        item_catalog: The patch's items; None while unknown.

    Returns:
        The stage.
    """
    catalog_item = item_catalog.items_by_id.get(item_id) if item_catalog is not None else None
    if catalog_item is not None and BOUNTY_OF_WORLDS_ID in catalog_item.builds_from:
        return LAST_SUPPORT_QUEST_STAGE
    return SUPPORT_QUEST_STAGE_BY_ITEM_ID.get(item_id, 0)


def _item_price(item: ScoreboardItem, item_catalog: ItemCatalog | None, rules: GoldRules) -> float:
    """Return what one of an item cost: each stage of the support item what World Atlas did.

    Args:
        item: The item.
        item_catalog: The patch's items; None while unknown.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    if _support_quest_stage_of(item.item_id, item_catalog) > 0:
        atlas_price = item_catalog.total_price(WORLD_ATLAS_ID) if item_catalog else None
        return float(atlas_price) if atlas_price is not None else rules.support_quest_item_gold
    catalog_price = item_catalog.total_price(item.item_id) if item_catalog is not None else None
    return float(catalog_price) if catalog_price is not None else float(item.price)


def _categories(item: ScoreboardItem, item_catalog: ItemCatalog | None) -> list[str]:
    """Return what the patch's catalog says an item is.

    Args:
        item: The item.
        item_catalog: The patch's items; None while unknown.

    Returns:
        Its categories; none when the catalog does not know it.
    """
    catalog_item = item_catalog.items_by_id.get(item.item_id) if item_catalog is not None else None
    return catalog_item.categories if catalog_item is not None else []


def _is_given(item: ScoreboardItem, item_catalog: ItemCatalog | None) -> bool:
    """Return whether an item is one the game gives, such as a rune's boots, biscuits or elixirs.

    Args:
        item: The item.
        item_catalog: The patch's items; None while unknown.

    Returns:
        Whether no shop sells it, the support item's later stages aside, which World Atlas grows
        into.
    """
    catalog_item = item_catalog.items_by_id.get(item.item_id) if item_catalog is not None else None
    return (
        catalog_item is not None
        and not catalog_item.is_in_store
        and _support_quest_stage_of(item.item_id, item_catalog) == 0
    )


def _is_consumable(item: ScoreboardItem, item_catalog: ItemCatalog | None) -> bool:
    """Return whether an item is used up when used.

    Args:
        item: The item.
        item_catalog: The patch's items; None while unknown.

    Returns:
        Whether it is, by the catalog's categories or else the scoreboard's word.
    """
    catalog_item = item_catalog.items_by_id.get(item.item_id) if item_catalog is not None else None
    if catalog_item is not None:
        return CONSUMABLE_CATEGORY in catalog_item.categories
    return item.is_consumable
