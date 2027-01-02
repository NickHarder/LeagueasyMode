"""The overlay page in Chromium, handed its states one at a time instead of a replayed game.

The page is the real one, served by the real server, so a move of the widgets or a mark goes to a
real engine. Only the stream of states is stood in for: the test pushes each state, and each sign
of life, when it wants the page to have it, which a replay's clock cannot promise.
"""

import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final, Literal

import aiohttp
import pytest
from playwright.async_api import Page

from browser_pages import open_page
from leagueasymode.engine import OverlayEngine
from leagueasymode.game_api import GameApiClient
from leagueasymode.overlay_server import create_overlay_application
from leagueasymode.overlay_state import (
    BackEstimate,
    BuffTimer,
    Callout,
    CalloutKind,
    CampTimer,
    CombatStats,
    CooldownTimer,
    DragonTimer,
    FightEstimate,
    GoldEstimate,
    HowlingAbyssBase,
    InhibitorTimer,
    JunglePath,
    LaneOpponent,
    LaneStructures,
    LevelEstimate,
    MinimapLayout,
    NextItemEstimate,
    NumbersWindow,
    ObjectiveContest,
    ObjectiveTimer,
    OpenNexus,
    OverlayLayout,
    OverlayPreferences,
    OverlayState,
    PlayerCard,
    PlayerIntel,
    PositionClue,
    PositionEstimate,
    QueueRecord,
    RankedStanding,
    RegionChance,
    SpellToMark,
    TeamGold,
    TeamItemGold,
    WardEstimate,
    WinChance,
    WinReason,
    YouPanel,
)
from leagueasymode.preferences import load_layout
from local_servers import serve, unused_local_url

type MarkedSpell = Literal["flash", "summoner", "ultimate"]
type NextBuilding = Literal[
    "outer_turret", "inhibitor_turret", "inhibitor", "nexus_turret", "nexus"
]

# Stands in for the browser's EventSource: the page's listeners are kept, and `pushEvent` calls
# them as the stream would, with a state ("message"), a sign of life ("alive") or a drop ("error").
PUSHED_EVENTS: Final = """
window.streamListeners = {};
window.EventSource = class {
    constructor(url) { this.url = url; }
    addEventListener(type, listener) {
        (window.streamListeners[type] ??= []).push(listener);
    }
    close() {}
};
window.pushEvent = (type, data) =>
    (window.streamListeners[type] ?? []).forEach((listener) => listener({ data }));
"""
# Every setting that shows more, and none that shows less: the fullest overlay a player can ask for.
EVERY_OPTION: Final = OverlayPreferences(
    click_to_mark=True,
    detailed_enemy_rows=True,
    show_experimental_estimates=True,
    show_ultimate_count=True,
)
TEAM_SIDES: Final[tuple[Literal["ally", "enemy"], ...]] = ("ally", "enemy")
ROLES: Final = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
ALLY_CHAMPIONS: Final = ("Garen", "Lee Sin", "Ahri", "Jinx", "Thresh")
# Long names on purpose: the longest a row has to hold.
ENEMY_CHAMPIONS: Final = (
    "Aurelion Sol",
    "Nunu & Willump",
    "Twisted Fate",
    "Miss Fortune",
    "Renata Glasc",
)
OTHER_SUMMONER_SPELLS: Final = ("Teleport", "Smite", "Ignite", "Heal", "Exhaust")
SPELL_PICTURE_IDS: Final = {
    "Flash": "SummonerFlash",
    "Teleport": "SummonerTeleport",
    "Smite": "SummonerSmite",
    "Ignite": "SummonerDot",
    "Heal": "SummonerHeal",
    "Exhaust": "SummonerExhaust",
}
SHOWN_CALLOUTS: Final[tuple[tuple[CalloutKind, str], ...]] = (
    ("cooldown_ready", "Renata Glasc's Flash is up"),
    ("cooldown_ready", "Aurelion Sol's Teleport is up"),
    ("missing", "Nunu & Willump missing 0:25, last seen at Dragon"),
    ("cooldown_ready", "Miss Fortune's ultimate is up"),
)
# The longest callout there is, as the engine words it (`inference/callouts.py`): where the jungler
# with the longest name usually starts and goes.
LONGEST_CALLOUT_TEXT: Final = (
    "Nunu & Willump usually starts bot (14 of 20): often top side 3:00 to 3:45"
)
CAMP_PLACES: Final = (
    ("their blue", 11000.0, 7000.0),
    ("their gromp", 12700.0, 6400.0),
    ("their wolves", 11000.0, 8400.0),
    ("their raptors", 7800.0, 9500.0),
    ("their red", 7100.0, 10900.0),
    ("their krugs", 6400.0, 12100.0),
)
# An ARAM's players: their level, their games in its queue and how many they won. The spread is the
# recorded games': a few have hardly played the queue.
ARAM_PLAYERS: Final[dict[str, tuple[tuple[int, int, int], ...]]] = {
    "ally": ((6, 21, 12), (5, 19, 9), (6, 20, 11), (7, 3, 1), (6, 0, 0)),
    "enemy": ((6, 20, 6), (5, 17, 10), (5, 21, 14), (6, 16, 8), (5, 12, 7)),
}
# What each pill of the strip says, as [kind, words]. Read at once, for the page draws them anew
# every quarter second. The nexus turrets are drawn and have no words: `NEXUS_TURRETS` reads them.
PILL_TEXTS: Final = """() => [...document.querySelectorAll('#objective-pills .pill')].map((pill) =>
    [pill.dataset.kind, [...pill.children].map((part) => part.textContent)
        .filter((text) => text !== '').join(' ')])"""
