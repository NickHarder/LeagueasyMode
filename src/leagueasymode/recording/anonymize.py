"""Make a copy of a recording in which no player, account or match can be identified.

Only an anonymized copy goes into the repository. Every Riot ID, summoner name, PUUID, account or
summoner number and game id is replaced with a pseudonym, the same one wherever it appears: the
player listed first in the game is `Player 1` everywhere, whether in the scoreboard, the kill feed
or the League client's answers. A whole number is an identity only where the game writes one, under
the fields of `NUMBER_ID_FIELDS`: anywhere else it is a statistic and stays as it is, whatever it
equals. Zero and below are no one's number (match history gives every other player an account
number of 0), so they are never replaced. Game content (champion, item, rune and spell names and
their texts) is never touched, so a player who chose a champion's name as their own does not rename
the champion.

The game hides every other player behind their champion's name: their `riotId` is `#`, and their
`summonerName` and their name in the kill feed are the champion's. A champion's name there is not a
player's, so it is neither collected nor replaced. Only the game's own answers do that: in the
League client's (the end-of-game block's `summonerName`), the same letters are the player's own
name, and are replaced. A name is replaced whole only where a player's name is written
(`NAME_FIELDS`, `EVENT_NAME_FIELDS`), never under any other key, so a champion's alias, a skin's
name or an item's required champion stays what it was.

A token (a JWT) names the game and the account in base64, where no search finds them: a string that
is one is blanked wherever it stands, and one left inside other text counts as an identity.

The copy fails closed: after replacing, every string is searched again for every identity, and one
found anywhere stops the copy before anything is written. A field this module does not know yet
then has to be added here, rather than slipping through. Names are not searched for in what Riot
writes about the game (`GAME_CONTENT_FIELDS`, and the client's game files), which is the same for
everyone; a PUUID, a token and a long number are, as Riot's words hold no player's, and a field not
known yet may be called `id` as an item's is. A player called like a champion is not searched for at
all, as nothing tells the two apart in a text: their name is replaced where names are written, and
only there.

The recording is read several times: to find the identities, then to write the copy. One still being
written is read as it stood at the start (`_as_it_stands`), so that no line reaches the copy which
the readings that find the identities did not see.
"""

import contextlib
import logging
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from leagueasymode.recording.file_format import (
    COMPRESSED_SUFFIX,
    PLAIN_SUFFIX,
    ClientResource,
    RecordingEnded,
    RecordingFormatError,
    RecordingLine,
    RecordingStarted,
    SnapshotDelta,
    SnapshotKeyframe,
)
from leagueasymode.recording.reader import changed_payload, iter_recording_lines
from leagueasymode.recording.writer import RecordingWriter

logger = logging.getLogger(__name__)

