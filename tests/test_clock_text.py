import pytest

from leagueasymode.clock_text import countdown_text, game_time_text


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(60.0, "1:00"), (23.1, "0:24"), (59.2, "1:00"), (0.4, "0:01"), (0.0, "0:00"), (-3.0, "0:00")],
)
def test_a_countdown_rounds_up_so_it_says_zero_only_when_the_time_is_up(
    seconds: float, text: str
) -> None:
    assert countdown_text(seconds) == text


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (161.4, "2:41"),
        (161.6, "2:42"),
        (59.6, "1:00"),
        (3725, "62:05"),
        (0, "0:00"),
        (-0.6, "0:00"),
    ],
)
def test_a_game_time_is_written_to_the_nearest_second(seconds: float, text: str) -> None:
    assert game_time_text(seconds) == text
