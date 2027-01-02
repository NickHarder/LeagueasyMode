"""The overlay's local web server: the widgets' page, and the engine's state as JSON and a stream.

It listens on 127.0.0.1 only. A request naming any host other than 127.0.0.1 or localhost is
refused, so that a web page elsewhere cannot reach it by pointing its own domain name at
127.0.0.1 (DNS rebinding).
"""

import asyncio
import dataclasses
import json
import logging
import re
from collections.abc import Awaitable, Callable
from importlib import resources
from pathlib import Path
from typing import Annotated, Final, Literal

from aiohttp import hdrs, web
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
)

from leagueasymode.accuracy_history import read_accuracy_history
from leagueasymode.engine import OverlayEngine
from leagueasymode.friends import FriendsList, save_friends
from leagueasymode.game_trends import TrendsKeeper, trends_of
from leagueasymode.overlay_state import (
    MovableWidget,
    OverlayLayout,
    OverlayPreferences,
    OverlayState,
    WidgetOffset,
)
from leagueasymode.preferences import save_layout, save_preferences
from leagueasymode.roast.case import CaseOptions
from leagueasymode.roast.case_view import CaseView, case_options_of, case_view
from leagueasymode.roast.claude_take import ClaudeTakeSettings, save_claude_take_settings
from leagueasymode.roast.last_game import LastGameRoast, roast_path_beside
from leagueasymode.roast.suggestions import roast_suggestions

logger = logging.getLogger(__name__)

# This machine by name, and a port after it: matched whole, so that nothing else can stand in the
# Host beside the name ("127.0.0.1:x@evil.example").
LOCAL_HOST_PATTERN: Final = re.compile(r"(?:127\.0\.0\.1|localhost)(?::[0-9]+)?")
# The header the macOS app sends with a mark.
MARK_REQUEST_HEADER: Final = "X-LeagueasyMode-Request"
MARK_REQUEST_VALUE: Final = "mark"
# The same header's value for a change of preferences, from the settings page.
PREFERENCES_REQUEST_VALUE: Final = "preferences"
# And for a change of Claude's take's settings (phase 11.8), also from the settings page.
CLAUDE_TAKE_REQUEST_VALUE: Final = "claude-take"
# And for a change of the friends list, also from the settings page.
FRIENDS_REQUEST_VALUE: Final = "friends"
# And for a round of sending games, from the status page.
SEND_GAMES_REQUEST_VALUE: Final = "send-games"
# And for a problem report, from the macOS app.
REPORT_REQUEST_VALUE: Final = "report"
# Where a browser says a request comes from, and what it says of this server's own pages and of an
# address the player typed in.
SITE_HEADER: Final = "Sec-Fetch-Site"
OWN_SITE_VALUES: Final = frozenset({"same-origin", "none"})
LONGEST_NOTE: Final = 4000
# The app's lines are a few words each (a build, a state, a window's place); these are far above
# any of them, and keep one request from writing a megabyte into a report that is then sent.
LONGEST_APP_LINE_NAME: Final = 100
LONGEST_APP_LINE: Final = 2000
MOST_APP_LINES: Final = 20


class ReportRequest(BaseModel):
    """What the macOS app sends with a request for a problem report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    note: str = Field(default="", max_length=LONGEST_NOTE)
    app: dict[
        Annotated[str, StringConstraints(max_length=LONGEST_APP_LINE_NAME)],
        Annotated[str, StringConstraints(max_length=LONGEST_APP_LINE)],
    ] = Field(default_factory=dict, max_length=MOST_APP_LINES)


# And for a move of the widgets, from the overlay page in edit mode.
LAYOUT_REQUEST_VALUE: Final = "layout"
ENEMY_SLOT_COUNT: Final = 5


class MarkRequest(BaseModel):
    """A mark from the macOS app: an enemy by their place in the strip, and the spell they used."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enemy_slot: int = Field(ge=1, le=ENEMY_SLOT_COUNT)
    spell: Literal["flash", "summoner", "ultimate"]


