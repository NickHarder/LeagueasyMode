"""The engine: ask the game, read its answer, run the estimators, and tell the overlay."""

import asyncio
import datetime
import logging
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final, Self

from pydantic import JsonValue, ValidationError

from leagueasymode.data_dragon import PatchStats
from leagueasymode.engine_status import StatusBoard
from leagueasymode.friends import FriendsList
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_state import EventList, GameSnapshot
from leagueasymode.inference.backs import BackTracker
from leagueasymode.inference.callouts import CalloutTracker
from leagueasymode.inference.clues import ClueTracker
from leagueasymode.inference.combat_stats import move_speed_of
from leagueasymode.inference.contests import objective_contests
from leagueasymode.inference.cooldowns import MarkedSpell, marked_cooldown, running_cooldowns
from leagueasymode.inference.experience import ExperienceTracker
from leagueasymode.inference.fights import FIGHT_RULES, FightRules, team_fight
from leagueasymode.inference.gold import (
    NEW_GAME_SLACK_SECONDS,
    GoldTracker,
    PlayerKey,
    can_price_the_items,
    player_key,
    team_gold,
)
from leagueasymode.inference.howling_abyss import howling_abyss_bases
from leagueasymode.inference.jungle_path import JunglePathTracker
from leagueasymode.inference.objectives import (
    buff_timers,
    dragon_timer,
    inhibitor_timers,
    objective_timers,
)
from leagueasymode.inference.open_nexus import open_nexuses
from leagueasymode.inference.players import (
    numbers_window,
    player_cards,
    players_in_card_order,
    team_item_gold,
)
from leagueasymode.inference.sightings import SightingTracker
from leagueasymode.inference.snowballs import SnowballTracker
from leagueasymode.inference.structures import lane_structures
from leagueasymode.inference.wards import WardTracker
from leagueasymode.inference.win_chance import (
    WIN_CHANCE_RULES,
    WinChanceRules,
    win_chance,
    win_features,
)
from leagueasymode.inference.you import YouTracker, you_panel
from leagueasymode.kept_feed import FeedTracker
from leagueasymode.league_client import ClientConnector, LeagueClient
from leagueasymode.overlay_state import (
    CooldownTimer,
    MinimapLayout,
    OverlayLayout,
    OverlayPreferences,
    OverlayState,
    PlayerCard,
    PositionEstimate,
)
from leagueasymode.patch_data import GAME_VERSION_PATH, ITEMS_PATH, ItemCatalog, game_version_of
from leagueasymode.player_forms import (
    PlayerFormTracker,
    PlayerIdentity,
    champions_by_identity,
)
from leagueasymode.player_intel import (
    DEFAULT_PAUSE_SECONDS,
    DEFAULT_RETRY_SECONDS,
    MOST_TRIES_PER_PLAYER,
    PlayerRecord,
    PlayerRecords,
    jungle_starts_of,
    load_player_records,
    records_told_apart,
)
from leagueasymode.problem_report import player_identities
from leagueasymode.refit import ModelWeights
from leagueasymode.roast.claude_take import ClaudeTake, ClaudeTakeSettings
from leagueasymode.roast.moments import Moment, MomentTracker
from leagueasymode.roast.team_calls import TeamCallTracker
from leagueasymode.tuning import DEFAULT_TUNING, Tuning

NOT_RUNNING: Final = OverlayState(is_game_running=False)

# Returns the stats of the game's patch, given the game's version (None when unknown).
type PatchStatsLoader = Callable[[str | None], Awaitable[PatchStats | None]]
type SpellPicturesLoader = Callable[[PatchStats], AsyncIterator[Mapping[str, bytes]]]

logger = logging.getLogger(__name__)


