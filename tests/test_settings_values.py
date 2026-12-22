"""The settings refuse a value the engine could not run with, naming the setting.

`leagueasymode run` runs all the same, on that setting's default, and sends no game when the
refused value says where games go; any other command says so in one line and fails.
"""

import asyncio
import os
import re
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from pydantic import ValidationError

from leagueasymode import cli
from leagueasymode.config import (
    REPOSITORY_ROOT,
    LoadedSettings,
    SettingProblem,
    Settings,
    default_application_directory,
    load_settings,
)
from leagueasymode.engine_status import EngineStatus
from leagueasymode.recording.sender import DEFAULT_SEND_GAMES_TO, GITHUB_API_BASE_URL
from local_servers import unused_local_url
from test_rift_invariants import RECORDED_GAMES_VARIABLE

SENDING_VARIABLE: Final = "LEAGUEASYMODE_SEND_GAMES_TO"
GITHUB_ADDRESS_VARIABLE: Final = "LEAGUEASYMODE_GITHUB_API_BASE_URL"
# The engine as the app runs it, which has no clone and so no `.env` of a developer's to read.
INSTALLED_ENGINE: Final = """
import sys
from leagueasymode import cli, config
cli.SETTINGS_FILES = (config.APPLICATION_SETTINGS_FILE,)
sys.exit(cli.main(["run"]))
"""


def settings_file(tmp_path: Path, *lines: str, name: str = "settings.env") -> Path:
    file_path = tmp_path / name
    file_path.write_text("".join(f"{line}\n" for line in lines))
    return file_path


def loaded_from(tmp_path: Path, *lines: str) -> LoadedSettings:
    return load_settings((settings_file(tmp_path, *lines),))


@pytest.mark.parametrize("interval_text", ["0", "-5", "nan", "inf", "-inf"])
def test_a_poll_interval_that_is_not_a_time_is_refused(
    monkeypatch: pytest.MonkeyPatch, interval_text: str
) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_POLL_INTERVAL_SECONDS", interval_text)
    with pytest.raises(ValidationError, match="poll_interval_seconds"):
        Settings()


@pytest.mark.parametrize("pause_text", ["-0.25", "nan", "inf"])
def test_a_pause_that_is_not_a_time_is_refused(
    monkeypatch: pytest.MonkeyPatch, pause_text: str
) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_PLAYER_LOOKUP_PAUSE_SECONDS", pause_text)
    with pytest.raises(ValidationError, match="player_lookup_pause_seconds"):
        Settings()


@pytest.mark.parametrize("port_text", ["-1", "65536", "99999"])
def test_a_port_out_of_range_is_refused(monkeypatch: pytest.MonkeyPatch, port_text: str) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_OVERLAY_PORT", port_text)
    with pytest.raises(ValidationError, match="overlay_port"):
        Settings()


def test_the_values_the_engine_runs_with_are_taken() -> None:
    settings = Settings(
        poll_interval_seconds=0.02, player_lookup_pause_seconds=0.0, overlay_port=65535
    )
    assert settings.poll_interval_seconds == 0.02
    assert settings.player_lookup_pause_seconds == 0.0
    assert Settings(overlay_port=0).overlay_port == 0


@pytest.mark.parametrize(
    "repository",
    [
        "owner/games/../../../orgs/x",
        "owner",
        "owner/",
        "/games",
        "owner/..",
        "owner/games?ref=x",
        "owner/ga mes",
        "https://github.com/owner/games",
    ],
)
def test_a_repository_that_is_not_an_owner_and_a_name_is_refused(repository: str) -> None:
    with pytest.raises(ValidationError, match="send_games_to"):
        Settings(send_games_to=repository)


@pytest.mark.parametrize("repository", ["", "NickHarder/LeagueasyMode-recordings", "a-b/c.d_e"])
def test_an_owner_and_a_name_or_nothing_is_taken(repository: str) -> None:
    assert Settings(send_games_to=repository).send_games_to == repository