# Set when the server shuts down, so that open streams end at once instead of at their next
# keep-alive, which would hold the shutdown up for as long as that.
SHUTTING_DOWN_KEY: Final = web.AppKey("shutting_down", asyncio.Event)
# With no new state for this long, the stream sends a sign of life. The page takes five seconds
# without a word for a stopped engine, and a game whose clock stands still brings no new state.
KEEPALIVE_INTERVAL_SECONDS: Final = 2.0
# An event of its own, not a comment: a page hears events only.
SIGN_OF_LIFE_EVENT: Final = b"event: alive\ndata: 1\n\n"


@dataclasses.dataclass(frozen=True)
class OffsetLimits:
    """How far a widget may be moved from its usual place and still show, in window shares."""

    least_x_share: float
    most_x_share: float
    least_y_share: float
    most_y_share: float


# From each widget's usual place in `overlay.css`: the point it is held by (the strips by the top's
# middle, the enemy strip by its top right, the You panel and the overview by their top left) stays
# in the window or close to it. The limits only refuse what nobody could want, for the page shows a
# widget inside the window whatever its place: they are loose enough for every place a drag can
# reach, at any size of the widget, on a window from 600 to 2160 points high. The first two and the
# You panel start a fixed few points from the window's top, a smaller share the taller it is.
WIDGET_OFFSET_LIMITS: Final[dict[MovableWidget, OffsetLimits]] = {
    "objective_strip": OffsetLimits(-0.5, 0.5, -0.02, 0.99),
    "callouts": OffsetLimits(-0.5, 0.5, -0.12, 0.99),
    "enemy_strip": OffsetLimits(-0.98, 0.02, -0.32, 0.68),
    "you_panel": OffsetLimits(-0.02, 0.98, -0.12, 0.99),
    "overview": OffsetLimits(-0.06, 0.93, -0.22, 0.77),
}
WEB_ASSET_PACKAGE: Final = "leagueasymode.overlay_web"
WEB_ASSETS: Final = {
    "/": ("index.html", "text/html"),
    "/overlay.js": ("overlay.js", "text/javascript"),
    "/clock_text.js": ("clock_text.js", "text/javascript"),
    "/off_rift.js": ("off_rift.js", "text/javascript"),
    "/big_lead.js": ("big_lead.js", "text/javascript"),
    "/rift.js": ("rift.js", "text/javascript"),
    "/state.js": ("state.js", "text/javascript"),
    "/layout.js": ("layout.js", "text/javascript"),
    "/speech.js": ("speech.js", "text/javascript"),
    "/spell_pictures.js": ("spell_pictures.js", "text/javascript"),
    "/marking.js": ("marking.js", "text/javascript"),
    "/roast_card.js": ("roast_card.js", "text/javascript"),
    "/overlay.css": ("overlay.css", "text/css"),
    "/summary.html": ("summary.html", "text/html"),
    "/summary.js": ("summary.js", "text/javascript"),
    "/deaths_section.js": ("deaths_section.js", "text/javascript"),
    "/leads_section.js": ("leads_section.js", "text/javascript"),
    "/page_elements.js": ("page_elements.js", "text/javascript"),
    "/summary_state.js": ("summary_state.js", "text/javascript"),
    "/summary.css": ("summary.css", "text/css"),
    "/trends.html": ("trends.html", "text/html"),
    "/trends.js": ("trends.js", "text/javascript"),
    "/trends_state.js": ("trends_state.js", "text/javascript"),
    "/case_file.js": ("case_file.js", "text/javascript"),
    "/case_state.js": ("case_state.js", "text/javascript"),
    "/settings.html": ("settings.html", "text/html"),
    "/settings.js": ("settings.js", "text/javascript"),
    "/status.html": ("status.html", "text/html"),
    "/how-to-use.html": ("how-to-use.html", "text/html"),
    "/status.js": ("status.js", "text/javascript"),
    "/status_state.js": ("status_state.js", "text/javascript"),
}

