"""The game reconstructed (phase 6.3): what the post-game window shows of the last game.

From a recorded game, once its timeline has come:

- the result, your champion and the game's length;
- the win chance at the start of each minute (estimator 12), and the gold lead each minute, as
  the overlay estimated it and as the timeline has it;
- the moments of the feed, from your side: kills, monsters, turrets and inhibitors;
- the minutes that moved the win chance most, with what happened in each;
- off Summoner's Rift, each of your deaths: how long it lasted and how many were alive on each side;
- on the Howling Abyss, your team's big leads: what each took, and when you stayed too long;
- every estimator's score on the game.

The page (`/summary.html`, phase 6.4) reads it as JSON from `/summary`;
`overlay/web/game_summary.schema.json` holds its JSON Schema, which a test keeps current.
"""

import itertools
import json
import sys
from collections.abc import Sequence
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from leagueasymode.game_state import GameEvent, GameSnapshot
from leagueasymode.inference.big_leads import BigLead, Overstay, game_end_seconds_of
from leagueasymode.inference.gold import CHAMPION_KILL_EVENT, OTHER_TEAM, TURRET_KILLED_EVENT
from leagueasymode.inference.howling_abyss import NextBuilding
from leagueasymode.inference.objectives import (
    BARON_KILL_EVENT,
    DRAGON_KILL_EVENT,
    ELDER_DRAGON_TYPE,
    INHIBITOR_KILLED_EVENT,
)
from leagueasymode.inference.structure_names import read_inhibitor_name, read_turret_name
from leagueasymode.inference.win_chance import WIN_CHANCE_RULES, WinChanceRules, win_chance
from leagueasymode.scoring import (
    EstimatorScore,
    RecordedGame,
    ally_result,
    has_a_nexus_fallen,
    timeline_gold_leads,
)

SECONDS_PER_MINUTE: Final = 60.0
SHOWN_SWING_COUNT: Final = 3
# How the feed names a minion that killed something: "Minion_T200L1S04N0007", its team first.
MINION_NAME_PREFIX: Final = "Minion_"
MONSTER_BY_EVENT: Final[dict[str, tuple[Literal["baron", "herald", "voidgrubs"], str]]] = {
    BARON_KILL_EVENT: ("baron", "Baron"),
    "HeraldKill": ("herald", "the Herald"),
    "HordeKill": ("voidgrubs", "the Voidgrubs"),
}

type MomentKind = Literal[
    "kill", "dragon", "elder", "baron", "herald", "voidgrubs", "turret", "inhibitor"
]


class SummaryPoint(BaseModel):
    """One minute's value of a series."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    minute: int
    value: float


class SummaryMoment(BaseModel):
    """One moment of the feed, from your side."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    game_time_seconds: float
    kind: MomentKind
    # Whose good it was: your team's ("ally") or theirs ("enemy").
    side: Literal["ally", "enemy"]
    # Such as "Zed killed Ahri" or "your team took their top outer turret".
    text: str


