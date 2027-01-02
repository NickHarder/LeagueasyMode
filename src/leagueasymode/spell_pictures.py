"""League's own picture of each summoner spell, from Riot's Data Dragon, fetched once a patch.

A spell marked on an enemy shows its picture on the overlay: a letter would name a key, and Flash
is on whichever key its owner likes. Data Dragon's `summoner.json` names a picture for each spell.
When a game starts, the pictures of its patch are read from disk, and those not there yet are
fetched: of every spell there is, so that the requests name only the patch and not which spells
this game's players have. Without a picture the overlay shows the spell's letters.
"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

from leagueasymode.atomic_write import write_whole
from leagueasymode.data_dragon import (
    DATA_DRAGON_VERSION_PATTERN,
    DataDragonClient,
    DataDragonUnreachableError,
    PatchStats,
)
from leagueasymode.game_state import FLASH_SPELL_ID, SummonerSpell

PICTURES_DIRECTORY_NAME: Final = "spell-pictures"
PICTURES_PATH_FORMAT: Final = "/cdn/{version}/img/spell/{file_name}"
# Nothing else may name a file on disk or an address: a plain word and ".png".
PICTURE_FILE_NAME_PATTERN: Final = re.compile(r"[A-Za-z0-9_]{1,80}\.png")
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
# Patch 16.24.1's are 64 by 64 pixels and 7 kB at most.
LARGEST_PICTURE_BYTES: Final = 100_000
# After this many without any answer, the rest wait for the next game: without a connection each can
# take the client's whole time limit.
MOST_UNANSWERED_PICTURES: Final = 3

logger = logging.getLogger(__name__)


class SpellPictureStore:
    """The pictures on disk, beside each patch's other files: `<version>/spell-pictures/`."""

    def __init__(self, patch_data_directory: Path) -> None:
        """Keep where the patches are.

        Args:
            patch_data_directory: The directory `PatchStatsStore` keeps the patches in.
        """
        self.patch_data_directory: Final = patch_data_directory

    def load(self, version: str, file_name: str) -> bytes | None:
        """Return one picture of a patch.

        Args:
            version: The patch's Data Dragon version.
            file_name: The picture's name, as Data Dragon has it.

        Returns:
            The picture; None when it is not on disk or is not a picture.
        """
        picture_path = self._path_of(version, file_name)
        if picture_path is None:
            return None
        try:
            picture = picture_path.read_bytes()
        except OSError:
            return None
        return picture if _is_a_picture(picture) else None

    def save(self, version: str, file_name: str, picture: bytes) -> None:
        """Keep one picture of a patch, written whole or not at all.

        Args:
            version: The patch's Data Dragon version.
            file_name: The picture's name, as Data Dragon has it.
            picture: The picture.

        Raises:
            ValueError: When the version or the name is not one of Data Dragon's.
        """
        picture_path = self._path_of(version, file_name)
        if picture_path is None:
            message = f"not a picture of a patch: {version!r}, {file_name!r}"
            raise ValueError(message)
        picture_path.parent.mkdir(parents=True, exist_ok=True)
        write_whole(picture_path, picture)

    def _path_of(self, version: str, file_name: str) -> Path | None:
        """Return where a picture is kept.

        Args:
            version: The patch's Data Dragon version.
            file_name: The picture's name.

        Returns:
            The path; None when the version or the name is not one of Data Dragon's.
        """
        is_named_well = DATA_DRAGON_VERSION_PATTERN.match(
            version
        ) and PICTURE_FILE_NAME_PATTERN.fullmatch(file_name)
        return (
            self.patch_data_directory / version / PICTURES_DIRECTORY_NAME / file_name
            if is_named_well
            else None
        )


