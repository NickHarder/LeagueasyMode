"""`leagueasymode objectives`: each recorded epic monster kill against the overlay's spawn rules."""

from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from game_payloads import DEFAULT_PLAYERS, all_game_data, dragon_kill_event, game_start_event
from leagueasymode.cli import main
from leagueasymode.game_state import GameSnapshot
from leagueasymode.objective_rules_check import (
    CheckedRule,
    check_recorded_objectives,
    monster_kills,
    rules_checked,
)
from recorded_games import game_details, players_at, write_scored_recording

ALLY: Final = DEFAULT_PLAYERS[1].riot_id_game_name
ENEMY: Final = DEFAULT_PLAYERS[6].riot_id_game_name


def monster_event(
    event_name: str, event_time: float, killer_name: str = ALLY
) -> dict[str, JsonValue]:
    return {
        "EventID": round(event_time),
        "EventName": event_name,
        "EventTime": event_time,
        "KillerName": killer_name,
        "Stolen": "False",
        "Assisters": [],
    }


def dragon(event_time: float, killer_name: str = ALLY, kind: str = "Fire") -> dict[str, JsonValue]:
    return dragon_kill_event(round(event_time), event_time, killer_name, kind)


def snapshot_with(*events: dict[str, JsonValue]) -> GameSnapshot:
    return GameSnapshot.model_validate(all_game_data(2400.0, [game_start_event(), *events]))


def allowed_by_rule(*events: dict[str, JsonValue]) -> list[tuple[str, bool]]:
    """Return what each kill says of each rule it tests, in the order of the kills."""
    return [
        (f"{test.rule.monster}: {test.rule.aspect}", test.is_allowed)
        for kill in monster_kills(snapshot_with(*events))
        for test in kill.rule_tests
    ]


def test_dragons_test_the_first_spawn_and_then_the_respawn() -> None:
    assert allowed_by_rule(dragon(372.0), dragon(700.0)) == [
        ("Dragon: first_spawn", True),
        ("Dragon: respawn", True),
    ]
    assert allowed_by_rule(dragon(299.0), dragon(598.0)) == [
        ("Dragon: first_spawn", False),
        ("Dragon: respawn", False),
    ]


def test_a_kill_says_how_far_it_is_from_the_rules_time() -> None:
    first_kill, second_kill = monster_kills(snapshot_with(dragon(372.0), dragon(650.0)))
    assert first_kill.monster == "Dragon (Fire)"
    assert [test.margin_seconds for test in first_kill.rule_tests] == [72.0]
    # 372 and the 300 seconds of the respawn are 672: this one is 22 seconds too early.
    assert [test.margin_seconds for test in second_kill.rule_tests] == [-22.0]
    assert first_kill.is_allowed
    assert not second_kill.is_allowed


def test_the_elder_comes_only_after_the_soul_and_six_minutes_after_it() -> None:
    four_dragons = [dragon(400.0 + 310.0 * index, ENEMY) for index in range(4)]
    after_the_soul = allowed_by_rule(*four_dragons, dragon(1700.0, kind="Elder"))
    assert after_the_soul[-2:] == [
        ("Elder Dragon: after_soul", True),
        ("Elder Dragon: respawn", True),
    ]
    too_early = allowed_by_rule(*four_dragons, dragon(1640.0, kind="Elder"))
    assert too_early[-1] == ("Elder Dragon: respawn", False)
    # As the two recorded Swiftplay games had it: an Elder after two elemental dragons.
    without_a_soul = allowed_by_rule(dragon(400.0), dragon(710.0), dragon(1100.0, kind="Elder"))
    assert without_a_soul[-1] == ("Elder Dragon: after_soul", False)
    # And an elemental dragon where only the Elder should come.
    elemental_after_the_soul = allowed_by_rule(*four_dragons, dragon(1800.0))
    assert elemental_after_the_soul[-1] == ("Elder Dragon: after_soul", False)


