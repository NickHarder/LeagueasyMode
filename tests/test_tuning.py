"""The hand-set thresholds in one file, `tuning.json`, that the owner edits."""

import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import CHAMPION_IDS, all_game_data, puuid_of
from leagueasymode.cli import main
from leagueasymode.engine import compute_overlay_state
from leagueasymode.engine_status import StatusBoard
from leagueasymode.inference.callouts import CalloutRules
from leagueasymode.inference.experience import ExperienceRules, SwiftplayExperienceRules
from leagueasymode.inference.gold import GoldRules, SwiftplayGoldRules
from leagueasymode.inference.intel import IntelRules
from leagueasymode.inference.objectives import DragonRules
from leagueasymode.player_intel import GamePlayerRecord, PlayerRecord, recent_games_of
from leagueasymode.scoring import read_recorded_game
from leagueasymode.tuning import (
    EARLIER_DEFAULTS,
    Tuning,
    changed_values,
    load_tuning,
    note_tuning,
    read_tuning_file,
    write_tuning,
)
from recorded_games import players_at, write_scored_recording
from test_engine_gaps import ScriptedGame, engine_on
from test_player_intel import ZED, zed_history

# Every value as `leagueasymode tuning --write` wrote it at `eeb66cb`, the last published version
# whose gold and experience were estimated in another way: a file an owner may still have. When a
# default changes, or a name goes, the tests that read it ask for the value it had there.
WHOLE_FILE_OF_AN_EARLIER_VERSION: Final = (
    Path(__file__).parent / "fixtures" / "tuning-of-an-earlier-version.json"
)


def test_without_a_file_the_tuning_is_the_hand_set_values(tmp_path: Path) -> None:
    assert load_tuning(tmp_path / "tuning.json") == (Tuning(), None)


def test_a_file_changes_only_what_it_names(tmp_path: Path) -> None:
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text(
        '{"callouts": {"habit_min_share": 0.8}, "intel": {"one_trick_min_games": 10}}'
    )
    tuning, problem = load_tuning(tuning_path)
    assert problem is None
    assert tuning.callouts.habit_min_share == 0.8
    assert tuning.intel.one_trick_min_games == 10
    assert tuning.callouts.shown_seconds == CalloutRules().shown_seconds
    assert changed_values(tuning) == ["callouts.habit_min_share", "intel.one_trick_min_games"]


@pytest.mark.parametrize(
    ("file_text", "problem"),
    [
        ('{"callouts": {"habit_min_shar": 0.8}}', "callouts.habit_min_shar: extra_forbidden"),
        ('{"callouts": {"habit_min_share": "high"}}', "callouts.habit_min_share: float_parsing"),
        ("not json", "the file: json_invalid"),
    ],
)
def test_a_misspelled_or_wrong_value_leaves_every_default_and_says_where(
    tmp_path: Path, file_text: str, problem: str
) -> None:
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text(file_text)
    assert load_tuning(tuning_path) == (Tuning(), problem)


def test_the_written_file_holds_every_value_and_reads_back_the_same(tmp_path: Path) -> None:
    tuning_path = tmp_path / "tuning.json"
    write_tuning(tuning_path, Tuning())
    assert set(json.loads(tuning_path.read_text())) == {
        "callouts",
        "intel",
        "lookups",
        "jungle_path",
        "positions",
        "experience",
        "swiftplay_experience",
        "dragon",
        "backs",
        "gold",
        "swiftplay_gold",
        "contests",
        "build_path",
        "you",
        "roast",
        "polling",
    }
    assert load_tuning(tuning_path) == (Tuning(), None)


def test_a_whole_file_of_an_earlier_version_changes_nothing_by_itself() -> None:
    # Its names that are gone, and the defaults it holds that were repaired since, are nobody's
    # edits: they neither cost the file its edits nor bring the old numbers back.
    tuning_file = read_tuning_file(WHOLE_FILE_OF_AN_EARLIER_VERSION)
    assert tuning_file.problem is None
    assert tuning_file.tuning == Tuning()
    assert "gold.unseen_gold_per_second" in tuning_file.passed_over
    assert "gold.leftover_mean_gold" in tuning_file.passed_over
    assert "callouts.shown_seconds" not in tuning_file.passed_over


def test_a_file_written_before_the_suggestions_went_keeps_its_edits(tmp_path: Path) -> None:
    # The version before 2027-01-02 wrote these names too. The file has nothing older, so each
    # other value in it is the owner's, a default that was once another included.
    file_content = Tuning().model_dump(mode="json")
    file_content["suggestions"] = {
        "shown_seconds": 6.0,
        "objective_window_seconds": 30.0,
        "shortest_usable_seconds": 20.0,
        "jungler_objective_seconds": 60.0,
        "fresh_buff_seconds": 120.0,
    }
    file_content["callouts"] |= {
        "jungle_four_minutes_from_seconds": 165.0,
        "jungle_four_minutes_until_seconds": 210.0,
        "shown_seconds": 12.0,
    }
    file_content["you"] |= {
        "gold_per_armor": 20.0,
        "gold_per_magic_resist": 18.0,
        "gold_per_health": 400.0 / 150.0,
    }
    earlier_default_place = "positions.moving_share"
    part_name, value_name = earlier_default_place.split(".")
    file_content[part_name][value_name] = EARLIER_DEFAULTS[earlier_default_place]
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text(json.dumps(file_content))
    tuning, problem = load_tuning(tuning_path)
    assert problem is None
    assert changed_values(tuning) == ["callouts.shown_seconds", earlier_default_place]