# What each widget covers, as [left, top, right, bottom], by its id; the two strips that span the
# window's width by what they hold, which is all of them that shows. A widget not showing is left
# out.
WIDGET_BOXES: Final = """() => {
    const boxes = {};
    const ids = ['objective-strip', 'callouts', 'enemy-strip', 'you-panel', 'overview', 'minimap'];
    for (const id of ids) {
        const element = document.getElementById(id);
        const spansTheWidth = id === 'objective-strip' || id === 'callouts';
        const parts = spansTheWidth
            ? [...element.querySelectorAll('.widget, .pill, .callout')]
            : [element];
        const shown = parts
            .map((part) => part.getBoundingClientRect())
            .filter((box) => box.width > 0 && box.height > 0);
        if (shown.length > 0) {
            boxes[id] = [
                Math.min(...shown.map((box) => box.left)),
                Math.min(...shown.map((box) => box.top)),
                Math.max(...shown.map((box) => box.right)),
                Math.max(...shown.map((box) => box.bottom)),
            ];
        }
    }
    return boxes;
}"""


# Stands in for the font the widgets ask for first. DejaVu Sans, which Linux computers have, and
# Verdana, which Macs have, are drawn to the same widths, about a sixth wider than Inter's.
WIDE_FONT_FACE: Final = """@font-face {
    font-family: "-apple-system";
    src: local("DejaVu Sans Bold"), local("DejaVuSans-Bold"),
        local("Verdana Bold"), local("Verdana-Bold");
    font-weight: 100 900;
}"""
IS_WIDE_FONT_LOADED: Final = """() => document.fonts.load('600 12px "-apple-system"')
    .then((faces) => faces.length > 0, () => false)"""


@contextlib.asynccontextmanager
async def open_pushed_page(
    tmp_path: Path, width: int, height: int, *, device_scale_factor: float = 1
) -> AsyncIterator[tuple[Page, OverlayEngine]]:
    layout_path = tmp_path / "layout.json"
    async with aiohttp.ClientSession() as session:
        engine = OverlayEngine(
            GameApiClient(session, unused_local_url(), tls_context=None),
            poll_interval_seconds=1,
            layout=load_layout(layout_path),
        )
        application = create_overlay_application(engine, layout_path=layout_path)
        async with (
            serve(application) as overlay_url,
            open_page(width=width, height=height, device_scale_factor=device_scale_factor) as page,
        ):
            await page.add_init_script(PUSHED_EVENTS)
            await page.goto(overlay_url + "/")
            await page.wait_for_function("window.leagueasymodeSetDetailsHeld !== undefined")
            yield page, engine


async def push_state(page: Page, state: OverlayState) -> None:
    await page.evaluate("text => window.pushEvent('message', text)", state.model_dump_json())


async def push_sign_of_life(page: Page) -> None:
    await page.evaluate("window.pushEvent('alive', '1')")


async def draw_in_a_wide_font(page: Page) -> None:
    """Draw the widgets in the widest font they may meet, whatever this computer's own is."""
    await page.add_style_tag(content=WIDE_FONT_FACE)
    if not await page.evaluate(IS_WIDE_FONT_LOADED):
        pytest.skip("neither DejaVu Sans nor Verdana is on this computer")


