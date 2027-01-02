"""Write what each champion usually deals to champions, physical and magic (`their_damage.py`).

Recordings hold the match history of everyone in them: what each champion did in some thousands of
finished games, by Riot's own count at the end of each. This averages it by champion and map, and
writes averages only: no player, no game, and no count of anyone's. The games the recordings are of
are left out, so that `leagueasymode score` judges the line on games it was not made from. Run it
again on newer recordings when champions are added or changed:

    uv run python scripts/make_champion_damage.py <recordings, or folders of them>
"""

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Final

from pydantic import JsonValue, ValidationError

from leagueasymode.inference.their_damage import ChampionDamage, DamageMap
from leagueasymode.match_history import entries_on_page
from leagueasymode.past_games import MATCH_HISTORY_PATH_PREFIX, TAUGHT_QUEUE_IDS
from leagueasymode.patch_data import CHAMPION_SUMMARY_PATH
from leagueasymode.player_intel import ARAM_MAYHEM_QUEUE_IDS
from leagueasymode.recording.file_format import ClientResource
from leagueasymode.recording.reader import iter_recording_lines
from leagueasymode.scoring import GAME_DETAILS_PATH_PREFIX, GameDetails

OUTPUT_PATH: Final = (
    Path(__file__).resolve().parents[1] / "src/leagueasymode/inference/champion_damage.json"
)
ARAM_QUEUE_ID: Final = 450
QUEUE_IDS: Final[Mapping[DamageMap, frozenset[int]]] = {
    "howling_abyss": ARAM_MAYHEM_QUEUE_IDS | {ARAM_QUEUE_ID},
    "summoners_rift": TAUGHT_QUEUE_IDS,
}
# A shorter one was given up early, and its damage is that of the first fights.
SHORTEST_GAME_SECONDS: Final = 600
# With fewer games of a champion on a map, those on both maps count; with fewer on both, none.
FEWEST_GAMES: Final = 3
SECONDS_PER_MINUTE: Final = 60.0
WORKER_COUNT: Final = 3

# When a game was made, how long it ran, and which participant this was.
type LineKey = tuple[int, int, int]


@dataclass(frozen=True)
class DamageLine:
    """What one champion dealt to champions in one finished game, a minute of it."""

    champion_id: int
    queue_id: int
    physical_per_minute: float
    magic_per_minute: float


@dataclass(frozen=True)
class RecordingDamage:
    """What one recording says: lines by who and when, its own games, and the champions' names."""

    lines: Mapping[LineKey, DamageLine]
    own_games: frozenset[tuple[int, int]]
    alias_by_id: Mapping[int, str]


def damage_in(recording_path: Path) -> RecordingDamage:
    """Return every champion's damage in the finished games a recording knows of.

    Args:
        recording_path: The recording.

    Returns:
        Its lines, its own games and the champions' names.
    """
    answers = [
        record
        for record in iter_recording_lines(recording_path, holding=b'"client_resource"')
        if isinstance(record, ClientResource)
    ]
    pages = [
        answer.payload for answer in answers if answer.path.startswith(MATCH_HISTORY_PATH_PREFIX)
    ]
    own_details = [
        answer.payload for answer in answers if answer.path.startswith(GAME_DETAILS_PATH_PREFIX)
    ]
    summaries = [answer.payload for answer in answers if answer.path == CHAMPION_SUMMARY_PATH]
    return RecordingDamage(
        lines=dict(
            line
            for page in pages
            for entry in entries_on_page(page) or []
            for line in _lines_of(entry)
        ),
        own_games=frozenset(
            (created, duration)
            for details in own_details
            if isinstance(details, dict)
            and isinstance(created := details.get("gameCreation"), int)
            and isinstance(duration := details.get("gameDuration"), int)
        ),
        alias_by_id={
            champion_id: alias
            for summary in summaries
            if isinstance(summary, list)
            for champion in summary
            if isinstance(champion, dict)
            and isinstance(champion_id := champion.get("id"), int)
            and isinstance(alias := champion.get("alias"), str)
        },
    )


