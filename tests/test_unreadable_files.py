"""A settings file that is not UTF-8, or is cut, leaves the defaults and never stops the engine."""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Final

import aiohttp
import pytest

from leagueasymode.accuracy_history import read_accuracy_history
from leagueasymode.engine import OverlayEngine
from leagueasymode.friends import FriendsList, load_friends
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import OverlayLayout, OverlayPreferences
from leagueasymode.preferences import load_layout, load_preferences
from leagueasymode.roast.claude_take import ClaudeTakeSettings, load_claude_take_settings
from leagueasymode.tuning import Tuning, load_tuning
from local_servers import serve, unused_local_url

# "é" as Latin-1 writes it, which is no UTF-8; and a file cut in the middle of a value.
NOT_UTF8: Final = b'{"note": "caf\xe9"}'
CUT: Final = b'{"show_win_chance": fal'

LOADERS: Final[list[tuple[Callable[[Path], object], object]]] = [
    (load_preferences, OverlayPreferences()),
    (load_layout, OverlayLayout()),
    (load_friends, FriendsList()),
    (load_claude_take_settings, ClaudeTakeSettings()),
]


@pytest.mark.parametrize(("load", "defaults"), LOADERS)
@pytest.mark.parametrize("file_bytes", [NOT_UTF8, CUT])
def test_a_file_that_is_not_utf8_or_is_cut_leaves_the_defaults_with_a_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    load: Callable[[Path], object],
    defaults: object,
    file_bytes: bytes,
) -> None:
    file_path = tmp_path / "settings.json"
    file_path.write_bytes(file_bytes)
    with caplog.at_level(logging.WARNING):
        assert load(file_path) == defaults
    assert "could not read" in caplog.text


@pytest.mark.parametrize("file_bytes", [NOT_UTF8, CUT])
def test_a_tuning_file_that_is_not_utf8_or_is_cut_leaves_the_defaults_and_says_so(
    tmp_path: Path, file_bytes: bytes
) -> None:
    tuning_path = tmp_path / "tuning.json"
    tuning_path.write_bytes(file_bytes)
    tuning, problem = load_tuning(tuning_path)
    assert tuning == Tuning()
    assert problem is not None and problem.startswith("the file: ")


def test_a_history_line_that_is_not_utf8_is_left_out_and_the_rest_is_read(tmp_path: Path) -> None:
    history_path = tmp_path / "accuracy-history.jsonl"
    whole_line = (
        b'{"recording_name": "game.jsonl.xz", "game_id": null, "game_version": null, '
        b'"scored_at": "2026-10-09T00:00:00+00:00", "scores": []}\n'
    )
    history_path.write_bytes(NOT_UTF8 + b"\n" + whole_line + CUT)
    assert [game.recording_name for game in read_accuracy_history(history_path)] == [
        "game.jsonl.xz"
    ]


@pytest.mark.parametrize("file_bytes", [NOT_UTF8[:-2], CUT, b"\xff\xfe"])
async def test_a_summary_or_a_history_that_cannot_be_read_is_answered_as_none_not_as_an_error(
    tmp_path: Path, file_bytes: bytes
) -> None:
    summary_path = tmp_path / "last-game.json"
    history_path = tmp_path / "accuracy-history.jsonl"
    summary_path.write_bytes(file_bytes)
    history_path.write_bytes(file_bytes)
    async with aiohttp.ClientSession() as session:
        statuses: list[int] = []
        for shows_experimental in (False, True):
            engine = OverlayEngine(
                GameApiClient(session, unused_local_url(), tls_context=None),
                poll_interval_seconds=1,
                preferences=OverlayPreferences(show_experimental_estimates=shows_experimental),
            )
            application = create_overlay_application(
                engine, summary_path=summary_path, history_path=history_path
            )
            async with serve(application) as overlay_url:
                async with session.get(overlay_url + "/summary") as summary_response:
                    statuses.append(summary_response.status)
                async with session.get(overlay_url + "/history") as history_response:
                    statuses.append(history_response.status)
                    history = await history_response.json()
                async with session.get(overlay_url + "/case") as roast_response:
                    assert roast_response.status != 500
            assert history == {"games": []}
    assert statuses == [404, 200, 404, 200]