# Fields that hold a player's name, alone or as a Riot ID (`name#tag`).
NAME_FIELDS: Final = frozenset(
    {"summonerName", "riotId", "riotIdGameName", "gameName", "summonerInternalName"}
)
# Of those, the fields in which the game writes the champion's name for a player whose own name it
# hides. A champion's name there is not a player's.
SUMMONER_NAME_FIELDS: Final = frozenset({"summonerName", "summonerInternalName"})
# The fields of the game's events that name a player, by Riot name or, when hidden, by champion.
EVENT_NAME_FIELDS: Final = frozenset({"KillerName", "VictimName", "Assisters", "Acer", "Recipient"})
TAG_LINE_FIELDS: Final = frozenset({"riotIdTagLine", "tagLine"})
# Where a player's champion is written, at any depth: the shown name.
CHAMPION_NAME_FIELD: Final = "championName"
# The client's champion summary, a list of champions, and champion files, a champion each: the
# champion's shown name and alias are at the top of each. Below them a file names the skins,
# chromas and abilities, which are no champion's name, and which a player may be called like.
CHAMPION_DATA_PATH_PATTERN: Final = re.compile(r"/champion-summary\.json|/champions/\d+\.json")
CHAMPION_DATA_NAME_FIELDS: Final = ("name", "alias")
# The client's files about the game itself, the same for every player: they name none.
GAME_DATA_PATH_PREFIX: Final = "/lol-game-data/"
PUUID_FIELDS: Final = frozenset({"puuid"})
NUMBER_ID_FIELDS: Final = frozenset(
    {"summonerId", "accountId", "currentAccountId", "gameId", "matchId", "reportGameId"}
)
# The gameflow session's game server address and the key to spectate the game: no one's name, but
# per-game values the copy has no use for (audit DQ-08). Their values become "" or 0.
SESSION_SECRET_FIELDS: Final = frozenset(
    {"serverIp", "serverPort", "observerServerIp", "observerServerPort", "spectatorKey"}
)
# The end-of-game block's chat token and chat password, which is that token. Blanked as well.
CHAT_TOKEN_FIELDS: Final = frozenset({"jwt", "multiUserChatPassword"})
# A JSON Web Token: three base64url parts, the first a JSON object's (`{"` is `eyJ`). Its payload
# is not readable text, so no search for a name finds what it holds: the real game's id, the
# region and the account. A string that is one is blanked; one inside other text is a leak.
JWT_PATTERN: Final = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
# What a leak is said to be. An error or a log names the kind of value and where it is, never the
# value: on a raw recording that would print a real name or number.
NAME_LEAK: Final = "a player's name"
PUUID_LEAK: Final = "a PUUID"
NUMBER_LEAK: Final = "an account, summoner or game number"
JWT_LEAK: Final = "a JWT"
# Shown in place of a pointer when a key on the way is itself an identity.
HIDDEN_POINTER: Final = "(a place whose own name holds it)"
MOST_LEAKS_SHOWN: Final = 5
# Text that Riot writes about the game itself. It is not changed, nor searched for a name: a
# champion called like a player is still that champion.
GAME_CONTENT_FIELDS: Final = frozenset(
    {
        "championName",
        "rawChampionName",
        "skinName",
        "rawSkinName",
        "displayName",
        "rawDisplayName",
        "description",
        "rawDescription",
        "name",
        "id",
        "DragonType",
        "TurretKilled",
        "InhibKilled",
    }
)
# Which anonymizer a copy was made by. Raised when a change makes the copies already sent worth
# making again, for `leagueasymode resend` to replace them: 2 keeps the zeros and the champions'
# names that 1 damaged.
ANONYMIZER_VERSION: Final = 2
TAG_LINE_PSEUDONYM: Final = "ANON"
NAME_PSEUDONYM_PREFIX: Final = "Player "
PUUID_PSEUDONYM_PREFIX: Final = "anonymous-puuid-"
# How a copy is told from a recording: by what only this module writes. A PUUID's pseudonym, as a
# value or in a client path, and a Riot ID made of a name's pseudonym and the tag line's.
RIOT_ID_FIELD: Final = "riotId"
PUUID_PSEUDONYM_PATTERN: Final = re.compile(rf"{PUUID_PSEUDONYM_PREFIX}\d+")
RIOT_ID_PSEUDONYM_PATTERN: Final = re.compile(rf"{NAME_PSEUDONYM_PREFIX}\d+#{TAG_LINE_PSEUDONYM}")
# Shorter names are replaced where they stand alone, but not searched for inside other text, where
# two or three letters would match by chance.
SHORTEST_SEARCHED_NAME_LENGTH: Final = 4
# A number this long is an account, summoner or game id wherever it appears, in a path included.
SHORTEST_SEARCHED_NUMBER_DIGITS: Final = 6
# Every whole run of digits long enough to be one. Each run found is looked up among the ids, so a
# text is searched once however many ids there are (a real game holds about 200).
LONG_NUMBER_PATTERN: Final = re.compile(rf"\d{{{SHORTEST_SEARCHED_NUMBER_DIGITS},}}")
ALL_PLAYERS_KEY: Final = "allPlayers"


class IdentityLeakError(Exception):
    """An identity is still in a recording after anonymizing it, so no copy was written."""


class AlreadyAnonymizedError(Exception):
    """The file is an anonymized copy already; a copy is made from a recording, not from a copy."""


class CopyOverSourceError(Exception):
    """The copy would take the place of the recording it is made from, so none is made."""


class CopyStoppedError(Exception):
    """A stop was requested while a copy was being made, so none was written."""


