"""Cooldowns the player marks: when an enemy's Flash, other summoner spell or ultimate is back.

The game never says when another player casts a spell, so the player marks it, with a hotkey in
the macOS app: an enemy by their place in the enemy strip (on the Rift in role order, 1 top to 5
support; elsewhere as the game lists them), then the spell. The timer starts at the game time of
the mark. Its length is the patch's cooldown (Data Dragon), the ultimate's at the rank the enemy's
level gives (6, 11 and 16), shortened by the haste the enemy's items give, and for a summoner spell
by the Howling Abyss's own: cooldown * 100 / (100 + haste). ARAM's snowball is back sooner still
once its owner dashed with it (`snowballs.py`). Runes, augments and other haste are not known, so
the spell may be back a little sooner than shown.
"""

from typing import Final, Literal

from leagueasymode.data_dragon import ItemHaste, PatchStats
from leagueasymode.game_state import (
    GameSnapshot,
    ScoreboardPlayer,
    SummonerSpell,
    champion_alias_of,
)
from leagueasymode.inference.gold import SAME_CHAMPION_SEPARATOR
from leagueasymode.inference.objectives import HOWLING_ABYSS_MAP_NUMBER
from leagueasymode.inference.roles import assign_roles
from leagueasymode.inference.snowballs import (
    SHARE_LEFT_BY_A_DASH,
    SNOWBALL_SPELL_ID,
    SnowballTracker,
)
from leagueasymode.overlay_state import CooldownTimer, SpellToMark
from leagueasymode.spell_pictures import picture_id_of

type MarkedSpell = Literal["flash", "summoner", "ultimate"]

ROLE_ORDER: Final = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
# The levels at which an ultimate reaches rank 2 and rank 3.
ULTIMATE_RANK_LEVELS: Final = (11, 16)
# The levels at which a player can put a point in their ultimate: most learn it at 6.
ULTIMATE_POINT_LEVELS: Final = (6, 11, 16)
# How many ranks an ultimate has: three for most; four for those learned at level 1 (Karma, Jayce,
# Elise, Nidalee), which rank up at 6, 11 and 16 too.
USUAL_ULTIMATE_RANKS: Final = 3
EARLY_ULTIMATE_RANKS: Final = 4
# The level at which a player has their ultimate, by the champion's alias in lower case; at 6 for
# any champion not named. Kept by hand and not read from the patch's files, so that it is known
# from the first second and without them. Elise, Jayce, Karma and Nidalee start the game with
# theirs, which switches their form or strengthens another ability.
FIRST_ULTIMATE_LEVELS: Final = {"elise": 1, "jayce": 1, "karma": 1, "nidalee": 1}
USUAL_FIRST_ULTIMATE_LEVEL: Final = ULTIMATE_POINT_LEVELS[0]
# Udyr's four abilities are all basic ones, learned from level 1 and ranked alike.
CHAMPIONS_WITHOUT_AN_ULTIMATE: Final = frozenset({"udyr"})
ULTIMATE_LABEL: Final = "R"
ULTIMATE_NAME: Final = "ultimate"
# The widget's short label for each summoner spell, shown while its picture is not on hand; any
# other is its name's first three letters.
SUMMONER_SPELL_LABELS: Final = {
    "SummonerFlash": "F",
    "SummonerTeleport": "TP",
    "SummonerDot": "IGN",
    "SummonerHeal": "HEAL",
    "SummonerExhaust": "EXH",
    "SummonerBarrier": "BAR",
    "SummonerBoost": "CLN",
    "SummonerHaste": "GHO",
    "SummonerSmite": "SMT",
}
# The summoner spell haste ARAM's map gives everyone, by the League wiki's "Howling Abyss Aura" as a
# web search quoted it on 2026-12-22. Held against how often each spell was cast in 37 recorded
# games of ARAM: Mayhem, by players without haste boots, Cosmic Insight or an augment in the spell's
# place. Of the 354 spells but the snowball cast at least twice, 104 were cast more often than the
# patch's cooldown allows, and 1 more often than this haste does. Of the 187 snowballs 98 and 22
# were, and 3 more often than this haste and a dash each time do (`snowballs.py`).
HOWLING_ABYSS_SUMMONER_SPELL_HASTE: Final = 70.0
PERCENT: Final = 100.0


