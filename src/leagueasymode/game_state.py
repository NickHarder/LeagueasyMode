"""The game's answer, `/liveclientdata/allgamedata`, as typed models: what the estimators read.

Riot adds fields to this answer between patches (the Riot ID fields arrived that way), so these
models ignore a field they do not know instead of refusing it, unlike the project's own contracts:
refusing one would stop the overlay in the middle of a game on the day a patch lands. Nothing is
lost by it, since the recorder keeps every answer whole.
"""

import functools
import re
from collections import Counter
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

RIOT_ID_SEPARATOR: Final = "#"
RAW_SUMMONER_SPELL_PATTERN: Final = re.compile(
    r"^GeneratedTip_SummonerSpell_(?P<spell_id>\w+?)_DisplayName$"
)
# The game renames two summoner spells in play, and a renamed one is still its base spell: Smite
# when the jungle pet evolves ("S5_SummonerSmitePlayerGanker", then "SummonerSmiteAvatarOffensive",
# "...Defensive" or "...Utility") and Teleport when it is upgraded ("S12_SummonerTeleportUpgrade").
# Those five are every variant the recorded games hold; an id that contains the base spell's id is
# a variant of it, so that a new one is read too.
SMITE_SPELL_ID: Final = "SummonerSmite"
TELEPORT_SPELL_ID: Final = "SummonerTeleport"
RENAMED_BASE_SPELL_IDS: Final = (SMITE_SPELL_ID, TELEPORT_SPELL_ID)
# Flash has a second id: one of ARAM: Mayhem's augments renames it in play, and the game still
# shows it as "Flash" (in 3 of the 38 recorded games of Mayhem, all on patch 16.21). It is named
# by that one id and not by a pattern, so that no other spell an augment gives is taken for
# Flash. What the augment does to its cooldown is in no file, so `base_spell_id` leaves it its
# own id, and a mark of it starts no timer.
FLASH_SPELL_ID: Final = "SummonerFlash"
FLASH_SPELL_IDS: Final = frozenset({FLASH_SPELL_ID, "Augment_ARAM_FlashySpell"})
# The game's raw name of a champion is this prefix and the champion's alias, or, for some
# champions (Seraphine and Aatrox, in 10 of the 47 recorded games), "Character_<alias>_Name".
RAW_CHAMPION_NAME_PREFIX: Final = "game_character_displayname_"
OTHER_RAW_CHAMPION_NAME_PATTERN: Final = re.compile(r"^Character_(?P<alias>\w+)_Name$")


def champion_alias_of(raw_champion_name: str) -> str:
    """Return the champion's alias from the game's raw name for it, in either form.

    Args:
        raw_champion_name: The scoreboard's `rawChampionName`: "game_character_displayname_Zed"
            or "Character_Seraphine_Name".

    Returns:
        The alias ("Zed", "Seraphine"); empty for an empty raw name, and a raw name of neither
        form as it came.
    """
    other_form_match = OTHER_RAW_CHAMPION_NAME_PATTERN.match(raw_champion_name)
    if other_form_match is not None:
        return other_form_match.group("alias")
    return raw_champion_name.removeprefix(RAW_CHAMPION_NAME_PREFIX)


class RiotPayloadModel(BaseModel):
    """A model of something Riot sends: unknown fields are ignored, and the model is frozen."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class GameEvent(RiotPayloadModel):
    """One entry of the kill and objective feed."""

    event_id: int = Field(alias="EventID")
    event_name: str = Field(alias="EventName")
    event_time_seconds: float = Field(alias="EventTime")
    killer_name: str | None = Field(default=None, alias="KillerName")
    victim_name: str | None = Field(default=None, alias="VictimName")
    assister_names: list[str] = Field(default_factory=list, alias="Assisters")
    dragon_type: str | None = Field(default=None, alias="DragonType")
    is_stolen: bool = Field(default=False, alias="Stolen")
    turret_killed_name: str | None = Field(default=None, alias="TurretKilled")
    inhibitor_killed_name: str | None = Field(default=None, alias="InhibKilled")
    inhibitor_respawned_name: str | None = Field(default=None, alias="InhibRespawned")
    inhibitor_respawning_soon_name: str | None = Field(default=None, alias="InhibRespawningSoon")


class EventList(RiotPayloadModel):
    """The feed so far, oldest first; a reconnect starts it over (`kept_feed.py`)."""

    events: list[GameEvent] = Field(alias="Events")


class ScoreboardItem(RiotPayloadModel):
    """One item in a player's inventory."""

    item_id: int = Field(alias="itemID")
    display_name: str = Field(default="", alias="displayName")
    count: int = 1
    # What the scoreboard says the item is worth; the patch's catalog is preferred when known.
    price: int = 0
    # Used up when used: a potion, a ward.
    is_consumable: bool = Field(default=False, alias="consumable")


