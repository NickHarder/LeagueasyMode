"""The players, from the scoreboard: who is on which side, their level, and when the dead return.

Exact: the scoreboard gives every player's level and, while they are dead, the seconds until they
respawn. The numbers window follows from those alone, since a death to come cannot be known.
"""

from collections.abc import Mapping

from leagueasymode.data_dragon import PatchStats
from leagueasymode.game_state import RIOT_ID_SEPARATOR, GameSnapshot, ScoreboardPlayer
from leagueasymode.inference.build_path import BUILD_RULES, BuildRules, next_item
from leagueasymode.inference.combat_stats import combat_stats_of, move_speed_of
from leagueasymode.inference.cooldowns import (
    enemies_in_strip_order,
    has_learned_ultimate,
    player_ultimate_rank,
    spells_to_mark,
)
from leagueasymode.inference.gold import GOLD_RULES, GoldRules, PlayerKey, player_key
from leagueasymode.inference.intel import (
    INTEL_RULES,
    IntelRules,
    player_intel,
    queue_record_of,
)
from leagueasymode.inference.positions import (
    POSITION_RULES,
    PositionRules,
    is_roaming,
    position_estimate,
)
from leagueasymode.inference.roles import RoleGuess, assign_roles
from leagueasymode.overlay_state import (
    BackEstimate,
    GoldEstimate,
    LevelEstimate,
    NextItemEstimate,
    NumbersWindow,
    PlayerCard,
    PlayerIntel,
    PositionClue,
    PositionEstimate,
    QueueRecord,
    TeamItemGold,
)
from leagueasymode.patch_data import ItemCatalog
from leagueasymode.player_intel import PlayerRecords


def players_in_card_order(snapshot: GameSnapshot) -> list[ScoreboardPlayer]:
    """Return the players as their cards list them: your team first, each in scoreboard order.

    The scoreboard lists Order first, whichever team is yours.

    Args:
        snapshot: The game's state.

    Returns:
        Every player, the first for the first card.
    """
    ally_team = snapshot.ally_team()
    allies = [player for player in snapshot.players if player.team == ally_team]
    enemies = [player for player in snapshot.players if player.team != ally_team]
    return [*allies, *enemies]


def player_cards(
    snapshot: GameSnapshot,
    item_catalog: ItemCatalog | None = None,
    *,
    patch_stats: PatchStats | None = None,
    player_records: PlayerRecords | None = None,
    gold_estimates: Mapping[PlayerKey, GoldEstimate] | None = None,
    level_estimates: Mapping[PlayerKey, LevelEstimate] | None = None,
    last_backs: Mapping[PlayerKey, BackEstimate] | None = None,
    position_clues: Mapping[PlayerKey, list[PositionClue]] | None = None,
    sightings: Mapping[PlayerKey, float] | None = None,
    intel_rules: IntelRules = INTEL_RULES,
    position_rules: PositionRules = POSITION_RULES,
    build_rules: BuildRules = BUILD_RULES,
    gold_rules: GoldRules = GOLD_RULES,
    friend_riot_ids: frozenset[str] = frozenset(),
) -> list[PlayerCard]:
    """Return a card for every player, in the order of `players_in_card_order`.

    Args:
        snapshot: The game's state.
        item_catalog: The patch's items, for item gold and finished items; None while unknown.
        patch_stats: The patch's champion and item stats, for the combat stats; None while
            unknown.
        player_records: Each player's record from the League client, for their intel; None
            while unknown.
        gold_estimates: Each player's gold, by key; None while the game's gold is not followed
            or the items cannot be priced.
        level_estimates: Each player's experience, by key; None while it is not followed.
        last_backs: Each player's last trip to base, by key; None while trips are not followed.
        position_clues: Each player's clues to where they are, oldest first, by key; None while
            they are not gathered.
        sightings: When your team last saw each enemy, by key; None while not followed.
        intel_rules: The intel's hand-set thresholds.
        position_rules: The positions'.
        build_rules: The build path's weights.
        gold_rules: The gold numbers of this game's mode, which the gold estimates follow.
        friend_riot_ids: The owner's friends' Riot IDs, in lower case, whose cards are marked.

    Returns:
        The cards.
    """
    ally_team = snapshot.ally_team()
    game_time_seconds = snapshot.game_data.game_time_seconds
    role_guesses = {
        player_key(player): role_guess
        for player, role_guess in zip(snapshot.players, assign_roles(snapshot), strict=True)
    }
    # The order a mark counts enemies in, so that a click and a shortcut name the same enemy.
    enemy_slots = {
        player_key(enemy): slot
        for slot, enemy in enumerate(enemies_in_strip_order(snapshot), start=1)
    }
    cards = [
        PlayerCard(
            champion_name=player.champion_name,
            side="ally" if player.team == ally_team else "enemy",
            is_you=snapshot.is_active_player(player),
            is_friend=_riot_id_key(player) in friend_riot_ids,
            position=player.position,
            role=role_guesses[player_key(player)].role,
            role_confidence=role_guesses[player_key(player)].confidence,
            level=player.level,
            is_dead=player.is_dead,
            kill_involvement_count=(
                player.scores.kills + player.scores.deaths + player.scores.assists
            ),
            respawns_at_game_time_seconds=_respawns_at_seconds(player, game_time_seconds),
            item_gold=_item_gold(player, item_catalog),
            finished_item_names=_finished_item_names(player, item_catalog),
            combat_stats=combat_stats_of(snapshot, player, patch_stats),
            intel=_intel(
                player,
                role_guesses[player_key(player)],
                player_records,
                is_on_the_rift=snapshot.game_data.is_summoners_rift,
                rules=intel_rules,
            ),
            queue_record=(
                None
                if snapshot.game_data.is_summoners_rift
                else _queue_record(player, player_records)
            ),
            gold=gold_estimates.get(player_key(player)) if gold_estimates is not None else None,
            level_estimate=(
                level_estimates.get(player_key(player)) if level_estimates is not None else None
            ),
            last_back=last_backs.get(player_key(player)) if last_backs is not None else None,
            next_item=_next_item(
                snapshot,
                player,
                item_catalog,
                patch_stats,
                player_records=player_records,
                gold=gold_estimates.get(player_key(player)) if gold_estimates is not None else None,
                gold_rules=gold_rules,
                rules=build_rules,
            ),
            last_clue=_last_clue(player, position_clues),
            seen_seconds_ago=_seen_seconds_ago(player, sightings, game_time_seconds),
            is_seen=_is_seen(player, sightings, game_time_seconds, position_rules),
            enemy_slot=enemy_slots.get(player_key(player)),
            ultimate_rank=player_ultimate_rank(player, patch_stats),
            has_learned_ultimate=has_learned_ultimate(player.raw_champion_name, player.level),
            marked_spells=(spells_to_mark(player, patch_stats) if player.team != ally_team else []),
            location=_location(
                snapshot,
                player,
                role_guesses[player_key(player)].role,
                patch_stats,
                position_clues,
                sightings=sightings,
                player_records=player_records,
                rules=position_rules,
            ),
        )
        for player in players_in_card_order(snapshot)
    ]
    return [
        card.model_copy(update={"is_roaming": is_roaming(card.role, card.location, position_rules)})
        for card in cards
    ]


