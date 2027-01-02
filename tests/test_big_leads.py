"""Your team's big leads over a game's answers: what each took, and when you stayed too long.

You are Ahri, with Garen, Lee Sin, Jinx and Thresh; against you Darius, Vi, Zed, Caitlyn and Lux.
"""

from collections.abc import Mapping, Sequence

import pytest
from pydantic import JsonValue

from game_payloads import (
    DEFAULT_PLAYERS,
    game_end_event,
    game_start_event,
    inhibitor_killed_event,
    turret_killed_event,
)
from games_with_deaths import FIVE_FALL, THREE_DOWN, Downtimes, answers_until
from leagueasymode.game_state import GameSnapshot
from leagueasymode.inference.big_leads import BigLead, FallenBuilding, Overstay, big_leads
from leagueasymode.inference.deaths import DeathFollower

type FeedEntry = dict[str, JsonValue]


def their_turret(event_time: float, place: int) -> FeedEntry:
    """A turret of theirs by its place: 3 the outer one, 2 the inhibitor's, 4 and 5 the nexus'."""
    return turret_killed_event(900, event_time, f"Turret_TChaos_L1_P{place}_35{place}_0", "Jinx")


def our_turret(event_time: float, place: int) -> FeedEntry:
    return turret_killed_event(901, event_time, f"Turret_TOrder_L1_P{place}_41{place}_0", "Zed")


def their_inhibitor(event_time: float) -> FeedEntry:
    return inhibitor_killed_event(902, event_time, "Inhib_TChaos_L1_P1_2432143522_0", "Jinx")


def feed_of(answer: dict[str, JsonValue]) -> list[FeedEntry]:
    events = answer["events"]
    assert isinstance(events, dict)
    entries = events["Events"]
    assert isinstance(entries, list)
    return [entry for entry in entries if isinstance(entry, dict)]


def followed(answers: Sequence[JsonValue]) -> list[BigLead] | None:
    follower = DeathFollower()
    for answer in answers:
        follower.update(GameSnapshot.model_validate(answer))
    return big_leads(follower)


def leads_in(
    downtimes_by_champion: Mapping[str, Downtimes],
    *events: FeedEntry,
    end_seconds: float = 100.0,
) -> list[BigLead]:
    leads = followed(answers_until(end_seconds, downtimes_by_champion, other_events=events))
    assert leads is not None
    return leads


def test_a_lead_says_who_was_alive_and_what_fell_in_it() -> None:
    assert leads_in(THREE_DOWN, their_turret(30.0, 3), their_turret(41.0, 2)) == [
        BigLead(
            opened_at_seconds=22.0,
            ally_count=5,
            enemy_count=2,
            buildings=(
                FallenBuilding(building="outer_turret", fell_at_seconds=30.0),
                FallenBuilding(building="inhibitor_turret", fell_at_seconds=41.0),
            ),
            overstay=None,
            is_until_the_end=False,
        )
    ]


@pytest.mark.parametrize(
    "downtimes",
    [
        pytest.param({"Darius": [(20.0, 50.0)], "Vi": [(21.0, 51.0)]}, id="two ahead"),
        pytest.param(
            {**THREE_DOWN, "Darius": [(20.0, 31.9)]}, id="one of them back in under ten seconds"
        ),
        pytest.param({**THREE_DOWN, "Garen": [(5.0, 90.0)]}, id="two ahead with one of yours down"),
    ],
)
def test_it_takes_three_ahead_for_ten_seconds(downtimes: dict[str, Downtimes]) -> None:
    assert leads_in(downtimes) == []


def test_the_feeds_start_comes_a_moment_into_the_game() -> None:
    # As real feeds have it: what stands is not known from the events of second zero.
    answers = answers_until(100.0, THREE_DOWN)
    for answer in answers:
        assert isinstance(answer, dict)
        answer["events"] = {
            "Events": [
                {**event, "EventTime": 0.09} if event["EventName"] == "GameStart" else event
                for event in feed_of(answer)
            ]
        }
    leads = followed(answers)
    assert leads is not None
    assert [lead.opened_at_seconds for lead in leads] == [22.0]