@pytest.mark.parametrize(
    "api_base_url",
    [
        "http://api.github.com",
        "http://example.com:8080",
        "http://127.0.0.1.example.com",
        "ftp://127.0.0.1",
        "api.github.com",
    ],
)
def test_the_token_is_never_sent_over_plain_http_beyond_this_machine(api_base_url: str) -> None:
    with pytest.raises(ValidationError, match="github_api_base_url"):
        Settings(github_api_base_url=api_base_url)


@pytest.mark.parametrize(
    "api_base_url",
    [
        "https://api.github.com",
        "https://github.example.com/api/v3",
        "http://127.0.0.1:9",
        "http://localhost:8080",
        "http://[::1]:8080",
    ],
)
def test_https_anywhere_and_plain_http_on_this_machine_are_taken(api_base_url: str) -> None:
    assert Settings(github_api_base_url=api_base_url).github_api_base_url == api_base_url


def test_an_empty_repository_in_the_settings_file_sends_nothing(tmp_path: Path) -> None:
    # The documented way to turn sending off. Every other setting takes an empty value as not set.
    env_file = settings_file(tmp_path, f"{SENDING_VARIABLE}=", "LEAGUEASYMODE_OVERLAY_PORT=")
    settings = Settings(_env_file=env_file)
    assert settings.send_games_to == ""
    assert settings.overlay_port == 0
    other_line = settings_file(tmp_path, "LEAGUEASYMODE_OVERLAY_PORT=0", name="other.env")
    assert Settings(_env_file=other_line).send_games_to == DEFAULT_SEND_GAMES_TO


def test_the_last_place_that_names_the_repository_decides_empty_or_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_file = settings_file(tmp_path, f"{SENDING_VARIABLE}=", name="empty.env")
    named_file = settings_file(tmp_path, f"{SENDING_VARIABLE}=owner/games", name="named.env")
    assert Settings(_env_file=(named_file, empty_file)).send_games_to == ""
    assert Settings(_env_file=(empty_file, named_file)).send_games_to == "owner/games"
    monkeypatch.setenv(SENDING_VARIABLE, "")
    assert Settings(_env_file=named_file).send_games_to == ""
    monkeypatch.setenv(SENDING_VARIABLE, "owner/others")
    assert Settings(_env_file=empty_file).send_games_to == "owner/others"


def test_spaces_around_where_games_go_are_no_part_of_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SENDING_VARIABLE, " owner/games ")
    monkeypatch.setenv(GITHUB_ADDRESS_VARIABLE, "https://github.example.com/api/v3 ")
    settings = Settings()
    assert settings.send_games_to == "owner/games"
    assert settings.github_api_base_url == "https://github.example.com/api/v3"
    monkeypatch.setenv(SENDING_VARIABLE, "  ")
    assert Settings().send_games_to == ""


@pytest.mark.parametrize("repository", ["off", "https://github.com/owner/games", "just-one"])
def test_a_refused_repository_is_loaded_as_send_nothing_with_its_reason(
    tmp_path: Path, repository: str
) -> None:
    loaded = loaded_from(tmp_path, f"{SENDING_VARIABLE}={repository}", "LEAGUEASYMODE_FRIENDS=f")
    assert loaded.settings.send_games_to == ""
    assert loaded.settings.friends == Path("f")
    assert [(problem.name, problem.stops_sending) for problem in loaded.problems] == [
        (SENDING_VARIABLE, True)
    ]
    assert "owner/name" in loaded.problems[0].reason
    assert repository not in loaded.problems[0].describe()


def test_a_refused_github_address_sends_nothing_rather_than_to_the_usual_one(
    tmp_path: Path,
) -> None:
    loaded = loaded_from(tmp_path, f"{GITHUB_ADDRESS_VARIABLE}=http://github.example.com")
    assert loaded.settings.send_games_to == ""
    assert loaded.settings.github_api_base_url == GITHUB_API_BASE_URL
    assert loaded.problems[0].name == GITHUB_ADDRESS_VARIABLE
    assert loaded.problems[0].stops_sending