class SummonerSpell(RiotPayloadModel):
    """One summoner spell, by the name the game shows (its cooldown is never sent)."""

    display_name: str = Field(default="", alias="displayName")
    # "GeneratedTip_SummonerSpell_SummonerFlash_DisplayName": the same in every language.
    raw_display_name: str = Field(default="", alias="rawDisplayName")

    def spell_id(self) -> str:
        """Return the spell's id, as Data Dragon names it ("SummonerFlash").

        Returns:
            The id, or empty when the raw name does not hold one.
        """
        id_match = RAW_SUMMONER_SPELL_PATTERN.match(self.raw_display_name)
        return id_match.group("spell_id") if id_match else ""

    def is_flash(self) -> bool:
        """Return whether the spell is Flash, under either id the game gives it.

        Returns:
            True for Flash and for the Flash an augment renamed; False for any other spell, and
            for one whose raw name holds no id.
        """
        return self.spell_id() in FLASH_SPELL_IDS

    def base_spell_id(self) -> str:
        """Return the id of the spell this one is, whatever the game renamed it to in play.

        Returns:
            "SummonerSmite" for every Smite and "SummonerTeleport" for every Teleport; any other
            spell's own id.
        """
        own_spell_id = self.spell_id()
        return next(
            (
                base_spell_id
                for base_spell_id in RENAMED_BASE_SPELL_IDS
                if base_spell_id in own_spell_id
            ),
            own_spell_id,
        )


class SummonerSpells(RiotPayloadModel):
    """A player's two summoner spells."""

    first: SummonerSpell = Field(default_factory=SummonerSpell, alias="summonerSpellOne")
    second: SummonerSpell = Field(default_factory=SummonerSpell, alias="summonerSpellTwo")

    def names(self) -> list[str]:
        """Return both spells' names.

        Returns:
            The names, empty ones left out.
        """
        return [spell.display_name for spell in (self.first, self.second) if spell.display_name]


class Scores(RiotPayloadModel):
    """A player's line on the scoreboard."""

    kills: int = 0
    deaths: int = 0
    assists: int = 0
    creep_score: int = Field(default=0, alias="creepScore")
    ward_score: float = Field(default=0.0, alias="wardScore")


class ScoreboardPlayer(RiotPayloadModel):
    """One of the ten players, as the scoreboard shows them."""

    champion_name: str = Field(alias="championName")
    # "game_character_displayname_MonkeyKing" or "Character_Seraphine_Name": the same in every
    # language, unlike the name.
    raw_champion_name: str = Field(default="", alias="rawChampionName")
    team: str
    position: str = ""
    level: int = 1
    is_dead: bool = Field(default=False, alias="isDead")
    respawn_timer_seconds: float = Field(default=0.0, alias="respawnTimer")
    summoner_name: str = Field(default="", alias="summonerName")
    riot_id: str = Field(default="", alias="riotId")
    riot_id_game_name: str = Field(default="", alias="riotIdGameName")
    items: list[ScoreboardItem] = Field(default_factory=list)
    summoner_spells: SummonerSpells = Field(default_factory=SummonerSpells, alias="summonerSpells")
    scores: Scores = Field(default_factory=Scores)
    # Which of their team's players on this champion they are, in scoreboard order: 1 for
    # everyone, but for the second (2) and later of a champion a team has twice (One for All,
    # Practice Tool bots). Not the game's: the snapshot numbers its players as it is read.
    same_champion_place: int = Field(default=1, exclude=True)

    def champion_alias(self) -> str:
        """Return the champion's alias, the game's own name for it in every language.

        Returns:
            The alias from `rawChampionName` ("MonkeyKing" for Wukong), or the shown name when the
            raw one is missing.
        """
        return champion_alias_of(self.raw_champion_name) or self.champion_name

    def is_named(self, name: str) -> bool:
        """Return whether the feed's name for someone is this player.

        The feed has named players by summoner name, by Riot ID and by the game name alone,
        depending on the patch, so every form is accepted.

        Args:
            name: A name from the feed, such as `KillerName`.

        Returns:
            Whether it names this player.
        """
        return bool(name) and name in self.feed_names

    @functools.cached_property
    def feed_names(self) -> frozenset[str]:
        """Return every name the feed may call this player by, worked out once per player.

        Every event of the feed is matched against every player many times an answer (some 3.7
        million calls while one recorded ARAM was read), so the names are kept rather than
        rebuilt each time; the model is frozen, so they cannot go stale.

        Returns:
            The summoner name, the Riot ID, the game name, and each one's part before the `#`.
        """
        own_names = {self.summoner_name, self.riot_id, self.riot_id_game_name}
        own_game_names = {
            own_name.partition(RIOT_ID_SEPARATOR)[0] for own_name in own_names if own_name
        }
        return frozenset(own_names | own_game_names)