def test_a_lead_goes_on_through_more_of_their_deaths() -> None:
    # Caitlyn falls before they are even again: one lead, and not two.
    more = {**THREE_DOWN, "Caitlyn": [(40.0, 70.0)], "Lux": [(41.0, 71.0)]}
    (lead,) = leads_in(more, their_inhibitor(60.0))
    assert lead.opened_at_seconds == 22.0
    assert [fallen.building for fallen in lead.buildings] == ["inhibitor"]


@pytest.mark.parametrize(
    ("third_back_at", "events", "opened_at"),
    [
        pytest.param(44.0, (), [24.0], id="twenty seconds for the outer turret"),
        pytest.param(43.9, (), [], id="not as much"),
        pytest.param(
            39.0,
            (
                their_turret(1.0, 3),
                their_turret(2.0, 2),
                their_inhibitor(3.0),
            ),
            [24.0],
            id="fifteen for a nexus turret",
        ),
    ],
)
def test_time_for_a_building_opens_a_lead_too(
    third_back_at: float, events: tuple[FeedEntry, ...], opened_at: list[float]
) -> None:
    # The next of them is back within ten seconds all along, so that the box names nothing else.
    ace: dict[str, Downtimes] = {
        "Darius": [(20.0, 31.5)],
        "Vi": [(21.0, 34.5)],
        "Zed": [(22.0, third_back_at)],
        "Caitlyn": [(23.0, third_back_at + 0.1)],
        "Lux": [(24.0, third_back_at + 0.2)],
    }
    assert [lead.opened_at_seconds for lead in leads_in(ace, *events)] == opened_at
    # The box says "Time's up" after none of these, and so none has you staying too long.
    overstayed = {
        "Ahri": [(third_back_at - 4.0, 80.0)],
        "Garen": [(third_back_at - 3.0, 80.0)],
    }
    assert all(lead.overstay is None for lead in leads_in({**ace, **overstayed}, *events))


def test_with_some_of_them_up_there_is_time_for_the_inhibitor_alone() -> None:
    back_soon: dict[str, Downtimes] = {
        "Darius": [(20.0, 29.0)],
        "Vi": [(21.0, 30.0)],
        "Zed": [(22.0, 31.0)],
    }
    assert leads_in(back_soon) == []
    # From the fall of the turret before it on.
    (lead,) = leads_in(
        back_soon, their_turret(10.0, 3), their_turret(24.0, 2), their_inhibitor(29.5)
    )
    assert (lead.opened_at_seconds, lead.ally_count, lead.enemy_count) == (24.0, 5, 2)
    assert [fallen.building for fallen in lead.buildings] == ["inhibitor"]


@pytest.mark.parametrize(("inhibitor_fell_at", "opened_at"), [(17.0, 252.0), (16.9, 258.0)])
def test_there_is_time_for_a_nexus_turret_only_while_the_inhibitor_is_down(
    inhibitor_fell_at: float, opened_at: float
) -> None:
    # It is back 4:10 after its fall: 15 seconds after the last of them fell, or a little less.
    # From 258 on the lead is a big one by itself: 17 seconds until the next of them is back.
    (lead,) = leads_in(
        {
            "Darius": [(248.0, 257.0)],
            "Vi": [(249.0, 258.0)],
            "Zed": [(250.0, 275.0)],
            "Caitlyn": [(251.0, 276.0)],
            "Lux": [(252.0, 277.0)],
        },
        their_turret(10.0, 3),
        their_turret(11.0, 2),
        their_inhibitor(inhibitor_fell_at),
        end_seconds=300.0,
    )
    assert lead.opened_at_seconds == opened_at


def test_what_falls_within_fifteen_seconds_of_times_up_still_came_of_the_lead() -> None:
    # Time was up at 0:47.
    (lead,) = leads_in(THREE_DOWN, their_turret(61.9, 3), their_turret(62.1, 2))
    assert [fallen.building for fallen in lead.buildings] == ["outer_turret"]


def test_a_building_belongs_to_the_last_lead_that_opened_before_it() -> None:
    again = {champion: [*downtimes, (55.0, 85.0)] for champion, downtimes in THREE_DOWN.items()}
    first, second = leads_in(again, their_turret(40.0, 3), their_turret(58.0, 2))
    assert [fallen.building for fallen in first.buildings] == ["outer_turret"]
    assert [fallen.building for fallen in second.buildings] == ["inhibitor_turret"]