class SummaryDeath(BaseModel):
    """One of your deaths, off the Rift (`inference/deaths.py`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    died_at_seconds: float
    # When you were back, or when the game ended if it ended first.
    back_at_seconds: float
    # How many were alive on each side just before it, you among yours.
    ally_count: int
    enemy_count: int
    # How long your side had been the smaller one; None when it was not.
    outnumbered_seconds: float | None
    # Whether it was so already when you came back from the death before.
    has_come_back_to_it: bool


class SummaryOverstay(BaseModel):
    """What it cost to stay after a big lead until they were back (`inference/big_leads.py`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # When the overlay's box said that the time was up, and who was alive then.
    began_at_seconds: float
    ally_count: int
    enemy_count: int
    # How many of your team died within twenty seconds, you among them, and when the last one did.
    dead_count: int
    last_death_at_seconds: float
    # What your team lost before you were back, oldest first, the nexus too.
    buildings_lost: list[NextBuilding]


class SummaryLead(BaseModel):
    """One big lead of your team, on the Howling Abyss (`inference/big_leads.py`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    opened_at_seconds: float
    # Who was alive as it opened, you among yours unless you were dead.
    ally_count: int
    enemy_count: int
    # What your team took with it, oldest first, the nexus too; and when the last of these fell.
    buildings: list[NextBuilding]
    last_fell_at_seconds: float | None
    # Whether the game was won with it, also by their surrender.
    is_game_won: bool
    # None when you did not stay too long after it.
    overstay: SummaryOverstay | None


class WinSwing(BaseModel):
    """A minute that moved the win chance, and what happened in it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    minute: int
    # The change of your team's chance over the minute: above 0 for your team.
    change: float
    moments: list[str]


class SummaryScore(BaseModel):
    """One estimator's score on the game."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    estimator: str
    measure: str
    sample_count: int
    value: float
    # The score in one line, as `leagueasymode score` prints it.
    text: str


class GameSummary(BaseModel):
    """The game reconstructed, for the post-game window."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    recording_name: str
    # None when the recording does not say.
    result: Literal["win", "loss"] | None
    champion_name: str | None
    duration_seconds: float
    # Your team's chance at the start of each minute.
    win_chance: list[SummaryPoint]
    # Your team's gold lead each minute: the overlay's estimate (no point for a minute whose items
    # could not be priced), and the timeline's truth (empty without a timeline).
    gold_lead_estimated: list[SummaryPoint]
    gold_lead_true: list[SummaryPoint]
    moments: list[SummaryMoment]
    swings: list[WinSwing]
    # Oldest first. None on the Rift, for a game not followed from its first death on, and as the
    # engine serves a summary that an older build wrote.
    deaths: list[SummaryDeath] | None = None
    # Oldest first. None off the Howling Abyss, and otherwise as the deaths.
    big_leads: list[SummaryLead] | None = None
    scores: list[SummaryScore]


def game_summary(
    recording_name: str,
    game: RecordedGame,
    scores: Sequence[EstimatorScore],
    rules: WinChanceRules = WIN_CHANCE_RULES,
) -> GameSummary:
    """Return the game reconstructed.

    Args:
        recording_name: The recording's file name.
        game: What the harness read from the recording.
        scores: Every estimator's score on it.
        rules: The win chance's weights.

    Returns:
        The summary.
    """
    last_snapshot = game.minute_snapshots[-1] if game.minute_snapshots else None
    features_by_minute = sorted(game.minute_win_features.items())
    win_series = [
        SummaryPoint(minute=minute, value=round(win_chance(features, rules).ally_chance, 4))
        for minute, features in features_by_minute
    ]
    moments = feed_moments(last_snapshot) if last_snapshot is not None else []
    has_won = ally_result(game)
    return GameSummary(
        recording_name=recording_name,
        result=None if has_won is None else ("win" if has_won else "loss"),
        champion_name=_your_champion(last_snapshot) if last_snapshot is not None else None,
        duration_seconds=(
            last_snapshot.game_data.game_time_seconds if last_snapshot is not None else 0.0
        ),
        win_chance=win_series,
        # A minute whose items could not be priced has no gold estimate, and is left out: its
        # lead of 0 would be drawn as an even game.
        gold_lead_estimated=[
            SummaryPoint(minute=minute, value=round(features.gold_lead))
            for minute, features in features_by_minute
            if minute in game.minute_gold_estimates
        ],
        gold_lead_true=[
            SummaryPoint(minute=minute, value=lead)
            for minute, lead in sorted(timeline_gold_leads(game).items())
        ],
        moments=moments,
        swings=win_swings(win_series, moments),
        deaths=(
            None
            if game.your_deaths is None
            else [
                SummaryDeath(
                    died_at_seconds=death.died_at_seconds,
                    back_at_seconds=death.back_at_seconds,
                    ally_count=death.ally_count,
                    enemy_count=death.enemy_count,
                    outnumbered_seconds=death.outnumbered_seconds,
                    has_come_back_to_it=death.has_come_back_to_it,
                )
                for death in game.your_deaths
            ]
        ),
        big_leads=None if game.big_leads is None else _summary_leads(game, game.big_leads),
        scores=[
            SummaryScore(
                estimator=score.estimator,
                measure=score.measure,
                sample_count=score.sample_count,
                value=score.value,
                text=score.describe(),
            )
            for score in scores
        ],
    )


def _summary_leads(game: RecordedGame, leads: Sequence[BigLead]) -> list[SummaryLead]:
    """Return your team's big leads, the one that won the game with the nexus it took.

    The live feed has no entry for a nexus, so that it fell is read from the game's details: won
    or lost, and not by a surrender.

    Args:
        game: The recorded game.
        leads: Its big leads.

    Returns:
        The leads, in their order.
    """
    has_won = ally_result(game)
    has_nexus_fallen = has_a_nexus_fallen(game)
    end_seconds = game_end_seconds_of(game.minute_snapshots[-1])
    return [
        _summary_lead(
            lead,
            end_seconds,
            is_game_won=lead.is_until_the_end and has_won is True,
            has_nexus_fallen=has_nexus_fallen,
            is_game_lost=has_won is False,
        )
        for lead in leads
    ]


def _summary_lead(
    lead: BigLead,
    end_seconds: float,
    *,
    is_game_won: bool,
    is_game_lost: bool,
    has_nexus_fallen: bool,
) -> SummaryLead:
    """Return one lead as the window tells it.

    Args:
        lead: The lead.
        end_seconds: When the game ended.
        is_game_won: Whether your team won the game with it.
        is_game_lost: Whether your team lost the game.
        has_nexus_fallen: Whether the game ended with a nexus.

    Returns:
        The lead.
    """
    has_taken_the_nexus = is_game_won and has_nexus_fallen
    last_fall_seconds = (
        end_seconds
        if has_taken_the_nexus
        else max((fallen.fell_at_seconds for fallen in lead.buildings), default=None)
    )
    nexus: list[NextBuilding] = ["nexus"]
    return SummaryLead(
        opened_at_seconds=lead.opened_at_seconds,
        ally_count=lead.ally_count,
        enemy_count=lead.enemy_count,
        buildings=[
            *(fallen.building for fallen in lead.buildings),
            *(nexus if has_taken_the_nexus else []),
        ],
        last_fell_at_seconds=last_fall_seconds,
        is_game_won=is_game_won,
        overstay=(
            None
            if lead.overstay is None
            else _summary_overstay(
                lead.overstay,
                has_lost_the_nexus=(
                    lead.overstay.is_until_the_end and is_game_lost and has_nexus_fallen
                ),
            )
        ),
    )


def _summary_overstay(overstay: Overstay, *, has_lost_the_nexus: bool) -> SummaryOverstay:
    """Return what staying too long cost, as the window tells it.

    Args:
        overstay: What it cost.
        has_lost_the_nexus: Whether your nexus fell before you were back.

    Returns:
        The same, with the nexus.
    """
    nexus: list[NextBuilding] = ["nexus"]
    return SummaryOverstay(
        began_at_seconds=overstay.began_at_seconds,
        ally_count=overstay.ally_count,
        enemy_count=overstay.enemy_count,
        dead_count=overstay.dead_count,
        last_death_at_seconds=overstay.last_death_at_seconds,
        buildings_lost=[*overstay.buildings_lost, *(nexus if has_lost_the_nexus else [])],
    )


def win_swings(
    win_series: Sequence[SummaryPoint],
    moments: Sequence[SummaryMoment],
    count: int = SHOWN_SWING_COUNT,
) -> list[WinSwing]:
    """Return the minutes that moved the win chance most, with the moments in each.

    Args:
        win_series: Your team's chance at the start of each minute, in order.
        moments: The game's moments.
        count: How many minutes to return.

    Returns:
        The swings, the largest first; a swing's minute runs from the minute before to its own.
    """
    changes = [
        (later.minute, later.value - earlier.value)
        for earlier, later in itertools.pairwise(win_series)
    ]
    largest = sorted(changes, key=lambda change: abs(change[1]), reverse=True)[:count]
    return [
        WinSwing(
            minute=minute,
            change=round(change, 4),
            moments=[
                moment.text
                for moment in moments
                if (minute - 1) * SECONDS_PER_MINUTE
                < moment.game_time_seconds
                <= minute * SECONDS_PER_MINUTE
            ],
        )
        for minute, change in largest
    ]


def feed_moments(snapshot: GameSnapshot) -> list[SummaryMoment]:
    """Return the moments of the feed, from your side, oldest first.

    Args:
        snapshot: The game's last answer, whose feed holds the whole game.

    Returns:
        The kills, monsters, turrets and inhibitors; the other entries are left out.
    """
    ally_team = snapshot.ally_team()
    moments = [
        moment
        for event in snapshot.event_list.events
        for moment in _event_moments(event, snapshot, ally_team)
    ]
    return sorted(moments, key=lambda moment: moment.game_time_seconds)


def _event_moments(event: GameEvent, snapshot: GameSnapshot, ally_team: str) -> list[SummaryMoment]:
    """Return the moment an entry of the feed is, alone; nothing for an entry left out.

    Args:
        event: The entry.
        snapshot: The game's state, for who is who.
        ally_team: Your team.

    Returns:
        The moment, or nothing.
    """
    if event.event_name == CHAMPION_KILL_EVENT:
        return _kill_moments(event, snapshot, ally_team)
    taking_team = _taking_team(event, snapshot)
    taken = _what_was_taken(event, ally_team)
    if taking_team is None or taken is None:
        return []
    kind, words = taken
    team_words = "your team" if taking_team == ally_team else "their team"
    return [
        SummaryMoment(
            game_time_seconds=event.event_time_seconds,
            kind=kind,
            side="ally" if taking_team == ally_team else "enemy",
            text=f"{team_words} took {words}",
        )
    ]


def _taking_team(event: GameEvent, snapshot: GameSnapshot) -> str | None:
    """Return the team a monster or a structure fell to.

    Args:
        event: An entry of the feed.
        snapshot: The game's state, for who is who.

    Returns:
        The killer's team; for a structure a minion killed, the team that does not own it; None
        when nobody took it, as a turret that Swiftplay fells by itself.
    """
    killer_team = snapshot.team_of(event.killer_name)
    if killer_team is not None:
        return killer_team
    structure = read_turret_name(event.turret_killed_name) or read_inhibitor_name(
        event.inhibitor_killed_name
    )
    is_minions_kill = (event.killer_name or "").startswith(MINION_NAME_PREFIX)
    return OTHER_TEAM[structure.team] if structure is not None and is_minions_kill else None


def _kill_moments(event: GameEvent, snapshot: GameSnapshot, ally_team: str) -> list[SummaryMoment]:
    """Return the moment of a champion's death, alone; nothing when the victim is not known.

    Args:
        event: The kill.
        snapshot: The game's state, for who is who.
        ally_team: Your team.

    Returns:
        "Zed killed Ahri", good for the killer's side; or "Ahri died", to a turret or a monster,
        good for the other side.
    """
    killer = snapshot.player_named(event.killer_name)
    victim = snapshot.player_named(event.victim_name)
    if victim is None:
        return []
    is_your_good = killer.team == ally_team if killer is not None else victim.team != ally_team
    return [
        SummaryMoment(
            game_time_seconds=event.event_time_seconds,
            kind="kill",
            side="ally" if is_your_good else "enemy",
            text=(
                f"{killer.champion_name} killed {victim.champion_name}"
                if killer is not None
                else f"{victim.champion_name} died"
            ),
        )
    ]


def _what_was_taken(event: GameEvent, ally_team: str) -> tuple[MomentKind, str] | None:
    """Return a monster or a structure the feed says was taken, in words from your side.

    Args:
        event: An entry of the feed.
        ally_team: Your team.

    Returns:
        Its kind, and such as "the Fire dragon" or "their top outer turret"; None for another
        entry.
    """
    if event.event_name == DRAGON_KILL_EVENT:
        if event.dragon_type == ELDER_DRAGON_TYPE:
            return "elder", "the Elder Dragon"
        return "dragon", f"the {event.dragon_type} dragon"
    if event.event_name in MONSTER_BY_EVENT:
        return MONSTER_BY_EVENT[event.event_name]
    return _structure_words(event, ally_team)


def _structure_words(
    event: GameEvent, ally_team: str
) -> tuple[Literal["turret", "inhibitor"], str] | None:
    """Return a turret or an inhibitor the feed says fell, in words from your side.

    Args:
        event: An entry of the feed.
        ally_team: Your team.

    Returns:
        Its kind, and such as "their top outer turret"; None for another entry.
    """
    if event.event_name == TURRET_KILLED_EVENT:
        turret = read_turret_name(event.turret_killed_name)
        if turret is None:
            return None
        whose = "your" if turret.team == ally_team else "their"
        if turret.tier == "nexus":
            return "turret", f"{whose} nexus turret"
        return "turret", f"{whose} {turret.lane} {turret.tier} turret"
    if event.event_name == INHIBITOR_KILLED_EVENT:
        inhibitor = read_inhibitor_name(event.inhibitor_killed_name)
        if inhibitor is None:
            return None
        whose = "your" if inhibitor.team == ally_team else "their"
        return "inhibitor", f"{whose} {inhibitor.lane} inhibitor"
    return None


def _your_champion(snapshot: GameSnapshot) -> str | None:
    """Return the champion of the player on this machine.

    Args:
        snapshot: The game's state.

    Returns:
        The champion's name; None when spectating.
    """
    return next(
        (player.champion_name for player in snapshot.players if snapshot.is_active_player(player)),
        None,
    )


if __name__ == "__main__":
    # `python -m leagueasymode.game_summary` prints the page's contract, kept in
    # overlay/web/game_summary.schema.json beside the TypeScript that mirrors it.
    sys.stdout.write(json.dumps(GameSummary.model_json_schema(), indent=2) + "\n")