def test_the_voidgrubs_are_three_kills_of_one_camp() -> None:
    three_grubs = [monster_event("HordeKill", 515.0 + 10.0 * index) for index in range(3)]
    assert allowed_by_rule(*three_grubs) == [
        ("Voidgrubs: first_spawn", True),
        ("Voidgrubs: leaves", True),
        ("Voidgrubs: leaves", True),
        ("Voidgrubs: leaves", True),
        ("Voidgrubs: comes_once", True),
    ]
    a_fourth = allowed_by_rule(*three_grubs, monster_event("HordeKill", 700.0))
    assert a_fourth[-1] == ("Voidgrubs: comes_once", False)
    assert ("Voidgrubs: comes_once", True) not in a_fourth


def test_a_monster_killed_after_it_should_have_left_contradicts_the_leave_time() -> None:
    assert allowed_by_rule(monster_event("HeraldKill", 1190.0)) == [
        ("Rift Herald: leaves", False),
    ]
    assert allowed_by_rule(monster_event("HeraldKill", 1100.0)) == [
        ("Rift Herald: first_spawn", True),
        ("Rift Herald: leaves", True),
        ("Rift Herald: comes_once", True),
    ]


def test_baron_respawns_six_minutes_after_a_kill() -> None:
    assert allowed_by_rule(
        monster_event("BaronKill", 1161.6),
        monster_event("BaronKill", 1530.0),
        monster_event("BaronKill", 1880.0),
    ) == [
        ("Baron: first_spawn", False),
        ("Baron: respawn", True),
        ("Baron: respawn", False),
    ]


def test_a_monster_no_rule_knows_is_listed_with_no_verdict() -> None:
    (kill,) = monster_kills(snapshot_with(monster_event("AtakhanKill", 1250.0)))
    assert kill.monster == "Atakhan"
    assert kill.rule_tests == ()


def test_a_champions_death_is_no_monster() -> None:
    champion_death = {**monster_event("ChampionKill", 200.0), "VictimName": ENEMY}
    assert monster_kills(snapshot_with(champion_death)) == []


def test_the_rules_are_the_overlays_own() -> None:
    assert [rule.describe() for rule in rules_checked()] == [
        "Dragon: first spawn at 5:00",
        "Dragon: back 5:00 after a kill",
        "Elder Dragon: only after a team's 4th dragon",
        "Elder Dragon: up 6:00 after the soul, and after its own death",
        "Voidgrubs: first spawn at 8:00",
        "Voidgrubs: gone at 14:45",
        "Voidgrubs: never back once taken",
        "Rift Herald: first spawn at 15:00",
        "Rift Herald: gone at 19:45",
        "Rift Herald: never back once taken",
        "Baron: first spawn at 20:00",
        "Baron: back 6:00 after a kill",
    ]
    assert CheckedRule("Baron", "first_spawn", 1200.0) in rules_checked()


def write_rift_game(
    directory: Path,
    *events: dict[str, JsonValue],
    game_mode: str = "CLASSIC",
    map_number: int = 11,
    last_minute: int = 30,
    details: JsonValue | None = None,
) -> Path:
    directory.mkdir()
    recording_path = write_scored_recording(
        directory,
        players_at(are_positions_given=True),
        feed_events=list(events),
        game_mode=game_mode,
        map_number=map_number,
        last_minute=last_minute,
        details=details,
    )
    return recording_path.rename(directory / f"{directory.name}.jsonl.xz")