type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def create_overlay_application(
    engine: OverlayEngine,
    *,
    summary_path: Path | None = None,
    history_path: Path | None = None,
    trends_keeper: TrendsKeeper | None = None,
    preferences_path: Path | None = None,
    layout_path: Path | None = None,
    friends_path: Path | None = None,
    claude_take_path: Path | None = None,
    send_games: Callable[[], Awaitable[None]] | None = None,
    make_report: Callable[[str, dict[str, str]], Awaitable[str]] | None = None,
) -> web.Application:
    """Return the overlay's web application.

    Args:
        engine: The engine whose state is served.
        summary_path: The last game's summary, served at `/summary`; None to serve none. Its
            case is built at `/case` from the file beside it (`roast_path_beside`).
        history_path: The accuracy history, served at `/history`; None to serve none.
        trends_keeper: The trends over every recorded game, served at `/trends`; None to serve
            them empty.
        preferences_path: Where a change of preferences is kept; None to keep it for this run.
        layout_path: Where a move of the widgets is kept; None to keep it for this run.
        friends_path: Where a change of the friends list is kept; None to keep it for this run.
        claude_take_path: Where a change of Claude's take's settings is kept; None for this run.
        send_games: Sends the recorded games not yet sent (`recording/sender.py`), which the
            status page asks for at `POST /games/send`; None when games are not sent.
        make_report: Makes a problem report from the player's note and the app's lines and
            returns its name (`problem_report.py`), which the app asks for at `POST /report`;
            None when reports are not made.

    Returns:
        The application.
    """
    application = web.Application(middlewares=[_refuse_other_hosts])
    shutting_down = asyncio.Event()
    application[SHUTTING_DOWN_KEY] = shutting_down

    async def announce_shutdown(_application: web.Application) -> None:
        shutting_down.set()

    application.on_shutdown.append(announce_shutdown)

    async def state(_request: web.Request) -> web.Response:
        return web.json_response(text=engine.current_state.model_dump_json())

    async def events(request: web.Request) -> web.StreamResponse:
        return await _stream_states(request, engine, shutting_down)

    async def mark(request: web.Request) -> web.Response:
        # A page elsewhere cannot send this header without a preflight this server never
        # answers, so only the macOS app, or another program on this machine, can mark.
        if request.headers.get(MARK_REQUEST_HEADER) != MARK_REQUEST_VALUE:
            return web.json_response({"message": "marks come from the app"}, status=403)
        try:
            mark_request = MarkRequest.model_validate_json(await request.read())
        except ValidationError:
            return web.json_response({"message": "not a mark"}, status=400)
        timer = engine.mark_cooldown(mark_request.enemy_slot, mark_request.spell)
        if timer is None:
            return web.json_response(
                {"message": "no game, no such enemy, or no cooldowns for this patch yet"},
                status=409,
            )
        return web.json_response(text=timer.model_dump_json())

    async def summary(_request: web.Request) -> web.Response:
        summary_text = await asyncio.to_thread(_text_or_none, summary_path)
        if summary_text is None:
            return web.json_response({"message": "no game recorded yet"}, status=404)
        try:
            kept_summary = _with_every_field(json.loads(summary_text))
        except ValueError:
            # A cut file is no summary: the window shows none, as before any game.
            return web.json_response({"message": "the last game's summary is damaged"}, status=404)
        if engine.preferences.show_experimental_estimates:
            return web.json_response(kept_summary)
        return web.json_response(_without_the_win_chance(kept_summary))

    async def history(_request: web.Request) -> web.Response:
        games = (
            await asyncio.to_thread(read_accuracy_history, history_path)
            if history_path is not None
            else []
        )
        return web.json_response({"games": [dataclasses.asdict(game) for game in games]})

    async def status(_request: web.Request) -> web.Response:
        return web.json_response(text=engine.status.report().model_dump_json())

    application.router.add_get("/status", status)
    _add_the_players_choices(
        application,
        engine,
        preferences_path=preferences_path,
        layout_path=layout_path,
        friends_path=friends_path,
        claude_take_path=claude_take_path,
    )
    application.router.add_get("/summary", summary)
    _add_the_last_games_case(application, engine, summary_path)
    application.router.add_get("/history", history)
    _add_trends(application, engine, trends_keeper)
    _add_spell_pictures(application, engine)
    application.router.add_get("/state", state)
    application.router.add_get("/events", events)
    application.router.add_post("/marks", mark)
    for route_path, (file_name, content_type) in WEB_ASSETS.items():
        application.router.add_get(route_path, _asset_handler(file_name, content_type))
    _add_game_sending(application, send_games)
    _add_problem_reports(application, make_report)
    return application