@dataclass
class IdentityMap:
    """Each identity found in a recording, and the pseudonym that replaces it.

    What a string becomes, and what is left in it, is worked out once and kept: a recording holds
    some five million strings, of which about nine thousand differ, because each answer of the
    game repeats nearly all of the one before. Adding an identity forgets what was kept.
    """

    name_pseudonyms: dict[str, str] = field(default_factory=dict)
    tag_lines: set[str] = field(default_factory=set)
    puuid_pseudonyms: dict[str, str] = field(default_factory=dict)
    number_pseudonyms: dict[int, int] = field(default_factory=dict)
    # Every champion's name and alias the recording holds: never a player's name where the game's
    # answers write a champion for a hidden player, and never searched for inside other text.
    champion_names: frozenset[str] = frozenset()
    # The numbers of `number_pseudonyms` long enough to be searched for inside text, as written.
    searched_number_pseudonyms: dict[str, str] = field(default_factory=dict, init=False)
    # What was worked out for each string: with its identities replaced and as a value, each by
    # the key it sits under and whether the game wrote it; and the kinds of identity left in it.
    _known_replacements: dict[tuple[str, str | None, bool], str] = field(
        default_factory=dict, init=False, repr=False
    )
    _known_values: dict[tuple[str, str | None, bool], str] = field(
        default_factory=dict, init=False, repr=False
    )
    _known_leaks: dict[str, list[str]] = field(default_factory=dict, init=False, repr=False)
    # Where a name left in the copy was logged already: each answer of the game repeats it.
    logged_leaks: set[tuple[str, str]] = field(default_factory=set, init=False, repr=False)

    def add_player_name(self, name_or_riot_id: str) -> None:
        """Give a player's name a pseudonym, the next free one, unless it has one.

        Args:
            name_or_riot_id: A name, or a Riot ID whose tag line is noted as well.
        """
        game_name, separator, tag_line = name_or_riot_id.partition("#")
        if not game_name:
            return
        if game_name not in self.name_pseudonyms:
            self.name_pseudonyms[game_name] = (
                f"{NAME_PSEUDONYM_PREFIX}{len(self.name_pseudonyms) + 1}"
            )
            self._forget_known_strings()
        if separator:
            self.add_tag_line(tag_line)

    def add_tag_line(self, tag_line: str) -> None:
        """Note a Riot ID's tag line, which one pseudonym stands for whoever has it.

        Args:
            tag_line: The tag line, without its `#`; empty for none.
        """
        if tag_line and tag_line not in self.tag_lines:
            self.tag_lines.add(tag_line)
            self._forget_known_strings()

    def add_puuid(self, puuid: str) -> None:
        """Give a PUUID a pseudonym, unless it has one.

        Args:
            puuid: The PUUID.
        """
        if puuid and puuid not in self.puuid_pseudonyms:
            self.puuid_pseudonyms[puuid] = (
                f"{PUUID_PSEUDONYM_PREFIX}{len(self.puuid_pseudonyms) + 1}"
            )
            self._forget_known_strings()

    def add_number(self, number_id: int) -> None:
        """Give an account, summoner or game number a pseudonym, unless it has one.

        Zero and below stand for "no number": match history gives every other player an account
        number of 0. Such a value identifies no one, so it gets no pseudonym and stays as it is.

        Args:
            number_id: The number.
        """
        if number_id > 0 and number_id not in self.number_pseudonyms:
            pseudonym_number = len(self.number_pseudonyms) + 1
            self.number_pseudonyms[number_id] = pseudonym_number
            if self.is_searched_number(number_id):
                self.searched_number_pseudonyms[str(number_id)] = str(pseudonym_number)
            self._forget_known_strings()

    def _forget_known_strings(self) -> None:
        """Forget what was worked out for each string, which a new identity may change."""
        self._known_replacements.clear()
        self._known_values.clear()
        self._known_leaks.clear()

    def value_in_copy(self, text: str, field_name: str | None, *, is_live_answer: bool) -> str:
        """Return what a string of a JSON value becomes in the copy.

        Args:
            text: The string.
            field_name: The key it sits under, or None at the top.
            is_live_answer: Whether the string is in one of the game's own answers.

        Returns:
            Nothing for a token, the string itself for what Riot writes about the game, and any
            other string with its identities replaced.
        """
        known_value = self._known_values.get((text, field_name, is_live_answer))
        if known_value is not None:
            return known_value
        if JWT_PATTERN.fullmatch(text.strip()) is not None:
            copied_value = ""
        elif field_name in GAME_CONTENT_FIELDS:
            copied_value = text
        else:
            copied_value = self.replace_text(text, field_name, is_live_answer=is_live_answer)
        self._known_values[text, field_name, is_live_answer] = copied_value
        return copied_value

    def replace_text(
        self, text: str, field_name: str | None = None, *, is_live_answer: bool = False
    ) -> str:
        """Return a string with every identity in it replaced.

        A whole Riot ID is replaced wherever it stands. A whole name is replaced only where a
        player's name is written, and a whole tag line only where a tag line is: under any other
        key the same letters are game content, such as a champion's alias. Inside longer text,
        PUUIDs and long numbers are replaced; names are not, so that the leak search catches them
        instead of a guess at where one starts.

        Args:
            text: The string.
            field_name: The key the string sits under; None for a key itself, a path or the top.
            is_live_answer: Whether the string is in one of the game's own answers.

        Returns:
            The string with its identities replaced.
        """
        known_replacement = self._known_replacements.get((text, field_name, is_live_answer))
        if known_replacement is not None:
            return known_replacement
        replaced_text = self._replacement_of(text, field_name, is_live_answer=is_live_answer)
        self._known_replacements[text, field_name, is_live_answer] = replaced_text
        return replaced_text

    def _replacement_of(self, text: str, field_name: str | None, *, is_live_answer: bool) -> str:
        """Work out what `replace_text` returns.

        Args:
            text: The string.
            field_name: The key the string sits under; None for a key itself, a path or the top.
            is_live_answer: Whether the string is in one of the game's own answers.

        Returns:
            The string with its identities replaced.
        """
        game_name, separator, tag_line = text.partition("#")
        if separator and game_name in self.name_pseudonyms and tag_line in self.tag_lines:
            return f"{self.name_pseudonyms[game_name]}#{TAG_LINE_PSEUDONYM}"
        if self.is_player_name_at(text, field_name, is_live_answer=is_live_answer):
            return self.name_pseudonyms[text]
        if field_name in TAG_LINE_FIELDS and text in self.tag_lines:
            return TAG_LINE_PSEUDONYM
        replaced_text = text
        for puuid, pseudonym in self.puuid_pseudonyms.items():
            replaced_text = replaced_text.replace(puuid, pseudonym)
        return LONG_NUMBER_PATTERN.sub(
            lambda found: self.searched_number_pseudonyms.get(found[0], found[0]), replaced_text
        )

    def is_player_name_at(self, text: str, field_name: str | None, *, is_live_answer: bool) -> bool:
        """Return whether a whole string, under its key, is a player's name to replace.

        Args:
            text: The string.
            field_name: The key it sits under, or None.
            is_live_answer: Whether the string is in one of the game's own answers.

        Returns:
            Whether it is replaced with the name's pseudonym.
        """
        return (
            text in self.name_pseudonyms
            and (field_name in NAME_FIELDS or field_name in EVENT_NAME_FIELDS)
            and not self.is_hidden_players_champion(text, field_name, is_live_answer=is_live_answer)
        )

    def is_hidden_players_champion(
        self, text: str, field_name: str | None, *, is_live_answer: bool
    ) -> bool:
        """Return whether a string is the champion the game writes in place of a player's name.

        The game's answers do so as `summonerName` and in the events. A champion's name there is
        left alone even when a player is called the same, because nothing tells the two apart.
        Under a field that only ever holds a player's own name (`riotIdGameName`, `gameName`),
        and under `summonerName` in the client's answers, the same letters are the player's.

        Args:
            text: The string.
            field_name: The key it sits under, or None.
            is_live_answer: Whether the string is in one of the game's own answers.

        Returns:
            Whether it is a champion's name, not a player's.
        """
        return (
            is_live_answer
            and (field_name in SUMMONER_NAME_FIELDS or field_name in EVENT_NAME_FIELDS)
            and text in self.champion_names
        )

    def leaks_in(self, text: str) -> list[str]:
        """Return the kinds of identity that a string still holds.

        Args:
            text: The string, already replaced.

        Returns:
            Each kind found in it once, never the identity itself; empty when none is.
        """
        known_kinds = self._known_leaks.get(text)
        if known_kinds is not None:
            return known_kinds
        kinds_found = self._kinds_left_in(text)
        self._known_leaks[text] = kinds_found
        return kinds_found

    def _kinds_left_in(self, text: str) -> list[str]:
        """Work out what `leaks_in` returns.

        Args:
            text: The string, already replaced.

        Returns:
            Each kind found in it once.
        """
        # A player called like a champion is not searched for: every skin, ability and tip of
        # that champion would hold the name.
        searched_names = [
            name
            for name in self.name_pseudonyms
            if len(name) >= SHORTEST_SEARCHED_NAME_LENGTH and name not in self.champion_names
        ]
        has_name = any(name in text for name in searched_names)
        has_puuid = any(puuid in text for puuid in self.puuid_pseudonyms)
        has_number = any(
            digits in self.searched_number_pseudonyms
            for digits in LONG_NUMBER_PATTERN.findall(text)
        )
        has_token = JWT_PATTERN.search(text) is not None
        kinds_found = {
            NAME_LEAK: has_name,
            PUUID_LEAK: has_puuid,
            NUMBER_LEAK: has_number,
            JWT_LEAK: has_token,
        }
        return [kind for kind, is_found in kinds_found.items() if is_found]

    def is_searched_number(self, number: int) -> bool:
        """Return whether a number is an identity long enough to be one wherever it appears.

        Args:
            number: The number.

        Returns:
            Whether it is one of the identities and has at least the searched number of digits.
        """
        return (
            number in self.number_pseudonyms and len(str(number)) >= SHORTEST_SEARCHED_NUMBER_DIGITS
        )