def test_the_report_lists_each_kill_and_then_each_rule(tmp_path: Path) -> None:
    first_path = write_rift_game(
        tmp_path / "first", dragon(372.0), dragon(700.0), monster_event("BaronKill", 1250.0)
    )
    second_path = write_rift_game(
        tmp_path / "second", dragon(330.5), monster_event("BaronKill", 1161.6)
    )
    report = check_recorded_objectives([first_path, second_path])
    assert report.has_contradiction
    assert not report.has_unreadable_file
    assert report.lines == (
        "first.jsonl.xz: CLASSIC, 30:00",
        "  6:12 Dragon (Fire): allowed (first spawn at 5:00, 1:12 after it)",
        "  11:40 Dragon (Fire): allowed (back 5:00 after a kill, 0:28 after it)",
        "  20:50 Baron: allowed (first spawn at 20:00, 0:50 after it)",
        "second.jsonl.xz: CLASSIC, 30:00",
        "  5:30 Dragon (Fire): allowed (first spawn at 5:00, 0:30 after it)",
        "  19:21 Baron: NOT ALLOWED (first spawn at 20:00, 0:38 too early)",
        "",
        "2 standard Rift game(s), 5 epic monster kill(s)",
        "Dragon: first spawn at 5:00: consistent (2 kills in 2 games, the closest 0:30 after it)",
        "Dragon: back 5:00 after a kill: consistent (1 kill in 1 game, the closest 0:28 after it)",
        "Elder Dragon: only after a team's 4th dragon: never tested",
        "Elder Dragon: up 6:00 after the soul, and after its own death: never tested",
        "Voidgrubs: first spawn at 8:00: never tested",
        "Voidgrubs: gone at 14:45: never tested",
        "Voidgrubs: never back once taken: never tested",
        "Rift Herald: first spawn at 15:00: never tested",
        "Rift Herald: gone at 19:45: never tested",
        "Rift Herald: never back once taken: never tested",
        "Baron: first spawn at 20:00: CONTRADICTED by 1 of 2 kills (second.jsonl.xz at 19:21)",
        "Baron: back 6:00 after a kill: never tested",
    )


def test_games_that_cannot_test_the_rules_are_left_out_and_said(tmp_path: Path) -> None:
    early_baron = monster_event("BaronKill", 300.0)
    remade_details = game_details({seed.champion_name: seed.position for seed in DEFAULT_PLAYERS})
    assert isinstance(remade_details, dict)
    remade_participants = remade_details["participants"]
    assert isinstance(remade_participants, list)
    for participant in remade_participants:
        assert isinstance(participant, dict)
        participant["stats"] = {"gameEndedInEarlySurrender": True}
    junk_path = tmp_path / "junk.jsonl"
    junk_path.write_text("junk\n")
    report = check_recorded_objectives(
        [
            write_rift_game(tmp_path / "swiftplay", early_baron, game_mode="SWIFTPLAY"),
            write_rift_game(tmp_path / "practice", early_baron, game_mode="PRACTICETOOL"),
            write_rift_game(tmp_path / "remade", early_baron, details=remade_details),
            write_rift_game(tmp_path / "short", early_baron, last_minute=4),
            write_rift_game(tmp_path / "aram", early_baron, game_mode="ARAM", map_number=12),
            junk_path,
        ]
    )
    assert report.lines[:7] == (
        "swiftplay.jsonl.xz: left out: Swiftplay, which has objective rules of its own",
        "practice.jsonl.xz: left out: a remake or a Practice Tool game",
        "remade.jsonl.xz: left out: a remake or a Practice Tool game",
        "short.jsonl.xz: left out: a remake or a Practice Tool game",
        "junk.jsonl: left out: cannot be read (RecordingFormatError)",
        "1 game(s) left out: not on Summoner's Rift",
        "",
    )
    assert report.lines[7] == "0 standard Rift game(s), 0 epic monster kill(s)"
    assert all(line.endswith(": never tested") for line in report.lines[8:])
    assert not report.has_contradiction
    assert report.has_unreadable_file


def test_the_command_takes_files_and_folders_and_fails_on_a_contradiction(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good_path = write_rift_game(tmp_path / "good", dragon(372.0))
    bad_path = write_rift_game(tmp_path / "bad", dragon(280.0))
    assert main(["objectives", str(good_path.parent)]) == 0
    assert "1 standard Rift game(s), 1 epic monster kill(s)" in capsys.readouterr().out
    assert main(["objectives", str(good_path.parent), str(bad_path)]) == 1
    assert "CONTRADICTED by 1 of 2 kills (bad.jsonl.xz at 4:40)" in capsys.readouterr().out