def team_item_gold(cards: list[PlayerCard]) -> TeamItemGold | None:
    """Return what each team's items are worth, or None while any player's is unknown.

    Args:
        cards: Every player's card.

    Returns:
        Each team's item gold, or None.
    """
    item_golds_by_side = {
        side: [card.item_gold for card in cards if card.side == side] for side in ("ally", "enemy")
    }
    all_item_golds = [*item_golds_by_side["ally"], *item_golds_by_side["enemy"]]
    if not all_item_golds or any(item_gold is None for item_gold in all_item_golds):
        return None
    return TeamItemGold(
        ally_item_gold=sum(gold for gold in item_golds_by_side["ally"] if gold is not None),
        enemy_item_gold=sum(gold for gold in item_golds_by_side["enemy"] if gold is not None),
    )


def _next_item(
    snapshot: GameSnapshot,
    player: ScoreboardPlayer,
    item_catalog: ItemCatalog | None,
    patch_stats: PatchStats | None,
    *,
    player_records: PlayerRecords | None,
    gold: GoldEstimate | None,
    gold_rules: GoldRules,
    rules: BuildRules,
) -> NextItemEstimate | None:
    """Return a player's likely next finished item, with what their record says they build.

    Args:
        snapshot: The game's state.
        player: The player.
        item_catalog: The patch's items; None while unknown.
        patch_stats: The patch's stats, for the champion's classes; None while unknown.
        player_records: Each player's record; None while unknown.
        gold: Their gold; None while it is not followed or the items cannot be priced.
        gold_rules: The gold numbers it follows.
        rules: The build path's weights.

    Returns:
        The item, or None without the catalog or any candidate.
    """
    game_record = player_records.get(player_key(player)) if player_records is not None else None
    return next_item(
        player,
        item_catalog,
        patch_stats,
        record=game_record.record if game_record is not None else None,
        champion_id=game_record.champion_id if game_record is not None else 0,
        gold=gold,
        gold_rules=gold_rules,
        game_time_seconds=snapshot.game_data.game_time_seconds,
        rules=rules,
    )


