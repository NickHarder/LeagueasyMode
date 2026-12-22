"""The hand-set thresholds, in one file the owner edits: `tuning.json`.

Every threshold the overlay was given by hand, not by a game's rules or a fit, lives in a rules
model beside the code it tunes, its value the model's default: when a callout comes and what it
needs (`inference/callouts.py`), the suggestions' windows (`inference/suggestions.py`), what makes
a main or a one-trick (`inference/intel.py`), whom the lookups read timelines for
(`player_intel.py`), the jungle path's camp timings and weights (`inference/jungle_path.py`), the
positions' (`inference/positions.py`), and the estimators' priors and the season's numbers that
recordings will correct: experience rates, dragon timings, trips to base, gold, the monsters'
health and Smite's damage, the build path's weights, the You panel's thresholds, and the roast's
(`roast/rules.py`): the lane thresholds, the verdict's counts and the chat line's length, and how
many unanswered polls end a game (`game_api.py`). This module gathers them under one name each.

`tuning.json` in the application's directory (`LEAGUEASYMODE_TUNING` moves it) names only what it
changes; anything it leaves out keeps its default. `leagueasymode tuning` prints every value the
engine would use, and `leagueasymode tuning --write` writes them all to the file, to edit, when
there is no file yet. The engine reads the file when it starts, so an edit takes effect the next
time the app opens. A file that cannot be read (a misspelled name, a value of the wrong kind, not
JSON at all) changes nothing, and the status page says where it went wrong.
"""

from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from leagueasymode.atomic_write import write_whole
from leagueasymode.engine_status import StatusBoard
from leagueasymode.game_api import PollingRules
from leagueasymode.inference.backs import BackRules
from leagueasymode.inference.build_path import BuildRules
from leagueasymode.inference.callouts import CalloutRules
from leagueasymode.inference.contests import ContestRules
from leagueasymode.inference.experience import ExperienceRules, SwiftplayExperienceRules
from leagueasymode.inference.gold import GoldRules, SwiftplayGoldRules
from leagueasymode.inference.intel import IntelRules
from leagueasymode.inference.jungle_path import CampRules
from leagueasymode.inference.objectives import DragonRules
from leagueasymode.inference.positions import PositionRules
from leagueasymode.inference.suggestions import SuggestionRules
from leagueasymode.inference.you import YouRules
from leagueasymode.player_intel import LookupRules
from leagueasymode.roast.rules import RoastRules


class Tuning(BaseModel):
    """Every hand-set threshold, by the part of the overlay it tunes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    callouts: CalloutRules = Field(default_factory=CalloutRules)
    suggestions: SuggestionRules = Field(default_factory=SuggestionRules)
    intel: IntelRules = Field(default_factory=IntelRules)
    lookups: LookupRules = Field(default_factory=LookupRules)
    jungle_path: CampRules = Field(default_factory=CampRules)
    positions: PositionRules = Field(default_factory=PositionRules)
    experience: ExperienceRules = Field(default_factory=ExperienceRules)
    swiftplay_experience: SwiftplayExperienceRules = Field(default_factory=SwiftplayExperienceRules)
    dragon: DragonRules = Field(default_factory=DragonRules)
    backs: BackRules = Field(default_factory=BackRules)
    gold: GoldRules = Field(default_factory=GoldRules)
    swiftplay_gold: SwiftplayGoldRules = Field(default_factory=SwiftplayGoldRules)
    contests: ContestRules = Field(default_factory=ContestRules)
    build_path: BuildRules = Field(default_factory=BuildRules)
    you: YouRules = Field(default_factory=YouRules)
    roast: RoastRules = Field(default_factory=RoastRules)
    polling: PollingRules = Field(default_factory=PollingRules)


DEFAULT_TUNING: Final = Tuning()


def load_tuning(tuning_path: Path) -> tuple[Tuning, str | None]:
    """Return the tuning a file sets, and what is wrong with the file if anything is.

    Args:
        tuning_path: The tuning file.

    Returns:
        The tuning, the defaults when there is no file or it cannot be read; and None, or each
        problem as `place.in.file: problem`, the places of the file where it went wrong.
    """
    try:
        # As bytes: a file saved in another encoding is then a problem of the file, said like
        # any other, where decoding it here would stop the engine at its start.
        file_bytes = tuning_path.read_bytes()
    except FileNotFoundError:
        return Tuning(), None
    except OSError as error:
        return Tuning(), f"the file: {type(error).__name__}"
    try:
        return Tuning.model_validate_json(file_bytes), None
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(place) for place in problem['loc']) or 'the file'}: {problem['type']}"
            for problem in error.errors(
                include_url=False, include_input=False, include_context=False
            )
        ]
        return Tuning(), "; ".join(problems)


def changed_values(tuning: Tuning) -> list[str]:
    """Return each value a tuning changes from its default, as `part.name`.

    Args:
        tuning: The tuning.

    Returns:
        The values' names, in the order the parts and their values are written.
    """
    defaults = Tuning()
    return [
        f"{part_name}.{value_name}"
        for part_name in Tuning.model_fields
        for value_name in type(getattr(defaults, part_name)).model_fields
        if getattr(getattr(tuning, part_name), value_name)
        != getattr(getattr(defaults, part_name), value_name)
    ]


def write_tuning(tuning_path: Path, tuning: Tuning) -> None:
    """Write every value of a tuning to a file, whole or not at all.

    Args:
        tuning_path: The tuning file.
        tuning: The tuning.
    """
    write_whole(tuning_path, tuning.model_dump_json(indent=2) + "\n")


def note_tuning(
    status: StatusBoard, tuning_path: Path, tuning: Tuning, problem: str | None
) -> None:
    """Say on the status page what the tuning file changed, or why it could not be read.

    Args:
        status: The status page's board.
        tuning_path: The tuning file.
        tuning: The tuning in use.
        problem: What is wrong with the file; None when nothing is.
    """
    path_text = status.path_text(tuning_path)
    if problem is not None:
        status.set_part(
            "tuning",
            "problem",
            f"{path_text} could not be read ({problem}); the hand-set values stand",
        )
        return
    changed = changed_values(tuning)
    if not changed:
        status.set_part("tuning", "ok", f"Hand-set values; none changed in {path_text}")
        return
    value_word = "value" if len(changed) == 1 else "values"
    status.set_part(
        "tuning",
        "ok",
        f"{len(changed)} {value_word} changed in {path_text}: {', '.join(changed)}",
    )