def _lines_of(entry: JsonValue) -> Iterator[tuple[LineKey, DamageLine]]:
    """Yield what each participant a history names dealt in one game.

    Args:
        entry: The game, as the history lists it.

    Yields:
        A key for each participant and their damage; none for a game that is too short, of
        another kind, or not worded as one.
    """
    if not isinstance(entry, dict):
        return
    created, duration = entry.get("gameCreation"), entry.get("gameDuration")
    if not isinstance(created, int) or not isinstance(duration, int):
        return
    try:
        game = GameDetails.model_validate(entry)
    except ValidationError:
        return
    is_counted_queue = any(game.queue_id in queue_ids for queue_ids in QUEUE_IDS.values())
    if not is_counted_queue or duration <= SHORTEST_GAME_SECONDS:
        return
    minutes = duration / SECONDS_PER_MINUTE
    for participant in game.participants:
        yield (
            (created, duration, participant.participant_id),
            DamageLine(
                champion_id=participant.champion_id,
                queue_id=game.queue_id,
                physical_per_minute=participant.stats.physical_damage_to_champions / minutes,
                magic_per_minute=participant.stats.magic_damage_to_champions / minutes,
            ),
        )


def usual_damage(
    lines: Iterable[DamageLine], alias_by_id: Mapping[int, str]
) -> dict[DamageMap, dict[str, ChampionDamage]]:
    """Return each champion's average damage a minute on each map.

    Args:
        lines: What each champion dealt, a line a game.
        alias_by_id: The champions' names.

    Returns:
        By map, then by champion: the map's own games where there are enough, both maps' where
        there are not, and no champion with too few on both.
    """
    lines_by_champion: defaultdict[str, list[DamageLine]] = defaultdict(list)
    for line in lines:
        if line.champion_id in alias_by_id:
            lines_by_champion[alias_by_id[line.champion_id]].append(line)
    return {
        damage_map: {
            alias: _average(on_the_map if len(on_the_map) >= FEWEST_GAMES else everywhere)
            for alias, everywhere in sorted(lines_by_champion.items())
            if len(everywhere) >= FEWEST_GAMES
            for on_the_map in [[line for line in everywhere if line.queue_id in queue_ids]]
        }
        for damage_map, queue_ids in QUEUE_IDS.items()
    }


def _average(lines: list[DamageLine]) -> ChampionDamage:
    """Return the average of a champion's games.

    Args:
        lines: The games, one at least.

    Returns:
        Their damage a minute.
    """
    return ChampionDamage(
        physical=fmean(line.physical_per_minute for line in lines),
        magic=fmean(line.magic_per_minute for line in lines),
    )


def main(arguments: list[str]) -> int:
    """Read the recordings and write the table.

    Args:
        arguments: The command's arguments.

    Returns:
        The exit code: 1 when the recordings hold no finished game.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", nargs="+", type=Path, help="recordings, or folders of them")
    options = parser.parse_args(arguments)
    recording_paths = [
        recording_path
        for path in options.recordings
        for recording_path in (sorted(path.glob("*.jsonl.xz")) if path.is_dir() else [path])
    ]
    with ProcessPoolExecutor(WORKER_COUNT) as workers:
        recordings = list(workers.map(damage_in, recording_paths))
    own_games = frozenset().union(*(recording.own_games for recording in recordings))
    lines = {
        key: line
        for recording in recordings
        for key, line in recording.lines.items()
        if key[:2] not in own_games
    }
    if not lines:
        sys.stderr.write("these recordings hold no finished game; nothing written\n")
        return 1
    alias_by_id = {
        champion_id: alias
        for recording in recordings
        for champion_id, alias in recording.alias_by_id.items()
    }
    damage_by_map = usual_damage(lines.values(), alias_by_id)
    rows_by_map = {
        damage_map: ",\n".join(
            f"    {json.dumps(alias)}: "
            + json.dumps({"physical": round(damage.physical), "magic": round(damage.magic)})
            for alias, damage in damage_by_champion.items()
        )
        for damage_map, damage_by_champion in damage_by_map.items()
    }
    maps_text = ",\n".join(
        f'  "{damage_map}": {{\n{rows}\n  }}' for damage_map, rows in rows_by_map.items()
    )
    OUTPUT_PATH.write_text(f"{{\n{maps_text}\n}}\n", encoding="utf-8")
    counts_text = ", ".join(
        f"{len(damage_by_champion)} champions on {damage_map}"
        for damage_map, damage_by_champion in damage_by_map.items()
    )
    sys.stdout.write(f"{len(lines)} lines of finished games: {counts_text}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