class ActiveChampionStats(RiotPayloadModel):
    """The stats of the player on this machine, as the game works them out: runes and all."""

    max_health: float = Field(alias="maxHealth")
    armor: float
    magic_resist: float = Field(alias="magicResist")
    attack_damage: float = Field(alias="attackDamage")
    ability_power: float = Field(alias="abilityPower")
    attack_speed: float = Field(alias="attackSpeed")
    move_speed: float = Field(alias="moveSpeed")


class ActivePlayer(RiotPayloadModel):
    """The player on this machine. Absent when spectating."""

    summoner_name: str = Field(default="", alias="summonerName")
    riot_id: str = Field(default="", alias="riotId")
    riot_id_game_name: str = Field(default="", alias="riotIdGameName")
    level: int = 1
    current_gold: float = Field(default=0.0, alias="currentGold")
    champion_stats: ActiveChampionStats | None = Field(default=None, alias="championStats")

    def names_to_be_found_by(self) -> tuple[str, ...]:
        """Return the names that can tell this player's line of the scoreboard, the surest first.

        A Riot ID is a game name, "#" and a tag. One with neither, as the "#" the game gives for a
        player it hides, is on every hidden line and tells nobody apart, so it is left out.

        Returns:
            The Riot ID when it holds a game name or a tag, then the summoner name.
        """
        names_someone = bool(self.riot_id.replace(RIOT_ID_SEPARATOR, "").strip())
        return (self.riot_id, self.summoner_name) if names_someone else (self.summoner_name,)


# Summoner's Rift, and 0, the number of an answer that names no map.
RIFT_MAP_NUMBERS: Final = frozenset({0, 11})


# Swiftplay: the Rift's map with objective rules of its own, which no source here gives.
SWIFTPLAY_GAME_MODE: Final = "SWIFTPLAY"


class GameData(RiotPayloadModel):
    """The game itself: its mode, its clock and the map's state."""

    game_mode: str = Field(default="", alias="gameMode")
    game_time_seconds: float = Field(alias="gameTime")
    map_number: int = Field(default=0, alias="mapNumber")
    # Meant to be "Default" until the second dragon, then the soul's element ("Infernal",
    # "Ocean", ...); in every recorded game it stayed "Default", so the dragons' own types are
    # read too (`objectives.dragon_timer`).
    map_terrain: str = Field(default="Default", alias="mapTerrain")

    @property
    def is_summoners_rift(self) -> bool:
        """Whether the game is on Summoner's Rift, whose dragons, jungle and lanes are known.

        An answer that names no map counts as the Rift, as the overlay assumed before maps were
        told apart; ARAM and its Mayhem (12), Arena (30) and the rest do not.

        Returns:
            True on the Rift, or when the map is not named.
        """
        return self.map_number in RIFT_MAP_NUMBERS

    @property
    def is_swiftplay(self) -> bool:
        """Whether the game is a Swiftplay: on the Rift's map, by rules of its own.

        Returns:
            True when the game's mode is Swiftplay's.
        """
        return self.game_mode == SWIFTPLAY_GAME_MODE

    @property
    def has_standard_rift_objectives(self) -> bool:
        """Whether the dragons and epic monsters follow the standard Rift's spawn rules.

        Not in Swiftplay: both recorded Swiftplay games contradict them (the Elder Dragon after
        two dragons, Baron dead before 20:00 and back in under 6:00, no Herald or Voidgrub event
        at all), and two games are too few to write Swiftplay's own rules from.

        Returns:
            True on the Rift in any mode but Swiftplay.
        """
        return self.is_summoners_rift and not self.is_swiftplay