def _add_spell_pictures(application: web.Application, engine: OverlayEngine) -> None:
    """Serve the summoner spells' pictures (`/spell-pictures/SummonerFlash.png`) the engine has.

    From memory, so that no request names a file.

    Args:
        application: The overlay's application.
        engine: The engine, which loads each patch's pictures.
    """

    async def spell_picture(request: web.Request) -> web.Response:
        picture = engine.spell_picture(request.match_info["picture_id"])
        if picture is None:
            return web.json_response({"message": "no such picture yet"}, status=404)
        return web.Response(
            body=picture,
            content_type="image/png",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    application.router.add_get("/spell-pictures/{picture_id:[A-Za-z0-9_]+}.png", spell_picture)


def _add_problem_reports(
    application: web.Application,
    make_report: Callable[[str, dict[str, str]], Awaitable[str]] | None,
) -> None:
    """Add `POST /report`, where the macOS app asks for a problem report.

    Args:
        application: The overlay's application.
        make_report: Makes a report and returns its name; None when reports are not made.
    """

    async def report(request: web.Request) -> web.Response:
        if request.headers.get(MARK_REQUEST_HEADER) != REPORT_REQUEST_VALUE:
            return web.json_response({"message": "a report comes from the app"}, status=403)
        if make_report is None:
            return web.json_response({"message": "reports are not made"}, status=404)
        try:
            report_request = ReportRequest.model_validate_json(await request.read())
        except ValidationError:
            return web.json_response({"message": "not a report request"}, status=400)
        report_name = await make_report(report_request.note, report_request.app)
        return web.json_response({"report": report_name}, status=201)

    application.router.add_post("/report", report)


def _add_game_sending(
    application: web.Application, send_games: Callable[[], Awaitable[None]] | None
) -> None:
    """Add `POST /games/send`, where the status page asks for a round of sending games.

    Args:
        application: The overlay's application.
        send_games: Sends the recorded games not yet sent; None when games are not sent.
    """
    sending_rounds: set[asyncio.Future[None]] = set()

    async def send_games_now(request: web.Request) -> web.Response:
        if request.headers.get(MARK_REQUEST_HEADER) != SEND_GAMES_REQUEST_VALUE:
            return web.json_response({"message": "a round comes from the status page"}, status=403)
        if send_games is None:
            return web.json_response({"message": "games are not sent"}, status=404)
        # The round runs on after the answer; the status page shows how it goes.
        sending_round: asyncio.Future[None] = asyncio.ensure_future(send_games())
        sending_rounds.add(sending_round)
        sending_round.add_done_callback(sending_rounds.discard)
        return web.json_response({"message": "sending"}, status=202)

    application.router.add_post("/games/send", send_games_now)


def _add_trends(
    application: web.Application, engine: OverlayEngine, trends_keeper: TrendsKeeper | None
) -> None:
    """Serve the trends over every recorded game (`/trends`), which the trends page asks for.

    Asking has the recordings not yet read read in the background, but never during a game.

    Args:
        application: The overlay's web application.
        engine: The engine, for whether a game is on.
        trends_keeper: Reads and keeps the games; None to serve no game.
    """

    async def trends(_request: web.Request) -> web.Response:
        current_trends = (
            await trends_keeper.current_trends(
                is_game_running=lambda: engine.current_state.is_game_running
            )
            if trends_keeper is not None
            else trends_of([], unread_recording_names=[], is_waiting=False)
        )
        return web.json_response(text=current_trends.model_dump_json())

    async def stop_reading(_application: web.Application) -> None:
        if trends_keeper is not None:
            await trends_keeper.stop()

    application.router.add_get("/trends", trends)
    application.on_shutdown.append(stop_reading)


def _add_the_last_games_case(
    application: web.Application, engine: OverlayEngine, summary_path: Path | None
) -> None:
    """Serve the last game's case (`/case`) and the line the copy shortcut copies (`/closing-line`).

    Args:
        application: The overlay's web application.
        engine: The engine, for its thresholds and whether a game is on.
        summary_path: The last game's summary; its case is kept beside it. None to serve none.
    """
    # The case the post-game window last showed, which the copy shortcut copies (phase 11.4).
    shown_case = ShownCase()
    no_case_answer = {"message": "no case yet: no game recorded, or its details have not come"}
    another_site_answer = {"message": "the case is for this server's own pages and the app"}

    async def last_game_roast() -> LastGameRoast | None:
        return await asyncio.to_thread(
            _last_game_roast_or_none,
            roast_path_beside(summary_path) if summary_path is not None else None,
        )

    async def case(request: web.Request) -> web.Response:
        # Asking has Claude write a take, and chooses the line the app copies next.
        if _is_from_another_site(request):
            return web.json_response(another_site_answer, status=403)
        try:
            options = case_options_of(request.query)
        except ValueError as error:
            return web.json_response({"message": str(error)}, status=400)
        last_game = await last_game_roast()
        if last_game is None:
            return web.json_response(no_case_answer, status=404)
        view = await asyncio.to_thread(case_view, last_game, options, engine.tuning.roast)
        shown_case.options = options
        take, is_pending = engine.claude_take.take_for(
            view.closing_line, _champions_of(view), view.closing_line_limit
        )
        with_take = view.model_copy(update={"claude_take": take, "claude_take_pending": is_pending})
        return web.json_response(text=with_take.model_dump_json())

    async def closing_line(request: web.Request) -> web.Response:
        # The app's ⌃⌥C asks for the line the window shows; pressed again, for the takes after it.
        # During a game, for the newest moment or team call, and pressed again, the one before.
        if _is_from_another_site(request):
            return web.json_response(another_site_answer, status=403)
        later_takes_text = request.query.get("next", "0")
        if not later_takes_text.isdigit():
            return web.json_response({"message": "next is a whole number"}, status=400)
        if engine.current_state.is_game_running:
            # During a game: the newest moment about a friend (11.6) or team call (11.9), then the
            # ones before it.
            lines = engine.lines_to_copy
            if not lines:
                return web.json_response(
                    {"message": "nothing to copy during a game until a moment or a team call"},
                    status=409,
                )
            earlier_lines = int(later_takes_text)
            return web.json_response(
                {"text": lines[-1 - earlier_lines % len(lines)], "take": earlier_lines}
            )
        last_game = await last_game_roast()
        if last_game is None:
            return web.json_response(no_case_answer, status=404)
        take = shown_case.options.take + int(later_takes_text)
        options = shown_case.options.model_copy(update={"take": take})
        view = await asyncio.to_thread(case_view, last_game, options, engine.tuning.roast)
        # Claude's take when it is on and ready, as the window shows it; else the approved line.
        claude_take, _ = engine.claude_take.take_for(
            view.closing_line, _champions_of(view), view.closing_line_limit
        )
        return web.json_response({"text": claude_take or view.closing_line, "take": take})

    async def roast_suggestions_route(request: web.Request) -> web.Response:
        # The overlay's roast card after a game: three lines at one spice level, and when the case
        # was kept, so the card shows only a case kept after the game it saw end.
        try:
            spice = case_options_of({"spice": request.query.get("spice", "3")}).spice
        except ValueError as error:
            return web.json_response({"message": str(error)}, status=400)
        roast_path = roast_path_beside(summary_path) if summary_path is not None else None
        kept = await asyncio.to_thread(_kept_roast_or_none, roast_path)
        if kept is None:
            return web.json_response(no_case_answer, status=404)
        last_game, kept_at = kept
        suggestions = await asyncio.to_thread(
            roast_suggestions, last_game, spice, engine.tuning.roast
        )
        return web.json_response(
            {"kept_at_seconds": kept_at, **suggestions.model_dump(mode="json")}
        )

    application.router.add_get("/case", case)
    application.router.add_get("/closing-line", closing_line)
    application.router.add_get("/roast-suggestions", roast_suggestions_route)


def _add_the_players_choices(
    application: web.Application,
    engine: OverlayEngine,
    *,
    preferences_path: Path | None,
    layout_path: Path | None,
    friends_path: Path | None,
    claude_take_path: Path | None,
) -> None:
    """Serve and take the player's choices: what the overlay shows, and where its widgets are.

    Args:
        application: The overlay's web application.
        engine: The engine, which sends the choices with its state.
        preferences_path: Where a change of preferences is kept; None to keep it for this run.
        layout_path: Where a move of the widgets is kept; None to keep it for this run.
        friends_path: Where a change of the friends list is kept; None to keep it for this run.
        claude_take_path: Where a change of Claude's take's settings is kept; None for this run.
    """

    async def preferences(_request: web.Request) -> web.Response:
        return web.json_response(text=engine.preferences.model_dump_json())

    async def change_preferences(request: web.Request) -> web.Response:
        # As with marks: a page elsewhere cannot send this header without a preflight this
        # server never answers, so only the settings page, served from here, can change them.
        if request.headers.get(MARK_REQUEST_HEADER) != PREFERENCES_REQUEST_VALUE:
            return web.json_response(
                {"message": "preferences come from the settings page"}, status=403
            )
        try:
            chosen = OverlayPreferences.model_validate_json(await request.read())
        except ValidationError:
            return web.json_response({"message": "not preferences"}, status=400)
        engine.set_preferences(chosen)
        if preferences_path is not None:
            await asyncio.to_thread(save_preferences, preferences_path, chosen)
        return web.json_response(text=chosen.model_dump_json())

    async def layout(_request: web.Request) -> web.Response:
        return web.json_response(text=engine.layout.model_dump_json())

    async def change_layout(request: web.Request) -> web.Response:
        # As with preferences: only the overlay page, served from here, can send this header.
        if request.headers.get(MARK_REQUEST_HEADER) != LAYOUT_REQUEST_VALUE:
            return web.json_response({"message": "a layout comes from the overlay"}, status=403)
        try:
            asked_layout = OverlayLayout.model_validate_json(await request.read())
        except ValidationError:
            return web.json_response({"message": "not a layout"}, status=400)
        moved = _kept_on_screen(asked_layout)
        engine.set_layout(moved)
        if layout_path is not None:
            await asyncio.to_thread(save_layout, layout_path, moved)
        return web.json_response(text=moved.model_dump_json())

    async def friends(_request: web.Request) -> web.Response:
        return web.json_response(text=engine.friends.model_dump_json())

    async def change_friends(request: web.Request) -> web.Response:
        # As with preferences: only the settings page, served from here, can send this header.
        if request.headers.get(MARK_REQUEST_HEADER) != FRIENDS_REQUEST_VALUE:
            return web.json_response({"message": "friends come from the settings page"}, status=403)
        try:
            chosen = FriendsList.model_validate_json(await request.read())
        except ValidationError as error:
            # Pydantic writes "Value error, " before the validator's own words.
            reasons = "; ".join(
                str(problem["msg"]).removeprefix("Value error, ") for problem in error.errors()
            )
            return web.json_response({"message": reasons}, status=400)
        engine.set_friends(chosen)
        if friends_path is not None:
            await asyncio.to_thread(save_friends, friends_path, chosen)
        return web.json_response(text=chosen.model_dump_json())

    async def claude_take(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "settings": engine.claude_take.settings.model_dump(),
                "is_available": engine.claude_take.is_available,
            }
        )

    async def change_claude_take(request: web.Request) -> web.Response:
        # As with preferences: only the settings page, served from here, can send this header.
        if request.headers.get(MARK_REQUEST_HEADER) != CLAUDE_TAKE_REQUEST_VALUE:
            return web.json_response(
                {"message": "Claude's take's settings come from the settings page"}, status=403
            )
        try:
            chosen = ClaudeTakeSettings.model_validate_json(await request.read())
        except ValidationError:
            return web.json_response({"message": "not Claude's take's settings"}, status=400)
        engine.claude_take.set_settings(chosen)
        if claude_take_path is not None:
            await asyncio.to_thread(save_claude_take_settings, claude_take_path, chosen)
        return web.json_response(
            {"settings": chosen.model_dump(), "is_available": engine.claude_take.is_available}
        )

    application.router.add_get("/claude-take", claude_take)
    application.router.add_put("/claude-take", change_claude_take)
    application.router.add_get("/friends", friends)
    application.router.add_put("/friends", change_friends)
    application.router.add_get("/layout", layout)
    application.router.add_put("/layout", change_layout)
    application.router.add_get("/preferences", preferences)
    application.router.add_put("/preferences", change_preferences)


