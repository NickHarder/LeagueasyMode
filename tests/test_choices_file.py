"""A choice this build does not take stays in its file when another one is saved.

An older build, gone back to for a while, reads the files a newer one wrote, and saves its own
changes over them; the newer one then finds what it had written.
"""

import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import JsonValue

from leagueasymode.friends import FriendsList, load_friends, save_friends
from leagueasymode.overlay_state import OverlayLayout, OverlayPreferences, WidgetOffset
from leagueasymode.preferences import load_layout, load_preferences, save_layout, save_preferences
from leagueasymode.roast.claude_take import (
    ClaudeTakeSettings,
    load_claude_take_settings,
    save_claude_take_settings,
)

NEW_WIDGETS_PLACE: Final[JsonValue] = {"x_share": 0.3, "y_share": 0.3}


def file_of(tmp_path: Path, document: JsonValue) -> Path:
    choices_path = tmp_path / "choices.json"
    choices_path.write_text(json.dumps(document))
    return choices_path


def kept_in(choices_path: Path) -> dict[str, JsonValue]:
    document = json.loads(choices_path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_a_preference_of_a_newer_build_stays_when_another_changes(tmp_path: Path) -> None:
    preferences_path = file_of(
        tmp_path, {"show_win_chance": False, "show_new_thing": False, "show_minimap": "maybe"}
    )
    loaded = load_preferences(preferences_path)
    save_preferences(preferences_path, loaded.model_copy(update={"show_callouts": False}))
    chosen = OverlayPreferences(show_win_chance=False, show_callouts=False)
    assert kept_in(preferences_path) == {**chosen.model_dump(), "show_new_thing": False}
    assert load_preferences(preferences_path) == chosen


def test_a_widget_of_a_newer_build_stays_in_place_when_another_moves(tmp_path: Path) -> None:
    layout_path = file_of(
        tmp_path,
        {
            "offsets": {
                "you_panel": {"x_share": 0.1, "y_share": 0.1},
                "callouts": {"x_share": 0.2, "y_share": 0.2},
                "new_widget": NEW_WIDGETS_PLACE,
            },
            "scales": {"overview": 2.0, "callouts": 1.7, "you_panel": 1.2},
            "hidden": ["new_widget", "overview", "you_panel"],
            "snap": {"grid": 8},
        },
    )
    loaded = load_layout(layout_path)
    assert loaded.scales == {"you_panel": 1.2}
    # The player moves the You panel, puts the callouts back, sizes them, and shows the overview.
    moved = OverlayLayout(
        offsets={"you_panel": WidgetOffset(x_share=0.5, y_share=0.1)},
        scales={"you_panel": 1.2, "callouts": 1.1},
        hidden=["you_panel"],
    )
    save_layout(layout_path, moved)
    kept = kept_in(layout_path)
    assert kept["offsets"] == {
        "you_panel": {"x_share": 0.5, "y_share": 0.1},
        "new_widget": NEW_WIDGETS_PLACE,
    }
    # A size this build refuses stays until the player sets another.
    assert kept["scales"] == {"you_panel": 1.2, "callouts": 1.1, "overview": 2.0}
    assert kept["hidden"] == ["you_panel", "new_widget"]
    assert kept["snap"] == {"grid": 8}
    assert load_layout(layout_path) == moved


def test_a_refused_friend_and_a_new_field_stay_in_the_friends_file(tmp_path: Path) -> None:
    friends_path = file_of(
        tmp_path,
        {"riot_ids": ["Zed Main#NA1", "ab#NA1", "Lux Fan#EUW", "LUX FAN#EUW"], "nicknames": {}},
    )
    assert load_friends(friends_path).riot_ids == ("Zed Main#NA1", "Lux Fan#EUW")
    save_friends(friends_path, FriendsList(riot_ids=("Lux Fan#EUW", "Jinx Fän#EUNE")))
    assert kept_in(friends_path) == {
        "riot_ids": ["Lux Fan#EUW", "Jinx Fän#EUNE", "ab#NA1"],
        "nicknames": {},
    }


def test_a_new_field_stays_in_claudes_takes_settings(tmp_path: Path) -> None:
    settings_path = file_of(
        tmp_path, {"enabled": True, "style": "pirate", "model": "-p", "language": "de"}
    )
    save_claude_take_settings(settings_path, ClaudeTakeSettings(enabled=True, style="bard"))
    assert kept_in(settings_path) == {
        "enabled": True,
        "style": "bard",
        "model": "",
        "language": "de",
    }
    assert load_claude_take_settings(settings_path).style == "bard"


@pytest.mark.parametrize("file_text", ["[]", '{"show_minimap": fal', '"x"', ""])
def test_a_file_that_holds_no_choices_is_written_over(tmp_path: Path, file_text: str) -> None:
    preferences_path = tmp_path / "preferences.json"
    preferences_path.write_text(file_text)
    save_preferences(preferences_path, OverlayPreferences(show_minimap=False))
    assert kept_in(preferences_path) == OverlayPreferences(show_minimap=False).model_dump()