def _is_never_stopped() -> bool:
    """Return that no stop is requested, for a copy nobody waits to stop."""
    return False


def anonymize_recording(
    source_path: Path,
    destination_plain_path: Path,
    *,
    is_strict: bool = True,
    is_stop_requested: Callable[[], bool] = _is_never_stopped,
) -> Path:
    """Write an anonymized copy of a recording, compressed, and return its path.

    A recording still being written is copied as it stands when this is called: what its recorder
    adds meanwhile, and its being closed, change nothing.

    A copy is made in a thread that nothing outside can end: `is_stop_requested` is asked before
    each line of the recording, each time it is read, so that an engine asked to stop does
    not live on until the copy is made.

    Args:
        source_path: The recording to copy.
        destination_plain_path: Where the copy is written while it is open; it ends in `.jsonl`
            and is compressed to `.jsonl.xz` when complete. A file already there, as a run that
            was interrupted leaves one, is replaced whole.
        is_strict: Whether an identity left in the copy stops it. When not, the copy keeps it and
            the log says where it is, never what it is.
        is_stop_requested: Asked at each line read, from the calling thread; the first yes ends
            the copy. A thread cannot be cancelled, so whoever runs this in one stops it so.

    Returns:
        The compressed copy's path.

    Raises:
        AlreadyAnonymizedError: The source is an anonymized copy, strict or not; nothing is
            written.
        CopyOverSourceError: The copy, or the file it is written to while it is open, is the
            source; nothing is written.
        IdentityLeakError: When strict, an identity would still be in the copy; nothing is left
            behind.
        CopyStoppedError: A stop was requested; nothing is left behind.
        OSError: The recording cannot be read, or the copy not written, as on a full disk; nothing
            is left behind.
        ValueError: The destination does not end in `.jsonl`.
    """
    if not destination_plain_path.name.endswith(PLAIN_SUFFIX):
        raise ValueError(f"the copy is written to a {PLAIN_SUFFIX} file: {destination_plain_path}")
    # Asked of the system, not of the names: a link, or another case on a Mac, is the same file.
    if any(
        written_path.exists() and written_path.samefile(source_path)
        for written_path in (destination_plain_path, _compressed_path_of(destination_plain_path))
    ):
        raise CopyOverSourceError(
            f"the copy would be written over {source_path.name}, the recording it is made from;"
            " give it another name"
        )
    with _as_it_stands(source_path) as standing_path:
        if is_anonymized_copy(standing_path, is_stop_requested):
            raise AlreadyAnonymizedError(
                f"{source_path.name} is already an anonymized copy;"
                " anonymize the recording it was made from"
            )
        identity_map = collect_identities(standing_path, is_stop_requested)
        # The writer appends. What an interrupted run left at the destination is not part of this
        # copy, so it is removed, not continued.
        destination_plain_path.unlink(missing_ok=True)
        writer = RecordingWriter(destination_plain_path)
        try:
            _write_anonymized_lines(
                _lines_until_stopped(standing_path, is_stop_requested),
                standing_path,
                writer,
                identity_map,
                is_strict=is_strict,
            )
            return writer.close()
        except (IdentityLeakError, CopyStoppedError, OSError):
            writer.abandon()
            destination_plain_path.unlink(missing_ok=True)
            raise


