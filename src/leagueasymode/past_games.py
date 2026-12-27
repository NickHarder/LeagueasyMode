"""Past Summoner's Rift games, read from their match timelines, for training the win chance.

The player lookups ask the League client for each player's recent games and for the timelines of
their newest ones, and a recording keeps every answer. So each recorded game, an ARAM too, brings
some fifteen finished Rift games of other players with it: their gold, levels, kills, structures and
monsters each minute, and who won. That is what the win chance reads (`inference/win_chance.py`),
and many times the games one player records themself.

Each game is read from the blue side, minute by minute. Everything is exact but how long the dead
stay away, which the timeline leaves out and `death_timer_seconds` works out. Two things a live game
knows less well: the gold, there an estimate with a band, and the enemies' levels, which the game's
API gives late by one to three in 13 of 82 minutes of three recorded games.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import JsonValue, ValidationError

from leagueasymode.inference.objectives import (
    BARON_BUFF_SECONDS,
    DRAGON_RULES,
    ELDER_BUFF_SECONDS,
    INHIBITOR_RESPAWN_SECONDS,
)
from leagueasymode.inference.win_chance import TEAM_SIZE, WinFeatures
from leagueasymode.match_timeline import GameTimeline, TimelineEvent, TimelineFrame
from leagueasymode.player_intel import (
    GAME_TIMELINE_PATH_PREFIX,
    SHORTEST_COUNTED_GAME_SECONDS,
    SUMMONERS_RIFT_MAP_ID,
    HistoryGame,
    MatchHistory,
)
from leagueasymode.scoring import GAME_DETAILS_PATH_PREFIX, this_games_resource

MATCH_HISTORY_PATH_PREFIX: Final = "/lol-match-history/v1/products/lol/"
SWIFTPLAY_QUEUE_ID: Final = 480
# Draft Pick, Ranked Solo/Duo, Ranked Flex and Swiftplay: people against people, by the Rift's
# rules. Not the Practice Tool, bots, nor modes with rules of their own.
TAUGHT_QUEUE_IDS: Final = frozenset({400, 420, 440, SWIFTPLAY_QUEUE_ID})
BLUE_TEAM_ID: Final = 100
RED_TEAM_ID: Final = 200
WON: Final = "Win"
LOST: Final = "Fail"
SECONDS_PER_MINUTE: Final = 60.0
MILLISECONDS_PER_SECOND: Final = 1000.0
# A timeline's frames come 25 milliseconds or so past each minute, but the last, which comes as the
# game ends.
FRAME_ALIGNMENT_SECONDS: Final = 3.0

BUILDING_KILL_EVENT: Final = "BUILDING_KILL"
TURRET_BUILDING_TYPE: Final = "TOWER_BUILDING"
INHIBITOR_BUILDING_TYPE: Final = "INHIBITOR_BUILDING"
MONSTER_KILL_EVENT: Final = "ELITE_MONSTER_KILL"
CHAMPION_KILL_EVENT: Final = "CHAMPION_KILL"
DRAGON_MONSTER_TYPE: Final = "DRAGON"
BARON_MONSTER_TYPE: Final = "BARON_NASHOR"
ELDER_SUB_TYPE: Final = "ELDER_DRAGON"

# How long a death takes at each level, from 1. League's published table; within 0.6 of a second of
# `respawnTimer` at every death of the owner's Draft and Ranked games but Sion's, whose timer runs
# already while his passive keeps him up.
RIFT_DEATH_SECONDS: Final = (
    *(10.0, 10.0, 12.0, 12.0, 14.0, 16.0, 20.0, 25.0, 28.0),
    *(32.5, 35.0, 37.5, 40.0, 42.5, 45.0, 47.5, 50.0, 52.5),
)
# Swiftplay's own, measured from the 150 or so deaths of the owner's two Swiftplay games.
SWIFTPLAY_DEATH_SECONDS: Final = (
    *(10.0, 10.0, 12.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0),
    *(24.0, 26.0, 28.0, 30.0, 32.0, 34.0, 36.0, 38.0, 40.0),
)
# On the Rift deaths grow longer from 15:00: from each minute here on, by this share a minute.
RIFT_DEATH_GROWTH: Final = ((15.0, 0.0085), (30.0, 0.006), (45.0, 0.029))
# In Swiftplay they are flat until 25:00.
SWIFTPLAY_DEATH_GROWTH: Final = ((25.0, 0.2),)
LONGEST_DEATH_GROWTH: Final = 0.5

# What tells a game from any other: when it was made, in milliseconds, and how long it ran, in
# seconds. A recording's game ids are its own.
type GameKey = tuple[int, int]


@dataclass(frozen=True)
class PastGame:
    """One finished Rift game: what the win chance would have read each minute, and the result."""

    key: GameKey
    # In order, from the blue side, or from the player's in a game they recorded themself; the
    # result is 1 when that side won.
    samples: tuple[tuple[WinFeatures, float], ...]


def past_games_in(client_resources: Mapping[str, JsonValue]) -> list[PastGame]:
    """Return the finished Rift games a recording holds both the result and the timeline of.

    Args:
        client_resources: The client's latest answer for each path it was asked.

    Returns:
        Each game once, whichever players' lists name it: only those people played against people,
        by the Rift's own rules, to a result.
    """
    listed_games = [
        *(
            game
            for path, payload in client_resources.items()
            if path.startswith(MATCH_HISTORY_PATH_PREFIX)
            for game in _games_listed(payload)
        ),
        *(
            game
            for path, payload in client_resources.items()
            if path.startswith(GAME_DETAILS_PATH_PREFIX)
            for game in _game_detailed(payload)
        ),
    ]
    game_by_id = {game.game_id: game for game in listed_games}
    return [
        past_game
        for game in game_by_id.values()
        for past_game in _past_game(
            game, client_resources.get(f"{GAME_TIMELINE_PATH_PREFIX}{game.game_id}")
        )
    ]


def key_of(game: HistoryGame) -> GameKey:
    """Return what tells a game from any other, across recordings.

    Args:
        game: The game.

    Returns:
        When it was made and how long it ran.
    """
    return (game.game_creation, game.game_duration_seconds)


def recorded_game_in(client_resources: Mapping[str, JsonValue]) -> HistoryGame | None:
    """Return a recording's own game, as its details have it.

    Args:
        client_resources: The client's latest answer for each path it was asked.

    Returns:
        The game; None when its details never came or cannot be read.
    """
    details_payload = this_games_resource(client_resources, GAME_DETAILS_PATH_PREFIX)
    return next(iter(_game_detailed(details_payload)), None)


def death_timer_seconds(level: int, died_at_seconds: float, *, is_swiftplay: bool) -> float:
    """Return how long a death takes, runes and items aside.

    Args:
        level: The champion's level.
        died_at_seconds: The game's time at the death.
        is_swiftplay: Whether the game is Swiftplay, whose deaths have their own lengths.

    Returns:
        The seconds until they respawn.
    """
    seconds_by_level = SWIFTPLAY_DEATH_SECONDS if is_swiftplay else RIFT_DEATH_SECONDS
    growth_steps = SWIFTPLAY_DEATH_GROWTH if is_swiftplay else RIFT_DEATH_GROWTH
    died_at_minutes = died_at_seconds / SECONDS_PER_MINUTE
    step_ends = [*(start for start, _ in growth_steps[1:]), float("inf")]
    growth = sum(
        max(0.0, min(died_at_minutes, end) - start) * share_a_minute
        for (start, share_a_minute), end in zip(growth_steps, step_ends, strict=True)
    )
    base_seconds = seconds_by_level[min(max(level, 1), len(seconds_by_level)) - 1]
    return base_seconds * (1 + min(growth, LONGEST_DEATH_GROWTH))


def _games_listed(payload: JsonValue) -> list[HistoryGame]:
    """Return the games of a player's match list.

    Args:
        payload: The client's answer.

    Returns:
        The games; none when it cannot be read.
    """
    try:
        return MatchHistory.model_validate(payload).games.games
    except ValidationError:
        return []


def _game_detailed(payload: JsonValue) -> list[HistoryGame]:
    """Return the game of the client's answer about one.

    Args:
        payload: The client's answer.

    Returns:
        The game, alone; none when it cannot be read.
    """
    try:
        return [HistoryGame.model_validate(payload)]
    except ValidationError:
        return []


def _past_game(game: HistoryGame, timeline_payload: JsonValue | None) -> list[PastGame]:
    """Return what a game teaches the win chance.

    Args:
        game: The game, as a match list or its details have it.
        timeline_payload: Its match timeline; None when the recording holds none.

    Returns:
        The game, alone; none when it is of another kind, was remade, has no result, or its
        timeline cannot be read.
    """
    has_blue_won = _blue_result(game)
    if (
        has_blue_won is None
        or game.map_id != SUMMONERS_RIFT_MAP_ID
        or game.queue_id not in TAUGHT_QUEUE_IDS
        or game.game_duration_seconds < SHORTEST_COUNTED_GAME_SECONDS
        or any(line.stats.ended_in_early_surrender for line in game.participants)
    ):
        return []
    try:
        timeline = GameTimeline.model_validate(timeline_payload)
    except ValidationError:
        return []
    result = 1.0 if has_blue_won else 0.0
    samples = tuple(
        (features, result)
        for features in _minute_features(timeline, is_swiftplay=game.queue_id == SWIFTPLAY_QUEUE_ID)
    )
    return [PastGame(key=key_of(game), samples=samples)] if samples else []


def _blue_result(game: HistoryGame) -> bool | None:
    """Return whether the blue side won.

    Args:
        game: The game.

    Returns:
        True when blue won and red lost, False the other way round, None otherwise.
    """
    result_by_team = {team.team_id: team.win for team in game.teams}
    return {(WON, LOST): True, (LOST, WON): False}.get(
        (result_by_team.get(BLUE_TEAM_ID, ""), result_by_team.get(RED_TEAM_ID, ""))
    )


def _minute_features(timeline: GameTimeline, *, is_swiftplay: bool) -> list[WinFeatures]:
    """Return what the win chance reads at each whole minute of a timeline, from the blue side.

    Args:
        timeline: The game's match timeline.
        is_swiftplay: Whether the game is Swiftplay, whose deaths have their own lengths.

    Returns:
        The features from 1:00 to before the end, in order; none for a timeline without both full
        teams.
    """
    events = sorted(
        (event for frame in timeline.frames for event in frame.events),
        key=lambda event: event.timestamp_milliseconds,
    )
    if any(len(frame.participant_frames) != 2 * TEAM_SIZE for frame in timeline.frames):
        return []
    features: list[WinFeatures] = []
    # Not the last frame: it comes as the game ends, and by then the result is on the board.
    for frame in timeline.frames[:-1]:
        frame_seconds = frame.timestamp_milliseconds / MILLISECONDS_PER_SECOND
        minute = round(frame_seconds / SECONDS_PER_MINUTE)
        if minute < 1 or abs(frame_seconds - minute * SECONDS_PER_MINUTE) > FRAME_ALIGNMENT_SECONDS:
            continue
        events_so_far = [
            event
            for event in events
            if event.timestamp_milliseconds <= frame.timestamp_milliseconds
        ]
        features.append(_features_at(frame, events_so_far, is_swiftplay=is_swiftplay))
    return features


def _features_at(
    frame: TimelineFrame, events: Sequence[TimelineEvent], *, is_swiftplay: bool
) -> WinFeatures:
    """Return what the win chance reads at one frame, from the blue side.

    Args:
        frame: Every participant's gold and level.
        events: What had happened by then, in order.
        is_swiftplay: Whether the game is Swiftplay, whose deaths have their own lengths.

    Returns:
        The features.
    """
    now_seconds = frame.timestamp_milliseconds / MILLISECONDS_PER_SECOND
    level_by_id = {line.participant_id: line.level for line in frame.participant_frames}
    dragon_sides = [
        _side_of(event.killer_id)
        for event in events
        if event.monster_type == DRAGON_MONSTER_TYPE
        and event.monster_sub_type != ELDER_SUB_TYPE
        and event.event_type == MONSTER_KILL_EVENT
    ]
    # The frame's level stands for the one they died at: a level gained since, as 9 of 346 of the
    # owner's Rift deaths brought before the respawn, makes the timer a few seconds too long.
    dead_ids = {
        event.victim_id
        for event in events
        if event.event_type == CHAMPION_KILL_EVENT
        and _seconds_of(event)
        + death_timer_seconds(
            level_by_id.get(event.victim_id, 1), _seconds_of(event), is_swiftplay=is_swiftplay
        )
        > now_seconds
    }
    ally_dead_count = sum(1 for participant_id in dead_ids if _side_of(participant_id) > 0)
    lines = frame.participant_frames
    return WinFeatures(
        game_minutes=now_seconds / SECONDS_PER_MINUTE,
        is_blue_side=True,
        gold_lead=float(sum(_side_of(line.participant_id) * line.total_gold for line in lines)),
        gold_lead_deviation=0.0,
        team_gold_scale=sum(line.total_gold for line in lines) / 2,
        level_lead=sum(_side_of(line.participant_id) * line.level for line in lines),
        turret_lead=_structure_lead(events, TURRET_BUILDING_TYPE, float("-inf")),
        inhibitor_lead=_structure_lead(
            events, INHIBITOR_BUILDING_TYPE, now_seconds - INHIBITOR_RESPAWN_SECONDS
        ),
        dragon_lead=sum(dragon_sides),
        soul=next(
            (side for side in (1, -1) if dragon_sides.count(side) >= DRAGON_RULES.dragons_for_soul),
            0,
        ),
        baron=_buff_side(
            [event for event in events if event.monster_type == BARON_MONSTER_TYPE],
            now_seconds - BARON_BUFF_SECONDS,
        ),
        elder=_buff_side(
            [event for event in events if event.monster_sub_type == ELDER_SUB_TYPE],
            now_seconds - ELDER_BUFF_SECONDS,
        ),
        ally_alive=TEAM_SIZE - ally_dead_count,
        enemy_alive=TEAM_SIZE - (len(dead_ids) - ally_dead_count),
    )


def _structure_lead(
    events: Sequence[TimelineEvent], building_type: str, fallen_after_seconds: float
) -> int:
    """Return the red side's structures down less the blue side's.

    Args:
        events: What has happened.
        building_type: The kind of structure.
        fallen_after_seconds: Those that fell at this time or before stand again.

    Returns:
        The blue side's lead.
    """
    return sum(
        {RED_TEAM_ID: 1, BLUE_TEAM_ID: -1}.get(event.team_id, 0)
        for event in events
        if event.event_type == BUILDING_KILL_EVENT
        and event.building_type == building_type
        and _seconds_of(event) > fallen_after_seconds
    )


def _buff_side(kills: Sequence[TimelineEvent], taken_after_seconds: float) -> int:
    """Return who holds a monster's buff.

    Args:
        kills: The monster's kills, in order.
        taken_after_seconds: A buff taken at this time or before has run out.

    Returns:
        1 for the blue side, -1 for the red, 0 for neither.
    """
    running_sides = [
        _side_of(kill.killer_id) for kill in kills if _seconds_of(kill) > taken_after_seconds
    ]
    return running_sides[-1] if running_sides else 0


def _seconds_of(event: TimelineEvent) -> float:
    """Return an event's game time.

    Args:
        event: The event.

    Returns:
        The seconds from the game's start.
    """
    return event.timestamp_milliseconds / MILLISECONDS_PER_SECOND


def _side_of(participant_id: int) -> int:
    """Return a participant's side: the first five are blue's, in all but Arena.

    So it was for all 9,868 lines of Rift and ARAM games in the owner's recordings but two, both of
    a Practice Tool game.

    Args:
        participant_id: The participant, 1 to 10; 0 is a minion, a turret or a monster.

    Returns:
        1 for blue, -1 for red, 0 for neither.
    """
    if 1 <= participant_id <= TEAM_SIZE:
        return 1
    return -1 if TEAM_SIZE < participant_id <= 2 * TEAM_SIZE else 0
