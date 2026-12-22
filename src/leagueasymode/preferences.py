"""The player's choices of what the overlay shows (phase 7.1) and where (8.3), kept between runs.

The settings page (`/settings.html`) changes the preferences through the overlay's server, which
keeps them in `preferences.json` in the application's directory (`LEAGUEASYMODE_PREFERENCES` moves
it) and sends them to the overlay with its state, so that a change shows at once. A file that is
missing or cannot be read leaves everything showing; a preference added in a later version takes
its default. A name this build does not know, as after going back to an older one, or a value it
refuses is left out, and the rest of the file stands.

The overlay itself, in edit mode, changes the layout the same way, kept in `layout.json`
(`LEAGUEASYMODE_LAYOUT` moves it); a file that cannot be read puts every widget in its usual place,
and a widget or a value this build does not take costs that one alone.
"""

import logging
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Final

from pydantic import BaseModel, JsonValue, ValidationError

from leagueasymode.atomic_write import write_whole
from leagueasymode.game_api import JSON_VALUE_ADAPTER
from leagueasymode.overlay_state import OverlayLayout, OverlayPreferences

# Where something is in a file: the names and list places that lead to it, from the outside in.
type FilePlace = tuple[int | str, ...]

# What pydantic calls a value that is not there, and what it puts after a dict's refused key.
MISSING_VALUE_ERROR: Final = "missing"
REFUSED_KEY_MARK: Final = "[key]"

logger = logging.getLogger(__name__)


def load_preferences(preferences_path: Path) -> OverlayPreferences:
    """Return the player's preferences.

    Args:
        preferences_path: The preferences file.

    Returns:
        The preferences, one this build does not take at its default; the defaults, everything
        showing, when the file is missing or unreadable.
    """
    try:
        return _load_choices(OverlayPreferences, preferences_path)
    except FileNotFoundError:
        return OverlayPreferences()
    except (OSError, ValidationError):
        logger.warning("could not read %s; everything shows", preferences_path)
        return OverlayPreferences()


def save_preferences(preferences_path: Path, preferences: OverlayPreferences) -> None:
    """Keep the player's preferences, replacing the file whole.

    Args:
        preferences_path: The preferences file.
        preferences: The preferences.
    """
    write_whole(preferences_path, preferences.model_dump_json(indent=2) + "\n")


def load_layout(layout_path: Path) -> OverlayLayout:
    """Return where the player moved the widgets.

    Args:
        layout_path: The layout file.

    Returns:
        The layout, without what this build does not take; every widget in its usual place when
        the file is missing or unreadable.
    """
    try:
        return _load_choices(OverlayLayout, layout_path)
    except FileNotFoundError:
        return OverlayLayout()
    except (OSError, ValidationError):
        logger.warning("could not read %s; every widget is in its usual place", layout_path)
        return OverlayLayout()


def save_layout(layout_path: Path, layout: OverlayLayout) -> None:
    """Keep where the player moved the widgets, replacing the file whole.

    Args:
        layout_path: The layout file.
        layout: The layout.
    """
    write_whole(layout_path, layout.model_dump_json(indent=2) + "\n")


def _load_choices[Choices: BaseModel](choices_model: type[Choices], choices_path: Path) -> Choices:
    """Return the choices a file holds, without those this build does not take.

    The file's bytes are parsed as they are, so one that is not UTF-8 is unreadable like a cut
    one, not an error of its own.

    Args:
        choices_model: The preferences, or the layout.
        choices_path: The file.

    Returns:
        The choices.

    Raises:
        OSError: If the file is missing or cannot be read.
        ValidationError: If it is not JSON, or holds no choices by name.
    """
    return _taken_choices(
        choices_model,
        JSON_VALUE_ADAPTER.validate_json(choices_path.read_bytes()),
        choices_path,
    )


def _taken_choices[Choices: BaseModel](
    choices_model: type[Choices], document: JsonValue, choices_path: Path
) -> Choices:
    """Return the choices in what a file holds, leaving out each one that is refused.

    Args:
        choices_model: The preferences, or the layout.
        document: What the file holds.
        choices_path: The file, for the log.

    Returns:
        The choices.

    Raises:
        ValidationError: If the document as a whole is refused, as a list is.
    """
    try:
        return choices_model.model_validate(document)
    except ValidationError as error:
        refused_places = _refused_places(error)
        if () in refused_places:
            raise
    logger.warning(
        "left out what this build does not take in %s: %s",
        choices_path,
        ", ".join(sorted(".".join(map(str, place)) for place in refused_places)),
    )
    # Again, since a widget's place with one of its two shares left out is refused in its turn.
    return _taken_choices(choices_model, _without_places(document, refused_places), choices_path)


def _refused_places(error: ValidationError) -> frozenset[FilePlace]:
    """Return where in a document each thing a check refused is.

    Args:
        error: What the check raised.

    Returns:
        The places, each of something the document holds: for a value that is not there, what
        should have held it. The empty place is the document itself.
    """
    refusals = error.errors(include_url=False, include_input=False, include_context=False)
    return frozenset(
        refusal["loc"][:-1]
        if refusal["type"] == MISSING_VALUE_ERROR or refusal["loc"][-1:] == (REFUSED_KEY_MARK,)
        else refusal["loc"]
        for refusal in refusals
    )


def _without_places(
    value: JsonValue, left_out_places: AbstractSet[FilePlace], own_place: FilePlace = ()
) -> JsonValue:
    """Return a value of a document without what is at some places in it.

    Args:
        value: The value.
        left_out_places: The places, in the document.
        own_place: The value's own.

    Returns:
        The value, those left out.
    """
    if isinstance(value, dict):
        return {
            name: _without_places(held_value, left_out_places, (*own_place, name))
            for name, held_value in value.items()
            if (*own_place, name) not in left_out_places
        }
    if isinstance(value, list):
        return [
            _without_places(held_value, left_out_places, (*own_place, index))
            for index, held_value in enumerate(value)
            if (*own_place, index) not in left_out_places
        ]
    return value