def test_each_refused_setting_takes_its_default_and_the_others_stay(tmp_path: Path) -> None:
    loaded = loaded_from(
        tmp_path,
        "LEAGUEASYMODE_POLL_INTERVAL_SECONDS=0",
        "LEAGUEASYMODE_OVERLAY_PORT=99999",
        "LEAGUEASYMODE_LOG_LEVEL=LOUD",
        "LEAGUEASYMODE_LOG_LEVLE=DEBUG",
        "LEAGUEASYMODE_PLAYER_LOOKUP_PAUSE_SECONDS=0.75",
        f"{SENDING_VARIABLE}=owner/games",
    )
    assert loaded.settings.poll_interval_seconds == 0.5
    assert loaded.settings.overlay_port == 0
    assert loaded.settings.log_level == "INFO"
    assert loaded.settings.player_lookup_pause_seconds == 0.75
    assert loaded.settings.send_games_to == "owner/games"
    assert sorted(problem.name for problem in loaded.problems) == [
        "LEAGUEASYMODE_LOG_LEVEL",
        "LEAGUEASYMODE_LOG_LEVLE",
        "LEAGUEASYMODE_OVERLAY_PORT",
        "LEAGUEASYMODE_POLL_INTERVAL_SECONDS",
    ]
    assert not any(problem.stops_sending for problem in loaded.problems)


@pytest.mark.parametrize(
    ("line", "sends_to"),
    [
        ("LEAGUEASYMODE_SEND_GAMES=", ""),
        ("LEAGUEASYMODE_SEND_GAME_TO=owner/games", ""),
        ("LEAGUEASYMODE_GITHUB_API_URL=https://github.example.com", ""),
        # Closest to the game's address and the log level, which say nothing of where games go.
        ("LEAGUEASYMODE_GAME_API_BASE_UR=http://127.0.0.1:2998", DEFAULT_SEND_GAMES_TO),
        ("LEAGUEASYMODE_LOG_LEVLE=DEBUG", DEFAULT_SEND_GAMES_TO),
    ],
)
def test_a_misspelled_name_sends_nothing_when_it_may_be_the_one_that_says_where_games_go(
    tmp_path: Path, line: str, sends_to: str
) -> None:
    loaded = loaded_from(tmp_path, line)
    assert loaded.settings.send_games_to == sends_to
    assert [problem.stops_sending for problem in loaded.problems] == [sends_to == ""]
    assert loaded.problems[0].describe() == f"{line.partition('=')[0]}: no setting has this name"


def test_an_empty_name_that_is_no_setting_and_says_nothing_of_sending_is_no_problem(
    tmp_path: Path,
) -> None:
    loaded = loaded_from(tmp_path, "LEAGUEASYMODE_LOG_LEVLE=", "OTHER_SEND_GAMES_TO=")
    assert loaded.problems == ()
    assert loaded.settings.send_games_to == DEFAULT_SEND_GAMES_TO


@pytest.mark.parametrize(
    ("variable_name", "value", "sends_to"),
    [
        ("LEAGUEASYMODE_SEND_GAMS_TO", "", ""),
        ("LEAGUEASYMODE_SEND_GAMS_TO", "owner/games", ""),
        ("leagueasymode_send_gams_to", "", ""),
        ("LEAGUEASYMODE_LOG_LEVLE", "DEBUG", DEFAULT_SEND_GAMES_TO),
    ],
)
def test_a_misspelled_name_in_the_environment_counts_as_one_in_a_settings_file(
    monkeypatch: pytest.MonkeyPatch, variable_name: str, value: str, sends_to: str
) -> None:
    monkeypatch.setenv(variable_name, value)
    loaded = load_settings(())
    assert loaded.settings.send_games_to == sends_to
    assert [problem.describe() for problem in loaded.problems] == [
        f"{variable_name.upper()}: no setting has this name"
    ]
    assert loaded.problems[0].stops_sending == (sends_to == "")


def test_a_misspelled_name_in_the_environment_and_in_a_file_is_one_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_LOG_LEVLE", "DEBUG")
    assert len(loaded_from(tmp_path, "LEAGUEASYMODE_LOG_LEVLE=DEBUG").problems) == 1