def _kept_on_screen(layout: OverlayLayout) -> OverlayLayout:
    """Return a layout with every widget's place pulled back into the window or close to it.

    A drag cannot leave the window, for the page drops a widget inside it, but the Settings
    sliders run a whole screen each way. The page shows a widget wholly inside the window
    whatever its place (`keepInWindow` in `layout.ts`), so this only keeps a place nobody could
    want out of the file.

    Args:
        layout: The layout as it was asked for.

    Returns:
        The layout, each offset within `WIDGET_OFFSET_LIMITS`.
    """
    offsets_on_screen = {
        widget: _offset_within(offset, WIDGET_OFFSET_LIMITS[widget])
        for widget, offset in layout.offsets.items()
    }
    return layout.model_copy(update={"offsets": offsets_on_screen})


def _offset_within(offset: WidgetOffset, limits: OffsetLimits) -> WidgetOffset:
    """Return a widget's offset, each share pulled back to its limit where it is past it.

    Args:
        offset: How far the widget was moved.
        limits: How far it may be.

    Returns:
        The offset within the limits.
    """
    return WidgetOffset(
        x_share=min(max(offset.x_share, limits.least_x_share), limits.most_x_share),
        y_share=min(max(offset.y_share, limits.least_y_share), limits.most_y_share),
    )


