"""Moving the widgets (phase 8.3): where the player put each one, kept between runs."""

import asyncio
import json
import logging
from pathlib import Path

import aiohttp
import pytest
from pydantic import JsonValue, ValidationError

from leagueasymode.config import Settings
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import LAYOUT_REQUEST_VALUE, create_overlay_application
from leagueasymode.overlay_state import MinimapFit, OverlayLayout, WidgetOffset
from leagueasymode.preferences import load_layout, save_layout
from local_servers import serve, unused_local_url


def moved_enemy_strip() -> OverlayLayout:
    return OverlayLayout(offsets={"enemy_strip": WidgetOffset(x_share=-0.25, y_share=0.1)})


def test_without_a_file_every_widget_is_in_its_usual_place(tmp_path: Path) -> None:
    assert load_layout(tmp_path / "layout.json") == OverlayLayout()


def test_a_layout_is_kept_and_read_back(tmp_path: Path) -> None:
    layout_path = tmp_path / "app" / "layout.json"
    save_layout(layout_path, moved_enemy_strip())
    assert load_layout(layout_path) == moved_enemy_strip()


def test_a_file_that_cannot_be_read_puts_every_widget_back(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text('{"offsets": {"minimap": {"x_share": 0.1, "y_share": 0.1}}}')
    assert load_layout(layout_path) == OverlayLayout()


def test_what_this_build_does_not_take_in_a_layout_costs_that_choice_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Kept by a newer build with more widgets and choices, or written by hand.
    layout_path = tmp_path / "layout.json"
    layout_path.write_text(
        json.dumps(
            {
                "offsets": {
                    "enemy_strip": {"x_share": -0.25, "y_share": 0.1},
                    "ward_counter": {"x_share": 0.1, "y_share": 0.1},
                    "you_panel": {"x_share": 7.0, "y_share": 0.1},
                    "callouts": {"x_share": 0.1},
                    "overview": {"x_share": 0.1, "y_share": 0.2, "z_share": 0.3},
                },
                "scales": {"enemy_strip": 1.3, "callouts": 9.0, "ward_counter": 1.0},
                "minimap_fit": {"scale": 1.1, "x_share": 0.5, "rotation": 0.0},
                "opacity": 0.0,
                "hidden": ["ward_counter", "you_panel", "minimap", "callouts"],
                "theme": {"name": "dark"},
            }
        )
    )
    with caplog.at_level(logging.WARNING):
        layout = load_layout(layout_path)
    assert layout == OverlayLayout(
        offsets={
            "enemy_strip": WidgetOffset(x_share=-0.25, y_share=0.1),
            "overview": WidgetOffset(x_share=0.1, y_share=0.2),
        },
        scales={"enemy_strip": 1.3},
        minimap_fit=MinimapFit(scale=1.1),
        hidden=["you_panel", "callouts"],
    )
    for left_out in ("offsets.ward_counter", "offsets.you_panel", "scales.callouts", "theme"):
        assert left_out in caplog.text


def test_a_size_is_kept_beside_the_place(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    resized = OverlayLayout(
        offsets={"enemy_strip": WidgetOffset(x_share=-0.25, y_share=0.1)},
        scales={"enemy_strip": 1.3, "callouts": 0.8},
    )
    save_layout(layout_path, resized)
    assert load_layout(layout_path) == resized


def test_a_file_from_before_sizes_keeps_its_places(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    layout_path.write_text('{"offsets": {"enemy_strip": {"x_share": -0.25, "y_share": 0.1}}}')
    assert load_layout(layout_path) == moved_enemy_strip()
    assert load_layout(layout_path).scales == {}


def test_a_widget_is_sized_from_60_to_160_percent() -> None:
    assert OverlayLayout(scales={"you_panel": 0.6, "callouts": 1.6}).scales["callouts"] == 1.6
    for out_of_range in (0.59, 1.61):
        try:
            OverlayLayout(scales={"you_panel": out_of_range})
        except ValidationError:
            continue
        raise AssertionError(f"{out_of_range} was accepted")


def test_the_minimap_layers_fit_is_kept_and_defaults_to_none(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    assert OverlayLayout().minimap_fit == MinimapFit(scale=1.0, x_share=0.0, y_share=0.0)
    fitted = OverlayLayout(minimap_fit=MinimapFit(scale=1.1, x_share=-0.02, y_share=0.015))
    save_layout(layout_path, fitted)
    assert load_layout(layout_path) == fitted


def test_the_minimap_layer_is_fitted_only_a_little() -> None:
    # It must stay over League's minimap: half to one and a half times the size League's
    # settings give, nudged at most a tenth of the window.
    MinimapFit(scale=0.5, x_share=0.1, y_share=-0.1)
    MinimapFit(scale=1.5, x_share=-0.1, y_share=0.1)
    for out_of_range in (
        {"scale": 0.49},
        {"scale": 1.51},
        {"x_share": 0.11},
        {"y_share": -0.11},
    ):
        try:
            MinimapFit.model_validate(out_of_range)
        except ValidationError:
            continue
        raise AssertionError(f"{out_of_range} was accepted")


def test_the_widgets_backgrounds_fade_from_full_to_40_percent(tmp_path: Path) -> None:
    # Layout slice L.4: the game shows through the widgets; their text stays as it is.
    assert OverlayLayout().opacity == 1.0
    layout_path = tmp_path / "layout.json"
    save_layout(layout_path, OverlayLayout(opacity=0.6))
    assert load_layout(layout_path).opacity == 0.6
    for out_of_range in (0.39, 1.01):
        try:
            OverlayLayout(opacity=out_of_range)
        except ValidationError:
            continue
        raise AssertionError(f"{out_of_range} was accepted")


def test_a_hidden_widget_is_kept_hidden(tmp_path: Path) -> None:
    # Layout slice L.5: a widget turned off from edit mode or Settings stays off.
    layout_path = tmp_path / "layout.json"
    save_layout(layout_path, OverlayLayout(hidden=["you_panel"]))
    assert load_layout(layout_path).hidden == ["you_panel"]
    try:
        OverlayLayout.model_validate({"hidden": ["minimap"]})
    except ValidationError:
        return
    raise AssertionError("the minimap layer, no movable widget, was accepted")


def test_a_widget_moves_at_most_a_whole_screen() -> None:
    for out_of_reach in (1.5, -1.01):
        try:
            WidgetOffset(x_share=out_of_reach, y_share=0.0)
        except ValidationError:
            continue
        raise AssertionError(f"{out_of_reach} was accepted")


async def put_layout(
    session: aiohttp.ClientSession, overlay_url: str, body: JsonValue, *, with_header: bool
) -> int:
    headers = {"X-LeagueasyMode-Request": LAYOUT_REQUEST_VALUE} if with_header else {}
    async with session.put(overlay_url + "/layout", json=body, headers=headers) as response:
        return response.status


async def test_a_move_reaches_the_overlay_and_is_kept(tmp_path: Path) -> None:
    layout_path = tmp_path / "layout.json"
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            layout=load_layout(layout_path),
        )
        updates = engine.subscribe()
        application = create_overlay_application(engine, layout_path=layout_path)
        async with serve(application) as overlay_url:
            refused = await put_layout(
                session, overlay_url, moved_enemy_strip().model_dump(), with_header=False
            )
            not_a_layout = await put_layout(
                session,
                overlay_url,
                {"offsets": {"minimap": {"x_share": 0.1, "y_share": 0.1}}},
                with_header=True,
            )
            accepted = await put_layout(
                session, overlay_url, moved_enemy_strip().model_dump(), with_header=True
            )
            published = await asyncio.wait_for(updates.get(), timeout=1)
            async with session.get(overlay_url + "/layout") as response:
                served = OverlayLayout.model_validate(await response.json())
    assert (refused, not_a_layout, accepted) == (403, 400, 200)
    assert published.layout == moved_enemy_strip()
    assert served == moved_enemy_strip()
    assert load_layout(layout_path) == moved_enemy_strip()


async def test_a_move_that_would_put_a_widget_off_the_screen_is_pulled_back(
    tmp_path: Path,
) -> None:
    # The review of 2026-12-22, W8: the Settings sliders run a whole screen each way, and the
    # enemy strip sent 95% left and 69% down was kept, wholly below a 720-point window. A place
    # a drag can reach is kept as it is, on a window up to 2160 points high; the You panel's limit
    # was 0.86, which pulled back a drop at the bottom edge of a window from about 700 points.
    layout_path = tmp_path / "layout.json"
    off_the_screen = OverlayLayout(
        offsets={
            "enemy_strip": WidgetOffset(x_share=-0.95, y_share=0.69),
            "you_panel": WidgetOffset(x_share=-0.5, y_share=1.0),
            "objective_strip": WidgetOffset(x_share=0.9, y_share=-0.5),
            "overview": WidgetOffset(x_share=0.4, y_share=0.3),
        }
    )
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            layout=load_layout(layout_path),
        )
        application = create_overlay_application(engine, layout_path=layout_path)
        async with serve(application) as overlay_url:
            accepted = await put_layout(
                session, overlay_url, off_the_screen.model_dump(), with_header=True
            )
            async with session.get(overlay_url + "/layout") as response:
                served = OverlayLayout.model_validate(await response.json())
    assert accepted == 200
    assert served.offsets == {
        "enemy_strip": WidgetOffset(x_share=-0.95, y_share=0.68),
        "you_panel": WidgetOffset(x_share=-0.02, y_share=0.99),
        "objective_strip": WidgetOffset(x_share=0.5, y_share=-0.02),
        "overview": WidgetOffset(x_share=0.4, y_share=0.3),
    }
    assert load_layout(layout_path) == served


def test_the_layout_file_is_a_setting(tmp_path: Path) -> None:
    layout_path = tmp_path / "elsewhere" / "layout.json"
    assert Settings(layout=layout_path).layout == layout_path
