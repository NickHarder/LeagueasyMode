"""The pictures of the summoner spells: fetched once a patch, kept, and served to the overlay."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web
from pydantic import JsonValue

from data_dragon_fixtures import (
    FIXTURE_FILES,
    FIXTURE_VERSIONS,
    SPELL_PICTURE,
    fake_data_dragon,
    fixture_patch_stats,
    picture_of,
)
from game_payloads import all_game_data, raw_summoner_spell_name
from leagueasymode.data_dragon import DataDragonClient, PatchStats, PatchStatsStore
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.game_state import SummonerSpell
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.spell_pictures import (
    LARGEST_PICTURE_BYTES,
    MOST_UNANSWERED_PICTURES,
    SpellPictureStore,
    load_spell_pictures,
    picture_id_of,
)
from local_servers import serve, unused_local_url

FLASH_PATH: Final = "/cdn/16.19.1/img/spell/SummonerFlash.png"
SPELL_IDS: Final = sorted(json.loads(FIXTURE_FILES.summoners)["data"])


def file_names_under(directory: Path) -> set[str]:
    """The names of every file kept under a directory."""
    return {path.name for path in directory.rglob("*")}


async def every_picture(
    client: DataDragonClient | None, store: SpellPictureStore, patch_stats: PatchStats
) -> dict[str, bytes]:
    """All the pictures that come, once no more do."""
    pictures: dict[str, bytes] = {}
    async for some_pictures in load_spell_pictures(client, store, patch_stats):
        pictures.update(some_pictures)
    return pictures


@asynccontextmanager
async def picture_client(
    requested_paths: list[str], pictures: Mapping[str, bytes] | None = None
) -> AsyncIterator[DataDragonClient]:
    async with (
        serve(fake_data_dragon(requested_paths, FIXTURE_VERSIONS, pictures=pictures)) as base_url,
        aiohttp.ClientSession() as session,
    ):
        yield DataDragonClient(session, base_url, tls_context=None)


def stats_naming_pictures(file_names: Mapping[str, str]) -> PatchStats:
    """The patch with other file names for these spells' pictures."""
    summoners = json.loads(FIXTURE_FILES.summoners)
    for spell_id, file_name in file_names.items():
        summoners["data"][spell_id]["image"]["full"] = file_name
    stats = PatchStats.from_data_dragon(
        "16.19.1", replace(FIXTURE_FILES, summoners=json.dumps(summoners).encode())
    )
    assert stats is not None
    return stats


def spell_named(spell_id: str, display_name: str = "") -> SummonerSpell:
    return SummonerSpell.model_validate(
        {"displayName": display_name, "rawDisplayName": raw_summoner_spell_name(spell_id)}
    )


async def test_the_pictures_are_fetched_once_a_patch_and_then_read_from_disk(
    tmp_path: Path,
) -> None:
    requested_paths: list[str] = []
    store = SpellPictureStore(tmp_path)
    async with picture_client(requested_paths) as client:
        first = await every_picture(client, store, fixture_patch_stats())
        paths_after_the_first = list(requested_paths)
        second = await every_picture(client, store, fixture_patch_stats())
    assert sorted(first) == SPELL_IDS
    assert first["SummonerFlash"] == SPELL_PICTURE
    # One request a picture, and each names only the patch and the spell: every spell there is, so
    # that none says which spells this game's players have.
    assert sorted(paths_after_the_first) == [
        f"/cdn/16.19.1/img/spell/{spell_id}.png" for spell_id in SPELL_IDS
    ]
    assert requested_paths == paths_after_the_first
    assert second == first


async def test_a_picture_that_did_not_come_is_asked_for_again_the_next_game(
    tmp_path: Path,
) -> None:
    store = SpellPictureStore(tmp_path)
    all_but_flash = {f"{spell_id}.png": SPELL_PICTURE for spell_id in SPELL_IDS}
    del all_but_flash["SummonerFlash.png"]
    async with picture_client([], all_but_flash) as client:
        without_flash = await every_picture(client, store, fixture_patch_stats())
    # One that is missing costs that one alone.
    assert sorted(without_flash) == [name for name in SPELL_IDS if name != "SummonerFlash"]
    requested_paths: list[str] = []
    async with picture_client(requested_paths) as later_client:
        assert sorted(await every_picture(later_client, store, fixture_patch_stats())) == SPELL_IDS
    assert requested_paths == [FLASH_PATH]


async def test_pictures_data_dragon_does_not_have_stop_none_of_the_others(tmp_path: Path) -> None:
    # A patch may list spells before their pictures are there, and the first ones in the file would
    # stand in Flash's way the whole patch long.
    first_ids = list(json.loads(FIXTURE_FILES.summoners)["data"])[:MOST_UNANSWERED_PICTURES]
    there = {f"{name}.png": SPELL_PICTURE for name in SPELL_IDS if name not in first_ids}
    async with picture_client([], there) as client:
        pictures = await every_picture(client, SpellPictureStore(tmp_path), fixture_patch_stats())
    assert sorted(pictures) == [name for name in SPELL_IDS if name not in first_ids]