@web.middleware
async def _refuse_other_hosts(request: web.Request, handler: Handler) -> web.StreamResponse:
    """Refuse a request whose Host names anything but this machine, or that has none.

    The header itself is read: for a request without one, `request.host` is the socket's own
    address.

    Args:
        request: The request.
        handler: The route's handler.

    Returns:
        The handler's response, or 403.
    """
    if LOCAL_HOST_PATTERN.fullmatch(request.headers.get(hdrs.HOST, "")) is None:
        return web.json_response({"message": "this server answers only 127.0.0.1"}, status=403)
    return await handler(request)


def _is_from_another_site(request: web.Request) -> bool:
    """Whether a page of another site made a request, by what its browser says of it.

    A browser says where a request comes from in headers no page can change: `Sec-Fetch-Site` on
    each one to this machine, and `Origin` on a script's, but not on an image's. The macOS app is no
    browser and sends neither; the routes that take a change ask for a header of the app's own.

    Args:
        request: The request.

    Returns:
        Whether another site's page made it. Another port of this machine is another site.
    """
    site = request.headers.get(SITE_HEADER, "same-origin")
    own_origin = f"{request.scheme}://{request.host}"
    origin = request.headers.get(hdrs.ORIGIN, own_origin)
    return site not in OWN_SITE_VALUES or origin != own_origin