@contextlib.contextmanager
def _as_it_stands(recording_path: Path) -> Iterator[Path]:
    """Give a file that holds a recording as it is now, whatever happens to the recording meanwhile.

    A compressed recording is complete, and is that file itself. A plain one may still be written:
    it is copied, in one go, to a folder of its own that is removed at the end.

    Args:
        recording_path: The recording.

    Yields:
        The file to read, in the place of the recording.

    Raises:
        RecordingFormatError: What was read in the block is no recording; the message names the
            recording, not the file read for it.
        OSError: The recording cannot be read, or there is no room for a second one.
    """
    if recording_path.name.endswith(COMPRESSED_SUFFIX):
        yield recording_path
        return
    with tempfile.TemporaryDirectory(prefix="leagueasymode-anonymize-") as temporary_directory:
        standing_path = Path(temporary_directory) / recording_path.name
        shutil.copyfile(recording_path, standing_path)
        try:
            yield standing_path
        except RecordingFormatError as error:
            message = str(error).replace(str(standing_path), str(recording_path))
            raise RecordingFormatError(message) from error


def _compressed_path_of(plain_path: Path) -> Path:
    """Return where a recording written plain ends up when it is closed.

    Args:
        plain_path: The `.jsonl` path.

    Returns:
        The `.jsonl.xz` path beside it.
    """
    return plain_path.with_name(plain_path.name.removesuffix(PLAIN_SUFFIX) + COMPRESSED_SUFFIX)


def is_anonymized_copy(
    recording_path: Path, is_stop_requested: Callable[[], bool] = _is_never_stopped
) -> bool:
    """Return whether a recording is an anonymized copy, told by what only a copy holds.

    A copy's pseudonyms are small numbers and `Player N` names, so taking one for a recording
    would collect them as identities and number them afresh. A copy is known by its shape, not
    by a marker in its first line: the copies made before this check existed carry no marker,
    and one test that knows them all cannot disagree with a second. Every copy of a played game
    holds one of the signs, because the player on the machine always has a Riot ID in the game's
    answers and every client answer about a player holds a PUUID; no recording holds either,
    short of a player whose real Riot ID is `Player 3#ANON`.

    The game's whole answers and the client's answers are read; the answers written as changes
    are not, as a sign in one of those is in the whole answer before it too.

    Args:
        recording_path: The recording.
        is_stop_requested: Asked at each line; the first yes ends the reading.

    Returns:
        Whether it holds a PUUID's pseudonym or a Riot ID's.

    Raises:
        CopyStoppedError: A stop was requested.
    """
    for record in _lines_until_stopped(recording_path, is_stop_requested):
        if isinstance(record, SnapshotKeyframe) and _holds_pseudonym(record.payload, None):
            return True
        if isinstance(record, ClientResource) and (
            PUUID_PSEUDONYM_PATTERN.search(record.path) is not None
            or _holds_pseudonym(record.payload, None)
        ):
            return True
    return False


