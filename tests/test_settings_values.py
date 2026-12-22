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