async def test_after_a_few_unanswered_the_rest_wait_for_the_next_game(tmp_path: Path) -> None:
    # Without a connection each could take its 15 seconds.
    requested_paths: list[str] = []

    async def hang_up(request: web.Request) -> web.Response:
        requested_paths.append(request.path)
        assert request.transport is not None
        request.transport.abort()
        return web.Response()

    application = web.Application()
    application.router.add_get("/{path:.*}", hang_up)
    async with serve(application) as base_url, aiohttp.ClientSession() as session:
        client = DataDragonClient(session, base_url, tls_context=None)
        store = SpellPictureStore(tmp_path)
        assert await every_picture(client, store, fixture_patch_stats()) == {}
    # By picture: the HTTP library itself asks once more when a connection is dropped.
    assert len(set(requested_paths)) == MOST_UNANSWERED_PICTURES


async def test_the_pictures_on_disk_do_not_wait_for_the_missing_ones(tmp_path: Path) -> None:
    store = SpellPictureStore(tmp_path)
    store.save("16.19.1", "SummonerFlash.png", SPELL_PICTURE)
    requested_paths: list[str] = []
    async with picture_client(requested_paths) as client:
        pictures = load_spell_pictures(client, store, fixture_patch_stats())
        # The first come before anything is asked for, and each other as soon as it is there.
        assert await anext(pictures) == {"SummonerFlash": SPELL_PICTURE}
        assert requested_paths == []
        assert [len(more) async for more in pictures] == [1] * (len(SPELL_IDS) - 1)


async def test_with_downloads_off_only_the_pictures_on_disk_are_used(tmp_path: Path) -> None:
    store = SpellPictureStore(tmp_path)
    assert await every_picture(None, store, fixture_patch_stats()) == {}
    async with picture_client([]) as client:
        await every_picture(client, store, fixture_patch_stats())
    assert sorted(await every_picture(None, store, fixture_patch_stats())) == SPELL_IDS


@pytest.mark.parametrize(
    "not_a_picture",
    [
        b"<html>Sign in to this network</html>",
        b"",
        picture_of(1, 2, 3) + b"\x00" * LARGEST_PICTURE_BYTES,
    ],
    ids=["a sign-in page", "nothing", "far too large"],
)
async def test_what_is_no_picture_is_neither_kept_nor_shown(
    tmp_path: Path, not_a_picture: bytes
) -> None:
    store = SpellPictureStore(tmp_path)
    pictures = {f"{spell_id}.png": SPELL_PICTURE for spell_id in SPELL_IDS}
    async with picture_client([], {**pictures, "SummonerFlash.png": not_a_picture}) as client:
        assert "SummonerFlash" not in await every_picture(client, store, fixture_patch_stats())
    assert "SummonerFlash.png" not in file_names_under(tmp_path)
    # Nor is one that was damaged on disk, which is fetched again.
    store.save("16.19.1", "SummonerFlash.png", not_a_picture)
    requested_paths: list[str] = []
    async with picture_client(requested_paths) as later_client:
        mended = await every_picture(later_client, store, fixture_patch_stats())
    assert (requested_paths, mended["SummonerFlash"]) == ([FLASH_PATH], SPELL_PICTURE)


@pytest.mark.parametrize(
    "file_name", ["../../../escaped.png", "/etc/escaped.png", "a/b.png", "SummonerFlash.svg", ""]
)
async def test_a_name_that_is_not_a_pictures_never_names_a_file_or_an_address(
    tmp_path: Path, file_name: str
) -> None:
    stats = stats_naming_pictures({"SummonerFlash": file_name})
    requested_paths: list[str] = []
    async with picture_client(requested_paths) as client:
        pictures = await every_picture(client, SpellPictureStore(tmp_path / "data"), stats)
    assert "SummonerFlash" not in pictures
    assert len(requested_paths) == len(SPELL_IDS) - 1
    assert "escaped.png" not in file_names_under(tmp_path)
    # Nothing is promised to the page that cannot be had.
    assert picture_id_of(spell_named("SummonerFlash"), stats) is None


async def test_pictures_that_cannot_be_kept_on_disk_are_still_shown(tmp_path: Path) -> None:
    in_the_way = tmp_path / "a-file"
    in_the_way.write_bytes(b"")
    async with picture_client([]) as client:
        pictures = await every_picture(client, SpellPictureStore(in_the_way), fixture_patch_stats())
    assert sorted(pictures) == SPELL_IDS


async def test_the_pictures_lie_beside_the_patchs_other_files(tmp_path: Path) -> None:
    # A patch directory that holds only pictures is no patch: its stats are still fetched.
    async with picture_client([]) as client:
        await every_picture(client, SpellPictureStore(tmp_path), fixture_patch_stats())
    assert (tmp_path / "16.19.1" / "spell-pictures" / "SummonerFlash.png").is_file()
    assert PatchStatsStore(tmp_path).load("16.19.1") is None