def collect_identities(source_path: Path, is_stop_requested: Callable[[], bool]) -> IdentityMap:
    """Find every identity in a recording and give each its pseudonym.

    The players of the scoreboard are numbered first, in its order, so that `Player 1` is the first
    player listed in the game whatever else names them.

    Args:
        source_path: The recording.
        is_stop_requested: Asked at each line; the first yes ends the reading.

    Returns:
        The identities and their pseudonyms.

    Raises:
        CopyStoppedError: A stop was requested.
    """
    identity_map = IdentityMap(
        champion_names=collect_champion_names(_lines_until_stopped(source_path, is_stop_requested))
    )
    for payload, is_live_answer in _iter_payloads(
        _lines_until_stopped(source_path, is_stop_requested), source_path
    ):
        all_players = payload.get(ALL_PLAYERS_KEY) if isinstance(payload, dict) else None
        if isinstance(all_players, list):
            _collect_from_value(all_players, None, identity_map, is_live_answer=is_live_answer)
            break
    for payload, is_live_answer in _iter_payloads(
        _lines_until_stopped(source_path, is_stop_requested), source_path
    ):
        _collect_from_value(payload, None, identity_map, is_live_answer=is_live_answer)
    return identity_map


def collect_champion_names(records: Iterable[RecordingLine]) -> frozenset[str]:
    """Find every champion's name and alias a recording holds.

    They come from the players of the game's whole answers and of the client's (`championName`),
    and from the client's champion summary and champion files (each champion's own `name` and
    `alias`, not what is below them). The answers written as changes are not read: the players'
    champions are in the first whole answer and do not change.

    Args:
        records: The recording's lines.

    Returns:
        The names and aliases.
    """
    champion_names: set[str] = set()
    for record in records:
        if isinstance(record, SnapshotKeyframe | ClientResource):
            _collect_players_champions(record.payload, None, champion_names)
        if (
            isinstance(record, ClientResource)
            and CHAMPION_DATA_PATH_PATTERN.search(record.path) is not None
        ):
            champions = record.payload if isinstance(record.payload, list) else [record.payload]
            champion_names.update(
                name
                for champion in champions
                if isinstance(champion, dict)
                for name in (champion.get(field_name) for field_name in CHAMPION_DATA_NAME_FIELDS)
                if isinstance(name, str) and name
            )
    return frozenset(champion_names)


def anonymize_value(
    value: JsonValue, field_name: str | None, identity_map: IdentityMap, *, is_live_answer: bool
) -> JsonValue:
    """Return a copy of a JSON value with every identity replaced.

    Args:
        value: The value.
        field_name: The key the value sits under, or None at the top.
        identity_map: The identities and their pseudonyms.
        is_live_answer: Whether the value is one of the game's own answers, not the client's.

    Returns:
        The anonymized copy.
    """
    if isinstance(value, dict):
        return {
            identity_map.replace_text(key): anonymize_value(
                item, key, identity_map, is_live_answer=is_live_answer
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            anonymize_value(item, field_name, identity_map, is_live_answer=is_live_answer)
            for item in value
        ]
    is_session_secret = (
        field_name in SESSION_SECRET_FIELDS or field_name in CHAT_TOKEN_FIELDS
    ) and isinstance(value, str | int)
    if is_session_secret:
        return "" if isinstance(value, str) else 0
    if isinstance(value, str):
        return identity_map.value_in_copy(value, field_name, is_live_answer=is_live_answer)
    # A whole number is replaced only where the game writes an identity: elsewhere a kill count
    # or a price that happens to equal one is not that identity.
    if field_name in NUMBER_ID_FIELDS and isinstance(value, int) and not isinstance(value, bool):
        return identity_map.number_pseudonyms.get(value, value)
    return value


def find_identity_leaks(value: JsonValue, path: str, identity_map: IdentityMap) -> list[str]:
    """Return where in a JSON value an identity is still found, as JSON Pointers with its kind.

    Args:
        value: The value, already anonymized.
        path: The value's own pointer.
        identity_map: The identities.

    Returns:
        One entry per leak, `<pointer>: <kind of identity>`; empty when there is none. A pointer
        can itself hold an identity, when a key is one; `_handle_leaks` hides such a pointer.
    """
    if isinstance(value, dict):
        return [
            leak
            for key, item in value.items()
            for leak in (
                [f"{path}/{key} (as a key): {kind}" for kind in identity_map.leaks_in(key)]
                + (
                    _leaks_but_names(find_identity_leaks(item, f"{path}/{key}", identity_map))
                    if key in GAME_CONTENT_FIELDS
                    else find_identity_leaks(item, f"{path}/{key}", identity_map)
                )
            )
        ]
    if isinstance(value, list):
        return [
            leak
            for index, item in enumerate(value)
            for leak in find_identity_leaks(item, f"{path}/{index}", identity_map)
        ]
    if isinstance(value, str):
        return [f"{path}: {kind}" for kind in identity_map.leaks_in(value)]
    # Under an identity's field every number was replaced; anywhere else only a number long
    # enough to be searched for in text is an identity, and a short one is a statistic.
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and identity_map.is_searched_number(value)
    ):
        return [f"{path}: {NUMBER_LEAK}"]
    return []