async def widget_boxes(page: Page) -> dict[str, list[float]]:
    boxes: dict[str, list[float]] = await page.evaluate(WIDGET_BOXES)
    return boxes


async def hold_details(page: Page, *, is_held: bool) -> None:
    await page.evaluate(f"window.leagueasymodeSetDetailsHeld({'true' if is_held else 'false'})")


async def pill_texts(page: Page) -> list[list[str]]:
    texts: list[list[str]] = await page.evaluate(PILL_TEXTS)
    return texts


def spells_to_mark(slot: int) -> list[SpellToMark]:
    """An enemy's Flash and their other spell, each with its picture."""
    return [
        SpellToMark(name=name, picture_id=SPELL_PICTURE_IDS[name])
        for name in ("Flash", OTHER_SUMMONER_SPELLS[slot])
    ]


def quiet_state(
    game_time_seconds: float,
    preferences: OverlayPreferences | None = None,
    layout: OverlayLayout | None = None,
) -> OverlayState:
    """A running game with a dragon less than a minute away and five enemies, nothing else."""
    return OverlayState(
        is_game_running=True,
        game_time_seconds=game_time_seconds,
        dragon=DragonTimer(
            objective="dragon",
            status="respawning",
            spawns_at_game_time_seconds=game_time_seconds + 40.4,
            ally_dragon_count=1,
            enemy_dragon_count=2,
            soul_type="Infernal",
            soul_holder=None,
        ),
        players=[
            *(ally_card(slot) for slot in range(5)),
            *(
                PlayerCard(
                    champion_name=ENEMY_CHAMPIONS[slot],
                    side="enemy",
                    position=ROLES[slot],
                    role=ROLES[slot],
                    role_confidence="given",
                    level=11,
                    is_dead=False,
                    respawns_at_game_time_seconds=None,
                    item_gold=6200,
                    enemy_slot=slot + 1,
                    marked_spells=spells_to_mark(slot),
                    ultimate_rank=2,
                    has_learned_ultimate=True,
                )
                for slot in range(5)
            ),
        ],
        preferences=preferences or OverlayPreferences(),
        layout=layout or OverlayLayout(),
    )


def everyday_state(
    game_time_seconds: float = 900.0,
    preferences: OverlayPreferences | None = None,
    layout: OverlayLayout | None = None,
) -> OverlayState:
    """An ordinary moment of a Rift game, as the engine sends it with the default settings.

    Every enemy has a clue to their place: the jungler's is the Dragon just taken, the laners' are
    their own lanes. Held, the enemy strip shows the gold lead and the jungler's clue.
    """
    quiet = quiet_state(game_time_seconds, preferences, layout)
    busiest = worst_case_state(game_time_seconds)
    clue_places = (
        "in the top lane",
        "at Dragon",
        "in the mid lane",
        "in the bot lane",
        "in the bot lane",
    )
    enemy_cards = [
        card.model_copy(
            update={
                "last_clue": PositionClue(
                    kind="objective" if slot == 1 else "lane",
                    game_time_seconds=game_time_seconds - 11 - slot,
                    place=clue_places[slot],
                    point_name=None,
                    region="bot_river" if slot == 1 else "mid_lane",
                ),
            }
        )
        for slot, card in enumerate(card for card in quiet.players if card.side == "enemy")
    ]
    return quiet.model_copy(
        update={
            "players": [card for card in quiet.players if card.side == "ally"] + enemy_cards,
            "team_item_gold": busiest.team_item_gold,
            "team_gold": busiest.team_gold,
            "minimap": busiest.minimap,
        }
    )


def with_experimental_estimates(state: OverlayState) -> OverlayState:
    """The same moment with "Show experimental estimates" on: both chances and the camps down."""
    busiest = worst_case_state(state.game_time_seconds or 0.0)
    return state.model_copy(
        update={
            "win_chance": busiest.win_chance,
            "fight": busiest.fight,
            "camp_timers": busiest.camp_timers,
        }
    )


def grandmaster_intel(league_points: int) -> PlayerIntel:
    return PlayerIntel(
        ranked=RankedStanding(
            queue="solo",
            tier="GRANDMASTER",
            division="I",
            league_points=league_points,
            wins=300,
            losses=250,
        ),
        recent_game_count=20,
        recent_win_count=13,
        streak=-7,
        champion_game_count=18,
        champion_win_count=12,
        usual_position="MIDDLE",
        is_off_role=True,
        jungle_start_side="red",
        jungle_start_half="top",
        jungle_start_count=3,
        jungle_start_games=4,
        champion_pool_size=1,
        is_main_champion=True,
        is_one_trick=True,
        ten_minute_creep_score=78.4,
        ten_minute_gold=3512,
        ten_minute_games=5,
    )


