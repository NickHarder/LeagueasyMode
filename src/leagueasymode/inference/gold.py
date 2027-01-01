"""Hidden gold (estimator 3): what each player earned and holds; the game shows yours only.

The game gives the gold of the player on this machine (`activePlayer.currentGold`) and nobody
else's. Everyone else's is estimated in two parts.

- **An income model** (`GoldRules`). From what the game does show: the starting gold, passive gold
  by the clock, gold for each creep at the rate of when it died, kill and assist gold with the
  bounties the feed implies, and turret, inhibitor, Baron and Elder Dragon gold. And from what it
  does not, as the match timelines of past games show it: the creeps a score given in tens leaves
  out, the farm of an enemy jungler nobody sees, and what each role earns besides, by the clock
  (the support's item, the quests of the roles, turret plates).
- **A filter** (`GoldTracker`) that corrects the model with what the inventory proves. Total gold
  is a normal estimate with a spread that grows with the clock, as the model's error does over
  past games. Nobody owns more than they earned, so the inventory's worth, with what was drunk,
  placed or lost on a sale, is a floor. A shopping trip that ends leaves little in hand, so its
  end is a measurement, total gold about the inventory's worth plus a small leftover, which is
  weighed against the model's estimate as a Kalman filter weighs one.

What a player holds is what they earned less what they own. An enemy's items are shown as last
seen, so part of what they earned beyond a trip that was seen, and a share of what an enemy seems to
hold, are taken to be spent already, and what they hold has a wider band than what they earned.

Swiftplay has an economy of its own (`SwiftplayGoldRules`): more gold at the start, every price
raised with the clock, and gold for players who are behind.

Your own gold corrects nobody else's: over 529 past games of standard Rift, how far the model is
off for one player says nothing of how far it is off for another (a correlation of 0.04 at most
from 5:00 to 25:00). In 117 of Swiftplay it says more the later it is, which is not used yet, and as
much of an opponent as of a teammate (0.08 and 0.09 at 5:00, 0.41 and 0.42 at 20:00). What all ten
are off by alike cancels in the teams' lead, so its band needs no widening for that: over those
games the ten players' bands in quadrature held it 77 to 98% of the time.
"""

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import pairwise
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
from leagueasymode.inference.roles import assign_roles
from leagueasymode.inference.structure_names import read_inhibitor_name, read_turret_name
from leagueasymode.overlay_state import GoldEstimate, PlayerCard, TeamGold
from leagueasymode.patch_data import ItemCatalog

# A player by team and champion alias, lower-cased, as the players' records are keyed; the
# second and later players of a champion a team has twice by "<alias>#<place>" (`player_key`).
type PlayerKey = tuple[str, str]
type CreepKind = Literal["lane", "jungle"]
# A quantity at some moments or levels, in between on the straight line from one to the next.
type Curve = tuple[tuple[float, float], ...]
# Gold per second, each rate from its game time in seconds until the next one's.
type GoldRates = tuple[tuple[float, float], ...]