def compute_overlay_state(
    payload: JsonValue | GameSnapshot | None,
    item_catalog: ItemCatalog | None = None,
    *,
    feed_as_sent: EventList | None = None,
    patch_stats: PatchStats | None = None,
    player_records: PlayerRecords | None = None,
    cooldown_timers: list[CooldownTimer] | None = None,
    gold_tracker: GoldTracker | None = None,
    experience_tracker: ExperienceTracker | None = None,
    back_tracker: BackTracker | None = None,
    clue_tracker: ClueTracker | None = None,
    sighting_tracker: SightingTracker | None = None,
    jungle_tracker: JunglePathTracker | None = None,
    ward_tracker: WardTracker | None = None,
    you_tracker: YouTracker | None = None,
    minimap: MinimapLayout | None = None,
    win_rules: WinChanceRules = WIN_CHANCE_RULES,
    fight_rules: FightRules = FIGHT_RULES,
    status: StatusBoard | None = None,
    tuning: Tuning = DEFAULT_TUNING,
    friend_riot_ids: frozenset[str] = frozenset(),
) -> OverlayState:
    """Return what the overlay shows for one answer of the game's API.

    Args:
        payload: The answer, as it came or read already, or None when no game answered. The engine
            gives it read, with every player as themselves (`player_forms.py`) and the game's
            whole feed (`kept_feed.py`).
        item_catalog: The patch's items, for the item facts; None while unknown, and then no
            estimate of gold is shown once a player holds an item, which only the catalog can
            price. The You panel's gold in hand is the game's own figure and stays.
        feed_as_sent: The answer's own feed, where the payload's has entries from before a
            reconnect put back; None when it is the same.
        patch_stats: The patch's champion and item stats, for the combat stats; None while
            unknown.
        player_records: Each player's record from the League client, for their intel; None
            while unknown.
        cooldown_timers: The spells marked this game; those not back yet are shown.
        gold_tracker: Follows each player's gold from answer to answer, and takes in this one;
            None to show no gold.
        experience_tracker: The same for each player's experience; None to show none.
        back_tracker: The same for each player's trips to base; None to show none.
        clue_tracker: The same for the clues to where each player is; None to show none.
        sighting_tracker: The same for when your team last saw each enemy; None to follow none.
        jungle_tracker: The same for the junglers' clears; None to show none.
        ward_tracker: The same for the control wards; None to show none.
        you_tracker: The same for how long you have held your gold; None to show no You panel.
        minimap: Where League draws its minimap; None while unknown.
        win_rules: The win chance's weights, built in or refit.
        fight_rules: The fight model's, likewise.
        status: Told whether the answer could be read, and what it held; None to tell nothing.
        tuning: The hand-set thresholds, as `tuning.json` sets them.
        friend_riot_ids: The owner's friends' Riot IDs, in lower case, whose cards are marked.

    Returns:
        The overlay's state; no game running when there is no answer or it cannot be read.
    """
    if payload is None:
        return NOT_RUNNING
    try:
        snapshot = GameSnapshot.model_validate(payload)
    except ValidationError as error:
        logger.warning("could not read the game's answer (%d problems)", error.error_count())
        if status is not None:
            status.note_unreadable_answer(error)
        return NOT_RUNNING
    if status is not None:
        status.note_game(snapshot)
    # Off the Rift, its dragons, jungle, lanes and minimap mean nothing, so none is worked out;
    # nor are the gold, experience and backs models and the win chance, which were set for the
    # Rift's income, levels and fountain, until they are tuned on other maps' games.
    on_the_rift = snapshot.game_data.is_summoners_rift
    # Asked of the scoreboard too: the client's list leaves out the bots.
    records_of_known_players = records_told_apart(
        player_records or {},
        ((player.team, player.champion_alias().lower()) for player in snapshot.players),
    )
    followed_gold = (
        gold_tracker.update(snapshot, item_catalog)
        if gold_tracker is not None and on_the_rift
        else None
    )
    # Without the patch's catalog an item has only the scoreboard's price, which is what combining
    # its parts costs and not what it is worth: gold built on it read thousands short, as exact.
    # The tracker follows every answer all the same, so that what is earned and spent meanwhile
    # is not lost (a potion drunk, a kill at its victim's level); what it estimates is shown once
    # the inventories can be priced.
    gold_estimates = followed_gold if can_price_the_items(snapshot, item_catalog) else None
    level_estimates = (
        experience_tracker.update(snapshot)
        if experience_tracker is not None and on_the_rift
        else None
    )
    last_backs = (
        back_tracker.update(snapshot, item_catalog, patch_stats)
        if back_tracker is not None and on_the_rift
        else None
    )
    position_clues = (
        clue_tracker.update(snapshot, last_backs or {})
        if clue_tracker is not None and on_the_rift
        else None
    )
    jungle_paths, camp_timers = (
        jungle_tracker.update(
            snapshot,
            {
                player_key(player): move_speed_of(snapshot, player, patch_stats)
                for player in snapshot.players
            },
            jungle_starts=jungle_starts_of(records_of_known_players),
        )
        if jungle_tracker is not None and on_the_rift
        else ([], [])
    )
    cards = player_cards(
        snapshot,
        item_catalog,
        patch_stats=patch_stats,
        player_records=records_of_known_players,
        gold_estimates=gold_estimates,
        level_estimates=level_estimates,
        last_backs=last_backs,
        position_clues=position_clues,
        sightings=sighting_tracker.update(snapshot) if sighting_tracker is not None else None,
        intel_rules=tuning.intel,
        position_rules=tuning.positions,
        build_rules=tuning.build_path,
        gold_rules=tuning.swiftplay_gold if snapshot.game_data.is_swiftplay else tuning.gold,
        friend_riot_ids=friend_riot_ids,
    )
    # The win chance reads the dragons taken, none off the Rift; only the Rift shows the timer.
    # Swiftplay shows no dragon or epic monster timer, and so announces, suggests and weighs
    # none: its recorded games contradict the standard Rift's spawn rules, the only ones known.
    has_objective_timers = snapshot.game_data.has_standard_rift_objectives
    dragons_taken = dragon_timer(snapshot, tuning.dragon)
    dragon = dragons_taken if has_objective_timers else None
    objectives = objective_timers(snapshot) if has_objective_timers else []
    buffs = buff_timers(snapshot) if on_the_rift else []
    # Off the Rift only the inhibitors are timed (the owner, 2026-10-29: "no ARAM timers except
    # inhib"), at ARAM's own respawn time, which the owner's recorded ARAMs set.
    inhibitors = inhibitor_timers(snapshot)
    teams_gold = team_gold(cards)
    teams_item_gold = team_item_gold(cards)
    return OverlayState(
        is_game_running=True,
        is_summoners_rift=on_the_rift,
        game_time_seconds=snapshot.game_data.game_time_seconds,
        dragon=dragon,
        objectives=objectives,
        buffs=buffs,
        inhibitors=inhibitors,
        structures=lane_structures(snapshot) if on_the_rift else [],
        open_nexuses=open_nexuses(snapshot),
        howling_abyss_bases=howling_abyss_bases(snapshot, feed_as_sent),
        players=cards,
        numbers_window=numbers_window(snapshot),
        team_item_gold=teams_item_gold,
        team_gold=teams_gold,
        cooldowns=running_cooldowns(cooldown_timers or [], snapshot.game_data.game_time_seconds),
        jungle_paths=jungle_paths,
        camp_timers=camp_timers,
        control_wards=(
            ward_tracker.update(snapshot, _locations_by_key(snapshot, cards))
            if ward_tracker is not None and on_the_rift
            else []
        ),
        minimap=minimap,
        win_chance=None
        if not on_the_rift
        else win_chance(
            win_features(
                snapshot,
                team_gold=teams_gold,
                team_item_gold=teams_item_gold,
                dragon=dragons_taken,
                buffs=buffs,
                inhibitors=inhibitors,
            ),
            win_rules,
        ),
        fight=team_fight(snapshot, patch_stats, fight_rules),
        contests=(
            objective_contests(
                snapshot,
                dragon=dragons_taken,
                objectives=objectives,
                position_clues=position_clues or {},
                patch_stats=patch_stats,
                rules=tuning.contests,
            )
            if has_objective_timers
            else []
        ),
        you=(
            you_panel(
                snapshot,
                holding_gold_seconds=you_tracker.update(snapshot),
                item_catalog=item_catalog,
                patch_stats=patch_stats,
                cards=cards,
                rules=tuning.you,
            )
            if you_tracker is not None
            else None
        ),
    )