def aram_card(slot: int, side: Literal["ally", "enemy"]) -> PlayerCard:
    """A player of an ARAM: Mayhem at about 6:00, three in five of whom played the Rift lately."""
    level, game_count, win_count = ARAM_PLAYERS[side][slot]
    has_rift_games = slot % 2 == 0
    return PlayerCard(
        champion_name=(ALLY_CHAMPIONS if side == "ally" else ENEMY_CHAMPIONS)[slot],
        side=side,
        is_you=side == "ally" and slot == 2,
        position="",
        level=level,
        has_learned_ultimate=level >= 6,
        is_dead=False,
        respawns_at_game_time_seconds=None,
        item_gold=3300 + 450 * slot,
        intel=PlayerIntel(
            ranked=RankedStanding(
                queue="solo", tier="GOLD", division="II", league_points=40, wins=50, losses=47
            ),
            recent_game_count=5 if has_rift_games else 0,
            recent_win_count=2 if has_rift_games else 0,
            streak=1 if has_rift_games else 0,
            champion_game_count=0,
            champion_win_count=0,
            usual_position="",
            is_off_role=False,
        ),
        queue_record=QueueRecord(recent_game_count=game_count, recent_win_count=win_count),
        enemy_slot=slot + 1 if side == "enemy" else None,
        marked_spells=spells_to_mark(slot) if side == "enemy" else [],
    )


def aram_state(preferences: OverlayPreferences | None = None) -> OverlayState:
    """An ARAM: Mayhem at 6:00 with each player's record on the Rift and in this queue."""
    return OverlayState(
        is_game_running=True,
        is_summoners_rift=False,
        game_time_seconds=360.0,
        players=[
            *(aram_card(slot, "ally") for slot in range(5)),
            *(aram_card(slot, "enemy") for slot in range(5)),
        ],
        team_item_gold=TeamItemGold(ally_item_gold=21000, enemy_item_gold=20600),
        preferences=preferences or OverlayPreferences(),
    )


def aram_state_with_dead(
    *,
    allies_back_at: dict[int, float] | None = None,
    enemies_back_at: dict[int, float] | None = None,
    acting_on: frozenset[tuple[Literal["ally", "enemy"], int]] = frozenset(),
    game_time_seconds: float = 360.0,
) -> OverlayState:
    """The ARAM of `aram_state` with some players dead, and when each is back, by their place.

    You are the third of your team, place 2. Those in `acting_on` were killed and still act, as
    Karthus, Sion and Kog'Maw do: League calls them alive, with the respawn timer running.
    """
    back_at_by_side = {"ally": allies_back_at or {}, "enemy": enemies_back_at or {}}
    state = aram_state()
    return state.model_copy(
        update={
            "game_time_seconds": game_time_seconds,
            "players": [
                aram_card(slot, side).model_copy(
                    update={
                        "is_dead": (
                            slot in back_at_by_side[side] and (side, slot) not in acting_on
                        ),
                        "respawns_at_game_time_seconds": back_at_by_side[side].get(slot),
                    }
                )
                for side in TEAM_SIDES
                for slot in range(5)
            ],
        }
    )


def with_bases(
    state: OverlayState,
    enemy_next: NextBuilding = "outer_turret",
    enemy_nexus_turrets: int = 2,
    ally_nexus_turrets: int = 2,
) -> OverlayState:
    """The state with what stands of both bases."""
    return state.model_copy(
        update={
            "howling_abyss_bases": [
                HowlingAbyssBase(
                    side="ally",
                    next_building="nexus_turret" if ally_nexus_turrets > 0 else "nexus",
                    nexus_turrets_standing=ally_nexus_turrets,
                ),
                HowlingAbyssBase(
                    side="enemy",
                    next_building=enemy_next,
                    nexus_turrets_standing=enemy_nexus_turrets,
                ),
            ]
        }
    )


def marked_spells(slot: int) -> tuple[tuple[MarkedSpell, str], ...]:
    """Each spell of an enemy that can be marked, and its label on their row."""
    return (("flash", "F"), ("summoner", OTHER_SUMMONER_SPELLS[slot]), ("ultimate", "R"))