CHAMPION_KILL_EVENT: Final = "ChampionKill"
TURRET_KILLED_EVENT: Final = "TurretKilled"
OUTER_TURRET_TIER: Final = "outer"
OTHER_TEAM: Final = {"ORDER": "CHAOS", "CHAOS": "ORDER"}
# Between a champion's alias and a player's place among their team's players on that champion.
SAME_CHAMPION_SEPARATOR: Final = "#"
# The support item, World Atlas, and what it grows into, by their ids of the 2024 season. An item
# built from Bounty of Worlds is one too, so that a new support item is known by its recipe.
WORLD_ATLAS_ID: Final = 3865
BOUNTY_OF_WORLDS_ID: Final = 3867
SUPPORT_ITEM_IDS: Final = frozenset({3865, 3866, 3867, 3869, 3870, 3871, 3876, 3877})
# What the catalog calls the pet a jungler buys at the start, the items made to start a lane, and
# boots.
JUNGLE_PET_CATEGORY: Final = "Jungle"
LANE_ITEM_CATEGORY: Final = "Lane"
BOOTS_CATEGORY: Final = "Boots"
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
    # first 100, and capped: 43 victims with 3,000 and more paid about 690 at the median. Nobody
    # whose team is behind carries one: over 10,626 kills it is paid in proportion to the team's
    # lead, in full from about this much. Paid whatever the lead, it made a player's gold worse
    # than no bounty at all.
    bounty_gold_per_gold_earned: float = 1 / 3
    unapplied_bounty_gold: float = 100.0
    max_bounty_gold: float = 700.0
    full_bounty_team_lead_gold: float = 2000.0
    # The assisters share half of what the kill is worth without the bounty: over 41,000 assists of
    # the past games, a victim who keeps dying takes half of their loss off it.
    assist_share: float = 0.5
    # (tier, gold to each of the destroying team, gold shared by the champions that took it). The
    # shares of the inner and the inhibitor turret, and of an outer one without plates, are not
    # confirmed: in the minute one falls, the past games show about 330, 315 and 160 shared. Paid
    # so, though, each player's gold was no better and the teams' lead was worse.
    turret_gold: tuple[tuple[str, float, float], ...] = (
        ("outer", 50.0, 600.0),
        ("inner", 25.0, 500.0),
        ("inhibitor", 25.0, 400.0),
        ("nexus", 50.0, 0.0),
    )
    # An outer turret's plates, 120 gold each, fall at 14:00. The feed never shows one taken, and
    # who takes the turret has mostly taken them, so until then they are in its shared gold: what
    # its takers have more than others by then, 602 give or take 23 over the past games.
    plates_fall_at_seconds: float = 840.0
    outer_turret_shared_gold_without_plates: float = 250.0
    # Gold shared by the champions that take an inhibitor, 35 give or take 7 over 1,659 of the past
    # games', and Baron's and the Elder Dragon's to each of the team that kills it. No other epic
    # monster pays gold.
    inhibitor_gold: float = 35.0
    baron_gold: float = 150.0
    elder_dragon_gold: float = 150.0
    # What World Atlas cost, and so each item it grows into, when the catalog does not say.
    support_item_gold: float = 400.0
    # What every price here is multiplied by, by the clock: only Swiftplay raises them.
    price_multipliers: Curve = ((0.0, 1.0),)
    # Gold a second for each gold a player is behind the average of the ten: only Swiftplay's.
    catch_up_gold_per_second: float = 0.0
    # The scoreboard gives every creep score rounded down to tens, so 0 to 9 creeps are not in it,
    # 4.5 on average; that many are there to miss by the second time.
    unshown_creeps: float = 4.5
    first_creeps_at_seconds: tuple[float, float] = (75.0, 165.0)
    # How far off the count is then, as a standard deviation.
    unshown_creeps_spread: float = 2.9
    # An enemy's creep score counts only what your team saw, and nobody sees a jungler farm: at
    # 20:00 five enemy junglers' scores were 70 to 110 creeps short. Their level is shown, though,
    # and a jungler of a level has farmed about this much: at 20:00 to within a standard deviation
    # of 14 creeps, against 22 by the clock.
    jungle_creeps_by_level: Curve = (
        (1, 0.0),
        (2, 4.0),
        (4, 22.5),
        (9, 83.0),
        (13, 139.0),
        (18, 222.0),
    )
    jungle_creeps_per_second: float = 0.107
    # What each role earns that neither the scoreboard nor the feed shows, in gold a second, by
    # the match timelines: the support's item, the plates of turrets that did not fall, and the
    # roles' quests. The bottom laner's is seen the most: about 450 between 11:00 and 15:00.
    top_unseen_rates: GoldRates = ((300.0, 0.3), (900.0, 0.2), (1200.0, 0.0))
    jungle_unseen_rates: GoldRates = ((75.0, 0.07), (300.0, 0.35), (1500.0, 0.05))
    middle_unseen_rates: GoldRates = ((300.0, 0.1), (480.0, 0.25), (900.0, 0.0))
    bottom_unseen_rates: GoldRates = ((300.0, 0.05), (660.0, 1.9), (900.0, 0.7))
    support_unseen_rates: GoldRates = ((75.0, 0.7), (480.0, 1.2), (900.0, 0.9), (1500.0, 0.75))
    # How far the model is off by a moment, as a standard deviation in gold for each second since
    # the first: 140 at 10:00, 230 at 15:00, 330 at 20:00 and 420 at 25:00 over the past games. An
    # enemy jungler's farm is unsure besides.
    spread_starts_at_seconds: float = 150.0
    spread_gold_per_second: float = 0.3
    unseen_farm_spread_gold_per_second: float = 0.26
    # After a shopping trip, the gold left in hand, by the timelines at 265 trips of the three
    # recorded standard games: 189 give or take 200 with a teammate, and with an enemy, whose trip
    # is seen only when they next are, 546 give or take 466, as they have earned more since. With
    # one number for both, in each of the five recorded games the enemies came out too poor and the
    # teammates too rich, the enemies by more the later it was.
    leftover_mean_gold: float = 190.0
    leftover_standard_deviation_gold: float = 200.0
    enemy_leftover_mean_gold: float = 550.0
    enemy_leftover_standard_deviation_gold: float = 470.0
    # What an enemy still holds of that when their trip is seen, for part of what they earned since
    # is spent on items not seen yet: 309 on average in the 20 recorded minutes that began within
    # 15 seconds of one, and 283 to 333 by the other two games for each of the three.
    enemy_held_after_trip_gold: float = 300.0
    # The scoreboard gives an enemy's items as last seen: in 25% of 655 enemy player-minutes of the
    # recorded games the timeline had over 300 gold more of them. So of what an enemy seems to hold
    # beyond this much, this share is taken to be spent, give or take that share (one standard
    # deviation). It brings the error of what an enemy holds in the five games from 319 to 561 gold
    # down to 281 to 504, and each game left out, the others' best share, a fifth, to 283 to 504.
    # How sure the share is was set on the five games themselves.
    surely_held_gold: float = 500.0
    unseen_spending_share: float = 0.25
    unseen_spending_spread_share: float = 0.55
    # A shopping trip buys at least this much, and ends when nothing more is bought for this long.
    shopping_trip_min_gold: float = 300.0
    shopping_trip_end_seconds: float = 5.0
    # A sale gives back 70% of the price; a starter item's 40%: one of the lane's items that cost
    # no more than this (a Doran's Shield and a Refillable Potion in the recordings, where a 950
    # gold lane item gave 70%).
    sale_loss_share: float = 0.3
    starter_sale_loss_share: float = 0.6
    starter_item_max_price: float = 450.0
    # An item gone alone this soon after it came was a purchase undone, which gives it all back:
    # the player's own, told by their gold, left within 15 seconds in 47 recorded games.
    undo_seconds: float = 30.0
    # The bottom laner's quest, done at 11:32 to 14:43 in the recordings, moves their boots out of
    # the inventory into a place of their own; a basic pair is finished there, out of sight, so
    # the boots count as a finished pair. 0 where the quest does no such thing. The four pairs seen
    # to move had come 52 to 488 seconds before, so a pair gone within `undo_seconds` was undone.
    quest_boots_gold: float = 1100.0
    quest_boots_from_seconds: float = 690.0
    # The band, as wide as the spreads above make it, is widened by about the 80th percentile of
    # the error over the band in the owner's five full Rift recordings, three standard and two
    # Swiftplay. Each left out in turn, the others' 0.97 to 1.03 held the gold earned in it 73, 72,
    # 81, 86 and 85% of the time. That is five games and 45 players, not the 1,179 player-minutes
    # they make: a player's error is much the same a minute later (a correlation of 0.79). And only
    # the numbers said to be were left out so. What is left after a trip and Swiftplay's raise of
    # the prices were read off these same five games, so how often the band holds in the next one is
    # not known yet. One number does for both modes, and for early and late: the spread that grows
    # with the clock is what tells them apart.
    band_width_scale: float = 1.06