def enemies_in_strip_order(snapshot: GameSnapshot) -> list[ScoreboardPlayer]:
    """Return the enemies as the enemy strip lists them, which is how a mark counts them.

    On the Rift in role order, top to support. Off it, as in ARAM, nobody has a role, and the
    strip keeps the scoreboard's order.

    Args:
        snapshot: The game's state.

    Returns:
        The enemies; a role nobody has goes last, in scoreboard order.
    """
    ally_team = snapshot.ally_team()
    enemies = [
        (index, player) for index, player in enumerate(snapshot.players) if player.team != ally_team
    ]
    if not snapshot.game_data.is_summoners_rift:
        return [player for _, player in enemies]
    role_guesses = assign_roles(snapshot)
    ordered_enemies = sorted(
        enemies,
        key=lambda pair: (
            ROLE_ORDER.index(role_guesses[pair[0]].role)
            if role_guesses[pair[0]].role in ROLE_ORDER
            else len(ROLE_ORDER),
            pair[0],
        ),
    )
    return [player for _, player in ordered_enemies]


def marked_cooldown(
    snapshot: GameSnapshot,
    enemy_slot: int,
    spell: MarkedSpell,
    patch_stats: PatchStats | None,
    snowballs: SnowballTracker | None = None,
) -> CooldownTimer | None:
    """Return the timer of a spell the player marked an enemy as having just used.

    Args:
        snapshot: The game's state at the mark.
        enemy_slot: The enemy's place in the strip, from 1 (`enemies_in_strip_order`).
        spell: "flash", "summoner" for their other summoner spell, or "ultimate".
        patch_stats: The patch's cooldowns; None while unknown.
        snowballs: What was seen of the enemies' snowballs this game, told of a snowball's mark;
            None when nothing was.

    Returns:
        The timer, or None when there is no such enemy or the patch's cooldowns are unknown.
    """
    enemies = enemies_in_strip_order(snapshot)
    if patch_stats is None or not 1 <= enemy_slot <= len(enemies):
        return None
    enemy = enemies[enemy_slot - 1]
    item_hastes = [
        patch_stats.item_haste(item.item_id) for item in enemy.items for _ in range(item.count)
    ]
    marked_at_seconds = snapshot.game_data.game_time_seconds
    if spell == "ultimate":
        return _ultimate_timer(enemy, patch_stats, marked_at_seconds, item_hastes)
    summoner_spell = _summoner_spell_marked(enemy, is_flash=spell == "flash")
    base_cooldown_seconds = _summoner_spell_cooldown_seconds(summoner_spell, patch_stats)
    if base_cooldown_seconds is None:
        return None
    map_haste = (
        HOWLING_ABYSS_SUMMONER_SPELL_HASTE
        if snapshot.game_data.map_number == HOWLING_ABYSS_MAP_NUMBER
        else 0.0
    )
    summoner_spell_haste = map_haste + sum(haste.summoner_spell_haste for haste in item_hastes)
    cooldown_seconds = _hasted(base_cooldown_seconds, summoner_spell_haste)
    dashed_cooldown_seconds = cooldown_seconds * SHARE_LEFT_BY_A_DASH
    last_dash_seconds = (
        snowballs.last_dash_seconds(enemy)
        if snowballs is not None and summoner_spell.spell_id() == SNOWBALL_SPELL_ID
        else None
    )
    # Until a snowball dashed with can be back, a mark can only mean that one, unless a new hit is
    # open: haste nobody sees can bring it back sooner.
    is_dash_of_this_mark = (
        last_dash_seconds is not None
        and marked_at_seconds - last_dash_seconds < dashed_cooldown_seconds
    )
    timer = CooldownTimer(
        cooldown_id=_cooldown_id(enemy, spell, marked_at_seconds),
        champion_name=enemy.champion_name,
        spell=spell,
        spell_name=summoner_spell.display_name,
        label=SUMMONER_SPELL_LABELS.get(
            summoner_spell.base_spell_id(), summoner_spell.display_name[:3].upper()
        ),
        picture_id=picture_id_of(summoner_spell, patch_stats),
        marked_at_game_time_seconds=marked_at_seconds,
        ready_at_game_time_seconds=marked_at_seconds
        + (dashed_cooldown_seconds if is_dash_of_this_mark else cooldown_seconds),
    )
    if snowballs is not None and summoner_spell.spell_id() == SNOWBALL_SPELL_ID:
        snowballs.note_mark(timer, enemy)
    return timer