class GameSnapshot(RiotPayloadModel):
    """One whole answer of the game's API."""

    active_player: ActivePlayer | None = Field(default=None, alias="activePlayer")
    players: list[ScoreboardPlayer] = Field(alias="allPlayers")
    event_list: EventList = Field(alias="events")
    game_data: GameData = Field(alias="gameData")

    @field_validator("players", mode="after")
    @classmethod
    def _number_players_on_one_champion(
        cls, players: list[ScoreboardPlayer]
    ) -> list[ScoreboardPlayer]:
        """Number the players of a team who play the same champion, as the answer is read.

        Args:
            players: The scoreboard's players, in its order.

        Returns:
            The same players, numbered.
        """
        return _numbered_by_champion(players)

    @field_validator("active_player", mode="before")
    @classmethod
    def _no_player_for_an_error(cls, value: JsonValue) -> JsonValue:
        """Read the API's refusal in place of the player on this machine as no player.

        On the loading screen, and when spectating, the game answers `{"error": "Spectator mode
        doesn't currently support this feature"}`, which would otherwise read as a level-1 player
        with no name and no gold (audit DQ-03, ARCH-06).

        Args:
            value: The answer's `activePlayer`.

        Returns:
            None for an error, else the value as it came.
        """
        if isinstance(value, dict) and "error" in value:
            return None
        return value

    def with_players(self, players: list[ScoreboardPlayer]) -> "GameSnapshot":
        """Return this answer with other players, those of a team on one champion numbered anew.

        Args:
            players: The players, in the scoreboard's order.

        Returns:
            The answer; what was worked out from the old players is worked out again.
        """
        # Not `model_copy`, which would keep `players_by_feed_name` as the old players had it.
        return GameSnapshot.model_construct(
            active_player=self.active_player,
            players=_numbered_by_champion(players),
            event_list=self.event_list,
            game_data=self.game_data,
        )

    def team_of(self, name: str | None) -> str | None:
        """Return the team of the player the feed names, or None for a monster, a turret or nobody.

        Args:
            name: A name from the feed.

        Returns:
            `ORDER`, `CHAOS`, or None.
        """
        named_player = self.player_named(name)
        return named_player.team if named_player is not None else None

    def player_named(self, name: str | None) -> ScoreboardPlayer | None:
        """Return the player the feed names, or None for a minion, a turret, a monster or nobody.

        Args:
            name: A name from the feed.

        Returns:
            The player, or None.
        """
        if not name:
            return None
        return self.players_by_feed_name.get(name)

    @functools.cached_property
    def players_by_feed_name(self) -> dict[str, ScoreboardPlayer]:
        """Return each player by every name the feed may call them, worked out once per answer.

        The feed's names are looked up for every event many times an answer (some 636,000 times
        while one recorded ARAM was read); the answer is frozen, so the table cannot go stale. A
        name two players share goes to the first on the scoreboard, as a search in order would.

        Returns:
            The players, by name.
        """
        table: dict[str, ScoreboardPlayer] = {}
        for player in self.players:
            for feed_name in player.feed_names:
                if feed_name:
                    table.setdefault(feed_name, player)
        return table

    def is_active_player(self, player: ScoreboardPlayer) -> bool:
        """Return whether a player of the scoreboard is the one on this machine.

        The game gives every player the name of their champion as their summoner name, the one on
        this machine too, so an enemy on your champion has your summoner name. A Riot ID that
        names someone is on your own line of the scoreboard alone, so it decides wherever a line
        bears it; the summoner name decides only in an answer in which none does.

        Args:
            player: A player of the scoreboard.

        Returns:
            Whether it is; never when spectating.
        """
        active_player = self.active_player
        if active_player is None:
            return False
        for active_name in active_player.names_to_be_found_by():
            if self.player_named(active_name) is not None:
                return player.is_named(active_name)
        return False

    def ally_team(self) -> str:
        """Return the team of the player on this machine; `ORDER` when spectating.

        Returns:
            `ORDER` or `CHAOS`.
        """
        active_player = self.active_player
        if active_player is not None:
            for active_name in active_player.names_to_be_found_by():
                active_team = self.team_of(active_name)
                if active_team is not None:
                    return active_team
        return "ORDER"


def _numbered_by_champion(players: list[ScoreboardPlayer]) -> list[ScoreboardPlayer]:
    """Number the players of a team who play the same champion, so that each has a key.

    Args:
        players: The scoreboard's players, in its order.

    Returns:
        The same players; the second and later of a champion on one team know their place.
    """
    seen_counts: Counter[tuple[str, str]] = Counter()
    numbered_players: list[ScoreboardPlayer] = []
    for player in players:
        team_and_champion = (player.team, player.champion_alias().lower())
        seen_counts[team_and_champion] += 1
        place = seen_counts[team_and_champion]
        numbered_players.append(
            player
            if player.same_champion_place == place
            else player.model_copy(update={"same_champion_place": place})
        )
    return numbered_players
