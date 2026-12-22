"""The files of the player's choices, read and saved without losing what this build does not take.

The preferences, the layout, the friends list and Claude's take's settings are each kept in a file
of its own, which another build may have written, or the player by hand. A name this build does not
know, as after going back to an older one, or a value it refuses is left out, and the rest of the
file stands. What was left out stays in the file when a choice is saved, so that the newer build
finds it again.
"""

import logging
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, JsonValue, ValidationError

from leagueasymode.atomic_write import write_whole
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
    taken_part = _taken_part(
        choices_model,
        JSON_VALUE_ADAPTER.validate_json(choices_path.read_bytes()),
        takes_part_of_the_values=takes_part_of_the_values,
    )
    if taken_part.left_out_names:
        logger.warning(
            "left out what this build does not take in %s: %s",
            choices_path,
            ", ".join(taken_part.left_out_names),
        )
    return taken_part.choices


def save_choices(choices_path: Path, choices: BaseModel) -> None:
    """Keep the choices, replacing the file whole but for what this build does not take in it.

    What `load_choices` leaves out of the file is written back as it is, for the build that knows
    it, unless the player has since chosen something in its place.

    Args:
        choices_path: The file.
        choices: The choices.
    """
    new_document: JsonValue = choices.model_dump(mode="json")
    write_whole(
        choices_path,
        JSON_VALUE_ADAPTER.dump_json(
            _with_what_was_left_out(new_document, type(choices), choices_path), indent=2
        )
        + b"\n",
    )


@dataclass(frozen=True)
class _TakenPart[Choices: BaseModel]:
    """What this build takes of a file: as choices, as it stands in the file, and what it leaves."""

    choices: Choices
    document: JsonValue
    left_out_names: tuple[str, ...]


def _taken_part[Choices: BaseModel](
    choices_model: type[Choices],
    document: JsonValue,
    *,
    takes_part_of_the_values: bool = True,
    left_out_names: tuple[str, ...] = (),
) -> _TakenPart[Choices]:
    """Return what this build takes of a file's document, leaving out each thing it refuses.

    Args:
        choices_model: What the file holds, such as the preferences.
        document: What the file holds, as it was read, or what is left of it.
        takes_part_of_the_values: Whether a refused value is left out like an unknown name.
        left_out_names: What was left out of the document already.

    Returns:
        What it takes.

    Raises:
        ValidationError: If the document as a whole is refused, as a list is, or for a value that
            is not to be left out.
    """
    try:
        return _TakenPart(choices_model.model_validate(document), document, left_out_names)
    except ValidationError as error:
        refused_places = _refused_places(error)
        has_refused_value = any(
            refusal["type"] != UNKNOWN_NAME_ERROR for refusal in error.errors(include_url=False)
        )
        if () in refused_places or (has_refused_value and not takes_part_of_the_values):
            raise
    refused_names = sorted(".".join(map(str, place)) for place in refused_places)
    # Again, since a widget's place with one of its two shares left out is refused in its turn.
    return _taken_part(
        choices_model,
        _without_places(document, refused_places),
        takes_part_of_the_values=takes_part_of_the_values,
        left_out_names=(*left_out_names, *refused_names),
    )


def _with_what_was_left_out(
    new_document: JsonValue, choices_model: type[BaseModel], choices_path: Path
) -> JsonValue:
    """Return choices about to be saved with what this build does not take of the file they replace.

    Args:
        new_document: The choices, as they would be written.
        choices_model: What the file holds, such as the preferences.
        choices_path: The file.

    Returns:
        The document to write: the new one alone when there is no file, or none that can be read.
    """
    try:
        file_document = JSON_VALUE_ADAPTER.validate_json(choices_path.read_bytes())
        taken_part = _taken_part(choices_model, file_document)
    except (OSError, ValidationError):
        return new_document
    return _merged(new_document, file_document, taken_part.document)


def _merged(new_value: JsonValue, file_value: JsonValue, taken_value: JsonValue) -> JsonValue:
    """Return a value about to be saved with what was left out of the one it replaces.

    Args:
        new_value: The value about to be saved.
        file_value: The one in the file.
        taken_value: What this build takes of that one.

    Returns:
        The new value; a name or a list's entry that was left out, and that the new value does not
        hold, is added after its own.
    """
    if (
        isinstance(new_value, dict)
        and isinstance(file_value, dict)
        and isinstance(taken_value, dict)
    ):
        return {
            **{
                name: _merged(held_value, file_value[name], taken_value[name])
                if name in taken_value
                else held_value
                for name, held_value in new_value.items()
            },
            **{
                name: held_value
                for name, held_value in file_value.items()
                if name not in taken_value and name not in new_value
            },
        }
    if (
        isinstance(new_value, list)
        and isinstance(file_value, list)
        and isinstance(taken_value, list)
    ):
        return [
            *new_value,
            *(
                held_value
                for held_value in file_value
                if held_value not in taken_value and held_value not in new_value
            ),
        ]
    return new_value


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
