"""What the engine tells the overlay: the contract between the Python engine and the widgets.

The overlay's widgets read this as JSON from `/state` and `/events`; `overlay/web/src/state.ts`
declares the same shape for TypeScript. The contract's JSON Schema is kept beside it in
`overlay/web/overlay_state.schema.json`, and a test fails when the two differ, so a change here
shows up in review next to the TypeScript that has to follow it.
"""

import json
import sys
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class DragonTimer(BaseModel):
    """The next dragon or Elder Dragon: when it spawns, and the race for the soul.

    Every value restates the kill feed and the map; nothing here is estimated.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    objective: Literal["dragon", "elder_dragon"]
    status: Literal["not_spawned", "respawning", "alive"]
    spawns_at_game_time_seconds: float
    ally_dragon_count: int
    enemy_dragon_count: int
    soul_type: str | None
    soul_holder: Literal["ally", "enemy"] | None


class ObjectiveTimer(BaseModel):
    """The next spawn of an epic monster other than the dragons.

    `is_rule_verified` is false while its spawn rule is not yet confirmed for this season, so the
    widget can mark the timer as provisional.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    objective: Literal["baron", "rift_herald", "voidgrubs"]
    status: Literal["not_spawned", "respawning", "alive", "gone"]
    spawns_at_game_time_seconds: float | None
    is_rule_verified: bool


class BuffTimer(BaseModel):
    """A team's Baron or Elder buff, and when it runs out."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    buff: Literal["baron", "elder"]
    holder: Literal["ally", "enemy"]
    ends_at_game_time_seconds: float


class InhibitorTimer(BaseModel):
    """A destroyed inhibitor, and when it comes back.

    `is_rule_verified` is false where the respawn time is not yet confirmed for the map (off the
    Rift), so the widget can mark the timer as provisional.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    side: Literal["ally", "enemy"]
    lane: Literal["top", "mid", "bot"]
    respawns_at_game_time_seconds: float
    is_rule_verified: bool


class LaneStructures(BaseModel):
    """One side's lane: how many of its three turrets are down, and whether its inhibitor is open.

    Exact: it restates the feed's turret and inhibitor announcements.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    side: Literal["ally", "enemy"]
    lane: Literal["top", "mid", "bot"]
    # Of the lane's outer, inner and inhibitor turrets.
    turrets_down: int = Field(ge=1, le=3)
    # The inhibitor turret is down and the inhibitor stands: the inhibitor can be taken.
    is_inhibitor_exposed: bool


class HowlingAbyssBase(BaseModel):
    """What still stands of one side's base on the Howling Abyss, ARAM's map of a single lane.

    Exact: it restates the feed. The buildings fall in one order, each open to attack once the one
    before it is down: the outer turret, the inhibitor's turret, the inhibitor, and while that is
    down the two nexus turrets and then the nexus. The inhibitor comes back, and the nexus and its
    turrets are then out of reach again; its turrets stay down.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    side: Literal["ally", "enemy"]
    # What the other team can hit next.
    next_building: Literal["outer_turret", "inhibitor_turret", "inhibitor", "nexus_turret", "nexus"]
    nexus_turrets_standing: int = Field(ge=0, le=2)


class CombatStats(BaseModel):
    """A player's combat stats.

    Exact for the player on this machine, whose stats the game gives in full. For the others an
    estimate: the champion's base stats grown to their level, plus their items' stats, at this
    patch's numbers; runes, passives, stacks and buffs are not counted.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["exact", "estimate"]
    health: float
    armor: float
    magic_resist: float
    attack_damage: float
    ability_power: float
    attack_speed: float
    move_speed: float


class RankedStanding(BaseModel):
    """A player's rank in one ranked queue this season."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    queue: Literal["solo", "flex"]
    # As the client names it: "IRON" to "CHALLENGER"; the division "I" to "IV".
    tier: str
    division: str
    league_points: int
    wins: int
    losses: int