async def _stream_states(
    request: web.Request, engine: OverlayEngine, shutting_down: asyncio.Event
) -> web.StreamResponse:
    """Send the current state, then each new one, as server-sent events until the reader leaves.

    While no new state comes, a sign of life goes out every two seconds, so that the page can tell
    a quiet engine from a stopped one.

    Args:
        request: The request.
        engine: The engine.
        shutting_down: Set when the server shuts down, which ends the stream at once.

    Returns:
        The stream, once the reader has gone or the server is shutting down.
    """
    response = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await response.prepare(request)
    updates = engine.subscribe()
    try:
        await response.write(_event_bytes(engine.current_state))
        while not shutting_down.is_set():
            new_state = await _next_state_or_none(updates, shutting_down)
            if new_state is not None:
                await response.write(_event_bytes(new_state))
            elif not shutting_down.is_set():
                await response.write(SIGN_OF_LIFE_EVENT)
        return response
    except ConnectionResetError:
        return response
    finally:
        engine.unsubscribe(updates)


async def _next_state_or_none(
    updates: asyncio.Queue[OverlayState], shutting_down: asyncio.Event
) -> OverlayState | None:
    """Wait for the next state, the shutdown, or the keep-alive interval, whichever comes first.

    Args:
        updates: The subscriber's queue.
        shutting_down: Set when the server shuts down.

    Returns:
        The next state, or None when the shutdown or the keep-alive interval came first.
    """
    next_state_task = asyncio.ensure_future(updates.get())
    shutdown_task = asyncio.ensure_future(shutting_down.wait())
    finished_tasks, pending_tasks = await asyncio.wait(
        {next_state_task, shutdown_task},
        timeout=KEEPALIVE_INTERVAL_SECONDS,
        return_when=asyncio.FIRST_COMPLETED,
    )
    for pending_task in pending_tasks:
        pending_task.cancel()
    if next_state_task in finished_tasks:
        return next_state_task.result()
    return None


