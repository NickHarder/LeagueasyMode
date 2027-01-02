"""ARAM's snowball ("Mark"): marked while its name is blank, and back sooner after a dash.

While its owner can dash to what it hit, for 3 seconds, the scoreboard gives the spell no name. A
dash takes a quarter off what is left of the cooldown: in the owner's 38 games of ARAM: Mayhem a
snowball dashed with was back after about 36 seconds, and one that was not after about 47.
"""

import dataclasses
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import DEFAULT_PLAYERS, PlayerSeed, all_game_data
from leagueasymode.engine import OverlayEngine
from test_engine_gaps import ScriptedGame, engine_on

# In ARAM the strip keeps the scoreboard's order: Zed is the third enemy listed.
ZED_SLOT: Final = 3
# Lux is the fifth.
SECOND_ZED_SLOT: Final = 5
# The patch's 80 seconds, by the 70 summoner spell haste of ARAM's map.
SNOWBALL_COOLDOWN_SECONDS: Final = 80.0 * 100 / 170
HIT_AT_SECONDS: Final = 600.0


def aram_answer(
    game_time_seconds: float,
    *,
    zed_snowball: str = "Mark",
    ally_snowball: str = "Mark",
    second_zed_snowball: str | None = None,
) -> JsonValue:
    """An answer in which an enemy and an ally on one champion have a snowball, named or blank; a
    second enemy too, in the place of Lux, when their snowball is given."""

    def in_aram(seed: PlayerSeed) -> PlayerSeed:
        if seed.champion_name == "Zed":
            return dataclasses.replace(seed, summoner_spells=("Flash", zed_snowball))
        if seed.champion_name == "Garen":
            return dataclasses.replace(
                seed, champion_name="Zed", summoner_spells=("Flash", ally_snowball)
            )
        if seed.champion_name == "Lux" and second_zed_snowball is not None:
            return dataclasses.replace(
                seed, champion_name="Zed", summoner_spells=("Flash", second_zed_snowball)
            )
        return seed

    return all_game_data(
        game_time_seconds,
        players=tuple(in_aram(seed) for seed in DEFAULT_PLAYERS),
        map_number=12,
        game_mode="KIWI",
    )


def hit_and(open_seconds: float) -> list[JsonValue | None]:
    """The answers of a hit at 600.0 whose dash was open for so long, twice a second."""
    blank_count = int(open_seconds * 2)
    return [
        aram_answer(HIT_AT_SECONDS - 0.5),
        *(
            aram_answer(HIT_AT_SECONDS + place * 0.5, zed_snowball="")
            for place in range(blank_count)
        ),
        aram_answer(HIT_AT_SECONDS + open_seconds),
        aram_answer(HIT_AT_SECONDS + open_seconds + 0.5),
    ]


async def take_answers(engine: OverlayEngine, count: int) -> None:
    for _ in range(count):
        await engine._take_one_answer()


def ready_at(engine: OverlayEngine) -> list[float]:
    return [timer.ready_at_game_time_seconds for timer in engine.current_state.cooldowns]


async def test_a_snowball_can_be_marked_while_its_name_is_blank() -> None:
    engine = await engine_on(ScriptedGame(hit_and(open_seconds=3.0)))
    await take_answers(engine, 1)
    zed_card = next(
        card
        for card in engine.current_state.players
        if card.champion_name == "Zed" and card.marked_spells
    )
    assert [spell.name for spell in zed_card.marked_spells] == ["Flash", "Mark"]
    timer = engine.mark_cooldown(ZED_SLOT, "summoner")
    assert timer is not None
    assert (timer.champion_name, timer.spell_name, timer.label) == ("Zed", "Mark", "MAR")
    assert timer.ready_at_game_time_seconds == pytest.approx(
        HIT_AT_SECONDS + SNOWBALL_COOLDOWN_SECONDS
    )


async def test_a_dash_takes_a_quarter_off_what_is_left_of_a_marked_snowball() -> None:
    engine = await engine_on(ScriptedGame(hit_and(open_seconds=1.0)))
    await take_answers(engine, 1)
    marked = engine.mark_cooldown(ZED_SLOT, "summoner")
    flash = engine.mark_cooldown(ZED_SLOT, "flash")
    assert marked is not None
    assert flash is not None
    await take_answers(engine, 1)
    assert ready_at(engine)[0] == marked.ready_at_game_time_seconds
    await take_answers(engine, 1)
    # Named again at 601.0: the dash was taken, with 46.1 seconds left. Flash keeps its own.
    after_the_dash = [
        pytest.approx(601.0 + 0.75 * (SNOWBALL_COOLDOWN_SECONDS - 1.0)),
        flash.ready_at_game_time_seconds,
    ]
    assert ready_at(engine) == after_the_dash
    assert engine.current_state.cooldowns[0].cooldown_id == marked.cooldown_id
    # Once, not at every answer after it.
    await take_answers(engine, 1)
    assert ready_at(engine) == after_the_dash


async def test_a_snowball_not_dashed_with_keeps_its_whole_cooldown() -> None:
    # Named again when the 3 seconds are over, which two answers a second can show as 2.5.
    for open_seconds in (2.5, 3.0, 3.5):
        engine = await engine_on(ScriptedGame(hit_and(open_seconds)))
        await take_answers(engine, 1)
        marked = engine.mark_cooldown(ZED_SLOT, "summoner")
        assert marked is not None
        await take_answers(engine, int(open_seconds * 2) + 1)
        assert ready_at(engine) == [marked.ready_at_game_time_seconds], open_seconds