def _location(
    snapshot: GameSnapshot,
    player: ScoreboardPlayer,
    role: str,
    patch_stats: PatchStats | None,
    position_clues: Mapping[PlayerKey, list[PositionClue]] | None,
    *,
    sightings: Mapping[PlayerKey, float] | None,
    player_records: PlayerRecords | None,
    rules: PositionRules,
) -> PositionEstimate | None:
    """Return where a player likely is, from their clues and, around 4:00, their past games.

    Args:
        snapshot: The game's state.
        player: The player.
        role: Their role, given or worked out.
        patch_stats: The patch's stats, for their move speed; None while unknown.
        position_clues: Each player's clues, oldest first; None while they are not gathered.
        sightings: When your team last saw each enemy; None while not followed.
        player_records: Each player's record, for a jungler's 4:00 habit; None while unknown.
        rules: The positions' hand-set thresholds.

    Returns:
        The estimate; None while dead, or while clues are not gathered.
    """
    if position_clues is None:
        return None
    game_record = (player_records or {}).get(player_key(player))
    return position_estimate(
        player,
        role,
        position_clues.get(player_key(player), []),
        move_speed=move_speed_of(snapshot, player, patch_stats),
        game_time_seconds=snapshot.game_data.game_time_seconds,
        ally_team=snapshot.ally_team(),
        is_swiftplay=snapshot.game_data.is_swiftplay,
        seen_at_seconds=(sightings or {}).get(player_key(player)),
        four_minute_sides=game_record.record.four_minute_sides if game_record else None,
        rules=rules,
    )


def _last_clue(
    player: ScoreboardPlayer, position_clues: Mapping[PlayerKey, list[PositionClue]] | None
) -> PositionClue | None:
    """Return the latest clue to where a player is.

    Args:
        player: The player.
        position_clues: Each player's clues, oldest first; None while they are not gathered.

    Returns:
        The clue, or None without one.
    """
    clues = position_clues.get(player_key(player), []) if position_clues is not None else []
    return clues[-1] if clues else None


def _seen_seconds_ago(
    player: ScoreboardPlayer, sightings: Mapping[PlayerKey, float] | None, game_time_seconds: float
) -> float | None:
    """Return how long since your team last saw a player.

    Args:
        player: The player.
        sightings: When each enemy was last seen; None while sightings are not followed.
        game_time_seconds: The game's clock.

    Returns:
        The seconds; None for an ally, or an enemy not seen yet.
    """
    seen_at = sightings.get(player_key(player)) if sightings is not None else None
    return game_time_seconds - seen_at if seen_at is not None else None


def _is_seen(
    player: ScoreboardPlayer,
    sightings: Mapping[PlayerKey, float] | None,
    game_time_seconds: float,
    rules: PositionRules,
) -> bool:
    """Return whether an enemy is taken to be in your team's sight now.

    Args:
        player: The player.
        sightings: When each enemy was last seen; None while sightings are not followed.
        game_time_seconds: The game's clock.
        rules: How long a sighting lasts.

    Returns:
        Whether they were seen within `rules.seen_for_seconds`, and are alive.
    """
    seen_ago = _seen_seconds_ago(player, sightings, game_time_seconds)
    return not player.is_dead and seen_ago is not None and seen_ago <= rules.seen_for_seconds


def _intel(
    player: ScoreboardPlayer,
    role_guess: RoleGuess,
    player_records: PlayerRecords | None,
    *,
    is_on_the_rift: bool,
    rules: IntelRules,
) -> PlayerIntel | None:
    """Return what a player's record says, matched to them by team and champion.

    Args:
        player: The player.
        role_guess: Their role this game; a guess is not used to call them off-role.
        player_records: Each player's record; None while unknown.
        is_on_the_rift: Whether this game is on Summoner's Rift.
        rules: The intel's hand-set thresholds.

    Returns:
        The intel, or None when the player has no record.
    """
    game_record = player_records.get(player_key(player)) if player_records is not None else None
    if game_record is None:
        return None
    is_position_known = role_guess.confidence in {"given", "likely"}
    return player_intel(
        game_record.record,
        game_record.champion_id,
        role_guess.role if is_position_known else "",
        team=player.team,
        is_on_the_rift=is_on_the_rift,
        rules=rules,
    )


def _queue_record(
    player: ScoreboardPlayer, player_records: PlayerRecords | None
) -> QueueRecord | None:
    """Return a player's recent games in this game's mode, matched as their intel is.

    Args:
        player: The player.
        player_records: Each player's record; None while unknown.

    Returns:
        The record; None when the player has none, or this game's queue is not known.
    """
    game_record = player_records.get(player_key(player)) if player_records is not None else None
    if game_record is None or game_record.queue_id <= 0:
        return None
    return queue_record_of(game_record.record, game_record.queue_id)