def _event_bytes(state: OverlayState) -> bytes:
    """Return one server-sent event carrying a state.

    Args:
        state: The state.

    Returns:
        The event's bytes.
    """
    return b"data: " + state.model_dump_json().encode() + b"\n\n"


def _champions_of(view: CaseView) -> frozenset[str]:
    """Return the champions of a case's game, which Claude's take slots out of a line."""
    return frozenset(player.champion for player in view.players)


@dataclasses.dataclass
class ShownCase:
    """The options of the case the post-game window last showed; the defaults before it asks."""

    options: CaseOptions = dataclasses.field(default_factory=CaseOptions)


def _last_game_roast_or_none(roast_path: Path | None) -> LastGameRoast | None:
    """Return what the last game's case is built from.

    Args:
        roast_path: The file it is kept in; None for none.

    Returns:
        It; None when there is no file, or one written by another version that cannot be read.
    """
    roast_text = _text_or_none(roast_path)
    if roast_text is None:
        return None
    try:
        return LastGameRoast.model_validate_json(roast_text)
    except ValidationError:
        return None


def _kept_roast_or_none(roast_path: Path | None) -> tuple[LastGameRoast, float] | None:
    """Return what the last game's case is built from, and when it was kept.

    Args:
        roast_path: The file it is kept in; None for none.

    Returns:
        It and its file's modification time, in seconds since the epoch; None as
        `_last_game_roast_or_none` gives none, or when the file went in between.
    """
    last_game = _last_game_roast_or_none(roast_path)
    if last_game is None or roast_path is None:
        return None
    try:
        kept_at = roast_path.stat().st_mtime
    except OSError:
        return None
    return last_game, kept_at


def _text_or_none(file_path: Path | None) -> str | None:
    """Return a file's text.

    Args:
        file_path: The file; None for none.

    Returns:
        The text; None when there is no file, or its bytes are not UTF-8 text.
    """
    if file_path is None:
        return None
    try:
        return file_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        logger.warning("could not read %s: it is not UTF-8 text", file_path.name)
        return None


def _with_every_field(summary: JsonValue) -> JsonValue:
    """Return the last game's summary with the fields that came after the build that wrote it.

    Args:
        summary: The summary, as `last-game.json` holds it, maybe written by an older build.

    Returns:
        The summary, null for each field it lacks.
    """
    return {"deaths": None, "big_leads": None, **summary} if isinstance(summary, dict) else summary


def _without_the_win_chance(summary: JsonValue) -> JsonValue:
    """Return the last game's summary with its win chance and the swings read from it emptied.

    The win chance has not beaten a coin flip on the owner's recorded games (an independent
    review, 2026-11-04), so the post-game window hides it as the overlay does, unless "Show
    experimental estimates" is on. The file keeps it, so turning the setting on shows it again.

    Args:
        summary: The summary, as `last-game.json` holds it.

    Returns:
        The summary, the win chance and the swings empty where it has them.
    """
    if not isinstance(summary, dict):
        return summary
    return {
        **summary,
        **{field_name: [] for field_name in ("win_chance", "swings") if field_name in summary},
    }


def _asset_handler(file_name: str, content_type: str) -> Handler:
    """Return a handler that serves one of the widgets' files from the package.

    Args:
        file_name: The file, in `leagueasymode/overlay_web/`.
        content_type: Its media type.

    Returns:
        The handler.
    """

    async def asset(_request: web.Request) -> web.Response:
        asset_bytes = await asyncio.to_thread(
            resources.files(WEB_ASSET_PACKAGE).joinpath(file_name).read_bytes
        )
        return web.Response(
            body=asset_bytes, content_type=content_type, headers={"Cache-Control": "no-cache"}
        )

    return asset