def _leaks_but_names(leaks: list[str]) -> list[str]:
    """Return the leaks that are one in the game's own words too: every kind but a name.

    Args:
        leaks: What was found, one entry each, as `<pointer>: <kind of identity>`.

    Returns:
        Those that are not a player's name.
    """
    return [leak for leak in leaks if not leak.endswith(f": {NAME_LEAK}")]


def _holds_pseudonym(value: JsonValue, field_name: str | None) -> bool:
    """Return whether a JSON value holds, at any depth, a pseudonym only a copy has.

    Args:
        value: The value.
        field_name: The key it sits under, or None at the top.

    Returns:
        Whether a PUUID field holds a PUUID's pseudonym or a Riot ID field a Riot ID's.
    """
    if isinstance(value, dict):
        return any(_holds_pseudonym(item, key) for key, item in value.items())
    if isinstance(value, list):
        return any(_holds_pseudonym(item, field_name) for item in value)
    if not isinstance(value, str):
        return False
    if field_name in PUUID_FIELDS:
        return PUUID_PSEUDONYM_PATTERN.fullmatch(value) is not None
    return field_name == RIOT_ID_FIELD and RIOT_ID_PSEUDONYM_PATTERN.fullmatch(value) is not None


def _collect_from_value(
    value: JsonValue, field_name: str | None, identity_map: IdentityMap, *, is_live_answer: bool
) -> None:
    """Note the identities held by a JSON value and everything inside it.

    Args:
        value: The value.
        field_name: The key it sits under, or None at the top.
        identity_map: Where the identities are noted.
        is_live_answer: Whether the value is one of the game's own answers, not the client's.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            _collect_from_value(item, key, identity_map, is_live_answer=is_live_answer)
        return
    if isinstance(value, list):
        for item in value:
            _collect_from_value(item, field_name, identity_map, is_live_answer=is_live_answer)
        return
    if field_name in NAME_FIELDS and isinstance(value, str):
        if not identity_map.is_hidden_players_champion(
            value, field_name, is_live_answer=is_live_answer
        ):
            identity_map.add_player_name(value)
    elif field_name in TAG_LINE_FIELDS and isinstance(value, str) and value:
        identity_map.add_tag_line(value)
    elif field_name in PUUID_FIELDS and isinstance(value, str):
        identity_map.add_puuid(value)
    elif field_name in NUMBER_ID_FIELDS and isinstance(value, int) and not isinstance(value, bool):
        identity_map.add_number(value)
    elif field_name in NUMBER_ID_FIELDS and isinstance(value, str) and value.isdigit():
        identity_map.add_number(int(value))


def _collect_players_champions(
    value: JsonValue, field_name: str | None, champion_names: set[str]
) -> None:
    """Note the players' champions held by a JSON value and everything inside it.

    Args:
        value: The value.
        field_name: The key it sits under, or None at the top.
        champion_names: Where the names are noted.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            _collect_players_champions(item, key, champion_names)
    elif isinstance(value, list):
        for item in value:
            _collect_players_champions(item, field_name, champion_names)
    elif field_name == CHAMPION_NAME_FIELD and isinstance(value, str) and value:
        champion_names.add(value)


def _lines_until_stopped(
    recording_path: Path, is_stop_requested: Callable[[], bool]
) -> Iterator[RecordingLine]:
    """Yield each line of a recording, asking before each whether to go on.

    Args:
        recording_path: The recording.
        is_stop_requested: The question.

    Yields:
        The lines.

    Raises:
        CopyStoppedError: A stop was requested.
    """
    for record in iter_recording_lines(recording_path):
        if is_stop_requested():
            raise CopyStoppedError(f"stopped while copying {recording_path.name}")
        yield record


def _iter_payloads(
    records: Iterable[RecordingLine], recording_path: Path
) -> Iterator[tuple[JsonValue, bool]]:
    """Yield every payload of a recording, game snapshots whole, in file order.

    Args:
        records: The recording's lines.
        recording_path: The recording, for the message of an error in it.

    Yields:
        Each answer of the game or of the client, and whether it is the game's.
    """
    current_payload: JsonValue = None
    for record in records:
        if isinstance(record, SnapshotKeyframe):
            current_payload = record.payload
            yield current_payload, True
        elif isinstance(record, SnapshotDelta):
            current_payload = changed_payload(current_payload, record, recording_path)
            yield current_payload, True
        elif isinstance(record, ClientResource):
            yield record.payload, False