def test_staying_until_they_are_back_is_told_with_what_it_cost() -> None:
    (lead,) = leads_in(
        {**THREE_DOWN, **FIVE_FALL},
        their_turret(30.0, 3),
        our_turret(65.0, 3),
        # After you were back: no cost of it.
        our_turret(80.0, 2),
    )
    assert lead.overstay == Overstay(
        began_at_seconds=47.0,
        ally_count=5,
        enemy_count=2,
        dead_count=5,
        last_death_at_seconds=54.0,
        buildings_lost=("outer_turret",),
        is_until_the_end=False,
    )


@pytest.mark.parametrize(
    ("changed", "events"),
    [
        pytest.param({"Ahri": []}, (), id="you lived"),
        pytest.param({"Ahri": [(67.5, 90.0)]}, (), id="you died later than twenty seconds on"),
        pytest.param({"Ahri": [(46.0, 70.0)]}, (), id="you were dead already"),
        pytest.param(
            {
                "LeeSin": [],
                "Jinx": [],
                "Thresh": [],
                "Caitlyn": [(50.0, 80.0)],
                "Lux": [(51.0, 81.0)],
            },
            (),
            id="as many of them died",
        ),
        pytest.param({}, (their_turret(55.0, 3),), id="a building fell for it"),
        pytest.param(
            {},
            (
                their_turret(10.0, 3),
                their_turret(11.0, 2),
                their_inhibitor(12.0),
                their_turret(13.0, 4),
            ),
            id="their last nexus turret was next, where the box is quiet",
        ),
    ],
)
def test_it_is_no_overstay(changed: dict[str, Downtimes], events: tuple[FeedEntry, ...]) -> None:
    (lead,) = leads_in({**THREE_DOWN, **FIVE_FALL, **changed}, *events)
    assert lead.overstay is None


def test_a_lead_lost_to_your_own_deaths_is_no_overstay_for_nobody_came_back() -> None:
    # Three of yours fall with theirs still down for twenty seconds, then you.
    (lead,) = leads_in(
        {
            **THREE_DOWN,
            "Garen": [(28.0, 70.0)],
            "LeeSin": [(29.0, 71.0)],
            "Jinx": [(30.0, 72.0)],
            "Ahri": [(33.0, 75.0)],
        }
    )
    assert lead.overstay is None


def test_a_lead_you_were_dead_for_is_your_teams_and_no_overstay_of_yours() -> None:
    # You are back at 0:45, with too little left of it for the box to have said anything.
    (lead,) = leads_in(
        {
            **THREE_DOWN,
            "Caitlyn": [(21.5, 51.5)],
            "Ahri": [(15.0, 45.0), (52.5, 72.5)],
            "Garen": [(51.0, 71.0)],
        },
        their_turret(35.0, 3),
    )
    assert (lead.ally_count, lead.enemy_count) == (4, 1)
    assert [fallen.building for fallen in lead.buildings] == ["outer_turret"]
    assert lead.overstay is None


def test_the_lead_you_died_in_goes_on_until_you_are_back() -> None:
    # Two more of them fall while you are down, so that your team stays ahead all along.
    down = {
        **THREE_DOWN,
        "Ahri": [(30.0, 58.0)],
        "Caitlyn": [(48.0, 78.0)],
        "Lux": [(49.0, 79.0)],
    }
    (lead,) = leads_in(down, their_turret(70.0, 3))
    assert lead.opened_at_seconds == 22.0
    assert [fallen.building for fallen in lead.buildings] == ["outer_turret"]
    # Back with four seconds left of it, you read at once that the time is up.
    (stayed,) = leads_in({**THREE_DOWN, "Ahri": [(30.0, 48.0), (55.0, 75.0)]})
    assert stayed.overstay is not None
    assert (stayed.overstay.began_at_seconds, stayed.overstay.dead_count) == (48.0, 1)