class PlayerIntel(BaseModel):
    """What a player's record says before the game: rank, recent form, and the champion and role.

    From the League client's ranked stats and match history for the player. The recent games are
    those on Summoner's Rift, remakes left out.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Solo queue's rank, or flex's when solo has none; None when unranked or unknown.
    ranked: RankedStanding | None
    recent_game_count: int
    recent_win_count: int
    # Wins in a row from the latest game when positive, losses when negative.
    streak: int
    champion_game_count: int
    champion_win_count: int
    # The position most of their recent games were in, when one clearly is; empty otherwise.
    usual_position: str
    # Whether this game's position is not their usual one.
    is_off_role: bool
    # A likely jungler's usual first camp's side, "blue" or "red" buff's half of their jungle, the
    # half of the map that is this game ("top" or "bot"), and how many of the recent jungle games
    # read started there; None and 0 when not known.
    jungle_start_side: Literal["blue", "red"] | None = None
    jungle_start_half: Literal["top", "bot"] | None = None
    jungle_start_count: int = 0
    jungle_start_games: int = 0
    # Where a likely jungler usually is at 4:00, after their first clear: the half of the map that
    # is this game ("top", "mid" or "bot"), and how many of the recent jungle games read found them
    # there; None and 0 when not known.
    four_minute_half: Literal["top", "mid", "bot"] | None = None
    four_minute_count: int = 0
    four_minute_games: int = 0
    # How many champions their recent games were on; whether this game's is the one they played
    # most (in at least three games); and whether most of many recent games were on it.
    champion_pool_size: int = 0
    is_main_champion: bool = False
    is_one_trick: bool = False
    # Their creep score and gold at 10:00, the mean of their recent games in this game's position
    # (every game read while it is unknown), and how many games; None and 0 without any.
    ten_minute_creep_score: float | None = None
    ten_minute_gold: float | None = None
    ten_minute_games: int = 0


class QueueRecord(BaseModel):
    """How many of their recent games in this game's mode a player won, off Summoner's Rift.

    Counted from the same match history as `PlayerIntel`: in an ARAM: Mayhem, the games in ARAM:
    Mayhem, whichever of its queues each was in, and no other.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    recent_game_count: int
    recent_win_count: int


class GoldEstimate(BaseModel):
    """A player's gold: what they have earned this game, and what they hold unspent.

    Exact for the player on this machine, whose gold the game gives; their total adds what they
    own and what they drank, placed or lost on a sale. For the others an estimate
    (`inference/gold.py`), each amount with a band that holds the truth about 4 times in 5.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["exact", "estimate"]
    # Earned this game, the starting gold included.
    total_gold: int
    unspent_gold: int
    # Half the width of the band of the gold earned; 0 when exact.
    band_gold: int
    # The same of the gold unspent: wider for an enemy, whose items are shown as last seen.
    unspent_band_gold: int


class LevelEstimate(BaseModel):
    """How far a player is to their next level, and when they reach the next of 6, 11 and 16.

    An estimate for every player, yours included: the scoreboard gives levels, not experience.
    Each level-up seen pins a player's experience; between them it grows at their role's rate and
    their own pace (`inference/experience.py`), with a band that holds the truth about 4 times in 5.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Earned this game.
    experience: int
    band_experience: int
    # From 0 to 1; None from level 18.
    progress_to_next_level: float | None
    # 6, 11 or 16, the next level that ranks up an ultimate; None past 16.
    next_power_level: int | None
    power_level_at_game_time_seconds: float | None
    # How unsure the experience they have now makes that time, in seconds each side; what is still
    # to come before it is as unsure again, and not in it.
    power_level_band_seconds: float | None