@pytest.mark.parametrize(
    ("spell_id", "picture_id"),
    [
        ("SummonerFlash", "SummonerFlash"),
        ("SummonerSnowball", "SummonerSnowball"),
        # Renamed in play, and still the spell it was.
        ("S12_SummonerTeleportUpgrade", "SummonerTeleport"),
        ("SummonerSmiteAvatarOffensive", "SummonerSmite"),
        # The Flash one of Mayhem's augments renames.
        ("Augment_ARAM_FlashySpell", "SummonerFlash"),
        # A spell of an augment's own, of which there is no picture.
        ("Augment_Totentanz", None),
        ("", None),
    ],
)
def test_a_spell_has_the_picture_of_the_spell_it_is(spell_id: str, picture_id: str | None) -> None:
    assert picture_id_of(spell_named(spell_id), fixture_patch_stats()) == picture_id
    assert picture_id_of(spell_named(spell_id), None) is None


class GameThatAnswers(GameApiClient):
    """A game at 10:00 of a game, whenever it is asked."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session, unused_local_url(), tls_context=None)

    async def fetch_all_game_data(self) -> JsonValue | None:
        return all_game_data(600.0)


@asynccontextmanager
async def engine_in_a_game(
    load_pictures: Mapping[str, bytes] | Exception,
) -> AsyncIterator[tuple[OverlayEngine, str, aiohttp.ClientSession]]:
    """An engine that has loaded the patch for a game, and where it serves the overlay."""

    async def patch_stats(_game_version: str | None) -> PatchStats:
        return fixture_patch_stats()

    async def pictures(_patch_stats: PatchStats) -> AsyncIterator[Mapping[str, bytes]]:
        if isinstance(load_pictures, Exception):
            raise load_pictures
        yield load_pictures

    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameThatAnswers(session),
            poll_interval_seconds=1,
            load_patch_stats=patch_stats,
            load_spell_pictures=pictures,
        )
        await engine._take_one_answer()
        assert engine._game_data_task is not None
        await engine._game_data_task
        async with serve(create_overlay_application(engine)) as overlay_url:
            yield engine, overlay_url, session


async def test_the_overlay_is_served_the_pictures_on_hand_and_no_others() -> None:
    async with engine_in_a_game({"SummonerFlash": SPELL_PICTURE}) as (_, overlay_url, session):
        async with session.get(f"{overlay_url}/spell-pictures/SummonerFlash.png") as response:
            assert (response.status, response.content_type) == (200, "image/png")
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert await response.read() == SPELL_PICTURE
        for other in ("SummonerDot.png", "..%2Foverlay.css", "SummonerFlash", "%2e%2e%2fstate.js"):
            async with session.get(f"{overlay_url}/spell-pictures/{other}") as response:
                assert response.status == 404, other


async def test_a_picture_is_served_while_others_are_still_on_their_way() -> None:
    the_others_came = asyncio.Event()

    async def patch_stats(_game_version: str | None) -> PatchStats:
        return fixture_patch_stats()

    async def pictures(_patch_stats: PatchStats) -> AsyncIterator[Mapping[str, bytes]]:
        yield {"SummonerFlash": SPELL_PICTURE}
        await the_others_came.wait()
        yield {"SummonerDot": SPELL_PICTURE}

    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameThatAnswers(session),
            poll_interval_seconds=1,
            load_patch_stats=patch_stats,
            load_spell_pictures=pictures,
        )
        await engine._take_one_answer()
        for _ in range(100):
            await asyncio.sleep(0.01)
            if engine.spell_picture("SummonerFlash") is not None:
                break
        assert engine.spell_picture("SummonerFlash") == SPELL_PICTURE
        assert engine.spell_picture("SummonerDot") is None
        the_others_came.set()
        assert engine._game_data_task is not None
        await engine._game_data_task
        assert engine.spell_picture("SummonerFlash") == SPELL_PICTURE
        assert engine.spell_picture("SummonerDot") == SPELL_PICTURE


async def test_an_error_in_the_pictures_costs_them_alone() -> None:
    async with engine_in_a_game(RuntimeError("no pictures")) as (engine, overlay_url, session):
        assert engine.patch_stats is not None
        async with session.get(f"{overlay_url}/spell-pictures/SummonerFlash.png") as response:
            assert response.status == 404


async def test_a_marked_spell_and_a_card_name_their_pictures() -> None:
    async with engine_in_a_game({"SummonerFlash": SPELL_PICTURE}) as (engine, _, _session):
        await engine._take_one_answer()
        zed = next(card for card in engine.current_state.players if card.champion_name == "Zed")
        assert [(spell.name, spell.picture_id) for spell in zed.marked_spells] == [
            ("Flash", "SummonerFlash"),
            ("Ignite", "SummonerDot"),
        ]
        assert zed.enemy_slot is not None
        flash, ultimate = (
            engine.mark_cooldown(zed.enemy_slot, spell) for spell in ("flash", "ultimate")
        )
        assert flash is not None and ultimate is not None
        assert (flash.picture_id, flash.label) == ("SummonerFlash", "F")
        # An ultimate is the champion's own, which no one knows by its picture: it stays "R".
        assert (ultimate.picture_id, ultimate.label) == (None, "R")


def test_every_id_in_the_page_address_is_a_plain_word() -> None:
    assert all(re.fullmatch(r"[A-Za-z0-9_]+", spell_id) for spell_id in SPELL_IDS)