def without_unproven_estimates(state: OverlayState) -> OverlayState:
    """Return the state without the estimates not yet shown to beat chance on real games.

    Two reviews scored them on recorded games. 2026-11-04, the owner's Rift games: the win chance
    no better than a coin flip (Brier 0.404 and 0.249, a coin flip 0.250), the likeliest region
    right 25% to 38% of the time, the jungle path some 4,500 units off. 2027-01, 41 games: the
    chance of a fight between everyone alive 0.293 over 656 ARAM: Mayhem fights and 0.257 on the
    Rift, both worse than a coin flip; the time to kill a dragon a fraction of the fastest seen;
    the camps' respawns no better than chance, and with them the trips to base read from
    purchases, whose way back is a guess. So none of those is shown, until it beats its baseline
    on 20 or more games (`leagueasymode thresholds`). The control wards go with the likely places:
    each is put where its owner likely was when their count dropped. What is read from the game or
    has held on real games stays: timers, structures, the gold, the damage's kind, the records.

    Args:
        state: The overlay's state, every estimate in it.

    Returns:
        The state without those estimates.
    """
    return state.model_copy(
        update={
            "win_chance": None,
            "fight": None,
            "contests": [],
            "jungle_paths": [],
            "camp_timers": [],
            "control_wards": [],
            "players": [
                card.model_copy(update={"location": None, "is_roaming": False, "last_back": None})
                for card in state.players
            ],
        }
    )


def _locations_by_key(
    snapshot: GameSnapshot, cards: list[PlayerCard]
) -> dict[PlayerKey, PositionEstimate]:
    """Return where each living player likely is, by key, from their cards.

    Args:
        snapshot: The game's state.
        cards: Every player's card, as `player_cards` lists them.

    Returns:
        The positions; a player without one is left out.
    """
    return {
        player_key(player): card.location
        for player, card in zip(players_in_card_order(snapshot), cards, strict=True)
        if card.location is not None
    }


@dataclass(frozen=True)
class GameTrackers:
    """What follows one game from answer to answer: made anew when a new game starts."""

    player_forms: PlayerFormTracker
    feed: FeedTracker
    snowballs: SnowballTracker
    gold: GoldTracker
    experience: ExperienceTracker
    backs: BackTracker
    clues: ClueTracker
    sightings: SightingTracker
    jungle_path: JunglePathTracker
    wards: WardTracker
    you: YouTracker

    @classmethod
    def starting_over(cls, tuning: Tuning) -> Self:
        """Return trackers that have seen no game.

        Args:
            tuning: The hand-set thresholds, as `tuning.json` sets them.

        Returns:
            The trackers.
        """
        return cls(
            player_forms=PlayerFormTracker(),
            feed=FeedTracker(),
            snowballs=SnowballTracker(),
            gold=GoldTracker(rules=tuning.gold, swiftplay_rules=tuning.swiftplay_gold),
            experience=ExperienceTracker(
                rules=tuning.experience, swiftplay_rules=tuning.swiftplay_experience
            ),
            backs=BackTracker(rules=tuning.backs),
            clues=ClueTracker(),
            sightings=SightingTracker(),
            jungle_path=JunglePathTracker(rules=tuning.jungle_path),
            wards=WardTracker(),
            you=YouTracker(rules=tuning.you),
        )


@dataclass(frozen=True)
class GameSeen:
    """The game the engine last had an answer from: its clock then, and who played what in it."""

    game_time_seconds: float
    # Each player's champion, by who they are; empty while the loading screen names nobody.
    champion_by_player: Mapping[PlayerIdentity, str]

    def is_another_game_than(self, snapshot: GameSnapshot, *, is_after_a_silence: bool) -> bool:
        """Return whether an answer is from another game than this one.

        Another game's clock starts over, or, when the overlay first sees it later than it saw
        the last, fewer than half of its players were in the last. Half, because one game's
        players change a little: a bot added in the Practice Tool is one more, and a champion in
        another form (`player_forms.py`) is a player on another champion. While the game keeps
        answering no other game can start: a champion says nothing then, and a list that still
        holds everyone known before is the same game, however many bots the Practice Tool added
        at once. After a silence both count: the champion tells a game from the same people's
        next one, and the list tells the Practice Tool from the real game played after it.

        Args:
            snapshot: The answer.
            is_after_a_silence: Whether the game had stopped answering for long enough to count
                as over.

        Returns:
            Whether the answer is a new game's.
        """
        has_clock_started_over = (
            snapshot.game_data.game_time_seconds < self.game_time_seconds - NEW_GAME_SLACK_SECONDS
        )
        champions_now = champions_by_identity(snapshot)
        known_player_count = sum(
            1
            for player, champion in champions_now.items()
            if player in self.champion_by_player
            and (not is_after_a_silence or self.champion_by_player[player] == champion)
        )
        is_everyone_still_here = known_player_count == len(self.champion_by_player)
        has_other_players = (
            bool(self.champion_by_player)
            and known_player_count * 2 < len(champions_now)
            and (is_after_a_silence or not is_everyone_still_here)
        )
        return has_clock_started_over or has_other_players