def ally_card(slot: int) -> PlayerCard:
    return PlayerCard(
        champion_name=ALLY_CHAMPIONS[slot],
        side="ally",
        is_you=slot == 2,
        position=ROLES[slot],
        role=ROLES[slot],
        role_confidence="given",
        level=16,
        has_learned_ultimate=True,
        is_dead=False,
        respawns_at_game_time_seconds=None,
        item_gold=14200 + 100 * slot,
        intel=grandmaster_intel(1012 + slot),
    )


def busiest_enemy_card(slot: int, game_time_seconds: float) -> PlayerCard:
    """An enemy whose row holds every line a row can hold; the first and third are dead."""
    is_dead = slot in (0, 2)
    return PlayerCard(
        champion_name=ENEMY_CHAMPIONS[slot],
        side="enemy",
        is_friend=slot == 1,
        position=ROLES[slot],
        role=ROLES[slot],
        role_confidence="guess" if slot == 4 else "given",
        level=15,
        is_dead=is_dead,
        respawns_at_game_time_seconds=game_time_seconds + 38 + slot if is_dead else None,
        item_gold=13400 + 100 * slot,
        combat_stats=CombatStats(
            source="estimate",
            health=3456,
            armor=187,
            magic_resist=92,
            attack_damage=200,
            ability_power=0,
            attack_speed=1,
            move_speed=380,
        ),
        intel=grandmaster_intel(1012 + slot),
        gold=GoldEstimate(
            source="estimate",
            total_gold=15400,
            unspent_gold=1400,
            band_gold=900,
            unspent_band_gold=300,
        ),
        level_estimate=LevelEstimate(
            experience=15000,
            band_experience=400,
            progress_to_next_level=0.8,
            next_power_level=16,
            power_level_at_game_time_seconds=game_time_seconds + 35,
            power_level_band_seconds=20,
        ),
        last_back=BackEstimate(
            shopped_at_game_time_seconds=game_time_seconds - 30,
            returns_at_game_time_seconds=game_time_seconds + 24,
        ),
        next_item=NextItemEstimate(
            item_id=3031,
            item_name="Infinity Edge",
            likelihood=0.8,
            remaining_gold=400,
            chance_to_afford=0.8,
            affordable_at_game_time_seconds=game_time_seconds + 20,
        ),
        last_clue=PositionClue(
            kind="objective",
            game_time_seconds=game_time_seconds - 12,
            place="at Dragon",
            point_name=None,
            region="bot_river",
        ),
        location=PositionEstimate(
            regions=[
                RegionChance(
                    region="bot_lane",
                    label="bot lane",
                    chance=0.6,
                    x_position=2000.0 + 2500.0 * slot,
                    y_position=12500.0 - 2500.0 * slot,
                )
            ],
            away_chance=0.2,
            unseen_seconds=25,
            reach_top_seconds=30,
            reach_mid_seconds=20,
            reach_bot_seconds=10,
        ),
        enemy_slot=slot + 1,
        marked_spells=spells_to_mark(slot),
        ultimate_rank=3,
        has_learned_ultimate=True,
        is_roaming=True,
    )