async def test_a_snowball_marked_after_its_dash_is_back_as_soon() -> None:
    engine = await engine_on(
        ScriptedGame([*hit_and(open_seconds=1.0), aram_answer(630.0), aram_answer(640.0)])
    )
    await take_answers(engine, 4)
    for marked_at_seconds, cooldown_seconds in (
        (601.5, 0.75 * SNOWBALL_COOLDOWN_SECONDS),
        (630.0, 0.75 * SNOWBALL_COOLDOWN_SECONDS),
        # It came back at 636 at the latest: this is another one, not dashed with, or that missed.
        (640.0, SNOWBALL_COOLDOWN_SECONDS),
    ):
        assert engine.current_state.game_time_seconds == marked_at_seconds
        timer = engine.mark_cooldown(ZED_SLOT, "summoner")
        assert timer is not None
        assert timer.ready_at_game_time_seconds == pytest.approx(
            marked_at_seconds + cooldown_seconds
        )
        await take_answers(engine, 1)


async def test_a_snowball_marked_as_it_hits_anew_is_not_the_last_ones_dash() -> None:
    # Hit again 33 seconds after a dash, as 6 of 735 recorded hits were, and marked at once: the
    # blank name says that a new one is open, whose own dash is still to come, or not.
    def hit_again(open_seconds: float) -> list[JsonValue | None]:
        return [
            *hit_and(open_seconds=1.0),
            aram_answer(633.5),
            *(
                aram_answer(634.0 + place * 0.5, zed_snowball="")
                for place in range(int(open_seconds * 2))
            ),
            aram_answer(634.0 + open_seconds),
        ]

    not_dashed_with = await engine_on(ScriptedGame(hit_again(open_seconds=3.0)))
    await take_answers(not_dashed_with, 6)
    assert not_dashed_with.current_state.game_time_seconds == 634.0
    marked = not_dashed_with.mark_cooldown(ZED_SLOT, "summoner")
    assert marked is not None
    await take_answers(not_dashed_with, 6)
    assert ready_at(not_dashed_with) == [pytest.approx(634.0 + SNOWBALL_COOLDOWN_SECONDS)]

    dashed_with = await engine_on(ScriptedGame(hit_again(open_seconds=1.0)))
    await take_answers(dashed_with, 6)
    dashed_with.mark_cooldown(ZED_SLOT, "summoner")
    await take_answers(dashed_with, 2)
    assert ready_at(dashed_with) == [
        pytest.approx(635.0 + 0.75 * (SNOWBALL_COOLDOWN_SECONDS - 1.0))
    ]


async def test_a_new_game_starts_without_the_last_ones_snowballs() -> None:
    # The last game ends as Zed's snowball hits, and the next one names it 2.5 seconds later on the
    # clock, as after a dash. The dash of the game before is forgotten too.
    engine = await engine_on(
        ScriptedGame(
            [
                aram_answer(1.0),
                aram_answer(1.5, zed_snowball=""),
                aram_answer(2.0),
                aram_answer(620.0),
                aram_answer(620.5, zed_snowball=""),
                aram_answer(3.0),
            ]
        )
    )
    await take_answers(engine, 5)
    assert engine.current_state.game_time_seconds == 3.0
    timer = engine.mark_cooldown(ZED_SLOT, "summoner")
    assert timer is not None
    assert timer.ready_at_game_time_seconds == pytest.approx(3.0 + SNOWBALL_COOLDOWN_SECONDS)


async def test_an_allys_dash_shortens_no_mark_of_an_enemy() -> None:
    engine = await engine_on(
        ScriptedGame(
            [
                aram_answer(599.5),
                aram_answer(600.0, ally_snowball=""),
                aram_answer(600.5),
            ]
        )
    )
    marked = engine.mark_cooldown(ZED_SLOT, "summoner")
    assert marked is not None
    await take_answers(engine, 2)
    assert ready_at(engine) == [marked.ready_at_game_time_seconds]


@pytest.mark.parametrize("dashing_place", [0, 1])
async def test_of_two_enemies_on_one_champion_only_the_one_who_dashed_is_back_sooner(
    dashing_place: int,
) -> None:
    both_named = {"zed_snowball": "Mark", "second_zed_snowball": "Mark"}
    one_blank = {**both_named, list(both_named)[dashing_place]: ""}
    engine = await engine_on(
        ScriptedGame(
            [
                aram_answer(599.5, **both_named),
                aram_answer(600.0, **one_blank),
                aram_answer(600.5, **both_named),
            ]
        )
    )
    marks = [engine.mark_cooldown(slot, "summoner") for slot in (ZED_SLOT, SECOND_ZED_SLOT)]
    timers = [mark for mark in marks if mark is not None]
    assert len({timer.cooldown_id for timer in timers}) == 2
    await take_answers(engine, 2)
    whole = 599.5 + SNOWBALL_COOLDOWN_SECONDS
    cut = 600.5 + 0.75 * (SNOWBALL_COOLDOWN_SECONDS - 1.0)
    assert ready_at(engine) == [
        pytest.approx(cut if place == dashing_place else whole) for place in (0, 1)
    ]


async def test_a_spell_that_took_the_snowballs_place_is_not_named_after_it() -> None:
    # Some of Mayhem's augments give a player another spell in its place.
    engine = await engine_on(
        ScriptedGame(
            [
                aram_answer(599.5),
                aram_answer(600.0, zed_snowball="Augment_Totentanz"),
                aram_answer(600.5, zed_snowball=""),
            ]
        )
    )
    await take_answers(engine, 2)
    assert engine.mark_cooldown(ZED_SLOT, "summoner") is None
