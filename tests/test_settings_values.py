"""The settings refuse a value the engine could not run with, naming the setting."""

import pytest
from pydantic import ValidationError

from leagueasymode.config import Settings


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