class BackEstimate(BaseModel):
    """A player's last trip to base: when they shopped, and when they are back where they play.

    Inferred (`inference/backs.py`): buying needs the fountain, so a purchase made alive is a trip
    to base; the way back is an estimate, the walk from the fountain at their move speed.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    shopped_at_game_time_seconds: float
    # When they are back in their lane, or in their jungle.
    returns_at_game_time_seconds: float


class NextItemEstimate(BaseModel):
    """A player's likely next finished item, what it still costs them, and when they can buy it.

    An estimate (`inference/build_path.py`), from the components they hold, their champion's
    class and what they built on it lately.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: int
    item_name: str
    # Its share of the chance among every finished item they might buy next, from 0 to 1.
    likelihood: float
    # Its price less the components they hold toward it.
    remaining_gold: int
    # The chance they hold that much now, and when they will at their income so far; None while
    # their gold is not followed or the items cannot be priced.
    chance_to_afford: float | None
    affordable_at_game_time_seconds: float | None


class PositionClue(BaseModel):
    """A moment a player's place was known, or nearly: what pinned it, when, and where.

    Inferred from the feed and the scoreboard (`inference/clues.py`): an objective's takers were
    at it, a respawn or an ally's trip to base is in base, creep score rising is in a lane or the
    jungle.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["fountain", "objective", "turret", "lane", "jungle"]
    game_time_seconds: float
    # Where, in words: "at Dragon", "at the top outer turret", "in base", "in the mid lane".
    place: str
    # The map's point (`inference/rift_map.py`), when the clue names one.
    point_name: str | None
    # The map's region, or "order_jungle" or "chaos_jungle" for somewhere in a team's jungle.
    region: str


class RegionChance(BaseModel):
    """The chance a player is in one region of the map."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The map's region (`inference/rift_map.py`), and in words from the player's side: "bot
    # lane", "their top jungle", "your base".
    region: str
    label: str
    chance: float
    # The region's middle, in the game's coordinates (x to the right, y up, from the blue
    # team's corner), for the minimap.
    x_position: float
    y_position: float


class PositionEstimate(BaseModel):
    """Where a player likely is now, and how soon they could be in each lane.

    An estimate (`inference/positions.py`), from their latest clue, their move speed and where a
    player of their role spends their time; it widens as the clue ages.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The likeliest regions, most likely first, at most three.
    regions: list[RegionChance]
    # The chance they are away from where they play: their lane, or their jungle.
    away_chance: float
    # Since their latest clue, or your team's last sighting of them when that is later; None with
    # neither.
    unseen_seconds: float | None
    # The soonest they could be in the middle of each lane; 0 when they could be there now.
    reach_top_seconds: float
    reach_mid_seconds: float
    reach_bot_seconds: float


class SpellToMark(BaseModel):
    """One of an enemy's summoner spells, as the button that marks it shows it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    # Which picture it has, served at `/spell-pictures/<picture_id>.png`; None without one.
    picture_id: str | None


