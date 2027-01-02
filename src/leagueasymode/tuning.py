"""The hand-set thresholds, in one file the owner edits: `tuning.json`.

Every threshold the overlay was given by hand, not by a game's rules or a fit, lives in a rules
model beside the code it tunes, its value the model's default: when a callout comes and what it
needs (`inference/callouts.py`), what makes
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

A file an earlier version wrote whole holds every value that version had. The names that are gone
since (`RETIRED_NAMES`), and the defaults repaired since that nobody edited there
(`EARLIER_DEFAULTS`), are passed over, and the status page names them; the edits in it still count.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError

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
from leagueasymode.inference.you import YouRules
from leagueasymode.player_intel import LookupRules
from leagueasymode.roast.rules import RoastRules


class Tuning(BaseModel):
    """Every hand-set threshold, by the part of the overlay it tunes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    callouts: CalloutRules = Field(default_factory=CalloutRules)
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

# The values a published version had and none reads any more, as `part.name`. Any other unknown name
# is a misspelling. First those of the gold and the experience, estimated in another way since: a
# file that has one was written before the defaults below were repaired.
NAMES_FROM_BEFORE_THE_REPAIRS: Final = frozenset(
    {
        "experience.solo_rate",
        "experience.duo_rate",
        "experience.jungle_rate",
        "experience.prior_rate_uncertainty",
        "experience.measured_rate_uncertainty",
        "experience.measured_rate_weight",
        "gold.support_quest_stage_gold",
        "gold.support_quest_starts_at_seconds",
        "gold.support_quest_gold_per_second",
        "gold.support_item_gold_per_second",
        "gold.support_quest_item_gold",
        "gold.creep_gold_uncertainty",
        "gold.champion_gold_uncertainty",
        "gold.objective_gold_uncertainty",
        "gold.quest_gold_uncertainty",
        "gold.unseen_gold_per_second",
        "gold.unseen_gold_starts_at_seconds",
        "gold.tuning_gold_per_weight",
        "gold.tuning_bounds",
    }
)
# Then those of what the overlay shows no more since 2027-01: callouts that name an action, where
# a jungler is at 4:00, and what a hundred gold of armor buys.
RETIRED_NAMES: Final = NAMES_FROM_BEFORE_THE_REPAIRS | {
    "suggestions.shown_seconds",
    "suggestions.objective_window_seconds",
    "suggestions.shortest_usable_seconds",
    "suggestions.jungler_objective_seconds",
    "suggestions.fresh_buff_seconds",
    "callouts.jungle_four_minutes_from_seconds",
    "callouts.jungle_four_minutes_until_seconds",
    "you.gold_per_armor",
    "you.gold_per_magic_resist",
    "you.gold_per_health",
}
# The parts that held nothing else, which are gone with them.
RETIRED_PARTS: Final = frozenset(
    value_place.partition(".")[0] for value_place in RETIRED_NAMES
) - frozenset(Tuning.model_fields)
# What the published versions that had the first of those names wrote for values whose default is
# another now. In a file with one of them they are that version's, not the owner's: 2.55 times as
# wide a band was right for the experience estimated then, not for today's.
EARLIER_DEFAULTS: Final[Mapping[str, JsonValue]] = {
    "jungle_path.first_spawn_seconds": 90.0,
    "positions.moving_share": 0.8,
    "experience.starts_at_seconds": 90.0,
    "experience.band_width_scale": 2.55,
    "gold.passive_gold_rates": [[90.0, 2.1], [900.0, 2.3], [1500.0, 2.6]],
    "gold.lane_gold_per_creep": [[0.0, 18.5], [900.0, 20.1], [1500.0, 23.9]],
    "gold.jungle_gold_per_creep": [[0.0, 22.0]],
    "gold.turret_gold": [
        ["outer", 50.0, 250.0],
        ["inner", 25.0, 425.0],
        ["inhibitor", 25.0, 375.0],
        ["nexus", 0.0, 50.0],
    ],
    "gold.inhibitor_gold": 50.0,
    "gold.baron_gold": 300.0,
    "gold.leftover_mean_gold": 300.0,
    "gold.leftover_standard_deviation_gold": 175.0,
    "gold.band_width_scale": 1.7,
}
FILE_CONTENT: Final[TypeAdapter[JsonValue]] = TypeAdapter(JsonValue)


@dataclass(frozen=True)
class TuningFile:
    """What a tuning file sets, and what of it does not count."""

    # The defaults when there is no file, or it cannot be read.
    tuning: Tuning
    # What is wrong with the file, each problem as `place.in.file: problem`; None when nothing is.
    problem: str | None = None
    # The values of an earlier version that were passed over, as `part.name`.
    passed_over: tuple[str, ...] = ()