class SwiftplayGoldRules(GoldRules):
    """The same for Swiftplay, whose economy is another.

    From the player's own exact gold in the owner's two full Swiftplay recordings, and the match
    timelines of 117 past Swiftplay games of patches 16.20 to 16.22, neither of the two among
    them.

    `tuning.json`'s "swiftplay_gold".
    """

    starting_gold: float = 1400.0
    quest_boots_gold: float = 0.0
    # A kill pays 300 whatever the victim's level: six assists on victims of level 18 paid the
    # player half of 300, raised with the clock, to within 1%, and over the past games a level adds
    # 0.4 gold give or take 0.6, where standard Rift's adds 7 to 9. The game's first pays no more:
    # 309 at the median of 92, against 400.
    base_bounty_gold_per_level: float = 0.0
    first_blood_gold: float = 0.0
    # The bounty above that is standard Rift's, not yet confirmed here: the killer gets about half
    # of it in the past games, and their team-mates some of the rest. Halved for the killer alone,
    # it brought each player's error down by 1% and put the teams' lead off by up to a fifth more.
    # A melee creep's 20 gold is 27 at 4:00 and 32 at 28:00; an assist and a turret grow as much.
    price_multipliers: Curve = ((65.0, 1.05), (240.0, 1.36), (480.0, 1.40), (1680.0, 1.61))
    # A jungle camp pays 0.87 of standard Rift's, before 8:00 and after.
    jungle_gold_per_creep: GoldRates = ((0.0, 19.8), (480.0, 20.5), (900.0, 21.4), (1500.0, 22.6))
    catch_up_gold_per_second: float = 0.0033
    turret_gold: tuple[tuple[str, float, float], ...] = (
        ("outer", 80.0, 350.0),
        ("inner", 55.0, 350.0),
        ("inhibitor", 30.0, 300.0),
        ("nexus", 50.0, 0.0),
    )
    outer_turret_shared_gold_without_plates: float = 400.0
    inhibitor_gold: float = 0.0
    jungle_creeps_by_level: Curve = (
        (3, 0.0),
        (4, 4.6),
        (6, 25.0),
        (9, 48.0),
        (11, 65.0),
        (14, 91.0),
        (18, 125.0),
    )
    # Unlike standard Rift's, these are not yet explained: lumps of up to 530 gold come to the
    # player's own gold with no kill, creep or turret beside them, most between 5:00 and 11:00.
    # Fitted on the past games with every other price here in place.
    top_unseen_rates: GoldRates = (
        (75.0, 1.55),
        (300.0, 4.4),
        (480.0, 3.45),
        (660.0, 2.75),
        (900.0, 2.5),
        (1200.0, 1.65),
    )
    jungle_unseen_rates: GoldRates = (
        (75.0, 0.75),
        (300.0, 2.0),
        (660.0, 1.6),
        (900.0, 1.4),
        (1200.0, 1.75),
    )
    middle_unseen_rates: GoldRates = (
        (75.0, 1.55),
        (300.0, 3.7),
        (480.0, 3.25),
        (660.0, 2.25),
        (900.0, 1.1),
        (1200.0, 1.4),
    )
    bottom_unseen_rates: GoldRates = (
        (75.0, 1.45),
        (300.0, 3.15),
        (480.0, 2.9),
        (660.0, 2.2),
        (900.0, 1.95),
        (1200.0, 2.15),
    )
    support_unseen_rates: GoldRates = (
        (75.0, 2.35),
        (300.0, 3.8),
        (480.0, 3.7),
        (660.0, 2.3),
        (900.0, 1.95),
        (1200.0, 0.85),
    )
    spread_starts_at_seconds: float = 75.0
    spread_gold_per_second: float = 0.7
    # At 179 trips of the two recorded Swiftplay games.
    leftover_mean_gold: float = 360.0
    leftover_standard_deviation_gold: float = 410.0
    enemy_leftover_mean_gold: float = 700.0
    enemy_leftover_standard_deviation_gold: float = 450.0
    # All of it: 769 on average in 22 such minutes.
    enemy_held_after_trip_gold: float = 700.0