def worst_case_state(game_time_seconds: float = 1800.0) -> OverlayState:
    """The busiest state a late game can plausibly bring, with every setting that shows more on.

    Baron is up and contested while two of them are down, both nexuses stand open, two inhibitors
    are down and others open, every enemy's row holds every line it can, and four callouts show. A
    running Baron buff is left out: it cannot be while Baron is up.
    """
    enemy_cards = [busiest_enemy_card(slot, game_time_seconds) for slot in range(5)]
    return OverlayState(
        is_game_running=True,
        game_time_seconds=game_time_seconds,
        dragon=DragonTimer(
            objective="elder_dragon",
            status="respawning",
            spawns_at_game_time_seconds=game_time_seconds + 191,
            ally_dragon_count=4,
            enemy_dragon_count=3,
            soul_type="Chemtech",
            soul_holder="ally",
        ),
        objectives=[
            ObjectiveTimer(
                objective="baron",
                status="alive",
                spawns_at_game_time_seconds=game_time_seconds - 5,
                is_rule_verified=False,
            )
        ],
        buffs=[
            BuffTimer(
                buff="elder", holder="ally", ends_at_game_time_seconds=game_time_seconds + 100
            )
        ],
        inhibitors=[
            InhibitorTimer(
                side="enemy",
                lane="mid",
                respawns_at_game_time_seconds=game_time_seconds + 250,
                is_rule_verified=False,
            ),
            InhibitorTimer(
                side="enemy",
                lane="bot",
                respawns_at_game_time_seconds=game_time_seconds + 280,
                is_rule_verified=False,
            ),
        ],
        structures=[
            # Your team's bot and mid inhibitors are open, and their top one.
            LaneStructures(
                side=side,
                lane=lane,
                turrets_down=3,
                is_inhibitor_exposed=(lane == "top") == (side == "enemy"),
            )
            for side in ("enemy", "ally")
            for lane in ("top", "mid", "bot")
        ],
        open_nexuses=[
            OpenNexus(side="ally", closes_at_game_time_seconds=game_time_seconds + 124),
            OpenNexus(side="enemy", closes_at_game_time_seconds=game_time_seconds + 161),
        ],
        players=[*(ally_card(slot) for slot in range(5)), *enemy_cards],
        numbers_window=NumbersWindow(
            ally_dead_count=1,
            enemy_dead_count=2,
            ends_at_game_time_seconds=game_time_seconds + 24,
            enemies_back_at_game_time_seconds=[game_time_seconds + 24, game_time_seconds + 24],
        ),
        team_item_gold=TeamItemGold(ally_item_gold=71000, enemy_item_gold=67000),
        team_gold=TeamGold(ally_total_gold=82100, enemy_total_gold=70000, lead_band_gold=2300),
        cooldowns=[
            CooldownTimer(
                cooldown_id=f"{spell}-{slot}",
                champion_name=ENEMY_CHAMPIONS[slot],
                spell=spell,
                spell_name=label,
                label=label,
                picture_id=SPELL_PICTURE_IDS.get("Flash" if spell == "flash" else label),
                marked_at_game_time_seconds=game_time_seconds - 5,
                ready_at_game_time_seconds=game_time_seconds + 200,
            )
            for slot in range(5)
            for spell, label in marked_spells(slot)
        ],
        jungle_paths=[
            JunglePath(
                champion_name=ENEMY_CHAMPIONS[1],
                side="enemy",
                recent_camps=["their red", "their krugs", "their raptors"],
                last_cleared_at_game_time_seconds=game_time_seconds - 20,
                next_camp="their wolves",
                next_camp_at_game_time_seconds=game_time_seconds + 15,
            )
        ],
        camp_timers=[
            CampTimer(
                camp=label,
                label=label,
                cleared_by="enemy",
                respawns_at_game_time_seconds=game_time_seconds + 70 + 20 * index,
                x_position=x_position,
                y_position=y_position,
            )
            for index, (label, x_position, y_position) in enumerate(CAMP_PLACES)
        ],
        control_wards=[
            WardEstimate(
                champion_name=ENEMY_CHAMPIONS[slot],
                side="enemy",
                placed_at_game_time_seconds=game_time_seconds - 130,
                region="top_river",
                label="top river",
                chance=0.6,
                x_position=4500.0 + 1500.0 * slot,
                y_position=9500.0 - 1500.0 * slot,
            )
            for slot in range(3)
        ],
        minimap=MinimapLayout(scale=1.0, is_flipped=False),
        win_chance=WinChance(
            ally_chance=0.64,
            reasons=[WinReason(label="gold +12.1k", effect=1), WinReason(label="Baron", effect=1)],
        ),
        fight=FightEstimate(
            ally_chance=0.71,
            ally_fighters=5,
            enemy_fighters=4,
            ally_physical_share=0.5,
            enemy_physical_share=0.7,
        ),
        contests=[
            ObjectiveContest(
                objective="baron",
                kill_seconds=38,
                ally_fighters=4,
                contest_chance=0.62,
                likeliest_contester=ENEMY_CHAMPIONS[1],
                likeliest_chance=0.5,
            )
        ],
        you=YouPanel(
            enemy_physical_share=0.7,
            unspent_gold=15234,
            holding_gold_seconds=730,
            creep_score_per_minute=7.2,
            lane_opponent=LaneOpponent(
                champion_name=ENEMY_CHAMPIONS[2],
                ten_minute_creep_score=78,
                ten_minute_gold=3500,
                ten_minute_games=5,
            ),
        ),
        preferences=EVERY_OPTION,
        callouts=[
            Callout(
                callout_id=f"callout-{index}",
                kind=kind,
                text=text,
                shown_until_game_time_seconds=game_time_seconds + 60,
            )
            for index, (kind, text) in enumerate(SHOWN_CALLOUTS)
        ],
    )