class PlayerCard(BaseModel):
    """One player as the scoreboard shows them: side, role, level, and when they are back."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    champion_name: str
    side: Literal["ally", "enemy"]
    # Whether this is the player on this machine.
    is_you: bool = False
    # Whether their Riot ID is on the owner's friends list (phase 11.5); never their name.
    is_friend: bool = False
    # As the game names it ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"); empty when the queue
    # assigns none.
    position: str
    # The position when the game gives it, otherwise estimator 1's guess, and how sure that is.
    role: str = ""
    role_confidence: Literal["given", "likely", "guess", "unknown"] = "unknown"
    level: int
    is_dead: bool
    # Set from the kill on, so also while Karthus, Sion or Kog'Maw acts on and `is_dead` is False.
    respawns_at_game_time_seconds: float | None
    # The patch price of everything in the inventory; None until the item catalog is known.
    item_gold: int | None = None
    finished_item_names: list[str] = Field(default_factory=list)
    # None until the patch's stats are known, except for the player on this machine.
    combat_stats: CombatStats | None = None
    # None until the League client has answered for this player.
    intel: PlayerIntel | None = None
    # Off the Rift: their recent games in this game's mode. None on the Rift, until the client
    # has answered, and in a game whose queue the client does not say.
    queue_record: QueueRecord | None = None
    # None while the engine does not follow the game's gold, and while it cannot price the items:
    # no item catalog yet, and someone holds an item.
    gold: GoldEstimate | None = None
    # None while the engine does not follow the players' experience.
    level_estimate: LevelEstimate | None = None
    # None until they are seen going back.
    last_back: BackEstimate | None = None
    # None while the patch's items are unknown, or no finished item is left for them.
    next_item: NextItemEstimate | None = None
    # The latest clue to where they are; None until there is one.
    last_clue: PositionClue | None = None
    # Where they likely are; None while dead, or while positions are not estimated.
    location: PositionEstimate | None = None
    # For an enemy: how long since your team last saw them (`inference/sightings.py`), and whether
    # that is recent enough that they are taken to be in sight; None and False before a sighting.
    seen_seconds_ago: float | None = None
    is_seen: bool = False
    # For an enemy: their place in the enemy strip, from 1, as a mark counts it (⌃⌥1 to 5 in the
    # app, or a click on their row): on the Rift in role order, 1 for top to 5 for support;
    # elsewhere as the game lists them. None for an ally.
    enemy_slot: int | None = None
    # For an enemy: the spells a "flash" and a "summoner" mark name, in that order; empty for an
    # ally. An enemy without Flash has their first spell marked as "flash".
    marked_spells: list[SpellToMark] = Field(default_factory=list)
    # The rank of their ultimate from their level: 0 before it is learned; None while the patch's
    # files are unknown, or for an ultimate that ranks like a basic ability.
    ultimate_rank: int | None = None
    # Whether their level gives them their ultimate, known without the patch's files; not whether
    # it is ready, which the game does not say. Always False for a champion without one (Udyr).
    has_learned_ultimate: bool = False
    # A laner likely away from their lane (`inference/positions.py`), whom the minimap's "jungler
    # and roamers only" setting shows; never the jungler, shown as the jungler.
    is_roaming: bool = False


class TeamItemGold(BaseModel):
    """What each team's items are worth: gold earned and spent, not gold in hand."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ally_item_gold: int
    enemy_item_gold: int


class TeamGold(BaseModel):
    """What each team has earned this game: estimated, but for the player's own gold."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ally_total_gold: int
    enemy_total_gold: int
    # Half the band of the lead (ally minus enemy), in gold.
    lead_band_gold: int


class NumbersWindow(BaseModel):
    """More of the enemy team is dead than of the player's, until the respawn that evens it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ally_dead_count: int
    enemy_dead_count: int
    ends_at_game_time_seconds: float
    # When each dead enemy respawns, soonest first. The window outlasts the first of them, so
    # "N enemies down for" needs these: that many are down only until the first is back.
    enemies_back_at_game_time_seconds: list[float]


class CooldownTimer(BaseModel):
    """A spell the player marked an enemy as having used, and when it is back.

    An estimate: the cooldown is the patch's, at the rank the enemy's level gives, shortened by
    the haste their items give; runes and other haste are not known, so it may be back sooner.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Stable for one mark, so that the widget and the callouts can tell marks apart.
    cooldown_id: str
    champion_name: str
    spell: Literal["flash", "summoner", "ultimate"]
    # The spell's name ("Flash", "Teleport", or "ultimate"); which picture it has, served at
    # `/spell-pictures/<picture_id>.png`, None for an ultimate; and the widget's short label for
    # it, shown without a picture.
    spell_name: str
    picture_id: str | None = None
    label: str
    marked_at_game_time_seconds: float
    ready_at_game_time_seconds: float


type CalloutKind = Literal[
    "numbers_window",
    "level_spike",
    "level_soon",
    "objective_soon",
    "item_spike",
    "item_soon",
    "cooldown_ready",
    "went_back",
    "missing",
    "jungle_start",
    "jungle_four_minutes",
    "one_trick",
    "inhibitor_open",
    "suggestion",
    # A moment about a friend (phase 11.6, `roast/moments.py`); never spoken.
    "moment",
    # A call for the team (phase 11.9, `roast/team_calls.py`); never spoken.
    "team_call",
]


class CampTimer(BaseModel):
    """A jungle camp a jungler likely cleared, and when it is back.

    An estimate (`inference/jungle_path.py`): which camps were cleared, and when, comes from the
    jungler's likely path.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The map's point (`inference/rift_map.py`), and in words from your side: "their raptors".
    camp: str
    label: str
    cleared_by: Literal["ally", "enemy"]
    respawns_at_game_time_seconds: float
    # The camp, in the game's coordinates, for the minimap.
    x_position: float
    y_position: float