GOLD_RULES: Final = GoldRules()
SWIFTPLAY_GOLD_RULES: Final = SwiftplayGoldRules()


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

    def pay_for_champions(self, key: PlayerKey, gold: float, price_multiplier: float) -> None:
        """Take in what a kill paid its killer or an assister.

        Args:
            key: The player paid.
            gold: The gold, before the mode raises it; bounties and leads are counted in it.
            price_multiplier: What the mode raises it by.
        """
        self.champion_gold[key] += gold * price_multiplier
        self.earned_since_death[key] += gold
        self.team_gold[key[0]] += gold
        self.deaths_in_a_row[key] = 0
        self.is_first_blood_paid = True

    def pay_for_objectives(self, key: PlayerKey, gold: float, price_multiplier: float) -> None:
        """Take in what an objective paid a player.

        Args:
            key: The player paid.
            gold: The gold, before the mode raises it.
            price_multiplier: What the mode raises it by.
        """
        self.objective_gold[key] += gold * price_multiplier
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
class _Anchor:
    """The last moment a player's total gold was estimated afresh, and their income then."""

    game_time_seconds: float
    mean_gold: float
    variance: float
    income_gold: float


@dataclass
class _PlayerGold:
    """What the tracker remembers of one player between answers."""

    anchor: _Anchor
    inventory: Counter[int]
    items_by_id: dict[int, ScoreboardItem]
    inventory_worth: float
    level: int
    level_reached_at_seconds: float
    observed_at_seconds: float = 0.0
    # The creeps they have killed, those the scoreboard does not show estimated, and their gold.
    creep_count: float = 0.0
    creep_gold: float = 0.0
    # What they were paid for being behind, and their total by the last answer to work it out.
    catch_up_gold: float = 0.0
    estimated_gold: float = 0.0
    # What was bought and is no longer owned (drunk, placed, grown up, or lost on a sale), less
    # what is owned and was never paid for, as a rune's boots are.
    spent_beyond_inventory_gold: float = 0.0
    # What an enemy has likely spent since their trips on items not seen yet, as far as the trips
    # moved the estimate of what they earned.
    unseen_spending_gold: float = 0.0
    # The inventory's worth before the shopping trip under way, if one is.
    shopping_trip_start_worth: float | None = None
    last_purchase_seconds: float = 0.0
    # When each item of the inventory last came into it, by its id.
    arrived_at_seconds: dict[int, float] = field(default_factory=dict)
    # What the player on this machine has earned, by their own gold, and what they held at the last
    # answer; None for the others.
    exact_total_gold: float | None = None
    gold_in_hand: float | None = None


def passive_gold(game_time_seconds: float, rules: GoldRules = GOLD_RULES) -> float:
    """Return the passive gold every player has earned by a moment of the game.

    Args:
        game_time_seconds: The moment.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    return _gold_until(rules.passive_gold_rates, game_time_seconds)


def unseen_role_gold(role: str, game_time_seconds: float, rules: GoldRules = GOLD_RULES) -> float:
    """Return what a role has usually earned that neither the scoreboard nor the feed shows.

    Args:
        role: The role, given or worked out; empty when unknown, taken as the middle lane.
        game_time_seconds: The moment.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    rates_by_role = {
        "TOP": rules.top_unseen_rates,
        "JUNGLE": rules.jungle_unseen_rates,
        "BOTTOM": rules.bottom_unseen_rates,
        "UTILITY": rules.support_unseen_rates,
    }
    return _gold_until(rates_by_role.get(role, rules.middle_unseen_rates), game_time_seconds)