async def load_spell_pictures(
    client: DataDragonClient | None, store: SpellPictureStore, patch_stats: PatchStats
) -> AsyncIterator[dict[str, bytes]]:
    """Yield a patch's pictures of the summoner spells: those on disk, then each fetched one.

    So none waits for another, however slow the network. One that cannot be had is left out and
    asked for again the next game. One that cannot be kept (the disk is full or cannot be written)
    is yielded all the same.

    Args:
        client: Data Dragon; None when downloads are off.
        store: The pictures on disk.
        patch_stats: The patch, whose files name the pictures.

    Yields:
        Some of the pictures, by Data Dragon's id of the spell ("SummonerFlash").
    """
    version = patch_stats.version
    file_names = {
        spell_id: file_name
        for spell_id in patch_stats.summoner_spells_by_id
        if (file_name := _picture_file_name(spell_id, patch_stats)) is not None
    }
    kept_pictures = await asyncio.to_thread(
        lambda: {
            spell_id: picture
            for spell_id, file_name in file_names.items()
            if (picture := store.load(version, file_name)) is not None
        }
    )
    yield kept_pictures
    if client is None:
        return
    missing_file_names = {
        spell_id: file_name
        for spell_id, file_name in file_names.items()
        if spell_id not in kept_pictures
    }
    unanswered_count = 0
    for missing_spell_id, missing_file_name in missing_file_names.items():
        try:
            picture = await client.answer_to(
                PICTURES_PATH_FORMAT.format(version=version, file_name=missing_file_name)
            )
        except DataDragonUnreachableError:
            unanswered_count += 1
            if unanswered_count >= MOST_UNANSWERED_PICTURES:
                logger.warning("left the spell pictures of patch %s for the next game", version)
                return
            continue
        if picture is not None and _is_a_picture(picture):
            yield {missing_spell_id: picture}
            await _keep(store, version, missing_file_name, picture)


async def _keep(store: SpellPictureStore, version: str, file_name: str, picture: bytes) -> None:
    """Keep a fetched picture on disk; one that cannot be kept is fetched again the next game.

    Args:
        store: The pictures on disk.
        version: The patch's Data Dragon version.
        file_name: The picture's name.
        picture: The picture.
    """
    try:
        await asyncio.to_thread(store.save, version, file_name, picture)
    except OSError as error:
        logger.warning("could not keep %s on disk (%s)", file_name, type(error).__name__)


def picture_id_of(spell: SummonerSpell, patch_stats: PatchStats | None) -> str | None:
    """Return which picture a spell in play has.

    One the game renamed has the picture of the spell it was (`SummonerSpell.base_spell_id`), and
    so has the Flash that an augment renames.

    Args:
        spell: The spell.
        patch_stats: The patch, whose files name the pictures; None while unknown.

    Returns:
        Data Dragon's id of the spell pictured; None for one without a picture, as an augment's
        own spells are.
    """
    if patch_stats is None:
        return None
    candidate_ids = (
        spell.spell_id(),
        spell.base_spell_id(),
        *((FLASH_SPELL_ID,) if spell.is_flash() else ()),
    )
    return next(
        (
            spell_id
            for spell_id in candidate_ids
            if _picture_file_name(spell_id, patch_stats) is not None
        ),
        None,
    )


def _picture_file_name(spell_id: str, patch_stats: PatchStats) -> str | None:
    """Return the file name of a spell's picture, as the patch's files give it.

    Args:
        spell_id: Data Dragon's id of the spell.
        patch_stats: The patch.

    Returns:
        The name; None for a spell the files do not have, or whose picture has no proper name.
    """
    spell = patch_stats.summoner_spells_by_id.get(spell_id)
    if spell is None or PICTURE_FILE_NAME_PATTERN.fullmatch(spell.image.file_name) is None:
        return None
    return spell.image.file_name


def _is_a_picture(picture: bytes) -> bool:
    """Return whether bytes are a PNG of a size a spell's picture may have.

    A network that asks to be signed in to answers any address with a page of its own.

    Args:
        picture: The bytes.

    Returns:
        Whether they are.
    """
    return picture.startswith(PNG_SIGNATURE) and len(picture) <= LARGEST_PICTURE_BYTES