class OverlayEngine:
    """Keeps the overlay's state current and passes each new state to its subscribers.

    One unanswered poll is not the game's end: the state stands until several in a row had no
    answer (`PollingRules`). A game that answers again after a longer silence is the same game,
    by its clock and its players (`GameSeen`), and keeps its marked cooldowns, its players'
    records and the callouts, moments and team calls already made; only a new game starts
    without them.

    The state of one answer is worked out on its own (`compute_overlay_state`); the callouts, which
    depend on what changed since the last answer, are added by the engine, which remembers. The
    patch's data is loaded again at each game's start, so a patch that lands between two games is
    picked up without a restart; until it arrives, the last patch's data stands.
    """

    def __init__(
        self,
        game_api: GameApiClient,
        poll_interval_seconds: float,
        connect_to_client: ClientConnector | None = None,
        load_patch_stats: PatchStatsLoader | None = None,
        intel_pause_seconds: float = DEFAULT_PAUSE_SECONDS,
        *,
        load_spell_pictures: SpellPicturesLoader | None = None,
        intel_retry_seconds: float = DEFAULT_RETRY_SECONDS,
        minimap_layout: MinimapLayout | None = None,
        model_weights: ModelWeights | None = None,
        preferences: OverlayPreferences | None = None,
        friends: FriendsList | None = None,
        claude_take: ClaudeTake | None = None,
        layout: OverlayLayout | None = None,
        status: StatusBoard | None = None,
        tuning: Tuning = DEFAULT_TUNING,
        on_error: Callable[[str, BaseException], None] | None = None,
    ) -> None:
        """Keep the game's API, how often to ask it, and where the patch's data comes from.

        Args:
            game_api: The game's API.
            poll_interval_seconds: How often to ask.
            connect_to_client: Finds the League client, for the patch's item catalog, the game's
                version and each player's record when a game starts; None to go without them.
            load_patch_stats: Returns the stats of the game's patch, for the combat stats; None to
                go without them.
            intel_pause_seconds: The pause after each question about a player.
            load_spell_pictures: Yields a patch's pictures of the summoner spells as they come, by
                the spell's id; None to go without them.
            intel_retry_seconds: The wait before the client is asked about the players again,
                when it gave no record of any.
            minimap_layout: Where League draws its minimap, from its settings; None while
                unknown.
            model_weights: The refit models' weights; None for the built-in ones.
            preferences: What the player chose to see; None for everything.
            friends: The owner's friends, whose cards are marked; None for none.
            claude_take: Rewords the lines to copy (phase 11.8); None for none.
            layout: Where the player moved the widgets; None for their usual places.
            status: Told what the engine sees, part by part, for the status page; None for a
                board of its own.
            tuning: The hand-set thresholds, as `tuning.json` sets them.
            on_error: Told of an error in using one answer of the game, after which the engine
                goes on to the next (`crash_reports.py`); None to log it only.
        """
        self.game_api: Final = game_api
        self.on_error: Final = on_error
        # Every name a game's answer gave this run, which a problem report scrubs.
        self.seen_identities: Final[set[str]] = set()
        self.tuning: Final = tuning
        self.poll_interval_seconds: Final = poll_interval_seconds
        self.connect_to_client: Final = connect_to_client
        self.load_patch_stats: Final = load_patch_stats
        self.load_spell_pictures: Final = load_spell_pictures
        self.intel_pause_seconds: Final = intel_pause_seconds
        self.intel_retry_seconds: Final = intel_retry_seconds
        self.minimap_layout: Final = minimap_layout
        self.model_weights: ModelWeights = model_weights or ModelWeights()
        # Every set of weights used since the start, and when each came into use.
        self._weights_since: Final[list[tuple[datetime.datetime, ModelWeights]]] = [
            (datetime.datetime.min.replace(tzinfo=datetime.UTC), self.model_weights)
        ]
        self.status: Final = status or StatusBoard()
        self._item_catalog: ItemCatalog | None = None
        self._patch_stats: PatchStats | None = None
        self._spell_pictures: Mapping[str, bytes] = {}
        self._player_records: PlayerRecords | None = None
        # Every player looked up in this game, by PUUID, so that none is asked about twice in it.
        self._record_cache: Final[dict[str, PlayerRecord]] = {}
        # How many times this game the client has not answered for each player, by PUUID.
        self._refusal_counts: Final[Counter[str]] = Counter()
        self._game_data_task: asyncio.Task[None] | None = None
        # The last answer of the game, which a mark is read against.
        self._last_snapshot: GameSnapshot | None = None
        self._cooldown_timers: list[CooldownTimer] = []
        # The game last answered from, and how many polls in a row have had no answer since.
        self._game_seen: GameSeen | None = None
        self._unanswered_poll_count = 0
        # Made anew for each game (`_forget_the_last_game`).
        self._trackers = GameTrackers.starting_over(tuning)
        self._preferences = preferences or OverlayPreferences()
        self._friends = friends or FriendsList()
        self.claude_take: Final = claude_take or ClaudeTake(ClaudeTakeSettings(), command=None)
        self._champion_names: frozenset[str] = frozenset()
        self._layout = layout or OverlayLayout()
        self._current_state = NOT_RUNNING.model_copy(
            update={"preferences": self._preferences, "layout": self._layout}
        )
        self._callouts: Final = CalloutTracker(rules=tuning.callouts)
        self._moments: Final = MomentTracker(rules=tuning.roast.moments)
        self._team_calls: Final = TeamCallTracker(rules=tuning.roast.team_calls)
        self._subscribers: Final[set[asyncio.Queue[OverlayState]]] = set()

    @property
    def current_state(self) -> OverlayState:
        """The latest state."""
        return self._current_state

    @property
    def item_catalog(self) -> ItemCatalog | None:
        """The patch's item catalog, once the League client has given it."""
        return self._item_catalog

    @property
    def patch_stats(self) -> PatchStats | None:
        """The patch's champion and item stats, once loaded."""
        return self._patch_stats

    def spell_picture(self, picture_id: str) -> bytes | None:
        """Return the picture of a summoner spell.

        Args:
            picture_id: The spell's id, as the overlay's state names its picture.

        Returns:
            The picture, a PNG; None while it is not on hand.
        """
        return self._spell_pictures.get(picture_id)

    @property
    def preferences(self) -> OverlayPreferences:
        """What the player chose to see."""
        return self._preferences

    @property
    def moments(self) -> tuple[Moment, ...]:
        """This game's moments about friends, oldest first (phase 11.6)."""
        return self._moments.moments

    @property
    def lines_to_copy(self) -> tuple[str, ...]:
        """This game's moments and team calls, in the order they were made, for ⌃⌥C.

        Each is Claude's take when it is on and its take is ready (phase 11.8), else the approved
        line.
        """
        limit = self.tuning.roast.chat_line_max_characters
        return tuple(
            self.claude_take.take_for(text, self._champion_names, limit)[0] or text
            for text in self._approved_lines_to_copy()
        )

    def _approved_lines_to_copy(self) -> list[str]:
        """Return this game's moments and team calls as approved, in the order they were made.

        Each kind only while its switch is on; neither is ever on screen, so the switch says
        whether ⌃⌥C copies it. None while no game runs.
        """
        if self._last_snapshot is None:
            return []
        preferences = self.preferences
        made = [
            *(
                (moment.made_at_game_time_seconds, moment.text)
                for moment in self._moments.moments
                if preferences.show_moments
            ),
            *(
                (call.made_at_game_time_seconds, call.text)
                for call in self._team_calls.calls
                if preferences.show_team_calls
            ),
        ]
        return [text for _, text in sorted(made, key=lambda pair: pair[0])]

    @property
    def friends(self) -> FriendsList:
        """The owner's friends, whose cards are marked."""
        return self._friends

    def set_friends(self, friends: FriendsList) -> None:
        """Mark these friends from the next answer on.

        Args:
            friends: The owner's friends.
        """
        self._friends = friends

    def use_weights(self, weights: ModelWeights) -> None:
        """Use a model's newly trained numbers from the next answer of a game on.

        Args:
            weights: The weights.
        """
        self.model_weights = weights
        # To the second, as a recording's name has its start.
        since = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
        self._weights_since.append((since, weights))

    def weights_at(self, moment: datetime.datetime) -> ModelWeights:
        """Return the weights that were in use at a moment.

        They never change while a game is on, so those at its start are the ones it was played
        with, however long after it that is asked: a recording waits minutes for its timeline.

        Args:
            moment: The moment.

        Returns:
            The weights.
        """
        return next(weights for since, weights in reversed(self._weights_since) if since <= moment)

    def set_preferences(self, preferences: OverlayPreferences) -> None:
        """Take the player's new choices, and send the current state again with them.

        Args:
            preferences: What the player chose to see.
        """
        self._preferences = preferences
        self._current_state = self._current_state.model_copy(update={"preferences": preferences})
        self._publish(self._current_state)

    @property
    def layout(self) -> OverlayLayout:
        """Where the player moved the widgets."""
        return self._layout

    def set_layout(self, layout: OverlayLayout) -> None:
        """Take where the player moved the widgets, and send the current state again with it.

        Args:
            layout: The widgets' places.
        """
        self._layout = layout
        self._current_state = self._current_state.model_copy(update={"layout": layout})
        self._publish(self._current_state)

    def mark_cooldown(self, enemy_slot: int, spell: MarkedSpell) -> CooldownTimer | None:
        """Start the timer of a spell the player marks an enemy as having just used.

        Args:
            enemy_slot: The enemy's place in the enemy strip, from 1: on the Rift in role order,
                1 for top to 5 for support; elsewhere as the game lists them.
            spell: "flash", "summoner" for their other summoner spell, or "ultimate".

        Returns:
            The timer, or None when no game runs, there is no such enemy, or the patch's
            cooldowns are not known yet.
        """
        if self._last_snapshot is None:
            return None
        timer = marked_cooldown(
            self._last_snapshot,
            enemy_slot,
            spell,
            self._patch_stats,
            snowballs=self._trackers.snowballs,
        )
        if timer is not None:
            self._cooldown_timers = [*self._cooldown_timers, timer]
            logger.info("marked %s's %s", timer.champion_name, timer.spell_name)
        return timer

    def subscribe(self) -> asyncio.Queue[OverlayState]:
        """Return a queue that receives each new state; a slow reader gets the latest only.

        Returns:
            The queue. Pass it to `unsubscribe` when done.
        """
        updates: asyncio.Queue[OverlayState] = asyncio.Queue(maxsize=1)
        self._subscribers.add(updates)
        return updates

    def unsubscribe(self, updates: asyncio.Queue[OverlayState]) -> None:
        """Stop sending states to a queue.

        Args:
            updates: A queue from `subscribe`.
        """
        self._subscribers.discard(updates)

    async def run(self, stop_requested: asyncio.Event) -> None:
        """Ask the game and publish the overlay's state until a stop is requested.

        Args:
            stop_requested: Set to stop.
        """
        while not stop_requested.is_set():
            try:
                await self._take_one_answer()
            except Exception as error:
                # One answer the engine could not use costs that answer, never the engine.
                if self.on_error is not None:
                    self.on_error("the engine", error)
                else:
                    logger.exception("could not use one answer of the game")
            try:
                await asyncio.wait_for(stop_requested.wait(), timeout=self.poll_interval_seconds)
            except TimeoutError:
                continue

    async def _take_one_answer(self) -> None:
        """Ask the game once, and publish the overlay's state if it changed."""
        payload = await self.game_api.fetch_all_game_data()
        self.seen_identities.update(player_identities(payload))
        no_answer = self.game_api.last_no_answer
        if payload is None and no_answer is not None:
            self.status.note_no_answer(no_answer)
        answer = _snapshot_or_none(payload)
        is_new_game = answer is not None and (
            self._game_seen is None
            or self._game_seen.is_another_game_than(
                answer, is_after_a_silence=not self._current_state.is_game_running
            )
        )
        if is_new_game:
            self._forget_the_last_game()
        # Every player as themselves, the game's whole feed and every snowball by its name, before
        # anything is worked out or remembered about any of them.
        snapshot = (
            self._trackers.snowballs.with_every_name(
                self._trackers.feed.with_whole_feed(
                    self._trackers.player_forms.in_own_forms(answer)
                )
            )
            if answer is not None
            else None
        )
        if snapshot is not None:
            self._cooldown_timers = self._trackers.snowballs.shortened(
                self._cooldown_timers, snapshot.game_data.game_time_seconds
            )
        computed_state = compute_overlay_state(
            snapshot if snapshot is not None else payload,
            self._item_catalog,
            feed_as_sent=answer.event_list if answer is not None else None,
            patch_stats=self._patch_stats,
            player_records=self._player_records,
            cooldown_timers=self._cooldown_timers,
            gold_tracker=self._trackers.gold,
            experience_tracker=self._trackers.experience,
            back_tracker=self._trackers.backs,
            clue_tracker=self._trackers.clues,
            sighting_tracker=self._trackers.sightings,
            jungle_tracker=self._trackers.jungle_path,
            ward_tracker=self._trackers.wards,
            you_tracker=self._trackers.you,
            minimap=self.minimap_layout,
            win_rules=self.model_weights.win_rules,
            fight_rules=self.model_weights.fight_rules,
            status=self.status,
            tuning=self.tuning,
            friend_riot_ids=self._friends.riot_id_keys,
        )
        # Hidden before the callouts and the team's calls are worked out, so that none of them is
        # built on an estimate the overlay does not show (a laner "missing" reads the likely place).
        answer_state = (
            computed_state
            if self._preferences.show_experimental_estimates
            else without_unproven_estimates(computed_state)
        )
        if snapshot is None and self._current_state.is_game_running:
            self._unanswered_poll_count += 1
            polls_before_no_game = self.tuning.polling.unanswered_polls_before_no_game
            if self._unanswered_poll_count < polls_before_no_game:
                # Too few misses to call the game over: the last state stands.
                return
        if snapshot is not None:
            self._unanswered_poll_count = 0
            # A new game's loading screen names nobody, and the last game's players are not its.
            last_champion_by_player = (
                self._game_seen.champion_by_player
                if self._game_seen is not None and not is_new_game
                else {}
            )
            self._game_seen = GameSeen(
                game_time_seconds=snapshot.game_data.game_time_seconds,
                champion_by_player=champions_by_identity(snapshot) or last_champion_by_player,
            )
        self._last_snapshot = snapshot if answer_state.is_game_running else None
        if answer_state.is_game_running and (
            is_new_game or not self._current_state.is_game_running
        ):
            self._start_loading_the_games_data()
        if snapshot is not None:
            # Not told of a silence, since they would forget a game that may answer again.
            self._moments.update(snapshot, answer_state.players)
            self._team_calls.update(answer_state, snapshot)
        # Each new moment and call starts its take at once, so it is ready when ⌃⌥C is pressed.
        self._champion_names = frozenset(card.champion_name for card in answer_state.players)
        for approved_line in self._approved_lines_to_copy():
            self.claude_take.take_for(
                approved_line, self._champion_names, self.tuning.roast.chat_line_max_characters
            )
        callouts = self._callouts.update(answer_state)
        is_numbers_window_shown = any(callout.kind == "numbers_window" for callout in callouts)
        new_state = answer_state.model_copy(
            update={
                "callouts": [
                    *callouts,
                    *self._moments.callouts(answer_state.game_time_seconds),
                    *self._team_calls.callouts(
                        answer_state.game_time_seconds,
                        is_numbers_window_shown=is_numbers_window_shown,
                    ),
                ],
                "preferences": self._preferences,
                "layout": self._layout,
            }
        )
        if new_state != self._current_state:
            self._current_state = new_state
            self._publish(new_state)

    def _forget_the_last_game(self) -> None:
        """Drop what belongs to one game, when an answer is a new game's.

        The last game's players are forgotten at once, so that none of them is shown as one of
        this game's, and so are its marked cooldowns and the callouts, moments and team calls
        made in it. A player met again is asked about again: their rank, their record and their
        streak have moved since, by that very game for one. Lookups still running, as a client
        slow to answer leaves them, are stopped: they ask about the last game's players, and
        would be shown as this game's.

        Every tracker starts over: each does so by itself when the clock starts over, but not when
        a new game is first seen later than the last was (after a remake, or a game left early),
        where a player on the same champion would inherit the last game's gold, creeps and trips.
        """
        if self._game_data_task is not None:
            self._game_data_task.cancel()
            self._game_data_task = None
        self._player_records = None
        self._record_cache.clear()
        self._refusal_counts.clear()
        self._cooldown_timers = []
        self._callouts.forget_the_game()
        self._moments.forget_the_game()
        self._team_calls.forget_the_game()
        self._trackers = GameTrackers.starting_over(self.tuning)

    def _start_loading_the_games_data(self) -> None:
        """Load the patch's data and the players' records in the background.

        Once when a game starts, and again when a game answers after a silence long enough to
        have counted as its end: the players already looked up are kept and not asked about
        twice, whether the client then lists the game or not, and the patch's data keeps its last
        value until the new one arrives.
        """
        is_loading = self._game_data_task is not None and not self._game_data_task.done()
        if is_loading:
            return
        self._game_data_task = asyncio.create_task(self._load_safely(self._load_the_games_data))

    async def _load_safely(self, load: Callable[[], Awaitable[None]]) -> None:
        """Load some of the game's data; an error costs that data alone, and is reported.

        Args:
            load: Loads the data.
        """
        try:
            await load()
        except Exception as error:
            if self.on_error is not None:
                self.on_error("loading the game's data", error)
            else:
                logger.exception("could not load the game's data")

    async def _load_the_games_data(self) -> None:
        """Ask the client for the items and the game's version, then the stats and the players.

        The patch's stats and the players' records are loaded side by side, so that a slow
        download of the stats does not hold back the players, and each safely, so that an error
        in one does not leave the other running on its own, past the end of the game.
        """
        client = await self.connect_to_client() if self.connect_to_client is not None else None
        item_count = await self._load_the_item_catalog(client) if client is not None else None
        game_version = (
            game_version_of(await client.get_json(GAME_VERSION_PATH))
            if client is not None
            else None
        )
        self._note_the_client(client, item_count, game_version)
        has_items = item_count is not None
        await asyncio.gather(
            self._load_safely(lambda: self._load_the_patch_stats(game_version)),
            self._load_safely(
                lambda: self._ask_the_client_until_it_answers(client, has_items=has_items)
            ),
        )

    async def _load_the_patch_stats(self, game_version: str | None) -> None:
        """Load the stats of the game's patch, keeping the last ones when none can be had.

        Args:
            game_version: The game's version, or None when unknown.
        """
        if self.load_patch_stats is None:
            self.status.set_part("patch", "off", "Not loaded in this run")
            return
        patch_stats = await self.load_patch_stats(game_version)
        if patch_stats is None:
            self.status.set_part(
                "patch",
                "problem",
                f"No stats for game version {game_version or 'unknown'}: Data Dragon was not "
                "reached, and none are kept",
            )
            return
        self._patch_stats = patch_stats
        logger.info("loaded patch %s's champion and item stats", patch_stats.version)
        growth_text = (
            f"; attack damage growth from {patch_stats.growth_version}, which Data Dragon has "
            "left out since"
            if patch_stats.growth_version is not None
            else ""
        )
        self.status.set_part(
            "patch",
            "ok",
            f"Patch {patch_stats.version}: {patch_stats.champion_count} champions, "
            f"{len(patch_stats.items_by_id)} items{growth_text}",
        )
        await self._load_safely(lambda: self._load_the_spell_pictures(patch_stats))

    async def _load_the_spell_pictures(self, patch_stats: PatchStats) -> None:
        """Load the patch's pictures of the summoner spells, beside those of the last patch.

        Each is on hand as soon as it comes. A spell whose new picture cannot be had keeps its last
        one.

        Args:
            patch_stats: The patch.
        """
        if self.load_spell_pictures is None:
            return
        async for spell_pictures in self.load_spell_pictures(patch_stats):
            self._spell_pictures = {**self._spell_pictures, **spell_pictures}

    async def _ask_the_client_until_it_answers(
        self, client: LeagueClient | None, *, has_items: bool
    ) -> None:
        """Ask the League client about each player in the game, and for the items it has not given.

        One question it leaves unanswered, that of the game it is in, leaves every player without
        a record. So it is found and asked again after a wait, for as long as the game answers:
        which game it is in, and for the items, so that a client that comes late gives both. One
        that says who plays and answers for none of them is asked about each once more only, since
        those questions go on to Riot.

        Args:
            client: The League client, or None when it is not running.
            has_items: Whether it has answered for this game's item catalog.
        """
        if self.connect_to_client is None:
            self.status.set_part("players", "off", "Not looked up in this run")
            return
        await self._ask_about_the_players(client)
        is_asking_for_items = not has_items
        is_asking_about_players = self._is_worth_asking_about_the_players_again()
        while is_asking_for_items or is_asking_about_players:
            await asyncio.sleep(self.intel_retry_seconds)
            if not self._current_state.is_game_running:
                return
            found_client = await self.connect_to_client()
            if is_asking_for_items and found_client is not None:
                is_asking_for_items = not await self._load_the_late_items(found_client)
            if is_asking_about_players:
                await self._ask_about_the_players(found_client)
                is_asking_about_players = self._is_worth_asking_about_the_players_again()

    def _is_worth_asking_about_the_players_again(self) -> bool:
        """Return whether the client may still answer about a player, when it has about none.

        In One for All it answers about everyone, and no record can be given to anyone: that is
        an answer too, and the end of asking.

        Returns:
            Whether it may.
        """
        return (
            not self._player_records
            and not self._record_cache
            and not self._has_given_up_on_the_players()
        )

    def _has_given_up_on_the_players(self) -> bool:
        """Return whether the client has left each player it listed unanswered too often.

        Returns:
            Whether nobody is left to ask about in this game; False while it has listed nobody.
        """
        return bool(self._refusal_counts) and all(
            refusal_count >= MOST_TRIES_PER_PLAYER
            for refusal_count in self._refusal_counts.values()
        )

    async def _ask_about_the_players(self, client: LeagueClient | None) -> None:
        """Ask the League client about each player in the game once, and keep what it knows.

        The records this game has already stay when it knows of none, as after a silence in which
        the client was started again.

        Args:
            client: The League client, or None when it is not running.
        """
        player_records = (
            await load_player_records(
                client,
                self._record_cache,
                self.intel_pause_seconds,
                self.tuning.lookups,
                self._refusal_counts,
            )
            if client is not None
            else {}
        )
        if player_records:
            self._player_records = player_records
            logger.info("looked up %d players", len(player_records))
            ranked_count = sum(
                1
                for game_record in player_records.values()
                if game_record.record.ranked is not None
            )
            self.status.set_part(
                "players",
                "ok",
                f"Looked up {len(player_records)} players; {ranked_count} with a rank",
            )
        elif self._record_cache and not self._player_records:
            self.status.set_part(
                "players",
                "ok",
                f"Looked up {len(self._record_cache)} players; no record is shown: each shares a "
                "champion with a teammate, and the League client does not say who is who",
            )
        elif not self._player_records:
            if client is None:
                problem_text = "Not looked up: the League client was not found"
            elif self._has_given_up_on_the_players():
                problem_text = (
                    "Not looked up: the League client answered no question about the players"
                )
            else:
                problem_text = (
                    "Not looked up yet: the League client gave no record of this game's players"
                )
            self.status.set_part("players", "problem", problem_text)

    async def _load_the_late_items(self, client: LeagueClient) -> bool:
        """Ask again for the item catalog a client had not given when the game started.

        Args:
            client: The League client.

        Returns:
            Whether it has answered now.
        """
        item_count = await self._load_the_item_catalog(client)
        if item_count is None:
            return False
        game_version = game_version_of(await client.get_json(GAME_VERSION_PATH))
        self._note_the_client(client, item_count, game_version)
        return True

    async def _load_the_item_catalog(self, client: LeagueClient) -> int | None:
        """Ask the League client for the item catalog, and keep it when it has items.

        Args:
            client: The League client.

        Returns:
            How many items it has, none when it cannot be read; None when the client gave none.
        """
        items_payload = await client.get_json(ITEMS_PATH)
        if not items_payload:
            return None
        catalog = ItemCatalog.from_client_items(items_payload)
        if not catalog.items_by_id:
            return 0
        self._item_catalog = catalog
        logger.info("loaded the item catalog: %d items", len(catalog.items_by_id))
        return len(catalog.items_by_id)

    def _note_the_client(
        self, client: LeagueClient | None, item_count: int | None, game_version: str | None
    ) -> None:
        """Say whether the League client was found when the game started, and what it gave.

        Args:
            client: The client, or None when it was not found.
            item_count: How many items its catalog has; none when it cannot be read, None when
                the client gave none.
            game_version: The game's version it gave, or None.
        """
        if self.connect_to_client is None:
            self.status.set_part("client", "off", "Not looked for in this run")
        elif client is None:
            self.status.set_part(
                "client",
                "problem",
                "Not found when the game started: no lockfile, and no LeagueClientUx process",
            )
        elif not item_count:
            self.status.set_part(
                "client",
                "problem",
                f"Found, but it gave no item catalog (game version {game_version or 'unknown'})",
            )
        else:
            self.status.set_part(
                "client",
                "ok",
                f"Answering: game version {game_version or 'unknown'}, {item_count} items",
            )

    def _publish(self, new_state: OverlayState) -> None:
        """Put a state in every subscriber's queue, replacing one not yet read.

        Args:
            new_state: The state.
        """
        for updates in self._subscribers:
            if updates.full():
                updates.get_nowait()
            updates.put_nowait(new_state)


def _snapshot_or_none(payload: JsonValue | None) -> GameSnapshot | None:
    """Return the game's answer as a snapshot.

    Args:
        payload: The answer.

    Returns:
        The snapshot; None when there is none or it cannot be read.
    """
    if payload is None:
        return None
    try:
        return GameSnapshot.model_validate(payload)
    except ValidationError:
        return None