def gold_per_creep(
    creep_kind: CreepKind, game_time_seconds: float, rules: GoldRules = GOLD_RULES
) -> float:
    """Return what one point of creep score pays at a moment of the game.

    Args:
        creep_kind: "lane" for lane creeps, "jungle" for the jungle's camps.
        game_time_seconds: The moment.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    rates = rules.jungle_gold_per_creep if creep_kind == "jungle" else rules.lane_gold_per_creep
    rate = next((rate for start, rate in reversed(rates) if game_time_seconds >= start), 0.0)
    return rate * _value_on(rules.price_multipliers, game_time_seconds)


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


def can_price_the_items(snapshot: GameSnapshot, item_catalog: ItemCatalog | None) -> bool:
    """Return whether what the players hold can be priced.

    Without the patch's catalog an item has only the scoreboard's price, which is what combining
    its parts costs and not what it is worth: gold built on it reads thousands short.

    Args:
        snapshot: The game's state.
        item_catalog: The patch's items; None while unknown.

    Returns:
        Whether the catalog is there, or nobody holds an item.
    """
    return item_catalog is not None or not any(player.items for player in snapshot.players)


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
        price_multiplier = _value_on(rules.price_multipliers, event.event_time_seconds)
        if event.event_name == CHAMPION_KILL_EVENT:
            victim = snapshot.player_named(event.victim_name)
            if victim is None:
                continue
            victim_level = (victim_levels or {}).get(event.event_id, victim.level)
            payments = _kill_payments(
                event, snapshot, victim, victim_level=victim_level, ledger=ledger, rules=rules
            )
            for key, gold in payments:
                ledger.pay_for_champions(key, gold, price_multiplier)
            ledger.count_death(player_key(victim))
        else:
            for key, gold in _objective_payments(event, snapshot, rules):
                ledger.pay_for_objectives(key, gold, price_multiplier)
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


def chance_of_affording(estimate: GoldEstimate, cost_gold: float) -> float:
    """Return the chance that a player holds at least some gold unspent.

    Args:
        estimate: The player's gold.
        cost_gold: The gold, such as the rest of an item's price.

    Returns:
        The chance, from 0 to 1; 0 or 1 when the gold is exact.
    """
    if estimate.unspent_band_gold <= 0:
        return 1.0 if estimate.unspent_gold >= cost_gold else 0.0
    standard_deviation_gold = estimate.unspent_band_gold / BAND_STANDARD_DEVIATIONS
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

    def __init__(
        self, rules: GoldRules = GOLD_RULES, swiftplay_rules: GoldRules = SWIFTPLAY_GOLD_RULES
    ) -> None:
        """Start with no game.

        Args:
            rules: The gold numbers.
            swiftplay_rules: The same for a Swiftplay.
        """
        self.rules: Final = rules
        self.swiftplay_rules: Final = swiftplay_rules
        self._players: Final[dict[PlayerKey, _PlayerGold]] = {}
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
        self._last_game_time_seconds = game_time_seconds
        rules = self.swiftplay_rules if snapshot.game_data.is_swiftplay else self.rules
        # A rise in an inventory's worth is a purchase only between two answers priced by the
        # same catalog: without one the scoreboard's prices are the combine costs, and the
        # catalog's arrival raises every inventory's worth at once, which is no shopping trip.
        are_prices_comparable = item_catalog is not None and item_catalog is self._last_item_catalog
        self._last_item_catalog = item_catalog
        self._note_victim_levels(snapshot)
        self._pay_who_is_behind(game_time_seconds, rules)
        gold_from_feed = feed_gold(snapshot, rules, self._victim_levels)
        ally_team = snapshot.ally_team()
        estimates: dict[PlayerKey, GoldEstimate] = {}
        for player, role_guess in zip(snapshot.players, assign_roles(snapshot), strict=True):
            key = player_key(player)
            your_gold_in_hand = (
                snapshot.active_player.current_gold
                if snapshot.active_player is not None and snapshot.is_active_player(player)
                else None
            )
            state = self._players.get(key) or _first_sight(
                player, game_time_seconds, item_catalog, rules
            )
            self._players[key] = state
            is_farm_unseen = creep_kind_of(player) == "jungle" and player.team != ally_team
            _count_creeps(state, player, game_time_seconds, rules, is_farm_unseen=is_farm_unseen)
            _follow_the_inventory(
                state,
                player,
                role=role_guess.role,
                game_time_seconds=game_time_seconds,
                item_catalog=item_catalog,
                are_prices_comparable=are_prices_comparable,
                gold_in_hand=your_gold_in_hand,
                rules=rules,
            )
            state.observed_at_seconds = game_time_seconds
            paid_gold = gold_from_feed.get(key, NO_FEED_GOLD)
            income_gold = (
                passive_gold(game_time_seconds, rules)
                + state.creep_gold
                + paid_gold.champion_gold
                + paid_gold.objective_gold
                + unseen_role_gold(role_guess.role, game_time_seconds, rules)
                + state.catch_up_gold
            )
            estimates[key] = (
                _exact(
                    state,
                    your_gold_in_hand,
                    rules.starting_gold,
                    are_prices_comparable=are_prices_comparable,
                )
                if your_gold_in_hand is not None
                else _estimate(
                    state,
                    income_gold,
                    game_time_seconds,
                    rules,
                    is_enemy=player.team != ally_team,
                    is_farm_unseen=is_farm_unseen,
                )
            )
            state.estimated_gold = estimates[key].total_gold
        return estimates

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

    def _pay_who_is_behind(self, game_time_seconds: float, rules: GoldRules) -> None:
        """Add what Swiftplay paid those behind the ten players' average since the last answer.

        Args:
            game_time_seconds: The game's clock.
            rules: The gold numbers.
        """
        if rules.catch_up_gold_per_second <= 0 or not self._players:
            return
        states = self._players.values()
        average_gold = sum(state.estimated_gold for state in states) / len(states)
        for state in states:
            seconds = max(0.0, game_time_seconds - state.observed_at_seconds)
            gold_behind = max(0.0, average_gold - state.estimated_gold)
            state.catch_up_gold += rules.catch_up_gold_per_second * gold_behind * seconds


def _first_sight(
    player: ScoreboardPlayer,
    game_time_seconds: float,
    item_catalog: ItemCatalog | None,
    rules: GoldRules,
) -> _PlayerGold:
    """Return what is known of a player before anything they earned is counted.

    Args:
        player: The player.
        game_time_seconds: The game's clock.
        item_catalog: The patch's items; None while unknown.
        rules: The gold numbers.

    Returns:
        Their state, from the game's start.
    """
    return _PlayerGold(
        anchor=_Anchor(0.0, rules.starting_gold, 0.0, 0.0),
        inventory=_inventory_counts(player.items),
        items_by_id={item.item_id: item for item in player.items},
        inventory_worth=inventory_worth(player.items, item_catalog, rules),
        level=player.level,
        level_reached_at_seconds=game_time_seconds,
        estimated_gold=rules.starting_gold,
    )


def _count_creeps(
    state: _PlayerGold,
    player: ScoreboardPlayer,
    game_time_seconds: float,
    rules: GoldRules,
    *,
    is_farm_unseen: bool,
) -> None:
    """Add the creeps killed since the last answer, at the rate halfway between the two.

    Args:
        state: The player's state.
        player: The player now.
        game_time_seconds: The game's clock.
        rules: The gold numbers.
        is_farm_unseen: Whether they are an enemy jungler, whose farm the scoreboard leaves out.
    """
    if player.level != state.level:
        state.level = player.level
        state.level_reached_at_seconds = game_time_seconds
    first_creep_seconds, all_missing_seconds = rules.first_creeps_at_seconds
    missing_share = (game_time_seconds - first_creep_seconds) / (
        all_missing_seconds - first_creep_seconds
    )
    counted_creeps = player.scores.creep_score + rules.unshown_creeps * min(
        max(missing_share, 0.0), 1.0
    )
    creep_count = (
        max(counted_creeps, _usual_jungle_creeps(state, game_time_seconds, rules))
        if is_farm_unseen
        else counted_creeps
    )
    if creep_count <= state.creep_count:
        return
    halfway_seconds = (state.observed_at_seconds + game_time_seconds) / 2
    state.creep_gold += (creep_count - state.creep_count) * gold_per_creep(
        creep_kind_of(player), halfway_seconds, rules
    )
    state.creep_count = creep_count


def _usual_jungle_creeps(state: _PlayerGold, game_time_seconds: float, rules: GoldRules) -> float:
    """Return how many creeps a jungler of a level has usually farmed, some time into it.

    Args:
        state: The jungler's state.
        game_time_seconds: The game's clock.
        rules: The gold numbers.

    Returns:
        The creeps: what the level takes and the usual pace since, short of the next level's.
    """
    level_creeps = _value_on(rules.jungle_creeps_by_level, state.level)
    next_level_creeps = _value_on(rules.jungle_creeps_by_level, state.level + 1)
    farming_since_seconds = max(state.level_reached_at_seconds, rules.first_creeps_at_seconds[0])
    creeps_since = rules.jungle_creeps_per_second * max(
        0.0, game_time_seconds - farming_since_seconds
    )
    is_last_level = state.level >= rules.jungle_creeps_by_level[-1][0]
    return level_creeps + (
        creeps_since if is_last_level else min(creeps_since, next_level_creeps - level_creeps)
    )


def _follow_the_inventory(
    state: _PlayerGold,
    player: ScoreboardPlayer,
    *,
    role: str,
    game_time_seconds: float,
    item_catalog: ItemCatalog | None,
    are_prices_comparable: bool,
    gold_in_hand: float | None,
    rules: GoldRules,
) -> None:
    """Count what left the inventory since the last answer, and follow a shopping trip.

    Without the patch's catalog, and on the answer it arrives with, no shopping trip is
    followed, and one under way is dropped: its start was priced otherwise.

    Args:
        state: The player's state.
        player: The player.
        role: Their role.
        game_time_seconds: The game's clock.
        item_catalog: The patch's items; None while unknown.
        are_prices_comparable: Whether this answer and the last were priced by the same
            catalog, so that a rise in the inventory's worth is a purchase.
        gold_in_hand: What the player on this machine holds; None for the others.
        rules: The gold numbers.
    """
    inventory = _inventory_counts(player.items)
    worth = inventory_worth(player.items, item_catalog, rules)
    vanished = state.inventory - inventory
    arrived = inventory - state.inventory
    items_by_id = {item.item_id: item for item in player.items}
    gold_rise = (
        gold_in_hand - state.gold_in_hand
        if gold_in_hand is not None and state.gold_in_hand is not None
        else None
    )
    state.spent_beyond_inventory_gold += sum(
        _cost_of_losing(
            state.items_by_id[item_id],
            item_catalog,
            rules,
            is_quest_place_possible=(
                role == "BOTTOM"
                and gold_in_hand is None
                and game_time_seconds >= rules.quest_boots_from_seconds
            ),
            is_anything_new=bool(arrived),
            held_seconds=game_time_seconds - state.arrived_at_seconds.get(item_id, 0.0),
            gold_back=gold_rise / count if gold_rise is not None else None,
        )
        * count
        for item_id, count in vanished.items()
        if item_id in state.items_by_id
    )
    if not vanished:
        state.spent_beyond_inventory_gold -= sum(
            _item_price(items_by_id[item_id], item_catalog, rules) * count
            for item_id, count in arrived.items()
            if _is_given(items_by_id[item_id], item_catalog)
        )
    if not are_prices_comparable:
        state.shopping_trip_start_worth = None
    elif worth > state.inventory_worth:
        if state.shopping_trip_start_worth is None:
            state.shopping_trip_start_worth = state.inventory_worth
        state.last_purchase_seconds = game_time_seconds
    state.arrived_at_seconds.update(dict.fromkeys(arrived, game_time_seconds))
    state.inventory = inventory
    state.items_by_id = items_by_id
    state.inventory_worth = worth
    state.gold_in_hand = gold_in_hand


def _cost_of_losing(
    item: ScoreboardItem,
    item_catalog: ItemCatalog | None,
    rules: GoldRules,
    *,
    is_quest_place_possible: bool,
    is_anything_new: bool,
    held_seconds: float,
    gold_back: float | None,
) -> float:
    """Return what an item that left the inventory cost beyond its worth there.

    Args:
        item: The item.
        item_catalog: The patch's items; None while unknown.
        rules: The gold numbers.
        is_quest_place_possible: Whether boots can have moved to the place the bottom laner's quest
            gives them. Never asked of the player on this machine: their gold in hand tells what
            they paid, and `_exact` makes up what is missing here.
        is_anything_new: Whether another item came at the same time, which it went into.
        held_seconds: How long they had it.
        gold_back: How much more the player on this machine holds than before it left, at most what
            it gave back; None for the others, whose gold in hand is not known.

    Returns:
        Its whole price when used up, as a grown jungle pet is; nothing when it went into a new
        item or its purchase was undone; a finished pair's price for boots the bottom laner's
        quest moved out of the inventory; the share a sale does not give back otherwise.
    """
    price = _item_price(item, item_catalog, rules)
    is_given = _is_given(item, item_catalog)
    is_soon_gone = held_seconds <= rules.undo_seconds
    is_price_back = gold_back is not None and gold_back >= price
    # Someone else's potion or ward gone so soon was used, as the player's own were; and with a
    # potion drunk later the gold can be a kill's.
    is_undone = not is_given and (
        (is_soon_gone and is_price_back) if item.is_consumable else (is_soon_gone or is_price_back)
    )
    if is_undone:
        return 0.0
    if item.is_consumable:
        return price
    if is_anything_new:
        return 0.0
    categories = _categories(item, item_catalog)
    if is_quest_place_possible and BOOTS_CATEGORY in categories and rules.quest_boots_gold > 0:
        return max(price, rules.quest_boots_gold)
    is_lane_item = LANE_ITEM_CATEGORY in categories
    # The catalog calls what laners and junglers both start with, a Refillable Potion, "Jungle" too.
    is_pet_grown_up = JUNGLE_PET_CATEGORY in categories and not is_lane_item
    if is_given or is_pet_grown_up:
        return price
    is_starter_item = is_lane_item and price <= rules.starter_item_max_price
    return (rules.starter_sale_loss_share if is_starter_item else rules.sale_loss_share) * price


def _exact(
    state: _PlayerGold, current_gold: float, starting_gold: float, *, are_prices_comparable: bool
) -> GoldEstimate:
    """Return the exact gold of the player on this machine.

    On the loading screen the game gives 0, and the starting gold once its clock runs. They have
    that gold already there, as everyone else is taken to, or their team would seem behind by it.

    Nobody loses gold they earned, so when their gold in hand and what they own come to less
    than the answer before, the rest went on what the inventory never showed: an elixir drunk
    in the shop.

    Args:
        state: Their state.
        current_gold: Their gold in hand, as the game gives it.
        starting_gold: What everyone starts the game with.
        are_prices_comparable: Whether this answer and the last were priced by the same
            catalog, so that a fall is gold spent.

    Returns:
        Their gold.
    """
    is_loading = current_gold <= 0 and state.exact_total_gold is None and not state.inventory
    if is_loading:
        return _exact_estimate(starting_gold, starting_gold)
    shown_gold = current_gold + state.inventory_worth + state.spent_beyond_inventory_gold
    if are_prices_comparable and state.exact_total_gold is not None:
        state.spent_beyond_inventory_gold += max(0.0, state.exact_total_gold - shown_gold)
    total_gold = current_gold + state.inventory_worth + state.spent_beyond_inventory_gold
    state.exact_total_gold = total_gold
    return _exact_estimate(total_gold, current_gold)


def _exact_estimate(total_gold: float, unspent_gold: float) -> GoldEstimate:
    """Return gold known exactly, without a band.

    Args:
        total_gold: What the player has earned.
        unspent_gold: What of it they hold.

    Returns:
        The gold.
    """
    return GoldEstimate(
        source="exact",
        total_gold=round(total_gold),
        unspent_gold=round(unspent_gold),
        band_gold=0,
        unspent_band_gold=0,
    )


def _estimate(
    state: _PlayerGold,
    income_gold: float,
    game_time_seconds: float,
    rules: GoldRules,
    *,
    is_enemy: bool,
    is_farm_unseen: bool,
) -> GoldEstimate:
    """Return a player's gold, after the measurements this answer brings.

    Args:
        state: The player's state.
        income_gold: Their modelled income so far, the starting gold aside.
        game_time_seconds: The game's clock.
        rules: The gold numbers.
        is_enemy: Whether they are an enemy, whose items are shown as last seen.
        is_farm_unseen: Whether they are an enemy jungler, whose farm is estimated.

    Returns:
        Their gold.
    """
    anchor = state.anchor
    modelled_gold = anchor.mean_gold + income_gold - anchor.income_gold
    # The model's error wanders, by larger steps the later the game: what it adds between two
    # moments does not follow from what it added before.
    modelled_variance = anchor.variance + max(
        0.0,
        _model_variance(game_time_seconds, rules, is_farm_unseen=is_farm_unseen)
        - _model_variance(anchor.game_time_seconds, rules, is_farm_unseen=is_farm_unseen),
    )
    measured_gold, measured_variance = _after_a_shopping_trip(
        state, modelled_gold, modelled_variance, game_time_seconds, rules, is_enemy=is_enemy
    )
    owned_gold = state.inventory_worth + state.spent_beyond_inventory_gold
    floored_gold = max(measured_gold, owned_gold)
    if (floored_gold, measured_variance) != (modelled_gold, modelled_variance):
        state.anchor = _Anchor(game_time_seconds, floored_gold, measured_variance, income_gold)
    unshown_creep_gold = (
        rules.unshown_creeps_spread * gold_per_creep("lane", game_time_seconds, rules)
        if state.creep_count > 0
        else 0.0
    )
    standard_deviation = math.sqrt(measured_variance + unshown_creep_gold**2)
    seemingly_held_gold = max(0.0, floored_gold - owned_gold - state.unseen_spending_gold)
    doubtful_gold = max(0.0, seemingly_held_gold - rules.surely_held_gold) if is_enemy else 0.0
    unspent_standard_deviation = math.hypot(
        standard_deviation, rules.unseen_spending_spread_share * doubtful_gold
    )
    band_width = rules.band_width_scale * BAND_STANDARD_DEVIATIONS
    return GoldEstimate(
        source="estimate",
        total_gold=round(floored_gold),
        unspent_gold=round(seemingly_held_gold - rules.unseen_spending_share * doubtful_gold),
        band_gold=round(band_width * standard_deviation),
        unspent_band_gold=round(band_width * unspent_standard_deviation),
    )


def _model_variance(game_time_seconds: float, rules: GoldRules, *, is_farm_unseen: bool) -> float:
    """Return how far the income model alone is off by a moment, as a variance.

    Args:
        game_time_seconds: The moment.
        rules: The gold numbers.
        is_farm_unseen: Whether the player is an enemy jungler, whose farm is estimated.

    Returns:
        The variance of a player's total gold.
    """
    seconds = max(0.0, game_time_seconds - rules.spread_starts_at_seconds)
    farm_rate = rules.unseen_farm_spread_gold_per_second if is_farm_unseen else 0.0
    return (rules.spread_gold_per_second**2 + farm_rate**2) * seconds**2


def _after_a_shopping_trip(
    state: _PlayerGold,
    mean_gold: float,
    variance: float,
    game_time_seconds: float,
    rules: GoldRules,
    *,
    is_enemy: bool,
) -> tuple[float, float]:
    """Weigh the end of a shopping trip, if one just ended, against the model's estimate.

    Args:
        state: The player's state.
        mean_gold: The model's estimate of their total gold.
        variance: Its variance.
        game_time_seconds: The game's clock.
        rules: The gold numbers.
        is_enemy: Whether they are an enemy, whose trip is seen some time after it.

    Returns:
        The estimate and its variance after the measurement; unchanged without one.
    """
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
    leftover_mean_gold, leftover_standard_deviation_gold = (
        (rules.enemy_leftover_mean_gold, rules.enemy_leftover_standard_deviation_gold)
        if is_enemy
        else (rules.leftover_mean_gold, rules.leftover_standard_deviation_gold)
    )
    measured_gold = state.inventory_worth + state.spent_beyond_inventory_gold + leftover_mean_gold
    measurement_variance = leftover_standard_deviation_gold**2
    gain = variance / (variance + measurement_variance)
    if is_enemy:
        spent_since_gold = leftover_mean_gold - rules.enemy_held_after_trip_gold
        state.unseen_spending_gold += gain * (spent_since_gold - state.unseen_spending_gold)
    return mean_gold + gain * (measured_gold - mean_gold), (1.0 - gain) * variance


def _value_on(curve: Curve, place: float) -> float:
    """Return a curve's value at a place, its first or last value beyond its ends.

    Args:
        curve: The curve.
        place: The moment or level.

    Returns:
        The value, on the straight line between the two points beside the place.
    """
    first_place, first_value = curve[0]
    if place <= first_place:
        return first_value
    for (start_place, start_value), (end_place, end_value) in pairwise(curve):
        if place <= end_place:
            share = (place - start_place) / (end_place - start_place)
            return start_value + share * (end_value - start_value)
    return curve[-1][1]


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
    assisted_gold = (base_gold - repeated_death_loss) * rules.assist_share
    assist_gold = assisted_gold / len(assisters) if assisters else 0.0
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


def _is_support_item(item_id: int, item_catalog: ItemCatalog | None) -> bool:
    """Return whether an item is the support's, at any stage of its quest.

    Args:
        item_id: The item.
        item_catalog: The patch's items; None while unknown.

    Returns:
        Whether it is World Atlas or an item it grows into.
    """
    catalog_item = item_catalog.items_by_id.get(item_id) if item_catalog is not None else None
    return item_id in SUPPORT_ITEM_IDS or (
        catalog_item is not None and BOUNTY_OF_WORLDS_ID in catalog_item.builds_from
    )


def _item_price(item: ScoreboardItem, item_catalog: ItemCatalog | None, rules: GoldRules) -> float:
    """Return what one of an item cost: each stage of the support item what World Atlas did.

    Args:
        item: The item.
        item_catalog: The patch's items; None while unknown.
        rules: The gold numbers.

    Returns:
        The gold.
    """
    if _is_support_item(item.item_id, item_catalog):
        atlas_price = item_catalog.total_price(WORLD_ATLAS_ID) if item_catalog else None
        return float(atlas_price) if atlas_price is not None else rules.support_item_gold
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
        and not _is_support_item(item.item_id, item_catalog)
    )