def test_a_name_in_the_environment_that_is_no_setting_but_is_read_elsewhere_is_no_problem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # What the macOS app reads or hands to its engine, as its own source writes the names.
    app_variables = {
        name
        for source_file in (REPOSITORY_ROOT / "overlay" / "macos" / "Sources").rglob("*.swift")
        for name in re.findall(r'"(LEAGUEASYMODE_[A-Z_]+)"', source_file.read_text())
    }
    assert app_variables >= {"LEAGUEASYMODE_BUILD", "LEAGUEASYMODE_REPOSITORY"}
    retired_variables = {"LEAGUEASYMODE_ENVIRONMENT", "LEAGUEASYMODE_MODEL_API_KEY"}
    for variable_name in (*app_variables, *retired_variables, RECORDED_GAMES_VARIABLE):
        monkeypatch.setenv(variable_name, "set")
    # Left empty, and close to nothing that says where games go: passed over as in a file.
    monkeypatch.setenv("LEAGUEASYMODE_LOG_LEVLE", "")
    loaded = load_settings(())
    assert loaded.problems == ()
    assert loaded.settings.send_games_to == DEFAULT_SEND_GAMES_TO


@pytest.mark.parametrize(
    ("line", "sends_to"),
    [
        ("SEND_GAMES_TO=", ""),
        ("SEND_GAMES_TO=owner/games", ""),
        ("export send_games_to=", ""),
        ("GITHUB_API_BASE_URL=https://github.example.com", ""),
        ("LOG_LEVEL=DEBUG", DEFAULT_SEND_GAMES_TO),
    ],
)
def test_a_settings_name_without_its_prefix_in_a_file_counts_as_a_misspelled_one(
    tmp_path: Path, line: str, sends_to: str
) -> None:
    loaded = loaded_from(tmp_path, line)
    assert loaded.settings.send_games_to == sends_to
    assert loaded.settings.log_level == "INFO"
    written_name = line.removeprefix("export ").partition("=")[0].upper()
    assert [problem.describe() for problem in loaded.problems] == [
        f"{written_name}: a setting's name starts with LEAGUEASYMODE_"
    ]
    assert loaded.problems[0].stops_sending == (sends_to == "")


def test_a_name_without_the_prefix_left_empty_or_in_the_environment_is_another_programs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("SEND_GAMES_TO", "")
    loaded = loaded_from(tmp_path, "LOG_LEVEL=", "OTHER_SETTING=1")
    assert loaded.problems == ()
    assert loaded.settings.send_games_to == DEFAULT_SEND_GAMES_TO


def test_settings_with_nothing_refused_load_as_they_are(tmp_path: Path) -> None:
    loaded = loaded_from(tmp_path, "LEAGUEASYMODE_POLL_INTERVAL_SECONDS=0.25")
    assert loaded.settings.poll_interval_seconds == 0.25
    assert loaded.problems == ()


def test_a_settings_file_that_cannot_be_read_is_passed_over_and_no_game_is_sent(
    tmp_path: Path,
) -> None:
    # It may be the file that turned sending off: nothing goes out until it can be read.
    latin_file = tmp_path / "settings.env"
    latin_file.write_bytes(b"# caf\xe9\nLEAGUEASYMODE_SEND_GAMES_TO=\n")
    other_file = settings_file(tmp_path, "LEAGUEASYMODE_OVERLAY_PORT=4321", name=".env")
    loaded = load_settings((latin_file, other_file))
    assert loaded.settings.overlay_port == 4321
    assert loaded.settings.send_games_to == ""
    assert [problem.name for problem in loaded.problems] == ["settings.env"]
    assert loaded.problems[0].stops_sending


@pytest.mark.parametrize(("level_text", "level"), [("debug", "DEBUG"), ("WARNING", "WARNING")])
def test_a_log_level_is_taken_in_any_case(
    monkeypatch: pytest.MonkeyPatch, level_text: str, level: str
) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_LOG_LEVEL", level_text)
    assert Settings().log_level == level