def _write_anonymized_lines(
    records: Iterable[RecordingLine],
    source_path: Path,
    writer: RecordingWriter,
    identity_map: IdentityMap,
    *,
    is_strict: bool,
) -> None:
    """Write each line of the source to the writer, anonymized, checking each for leaks first.

    Args:
        records: The lines of the recording to copy.
        source_path: The recording, for the message of an error in it.
        writer: The copy's writer.
        identity_map: The identities and their pseudonyms.
        is_strict: Whether a leak stops the copy rather than being logged.

    Raises:
        IdentityLeakError: When strict, a line would still hold an identity.
    """
    current_payload: JsonValue = None
    for record in records:
        if isinstance(record, RecordingStarted):
            writer.write_started(
                started_at=record.started_at,
                recorder_version=record.recorder_version,
                poll_interval_seconds=record.poll_interval_seconds,
            )
        elif isinstance(record, SnapshotKeyframe | SnapshotDelta):
            current_payload = (
                record.payload
                if isinstance(record, SnapshotKeyframe)
                else changed_payload(current_payload, record, source_path)
            )
            writer.write_snapshot(
                received_at_seconds=record.received_at_seconds,
                payload=_anonymized_and_checked(
                    current_payload,
                    "snapshot",
                    identity_map,
                    is_strict=is_strict,
                    is_live_answer=True,
                ),
            )
        elif isinstance(record, ClientResource):
            anonymized_path = identity_map.replace_text(record.path)
            _handle_leaks(
                [f"(the path): {kind}" for kind in identity_map.leaks_in(anonymized_path)],
                "client resource path",
                identity_map,
                is_strict=is_strict,
            )
            writer.write_client_resource(
                received_at_seconds=record.received_at_seconds,
                path=anonymized_path,
                payload=_anonymized_and_checked(
                    record.payload,
                    anonymized_path,
                    identity_map,
                    is_strict=is_strict,
                    is_live_answer=False,
                ),
            )
        elif isinstance(record, RecordingEnded):
            writer.write_ended(received_at_seconds=record.received_at_seconds, reason=record.reason)


def _anonymized_and_checked(
    payload: JsonValue,
    where: str,
    identity_map: IdentityMap,
    *,
    is_strict: bool,
    is_live_answer: bool,
) -> JsonValue:
    """Return a payload anonymized, after checking that no identity is left in it.

    Args:
        payload: The payload.
        where: What the payload is, for the error message: a client answer's is its path.
        identity_map: The identities and their pseudonyms.
        is_strict: Whether a leak stops the copy rather than being logged.
        is_live_answer: Whether the payload is one of the game's own answers, not the client's.

    Returns:
        The anonymized payload.
    """
    anonymized_payload = anonymize_value(payload, None, identity_map, is_live_answer=is_live_answer)
    all_leaks = find_identity_leaks(anonymized_payload, "", identity_map)
    # A name found in the client's files about the game is the game's own word: an item, a rune
    # or an ability a player is called like.
    is_game_data = where.startswith(GAME_DATA_PATH_PREFIX)
    leaks = _leaks_but_names(all_leaks) if is_game_data else all_leaks
    _handle_leaks(leaks, where, identity_map, is_strict=is_strict)
    return anonymized_payload


def _handle_leaks(
    leaks: list[str], where: str, identity_map: IdentityMap, *, is_strict: bool
) -> None:
    """Stop the copy when there is any leak, or when not strict, log once where each one is.

    Neither the error nor the log holds an identity: each says where a leak is and, in the error,
    what kind of value it is; a pointer that itself holds one (a key that is a name) is not shown.

    Args:
        leaks: What was found, one entry each, as `<pointer>: <kind of identity>`.
        where: What was searched, for the error message.
        identity_map: The identities, to keep them out of the message, and what was logged.
        is_strict: Whether a leak stops the copy rather than being logged.

    Raises:
        IdentityLeakError: When strict, there is at least one leak.
    """
    new_leaks = [leak for leak in leaks if (where, leak) not in identity_map.logged_leaks]
    if not new_leaks:
        return
    shown_leaks = new_leaks[:MOST_LEAKS_SHOWN]
    pointers_and_kinds = [leak.rpartition(": ") for leak in shown_leaks]
    shown_pointers_and_kinds = [
        (HIDDEN_POINTER if identity_map.leaks_in(pointer) else pointer, kind)
        for pointer, _, kind in pointers_and_kinds
    ]
    if not is_strict:
        identity_map.logged_leaks.update((where, leak) for leak in shown_leaks)
        logger.warning(
            "a name was left in the copy at %s",
            ", ".join(pointer for pointer, _ in shown_pointers_and_kinds),
        )
        return
    leaks_text = "; ".join(f"{pointer}: {kind}" for pointer, kind in shown_pointers_and_kinds)
    more_leaks = (
        f" (and {len(new_leaks) - MOST_LEAKS_SHOWN} more)"
        if len(new_leaks) > MOST_LEAKS_SHOWN
        else ""
    )
    raise IdentityLeakError(
        f"an identity would stay in the copy ({where}): {leaks_text}{more_leaks}"
    )