@pytest.mark.parametrize(("fell_at", "building_count"), [(65.9, 1), (66.1, 0)])
def test_the_lead_you_died_in_is_over_once_your_team_is_not_ahead(
    fell_at: float, building_count: int
) -> None:
    # Four against four from 0:51.
    (lead,) = leads_in({**THREE_DOWN, "Ahri": [(30.0, 80.0)]}, their_turret(fell_at, 3))
    assert len(lead.buildings) == building_count


def test_against_a_smaller_team_a_lead_is_over_once_they_are_all_back() -> None:
    four_of_them = tuple(seed for seed in DEFAULT_PLAYERS if seed.champion_name != "Lux")
    leads = followed(
        answers_until(
            300.0,
            {
                "Darius": [(20.0, 50.0)],
                "Vi": [(21.0, 51.0), (200.0, 230.0)],
                "Zed": [(201.0, 231.0)],
            },
            players=four_of_them,
            other_events=(their_turret(120.0, 3), their_turret(210.0, 2)),
        )
    )
    assert leads is not None
    assert [
        (lead.opened_at_seconds, len(lead.buildings), lead.is_until_the_end) for lead in leads
    ] == [(21.0, 0, False), (201.0, 1, False)]


def test_a_lead_the_game_ends_in_says_so() -> None:
    (lead,) = leads_in(THREE_DOWN, end_seconds=40.0)
    assert lead.is_until_the_end
    # And one whose time was just up: nothing after it can be told apart from it.
    (short_past,) = leads_in(THREE_DOWN, end_seconds=60.0)
    assert short_past.is_until_the_end
    (long_past,) = leads_in(THREE_DOWN, end_seconds=63.0)
    assert not long_past.is_until_the_end


@pytest.mark.parametrize(("ended_at", "is_until_the_end"), [(61.5, True), (62.5, False)])
def test_the_game_is_over_when_the_feed_says_so_and_not_on_the_victory_screen(
    ended_at: float, is_until_the_end: bool
) -> None:
    # Time was up at 0:47. The game goes on answering for some seconds after its end.
    (lead,) = leads_in(THREE_DOWN, game_end_event(ended_at), end_seconds=ended_at + 7.5)
    assert lead.is_until_the_end is is_until_the_end


@pytest.mark.parametrize(("ended_at", "is_until_the_end"), [(72.0, True), (73.0, False)])
def test_what_you_lost_while_down_ends_with_the_game_too(
    ended_at: float, is_until_the_end: bool
) -> None:
    # You would be back at 1:12.5, which passes on the victory screen.
    (lead,) = leads_in(
        {**THREE_DOWN, **FIVE_FALL}, game_end_event(ended_at), end_seconds=ended_at + 7.5
    )
    assert lead.overstay is not None
    assert lead.overstay.is_until_the_end is is_until_the_end


def test_an_overstay_the_game_ends_in_says_so() -> None:
    (lead,) = leads_in({**THREE_DOWN, **FIVE_FALL}, end_seconds=70.0)
    assert lead.overstay is not None
    assert lead.overstay.is_until_the_end


def test_a_teammate_who_dies_twice_in_it_is_counted_once() -> None:
    twice = {**THREE_DOWN, **FIVE_FALL, "Garen": [(48.0, 56.0), (60.0, 80.0)]}
    (lead,) = leads_in(twice)
    assert lead.overstay is not None
    assert lead.overstay.dead_count == 5


@pytest.mark.parametrize(
    "answers",
    [
        pytest.param([], id="no answer"),
        pytest.param(answers_until(100.0, THREE_DOWN, map_number=11), id="on the Rift"),
        pytest.param(
            # The feed a reconnect starts over has a start of its own.
            answers_until(
                250.0,
                {"Darius": [(200.0, 230.0)], "Vi": [(201.0, 231.0)], "Zed": [(202.0, 232.0)]},
                start_seconds=190.0,
                other_events=({**game_start_event(), "EventTime": 190.0},),
            ),
            id="what fell may be missing from the feed",
        ),
        pytest.param(
            # Nobody is seen dead before, and the scoreboard counts a death all the same.
            answers_until(100.0, {**THREE_DOWN, "Lux": [(1.0, 5.0)]}, start_seconds=10.0),
            id="the app was started late",
        ),
    ],
)
def test_the_leads_are_not_told(answers: list[JsonValue]) -> None:
    assert followed(answers) is None