def test_a_log_level_logging_does_not_know_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_LOG_LEVEL", "LOUD")
    with pytest.raises(ValidationError, match="log_level"):
        Settings()


def test_a_command_with_a_refused_setting_names_it_in_one_line_and_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LEAGUEASYMODE_POLL_INTERVAL_SECONDS", "-41")
    assert cli.main(["history"]) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines() == [
        "leagueasymode: LEAGUEASYMODE_POLL_INTERVAL_SECONDS: Input should be greater than 0"
    ]


def test_run_goes_on_with_the_default_of_a_refused_setting_and_logs_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run_with: list[tuple[Settings, Sequence[SettingProblem]]] = []

    async def note_the_settings(
        settings: Settings, _stop: object, _announce: object, problems: Sequence[SettingProblem]
    ) -> None:
        run_with.append((settings, problems))

    monkeypatch.setattr(cli, "run_overlay", note_the_settings)
    monkeypatch.setenv("LEAGUEASYMODE_POLL_INTERVAL_SECONDS", "-41")
    with caplog.at_level("WARNING"):
        assert cli.main(["run"]) == 0
    assert run_with[0][0].poll_interval_seconds == 0.5
    assert [problem.name for problem in run_with[0][1]] == ["LEAGUEASYMODE_POLL_INTERVAL_SECONDS"]
    warnings = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert warnings == [
        "LEAGUEASYMODE_POLL_INTERVAL_SECONDS: Input should be greater than 0; its default is used"
    ]


@pytest.mark.parametrize(
    ("line", "state", "detail"),
    [
        (
            f"{SENDING_VARIABLE}=off",
            "problem",
            f"Nothing is sent: {SENDING_VARIABLE}: the repository games are sent to is written "
            "owner/name, or left empty to send nothing",
        ),
        (f"{SENDING_VARIABLE}=", "off", f"Off: {SENDING_VARIABLE} is empty"),
    ],
)
async def test_the_installed_engine_starts_whatever_its_settings_file_says_of_sending(
    tmp_path: Path, line: str, state: str, detail: str
) -> None:
    home_directory = tmp_path / "home"
    application_directory = home_directory / default_application_directory().relative_to(
        Path.home()
    )
    application_directory.mkdir(parents=True)
    settings_file(application_directory, line)
    kept_variables = {
        name: value for name, value in os.environ.items() if not name.startswith("LEAGUEASYMODE_")
    }
    engine_process = subprocess.Popen(  # noqa: ASYNC220, S603  the test's own interpreter; stopped below
        [sys.executable, "-c", INSTALLED_ENGINE],
        env={
            **kept_variables,
            "HOME": str(home_directory),
            "LEAGUEASYMODE_GAME_API_BASE_URL": unused_local_url(),
            "LEAGUEASYMODE_LEAGUE_CLIENT_BASE_URL": unused_local_url(),
            "LEAGUEASYMODE_DOWNLOAD_PATCH_STATS": "false",
            # A real token would let a wrong repository be written to; this one opens nothing.
            "LEAGUEASYMODE_GITHUB_TOKEN": "stand-in",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert engine_process.stdout is not None
        announcement = await asyncio.to_thread(engine_process.stdout.readline)
        assert announcement.startswith(cli.OVERLAY_URL_ANNOUNCEMENT)
        overlay_url = announcement.removeprefix(cli.OVERLAY_URL_ANNOUNCEMENT).strip()
        shown = ("waiting", "")
        async with aiohttp.ClientSession() as session:
            for _ in range(200):
                async with session.get(overlay_url + "status") as response:
                    status = EngineStatus.model_validate(await response.json())
                part = next(part for part in status.parts if part.key == "sending")
                shown = (part.state, part.detail)
                if part.updated_at is not None:
                    break
                await asyncio.sleep(0.02)
        assert shown == (state, detail)
        engine_process.send_signal(signal.SIGTERM)
        assert await asyncio.to_thread(engine_process.wait, 20) == 0
    finally:
        engine_process.kill()
        engine_process.communicate()