def test_a_retired_part_left_empty_costs_the_file_none_of_its_edits(tmp_path: Path) -> None:
    # As an owner leaves it who deletes their edits in it and not its braces. Any other unknown
    # part is a misspelling, empty or not.
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text('{"suggestions": {}, "callouts": {"shown_seconds": 12}}')
    tuning, problem = load_tuning(tuning_path)
    assert problem is None
    assert changed_values(tuning) == ["callouts.shown_seconds"]
    tuning_path.write_text('{"sugestions": {}, "callouts": {"shown_seconds": 12}}')
    assert load_tuning(tuning_path) == (Tuning(), "sugestions: extra_forbidden")


def test_what_was_edited_in_a_file_of_an_earlier_version_still_counts(tmp_path: Path) -> None:
    file_content = json.loads(WHOLE_FILE_OF_AN_EARLIER_VERSION.read_text())
    file_content["callouts"]["shown_seconds"] = 12.0
    file_content["gold"]["leftover_mean_gold"] = 250.0
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text(json.dumps(file_content))
    tuning, problem = load_tuning(tuning_path)
    assert problem is None
    assert tuning.callouts.shown_seconds == 12.0
    assert tuning.gold.leftover_mean_gold == 250.0
    assert changed_values(tuning) == ["callouts.shown_seconds", "gold.leftover_mean_gold"]


def test_a_value_set_back_to_an_earlier_default_counts(tmp_path: Path) -> None:
    # Only a file with names that are gone was written by an earlier version.
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text('{"gold": {"leftover_mean_gold": 300.0}}')
    tuning_file = read_tuning_file(tuning_path)
    assert tuning_file.tuning.gold.leftover_mean_gold == 300.0
    assert tuning_file.passed_over == ()


def test_a_misspelled_name_beside_a_name_that_is_gone_is_still_a_problem(tmp_path: Path) -> None:
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text(
        '{"gold": {"unseen_gold_per_second": 0.5}, "callouts": {"habit_min_shar": 0.8}}'
    )
    assert load_tuning(tuning_path) == (Tuning(), "callouts.habit_min_shar: extra_forbidden")


def test_the_engine_shows_what_the_tuning_says() -> None:
    records = {
        ("CHAOS", "zed"): GamePlayerRecord(
            champion_id=CHAMPION_IDS["Zed"],
            record=PlayerRecord(
                ranked=None, recent_games=tuple(recent_games_of(zed_history(), puuid_of(ZED)))
            ),
        )
    }

    def is_zed_main(tuning: Tuning) -> bool:
        state = compute_overlay_state(all_game_data(600.0), player_records=records, tuning=tuning)
        zed = next(card for card in state.players if card.champion_name == "Zed")
        assert zed.intel is not None
        return zed.intel.is_main_champion

    # Three games on Zed make a main by default, not when a main needs four.
    assert is_zed_main(Tuning())
    assert not is_zed_main(Tuning(intel=IntelRules(main_champion_min_games=4)))


def test_the_engine_times_the_dragon_as_the_tuning_says() -> None:
    def first_dragon_spawn(tuning: Tuning) -> float | None:
        dragon = compute_overlay_state(all_game_data(60.0), tuning=tuning).dragon
        assert dragon is not None
        return dragon.spawns_at_game_time_seconds

    assert first_dragon_spawn(Tuning()) == 300.0
    assert first_dragon_spawn(Tuning(dragon=DragonRules(first_spawn_seconds=240.0))) == 240.0


def test_the_status_page_says_what_the_tuning_changed(tmp_path: Path) -> None:
    board = StatusBoard(home_directory=tmp_path)
    tuning_path = tmp_path / "tuning.json"
    note_tuning(board, tuning_path, Tuning(), None)
    assert _part(board, "tuning") == ("ok", "Hand-set values; none changed in ~/tuning.json")
    note_tuning(board, tuning_path, Tuning(intel=IntelRules(main_champion_min_games=4)), None)
    assert _part(board, "tuning") == (
        "ok",
        "1 value changed in ~/tuning.json: intel.main_champion_min_games",
    )
    note_tuning(board, tuning_path, Tuning(), "callouts.habit_min_shar: extra_forbidden")
    assert _part(board, "tuning") == (
        "problem",
        "~/tuning.json could not be read (callouts.habit_min_shar: extra_forbidden); the "
        "hand-set values stand",
    )
    passed_over = ("gold.tuning_bounds", "gold.leftover_mean_gold")
    note_tuning(board, tuning_path, Tuning(), None, passed_over)
    assert _part(board, "tuning") == (
        "ok",
        "Hand-set values; none changed in ~/tuning.json; passed over, as an earlier version's: "
        "gold.tuning_bounds, gold.leftover_mean_gold",
    )