def _item_gold(player: ScoreboardPlayer, item_catalog: ItemCatalog | None) -> int | None:
    """Return what a player's inventory is worth at this patch's prices.

    An item the catalog does not have counts at the price the scoreboard gives it.

    Args:
        player: The player.
        item_catalog: The patch's items; None while unknown.

    Returns:
        The gold, or None while the catalog is unknown.
    """
    if item_catalog is None:
        return None
    return sum(
        (item_catalog.total_price(item.item_id) or item.price) * item.count for item in player.items
    )


def _finished_item_names(player: ScoreboardPlayer, item_catalog: ItemCatalog | None) -> list[str]:
    """Return the names of a player's finished items, in inventory order.

    Args:
        player: The player.
        item_catalog: The patch's items; None while unknown.

    Returns:
        The names; empty while the catalog is unknown.
    """
    if item_catalog is None:
        return []
    return [
        item_catalog.name_of(item.item_id) or item.display_name
        for item in player.items
        if item_catalog.is_finished(item.item_id)
    ]


def numbers_window(snapshot: GameSnapshot) -> NumbersWindow | None:
    """Return the window in which more enemies are dead than allies, or None when there is none.

    The window ends at the first respawn after which no more enemies than allies are dead.

    Args:
        snapshot: The game's state.

    Returns:
        The window, or None.
    """
    game_time_seconds = snapshot.game_data.game_time_seconds
    cards = player_cards(snapshot)
    respawn_times_by_side = {
        side: sorted(
            card.respawns_at_game_time_seconds
            for card in cards
            if card.side == side and card.is_dead and card.respawns_at_game_time_seconds is not None
        )
        for side in ("ally", "enemy")
    }
    ally_dead_count = len(respawn_times_by_side["ally"])
    enemy_dead_count = len(respawn_times_by_side["enemy"])
    if enemy_dead_count <= ally_dead_count:
        return None
    respawn_instants = sorted(set(respawn_times_by_side["ally"] + respawn_times_by_side["enemy"]))
    ends_at_seconds = next(
        instant
        for instant in respawn_instants
        if _dead_after(respawn_times_by_side["enemy"], instant)
        <= _dead_after(respawn_times_by_side["ally"], instant)
    )
    return NumbersWindow(
        ally_dead_count=ally_dead_count,
        enemy_dead_count=enemy_dead_count,
        ends_at_game_time_seconds=max(ends_at_seconds, game_time_seconds),
        enemies_back_at_game_time_seconds=respawn_times_by_side["enemy"],
    )


def enemies_staying_down(
    window: NumbersWindow, game_time_seconds: float, *, least_seconds: float
) -> tuple[int, float] | None:
    """Return how many enemies stay down for a time worth naming, and for how long.

    The most enemies who are all down for at least `least_seconds` more, with the time until the
    first of those is back. Those back sooner are left out: "4 enemies down for 0:14" was said
    with one of the four back in half a second.

    Args:
        window: The numbers window.
        game_time_seconds: The game's time now.
        least_seconds: The shortest time worth naming.

    Returns:
        The count and the seconds; None when no more enemies than allies stay down that long.
    """
    seconds_down = [
        back_at_seconds - game_time_seconds
        for back_at_seconds in window.enemies_back_at_game_time_seconds
        if back_at_seconds - game_time_seconds >= least_seconds
    ]
    if len(seconds_down) <= window.ally_dead_count:
        return None
    return len(seconds_down), min(seconds_down)


def enemies_down_text(enemy_count: int) -> str:
    """Return "2 enemies down", as the callout says it."""
    return f"{enemy_count} {'enemy' if enemy_count == 1 else 'enemies'} down"


def _respawns_at_seconds(player: ScoreboardPlayer, game_time_seconds: float) -> float | None:
    """Return when a killed player respawns, or None for one who was not.

    The timer runs from the kill on, also for Karthus, Sion and Kog'Maw, whom the game calls alive
    for the seconds in which they act on.

    Args:
        player: The player.
        game_time_seconds: The game's clock.

    Returns:
        The game time of the respawn, or None.
    """
    if not player.is_dead and player.respawn_timer_seconds <= 0:
        return None
    return game_time_seconds + max(player.respawn_timer_seconds, 0.0)


def _dead_after(respawn_times_seconds: list[float], instant_seconds: float) -> int:
    """Return how many of a side are still dead just after an instant.

    Args:
        respawn_times_seconds: When each dead player of the side respawns.
        instant_seconds: The instant.

    Returns:
        The count still dead.
    """
    return sum(1 for respawn_seconds in respawn_times_seconds if respawn_seconds > instant_seconds)


def _riot_id_key(player: ScoreboardPlayer) -> str:
    """Return a player's Riot ID in lower case, as the friends list is matched.

    Args:
        player: A player of the scoreboard.

    Returns:
        "name#tag" in lower case; empty when the scoreboard gives no Riot ID.
    """
    riot_id = next(
        (name for name in (player.riot_id, player.summoner_name) if RIOT_ID_SEPARATOR in name), ""
    )
    return riot_id.lower()
