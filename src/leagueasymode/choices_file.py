"""Reading a file of the player's choices without losing them all to one this build does not take.

The preferences, the layout, the friends list and Claude's take's settings are each kept in a file
of its own, which another build may have written, or the player by hand. A name this build does not
know, as after going back to an older one, or a value it refuses is left out, and the rest of the
file stands.
"""

import logging
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Final

from pydantic import BaseModel, JsonValue, ValidationError

from leagueasymode.game_api import JSON_VALUE_ADAPTER

# Where something is in a file: the names and list places that lead to it, from the outside in.
type FilePlace = tuple[int | str, ...]

# What pydantic calls a value that is not there and a name it does not know, and what it puts
# after a dict's refused key.
MISSING_VALUE_ERROR: Final = "missing"
UNKNOWN_NAME_ERROR: Final = "extra_forbidden"
REFUSED_KEY_MARK: Final = "[key]"

logger = logging.getLogger(__name__)


def load_choices[Choices: BaseModel](
    choices_model: type[Choices], choices_path: Path, *, takes_part_of_the_values: bool = True
) -> Choices:
    """Return the choices a file holds, without those this build does not take.

    The file's bytes are parsed as they are, so one that is not UTF-8 is unreadable like a cut
    one, not an error of its own.

    Args:
        choices_model: What the file holds, such as the preferences.
        choices_path: The file.
        takes_part_of_the_values: Whether a value the model refuses is left out like a name it
            does not know; False to refuse the file for it.

    Returns:
        The choices.

    Raises:
        OSError: If the file is missing or cannot be read.
        ValidationError: If it is not JSON, holds no choices by name, or holds a value that is
            refused and not to be left out.
    """
    return _taken_choices(
        choices_model,
        JSON_VALUE_ADAPTER.validate_json(choices_path.read_bytes()),
        choices_path,
        takes_part_of_the_values=takes_part_of_the_values,
    )


def _taken_choices[Choices: BaseModel](
    choices_model: type[Choices],
    document: JsonValue,
    choices_path: Path,
    *,
    takes_part_of_the_values: bool,
) -> Choices:
    """Return the choices in what a file holds, leaving out each one that is refused.

    Args:
        choices_model: What the file holds, such as the preferences.
        document: What the file holds, as it was read.
        choices_path: The file, for the log.
        takes_part_of_the_values: Whether a refused value is left out like an unknown name.

    Returns:
        The choices.

    Raises:
        ValidationError: If the document as a whole is refused, as a list is, or for a value that
            is not to be left out.
    """
    try:
        return choices_model.model_validate(document)
    except ValidationError as error:
        refused_places = _refused_places(error)
        has_refused_value = any(
            refusal["type"] != UNKNOWN_NAME_ERROR for refusal in error.errors(include_url=False)
        )
        if () in refused_places or (has_refused_value and not takes_part_of_the_values):
            raise
    logger.warning(
        "left out what this build does not take in %s: %s",
        choices_path,
        ", ".join(sorted(".".join(map(str, place)) for place in refused_places)),
    )
    # Again, since a widget's place with one of its two shares left out is refused in its turn.
    return _taken_choices(
        choices_model,
        _without_places(document, refused_places),
        choices_path,
        takes_part_of_the_values=takes_part_of_the_values,
    )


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
