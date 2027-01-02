"""Their damage: how much of what the enemy team deals to champions is physical, the rest magic.

Each champion deals what it usually deals: its average physical and magic damage to champions a
minute over some thousands of finished games, by Riot's own count at the end of each
(`champion_damage.json`, written by `scripts/make_champion_damage.py`). Howling Abyss games and
Rift games are averaged apart, since some champions are built otherwise there; one with too few
games on a map counts by those on the other too, at this map's size. Each enemy counts by how far
along they are: what their items are worth, on top of a start's gold.

Until 2027-01 the share was worked out from attack damage and ability power as `fights.py` weighs
them. That leaned to physical for every champion that attacks: over the 36 recorded ARAM: Mayhem
games it was 30 points off on average, and named the larger kind in 15. Against the same games this
is 4 points off and names it in 30; the games are in none of the averages.

True damage is in neither share: nothing bought holds against it.
"""

import functools
from importlib import resources
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from leagueasymode.data_dragon import PatchStats
from leagueasymode.game_state import GameSnapshot, ScoreboardPlayer
from leagueasymode.patch_data import ItemCatalog

type DamageMap = Literal["howling_abyss", "summoners_rift"]

CHAMPION_DAMAGE_FILE: Final = "champion_damage.json"
# An ARAM's start. The more of it, the more alike the five count; anything from 1,000 to 2,000
# did as well on the recorded games.
STARTING_GOLD: Final = 1400.0


class ChampionDamage(BaseModel):
    """What a champion usually deals to champions in a minute of a game."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    physical: float
    magic: float


class UsualDamage(BaseModel):
    """Every champion's usual damage on each map, by its alias."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    howling_abyss: dict[str, ChampionDamage]
    summoners_rift: dict[str, ChampionDamage]


@functools.cache
def usual_damage_of_champions(damage_map: DamageMap) -> dict[str, ChampionDamage]:
    """Return every champion's usual damage on a map.

    Args:
        damage_map: The map.

    Returns:
        The damage by the champion's alias in lower case: the game writes some aliases with other
        capitals than the client does.
    """
    file_text = resources.files(__package__).joinpath(CHAMPION_DAMAGE_FILE).read_text("utf-8")
    table = UsualDamage.model_validate_json(file_text)
    damage_by_alias = {
        "howling_abyss": table.howling_abyss,
        "summoners_rift": table.summoners_rift,
    }[damage_map]
    return {alias.casefold(): damage for alias, damage in damage_by_alias.items()}


def physical_share_of_the_enemy(
    snapshot: GameSnapshot, item_catalog: ItemCatalog | None, patch_stats: PatchStats | None
) -> float | None:
    """Return the share of the enemy team's damage that is physical, the dead counted too.

    Args:
        snapshot: The game's state.
        item_catalog: The patch's items, for what each enemy's are worth; None for the
            scoreboard's own prices.
        patch_stats: The patch's stats, for a champion too new to have an average; None while
            unknown.

    Returns:
        The share; None without enemies, or while nothing is known of what one of them deals.
    """
    ally_team = snapshot.ally_team()
    enemies = [player for player in snapshot.players if player.team != ally_team]
    usual_damages = [_usual_damage(player, _map_of(snapshot), patch_stats) for player in enemies]
    weighted_damages = [
        (damage.physical * progress, damage.magic * progress)
        for player, damage in zip(enemies, usual_damages, strict=True)
        if damage is not None
        for progress in [STARTING_GOLD + _items_worth(player, item_catalog)]
    ]
    total = sum(physical + magic for physical, magic in weighted_damages)
    if len(weighted_damages) < len(enemies) or total <= 0:
        return None
    return sum(physical for physical, _ in weighted_damages) / total


def _map_of(snapshot: GameSnapshot) -> DamageMap:
    """Return which map's averages a game is read by.

    Args:
        snapshot: The game's state.

    Returns:
        Summoner's Rift's on the Rift, and the Howling Abyss's anywhere else: no other map has
        games enough, and its champions too are always near each other.
    """
    return "summoners_rift" if snapshot.game_data.is_summoners_rift else "howling_abyss"


def _usual_damage(
    player: ScoreboardPlayer, damage_map: DamageMap, patch_stats: PatchStats | None
) -> ChampionDamage | None:
    """Return what a player's champion usually deals.

    Args:
        player: The player.
        damage_map: The map whose averages count.
        patch_stats: The patch's stats; None while unknown.

    Returns:
        The champion's average; for a champion without one, as much as the average champion, split
        by Riot's ratings of its attack and magic; None when those are not known either.
    """
    damage_by_alias = usual_damage_of_champions(damage_map)
    known_damage = damage_by_alias.get(player.champion_alias().casefold())
    if known_damage is not None:
        return known_damage
    magic_share = (
        patch_stats.champion_magic_share(player.raw_champion_name, player.champion_name)
        if patch_stats is not None
        else None
    )
    if magic_share is None:
        return None
    average_damage = sum(
        damage.physical + damage.magic for damage in damage_by_alias.values()
    ) / len(damage_by_alias)
    return ChampionDamage(
        physical=average_damage * (1 - magic_share), magic=average_damage * magic_share
    )


def _items_worth(player: ScoreboardPlayer, item_catalog: ItemCatalog | None) -> float:
    """Return what a player's items are worth.

    Args:
        player: The player.
        item_catalog: The patch's items; None while unknown.

    Returns:
        The gold at the patch's prices, at the scoreboard's for an item the catalog lacks.
    """
    return float(
        sum(
            (
                (item_catalog.total_price(item.item_id) if item_catalog is not None else None)
                or item.price
            )
            * item.count
            for item in player.items
        )
    )