class JunglePath(BaseModel):
    """A jungler's likely clear: the camps lately, which side they are on, and the next camp."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    champion_name: str
    side: Literal["ally", "enemy"]
    # The last few camps in words, oldest first.
    recent_camps: list[str]
    last_cleared_at_game_time_seconds: float | None
    next_camp: str | None
    next_camp_at_game_time_seconds: float | None


class WardEstimate(BaseModel):
    """Where a player's control ward likely is: placed when their count dropped, where they were.

    An estimate (`inference/wards.py`): the moment is known from the inventory, the place is the
    position estimate's likeliest region then. Each player has one control ward down at a time.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    champion_name: str
    side: Literal["ally", "enemy"]
    placed_at_game_time_seconds: float
    # The map's region, in words from your side, and the chance it is there.
    region: str
    label: str
    chance: float
    # The region's middle, in the game's coordinates, for the minimap.
    x_position: float
    y_position: float


class MinimapLayout(BaseModel):
    """Where League draws its minimap, from League's own settings (`game.cfg`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # League's minimap scale setting, 1 by default.
    scale: float
    # Whether the minimap is on the left (League's "flip minimap"); on the right otherwise.
    is_flipped: bool


class FightEstimate(BaseModel):
    """An even fight now: every living player of both teams, at full health, all at once.

    An estimate (`inference/fights.py`): each team's damage times its health against the other's
    damage, from the combat stats, as Lanchester's square law has it; how steep the
    chance is was trained on recorded fights.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    ally_chance: float
    ally_fighters: int
    enemy_fighters: int
    # The share of each team's damage that is physical, the rest magic.
    ally_physical_share: float
    enemy_physical_share: float


class ObjectiveContest(BaseModel):
    """A monster up or soon: how long the player's team takes, and whether the enemy can come.

    An estimate (`inference/contests.py`): the monster's health over the living team's damage,
    against each enemy's chance to reach its pit before it dies.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    objective: Literal["dragon", "elder_dragon", "baron"]
    # From when it is up, with every living ally on it.
    kill_seconds: float
    ally_fighters: int
    # The chance at least one enemy reaches its pit before it dies, counting the wait for its
    # spawn; and the enemy likeliest to, with their chance.
    contest_chance: float
    likeliest_contester: str | None
    likeliest_chance: float


class DefenseValue(BaseModel):
    """What a hundred gold of one defensive stat buys you now, against the enemy's damage."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stat: Literal["armor", "magic_resist", "health"]
    effective_health_per_hundred_gold: float


class LaneOpponent(BaseModel):
    """The enemy in your role, and their usual creep score and gold at 10:00 in it.

    The mean of their recent games in that role, from the timelines the League client keeps of
    them (`player_intel.py`).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    champion_name: str
    ten_minute_creep_score: float
    ten_minute_gold: float
    ten_minute_games: int


class YouPanel(BaseModel):
    """Facts about your build and pace (`inference/you.py`), from your own exact numbers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Armor, magic resist and health, the one that buys the most effective health first; empty
    # while the enemy's damage is unknown.
    defenses: list[DefenseValue]
    # The share of the enemy's damage that is physical; None while unknown.
    enemy_physical_share: float | None
    unspent_gold: int
    # How long your unspent gold has stayed at the threshold or more while alive; None while not.
    holding_gold_seconds: float | None
    # Your creep score a minute this game, from 3:00; and over your recent games, when known.
    creep_score_per_minute: float | None
    usual_creep_score_per_minute: float | None
    # Before 10:00, the enemy in your role and their usual numbers at 10:00; None when either
    # role is a guess or their games read have none.
    lane_opponent: LaneOpponent | None = None