def _cooldown_id(enemy: ScoreboardPlayer, spell: MarkedSpell, marked_at_seconds: float) -> str:
    """Return what tells one mark from every other.

    Args:
        enemy: The enemy marked.
        spell: The spell marked.
        marked_at_seconds: The game time of the mark.

    Returns:
        Such as "Zed-flash-600.0"; "Zed#2-flash-600.0" for their team's second Zed.
    """
    place = enemy.same_champion_place
    place_text = f"{SAME_CHAMPION_SEPARATOR}{place}" if place > 1 else ""
    return f"{enemy.champion_name}{place_text}-{spell}-{marked_at_seconds:.1f}"


def running_cooldowns(timers: list[CooldownTimer], game_time_seconds: float) -> list[CooldownTimer]:
    """Return the timers whose spell is not back yet.

    Args:
        timers: Every timer marked this game.
        game_time_seconds: The game's clock.

    Returns:
        The timers still running, in the order they were marked.
    """
    return [timer for timer in timers if timer.ready_at_game_time_seconds > game_time_seconds]


def _ultimate_timer(
    enemy: ScoreboardPlayer,
    patch_stats: PatchStats,
    marked_at_seconds: float,
    item_hastes: list[ItemHaste],
) -> CooldownTimer | None:
    """Return the timer of an enemy's ultimate, at the rank their level gives.

    Args:
        enemy: The enemy.
        patch_stats: The patch's cooldowns.
        marked_at_seconds: The game time of the mark.
        item_hastes: The haste of each item the enemy holds.

    Returns:
        The timer, or None when the patch's files do not have the champion.
    """
    cooldowns_by_rank = patch_stats.ultimate_cooldowns(enemy.raw_champion_name, enemy.champion_name)
    if not cooldowns_by_rank:
        return None
    # The rank the row shows, and at least 1: a marked ultimate was cast, so it was learned. An
    # ultimate ranked in another way takes the usual rule.
    shown_rank = ultimate_rank(enemy.level, len(cooldowns_by_rank))
    rank = (
        max(1, shown_rank)
        if shown_rank is not None
        else 1 + sum(1 for level in ULTIMATE_RANK_LEVELS if enemy.level >= level)
    )
    base_cooldown_seconds = cooldowns_by_rank[min(rank, len(cooldowns_by_rank)) - 1]
    ability_haste = sum(haste.ability_haste for haste in item_hastes)
    return CooldownTimer(
        cooldown_id=_cooldown_id(enemy, "ultimate", marked_at_seconds),
        champion_name=enemy.champion_name,
        spell="ultimate",
        spell_name=ULTIMATE_NAME,
        label=ULTIMATE_LABEL,
        picture_id=None,
        marked_at_game_time_seconds=marked_at_seconds,
        ready_at_game_time_seconds=marked_at_seconds
        + _hasted(base_cooldown_seconds, ability_haste),
    )


def ultimate_rank(level: int, rank_count: int) -> int | None:
    """Return the rank of a player's ultimate at a level, as the game lets them put points in it.

    Args:
        level: The player's level.
        rank_count: How many ranks the ultimate has, from the patch's files.

    Returns:
        The rank, 0 before it is learned; None for an ultimate ranked in another way, as one that
        ranks like a basic ability, whose rank the level does not give.
    """
    points_by_level = sum(1 for point_level in ULTIMATE_POINT_LEVELS if level >= point_level)
    if rank_count == USUAL_ULTIMATE_RANKS:
        return points_by_level
    if rank_count == EARLY_ULTIMATE_RANKS:
        return 1 + points_by_level
    return None