def load_tuning(tuning_path: Path) -> tuple[Tuning, str | None]:
    """Return the tuning a file sets, and what is wrong with the file if anything is.

    Args:
        tuning_path: The tuning file.

    Returns:
        The tuning, the defaults when there is no file or it cannot be read; and None, or each
        problem as `place.in.file: problem`, the places of the file where it went wrong.
    """
    tuning_file = read_tuning_file(tuning_path)
    return tuning_file.tuning, tuning_file.problem


def read_tuning_file(tuning_path: Path) -> TuningFile:
    """Return what a tuning file sets, what is wrong with it, and what of it was passed over.

    Args:
        tuning_path: The tuning file.

    Returns:
        The file as read.
    """
    try:
        # As bytes: a file saved in another encoding is then a problem of the file, said like
        # any other, where decoding it here would stop the engine at its start.
        file_bytes = tuning_path.read_bytes()
    except FileNotFoundError:
        return TuningFile(Tuning())
    except OSError as error:
        return TuningFile(Tuning(), problem=f"the file: {type(error).__name__}")
    try:
        file_content = FILE_CONTENT.validate_json(file_bytes)
        passed_over = _values_of_an_earlier_version(file_content)
        kept_content = _without_values(file_content, passed_over)
        return TuningFile(
            Tuning.model_validate_json(json.dumps(kept_content)), passed_over=passed_over
        )
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(place) for place in problem['loc']) or 'the file'}: {problem['type']}"
            for problem in error.errors(
                include_url=False, include_input=False, include_context=False
            )
        ]
        return TuningFile(Tuning(), problem="; ".join(problems))


def _values_of_an_earlier_version(file_content: JsonValue) -> tuple[str, ...]:
    """Return which values of a tuning file are an earlier version's, and not an edit.

    Args:
        file_content: The file's content.

    Returns:
        The values, as `part.name`: the names that are gone, and beside one from before the
        repairs the defaults of the version that had it.
    """
    if not isinstance(file_content, dict):
        return ()
    file_values = {
        f"{part_name}.{value_name}": value
        for part_name, part in file_content.items()
        if isinstance(part, dict)
        for value_name, value in part.items()
    }
    is_from_before_the_repairs = not NAMES_FROM_BEFORE_THE_REPAIRS.isdisjoint(file_values)
    return tuple(
        value_place
        for value_place, value in file_values.items()
        if value_place in RETIRED_NAMES
        or (
            is_from_before_the_repairs
            and value_place in EARLIER_DEFAULTS
            and value == EARLIER_DEFAULTS[value_place]
        )
    )


def _without_values(file_content: JsonValue, value_places: tuple[str, ...]) -> JsonValue:
    """Return a tuning file's content without some of its values.

    Args:
        file_content: The file's content.
        value_places: The values to leave out, as `part.name`.

    Returns:
        The rest, without a part all of whose values are left out, for it may be gone as well, and
        without one that is gone and was left empty.
    """
    if not isinstance(file_content, dict):
        return file_content
    kept_content = {
        part_name: {
            value_name: value
            for value_name, value in part.items()
            if f"{part_name}.{value_name}" not in value_places
        }
        if isinstance(part, dict)
        else part
        for part_name, part in file_content.items()
    }
    return {
        part_name: kept_part
        for part_name, kept_part in kept_content.items()
        if kept_part or (not file_content[part_name] and part_name not in RETIRED_PARTS)
    }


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


def passed_over_text(passed_over: tuple[str, ...]) -> str:
    """Return the words for the values of a tuning file that do not count.

    Args:
        passed_over: The values, as `part.name`.

    Returns:
        Such as "passed over, as an earlier version's: gold.tuning_bounds".
    """
    return f"passed over, as an earlier version's: {', '.join(passed_over)}"


def note_tuning(
    status: StatusBoard,
    tuning_path: Path,
    tuning: Tuning,
    problem: str | None,
    passed_over: tuple[str, ...] = (),
) -> None:
    """Say on the status page what the tuning file changed, or why it could not be read.

    Args:
        status: The status page's board.
        tuning_path: The tuning file.
        tuning: The tuning in use.
        problem: What is wrong with the file; None when nothing is.
        passed_over: The values of an earlier version in the file, which do not count.
    """
    path_text = status.path_text(tuning_path)
    if problem is not None:
        status.set_part(
            "tuning",
            "problem",
            f"{path_text} could not be read ({problem}); the hand-set values stand",
        )
        return
    passed_over_note = f"; {passed_over_text(passed_over)}" if passed_over else ""
    changed = changed_values(tuning)
    if not changed:
        status.set_part(
            "tuning", "ok", f"Hand-set values; none changed in {path_text}{passed_over_note}"
        )
        return
    value_word = "value" if len(changed) == 1 else "values"
    status.set_part(
        "tuning",
        "ok",
        f"{len(changed)} {value_word} changed in {path_text}: {', '.join(changed)}"
        f"{passed_over_note}",
    )