class WinReason(BaseModel):
    """One thing moving the win chance, from the player's side."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Such as "gold +2.1k", "their Baron" or "5v3".
    label: str
    # Its pull on the log-odds of a win: above 0 for the player's team, below for the other.
    effect: float


class WinChance(BaseModel):
    """The chance the player's team wins, and the two things moving it most.

    An estimate (`inference/win_chance.py`): a logistic model over the gold lead, levels,
    structures, monsters and players alive, trained on past Rift games.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    ally_chance: float
    reasons: list[WinReason]


class Callout(BaseModel):
    """A short notice shown for a few seconds when something happens.

    Most state a fact; a suggestion names an action.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Stable for one happening, so that the widget does not show it twice.
    callout_id: str
    kind: CalloutKind
    text: str
    shown_until_game_time_seconds: float


class OverlayPreferences(BaseModel):
    """What the player chose to see, from the settings page; everything shows by default.

    Kept in `preferences.json` in the application's directory (`leagueasymode.preferences`).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    show_win_chance: bool = True
    show_fight_chance: bool = True
    show_contests: bool = True
    show_you_panel: bool = True
    show_minimap: bool = True
    # The enemy strip's estimates: unspent gold, next item, last back, clues and positions.
    show_enemy_estimates: bool = True
    show_callouts: bool = True
    # Callouts that name an action, such as "take it".
    show_suggestions: bool = True
    # Moments about friends (phase 11.6), never on screen: whether ⌃⌥C copies them.
    show_moments: bool = True
    # Calls for the team, to paste in team chat (phase 11.9), never on screen: whether ⌃⌥C
    # copies them.
    show_team_calls: bool = True
    # Each new callout shown is read aloud in macOS's voice; off unless the player turns it on.
    speak_callouts: bool = False
    # Buttons on each enemy's row that mark a spell in one click, beside the app's shortcuts; off
    # unless the player turns it on, as the overlay then takes the clicks on those buttons.
    click_to_mark: bool = False
    # The minimap layer marks only the enemy jungler and laners likely away from their lane (a
    # top laner freezing a wave stays off it); every enemy unless the player narrows it.
    minimap_roamers_only: bool = False
    # Every line on each enemy's row; off, the rows keep only what may change a decision now: rank
    # and record in the first three minutes, next item when they can buy it, likely place for the
    # jungler and a roaming laner.
    detailed_enemy_rows: bool = False
    # The details (win and fight chances, gold, the You panel, each enemy's second line, the spell
    # buttons and callouts past the newest two) show only while Tab or Option is held; at a
    # glance, one short line an enemy (the owner: "maybe extra details onyl show if i hit tab").
    # Off, they always show.
    details_on_hold: bool = True
    # The estimates not yet shown to beat chance on the owner's recorded games: the win chance,
    # each enemy's likely place (the minimap's marks, the row's "likely …", roaming and the "laner
    # missing" callout) and the jungle path. Off until each beats its baseline on 20 or more Rift
    # games (an independent review, 2026-11-04: a win chance no better than a coin flip, likely
    # places right 25% to 38% of the time).
    show_experimental_estimates: bool = False
    # How many of each team have learned their ultimate, beside the team's name in the overview;
    # off until the owner has seen it.
    show_ultimate_count: bool = False


# The widgets the player can move; the minimap layer stays over League's minimap.
type MovableWidget = Literal["objective_strip", "callouts", "enemy_strip", "you_panel", "overview"]