def test_the_tuning_command_names_what_it_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text('{"gold": {"tuning_bounds": [0.75, 1.35]}}')
    monkeypatch.setenv("LEAGUEASYMODE_TUNING", str(tuning_path))
    assert main(["tuning"]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out) == json.loads(Tuning().model_dump_json())
    assert "passed over, as an earlier version's: gold.tuning_bounds" in printed.err


def test_the_tuning_command_writes_every_value_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tuning_path = tmp_path / "tuning.json"
    monkeypatch.setenv("LEAGUEASYMODE_TUNING", str(tuning_path))
    assert main(["tuning"]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(Tuning().model_dump_json())
    assert main(["tuning", "--write"]) == 0
    assert load_tuning(tuning_path) == (Tuning(), None)
    # A file already there is the owner's: never written over.
    tuning_path.write_text('{"intel": {"one_trick_min_games": 10}}')
    assert main(["tuning", "--write"]) == 1
    assert tuning_path.read_text() == '{"intel": {"one_trick_min_games": 10}}'


def _part(board: StatusBoard, key: str) -> tuple[str, str]:
    part = next(part for part in board.report().parts if part.key == key)
    return part.state, part.detail


def test_a_file_that_changes_one_swiftplay_value_keeps_swiftplays_others(tmp_path: Path) -> None:
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_text('{"swiftplay_experience": {"band_width_scale": 1.5}}')
    tuning, problem = load_tuning(tuning_path)
    assert problem is None
    assert tuning.swiftplay_experience.band_width_scale == pytest.approx(1.5)
    assert tuning.swiftplay_experience.starting_level == 3
    assert changed_values(tuning) == ["swiftplay_experience.band_width_scale"]


PLAYERS_AT_LEVEL_3: Final = players_at(are_positions_given=True, level=3)
# Each part's numbers so far from the set ones that an estimate that reads them cannot miss it.
RICH_START_GOLD: Final = 9000.0
FAST_RATES: Final = ((1, 60.0),)
CHANGED_TUNINGS: Final = {
    "CLASSIC": Tuning(
        gold=GoldRules(starting_gold=RICH_START_GOLD),
        experience=ExperienceRules(top_rates=FAST_RATES),
    ),
    "SWIFTPLAY": Tuning(
        swiftplay_gold=SwiftplayGoldRules(starting_gold=RICH_START_GOLD),
        swiftplay_experience=SwiftplayExperienceRules(top_rates=FAST_RATES),
    ),
}


@pytest.mark.parametrize("game_mode", ["CLASSIC", "SWIFTPLAY"])
@pytest.mark.parametrize("changed_mode", ["CLASSIC", "SWIFTPLAY"])
async def test_the_engine_estimates_each_mode_with_that_modes_numbers(
    game_mode: str, changed_mode: str
) -> None:
    async def darius_with(tuning: Tuning) -> tuple[int, int]:
        answers: list[JsonValue | None] = [
            all_game_data(seconds, players=PLAYERS_AT_LEVEL_3, game_mode=game_mode)
            for seconds in (60.0, 75.0)
        ]
        engine = await engine_on(ScriptedGame(answers), tuning)
        await engine._take_one_answer()
        darius = next(
            card for card in engine.current_state.players if card.champion_name == "Darius"
        )
        assert darius.gold is not None and darius.level_estimate is not None
        return darius.gold.total_gold, darius.level_estimate.experience

    set_gold, set_experience = await darius_with(Tuning())
    gold, experience = await darius_with(CHANGED_TUNINGS[changed_mode])
    assert (gold > set_gold + 5000) == (game_mode == changed_mode)
    assert (experience > set_experience) == (game_mode == changed_mode)


@pytest.mark.parametrize("game_mode", ["CLASSIC", "SWIFTPLAY"])
@pytest.mark.parametrize("changed_mode", ["CLASSIC", "SWIFTPLAY"])
def test_the_harness_scores_each_mode_with_that_modes_numbers(
    tmp_path: Path, game_mode: str, changed_mode: str
) -> None:
    recording = write_scored_recording(
        tmp_path, PLAYERS_AT_LEVEL_3, game_mode=game_mode, last_minute=2
    )

    def darius_with(tuning: Tuning) -> tuple[int, int]:
        game = read_recorded_game(recording, tuning)
        darius = ("CHAOS", "darius")
        return (
            game.minute_gold_estimates[2][darius].total_gold,
            game.minute_level_estimates[2][darius].experience,
        )

    set_gold, set_experience = darius_with(Tuning())
    gold, experience = darius_with(CHANGED_TUNINGS[changed_mode])
    assert (gold > set_gold + 5000) == (game_mode == changed_mode)
    assert (experience > set_experience) == (game_mode == changed_mode)