def player_ultimate_rank(player: ScoreboardPlayer, patch_stats: PatchStats | None) -> int | None:
    """Return the rank of a player's ultimate now.

    Args:
        player: The player.
        patch_stats: The patch's files; None while unknown.

    Returns:
        The rank, 0 before it is learned; None while it cannot be known.
    """
    if patch_stats is None:
        return None
    cooldowns_by_rank = patch_stats.ultimate_cooldowns(
        player.raw_champion_name, player.champion_name
    )
    if not cooldowns_by_rank:
        return None
    return ultimate_rank(player.level, len(cooldowns_by_rank))


def has_learned_ultimate(raw_champion_name: str, level: int) -> bool:
    """Return whether a champion has learned their ultimate by a level.

    Whether it is ready is another matter, which the game does not say.

    Args:
        raw_champion_name: The scoreboard's raw name for the champion.
        level: The champion's level.

    Returns:
        Whether the level gives them their ultimate; always False for a champion without one.
    """
    alias = champion_alias_of(raw_champion_name).lower()
    if alias in CHAMPIONS_WITHOUT_AN_ULTIMATE:
        return False
    return level >= FIRST_ULTIMATE_LEVELS.get(alias, USUAL_FIRST_ULTIMATE_LEVEL)


def spells_to_mark(enemy: ScoreboardPlayer, patch_stats: PatchStats | None) -> list[SpellToMark]:
    """Return the spells a "flash" and a "summoner" mark name for an enemy, in that order.

    Args:
        enemy: The enemy.
        patch_stats: The patch, whose files name the spells' pictures; None while unknown.

    Returns:
        The two spells.
    """
    return [
        SpellToMark(
            name=summoner_spell.display_name, picture_id=picture_id_of(summoner_spell, patch_stats)
        )
        for summoner_spell in (
            _summoner_spell_marked(enemy, is_flash=True),
            _summoner_spell_marked(enemy, is_flash=False),
        )
    ]


def _summoner_spell_marked(enemy: ScoreboardPlayer, *, is_flash: bool) -> SummonerSpell:
    """Return which of an enemy's summoner spells a mark names.

    Flash is their Flash, and the other spell the one that is not; an enemy without Flash has
    their first spell marked as "Flash" and their second as the other. A Flash that an augment
    renamed is still their Flash (`SummonerSpell.is_flash`), so that the two marks keep naming
    the same spells when it is renamed in the middle of a game.

    Args:
        enemy: The enemy.
        is_flash: Whether the mark is for Flash.

    Returns:
        The spell.
    """
    spells = (enemy.summoner_spells.first, enemy.summoner_spells.second)
    flash = next((spell for spell in spells if spell.is_flash()), None)
    if flash is None:
        return spells[0] if is_flash else spells[1]
    if is_flash:
        return flash
    return next(spell for spell in spells if spell is not flash)


def _summoner_spell_cooldown_seconds(
    summoner_spell: SummonerSpell, patch_stats: PatchStats
) -> float | None:
    """Return a summoner spell's cooldown before haste, an upgraded spell's included.

    The game renames Smite and Teleport in play. The patch's files are asked for the spell under
    its own id first, since an upgrade may have its own cooldown there, and then under the base
    spell's, which is the closest known cooldown for an upgrade the files leave out.

    Args:
        summoner_spell: The spell.
        patch_stats: The patch's cooldowns.

    Returns:
        The cooldown in seconds, or None for a spell the patch's files do not have.
    """
    own_cooldown_seconds = patch_stats.summoner_spell_cooldown(summoner_spell.spell_id())
    if own_cooldown_seconds is not None:
        return own_cooldown_seconds
    return patch_stats.summoner_spell_cooldown(summoner_spell.base_spell_id())


def _hasted(cooldown_seconds: float, haste: float) -> float:
    """Return a cooldown shortened by haste, as the game shortens it.

    Args:
        cooldown_seconds: The cooldown without haste.
        haste: The haste.

    Returns:
        The cooldown in seconds.
    """
    return cooldown_seconds * PERCENT / (PERCENT + haste)