class WidgetOffset(BaseModel):
    """How far the player moved a widget from its usual place.

    The offset is in shares of the overlay's width and height: an `x_share` of 0.25 and a `y_share`
    of -0.1 are a quarter of the width right and a tenth of the height up.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    x_share: float = Field(ge=-1.0, le=1.0)
    y_share: float = Field(ge=-1.0, le=1.0)


# A widget's size, as a share of its usual size: 60% to 160%.
type WidgetScale = Annotated[float, Field(ge=0.6, le=1.6)]


class MinimapFit(BaseModel):
    """How the player fitted the minimap layer to League's minimap, where the two do not line up.

    `scale` multiplies the size League's settings give; the shares nudge the layer right and down,
    as shares of the overlay's width and height. It must stay over League's minimap, so it is
    fitted only a little.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    scale: float = Field(default=1.0, ge=0.5, le=1.5)
    x_share: float = Field(default=0.0, ge=-0.1, le=0.1)
    y_share: float = Field(default=0.0, ge=-0.1, le=0.1)


class OverlayLayout(BaseModel):
    """Where the player moved the widgets, how big they made them, and the minimap layer's fit.

    A widget not named in `offsets` is in its usual place, and one not named in `scales` at its
    usual size.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    offsets: dict[MovableWidget, WidgetOffset] = Field(default_factory=dict)
    scales: dict[MovableWidget, WidgetScale] = Field(default_factory=dict)
    minimap_fit: MinimapFit = Field(default_factory=MinimapFit)
    # How much of the widgets' backgrounds shows, so the game shows through them (layout slice
    # L.4); their text stays as it is.
    opacity: float = Field(default=1.0, ge=0.4, le=1.0)
    # The widgets the player turned off, from edit mode or Settings (layout slice L.5).
    hidden: list[MovableWidget] = Field(default_factory=list)


class OverlayState(BaseModel):
    """Everything the overlay shows at one moment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    is_game_running: bool
    # False on ARAM, its Mayhem, Arena and any other map: the Rift's widgets and minimap then hide.
    is_summoners_rift: bool = True
    game_time_seconds: float | None = None
    dragon: DragonTimer | None = None
    objectives: list[ObjectiveTimer] = Field(default_factory=list)
    buffs: list[BuffTimer] = Field(default_factory=list)
    inhibitors: list[InhibitorTimer] = Field(default_factory=list)
    # Only the lanes that have lost a turret, the player's side first, top to bot.
    structures: list[LaneStructures] = Field(default_factory=list)
    # On the Howling Abyss only, the player's side first. Empty while the feed may have missed a
    # building's fall, after a reconnect.
    howling_abyss_bases: list[HowlingAbyssBase] = Field(default_factory=list)
    players: list[PlayerCard] = Field(default_factory=list)
    numbers_window: NumbersWindow | None = None
    team_item_gold: TeamItemGold | None = None
    team_gold: TeamGold | None = None
    cooldowns: list[CooldownTimer] = Field(default_factory=list)
    jungle_paths: list[JunglePath] = Field(default_factory=list)
    camp_timers: list[CampTimer] = Field(default_factory=list)
    control_wards: list[WardEstimate] = Field(default_factory=list)
    # None while League's settings are not known; the minimap layer then takes the default place.
    minimap: MinimapLayout | None = None
    win_chance: WinChance | None = None
    # None while any living player's combat stats are unknown.
    fight: FightEstimate | None = None
    contests: list[ObjectiveContest] = Field(default_factory=list)
    # None while the engine does not follow you, or when spectating.
    you: YouPanel | None = None
    preferences: OverlayPreferences = Field(default_factory=OverlayPreferences)
    layout: OverlayLayout = Field(default_factory=OverlayLayout)
    callouts: list[Callout] = Field(default_factory=list)


if __name__ == "__main__":
    # `python -m leagueasymode.overlay_state` prints the contract's JSON Schema, which is kept in
    # overlay/web/overlay_state.schema.json beside the TypeScript that mirrors it.
    sys.stdout.write(json.dumps(OverlayState.model_json_schema(), indent=2) + "\n")
