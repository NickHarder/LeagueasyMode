"""Settings, read from the environment and from the `.env` file at the repository root."""

import re
import sys
import urllib.parse
from pathlib import Path
from typing import Final

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from leagueasymode.data_dragon import DEFAULT_DATA_DRAGON_BASE_URL
from leagueasymode.game_api import DEFAULT_GAME_API_BASE_URL
from leagueasymode.recording.sender import DEFAULT_SEND_GAMES_TO, GITHUB_API_BASE_URL

# This file is <repository root>/src/leagueasymode/config.py.
REPOSITORY_ROOT: Final = Path(__file__).resolve().parents[2]
ENV_FILE: Final = REPOSITORY_ROOT / ".env"
APPLICATION_NAME: Final = "LeagueasyMode"
# The highest port a TCP server can listen on.
HIGHEST_PORT: Final = 65535
# A GitHub repository as `owner/name`: the letters GitHub allows in each, and nothing that could
# lead the request to another path of its API.
REPOSITORY_PATTERN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
# The hosts that are this machine, where a stand-in for GitHub's API may be reached without TLS.
LOOPBACK_HOST_NAMES: Final = frozenset({"127.0.0.1", "localhost", "::1"})


def default_application_directory() -> Path:
    """Return where the application keeps its files.

    Returns:
        `~/Library/Application Support/LeagueasyMode` on a Mac, and
        `~/.local/share/leagueasymode` elsewhere.
    """
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APPLICATION_NAME
    return Path.home() / ".local" / "share" / APPLICATION_NAME.lower()


# The settings of an installed app, which has no clone and so no `.env` of the repository's.
APPLICATION_SETTINGS_FILE: Final = default_application_directory() / "settings.env"


def default_recordings_directory() -> Path:
    """Return where recordings are kept when no setting says otherwise.

    Returns:
        `recordings` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "recordings"


def default_patch_data_directory() -> Path:
    """Return where each patch's Data Dragon files are kept when no setting says otherwise.

    Returns:
        `patch-data` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "patch-data"


def default_accuracy_history_path() -> Path:
    """Return where every game's estimator scores are kept when no setting says otherwise.

    Returns:
        `accuracy-history.jsonl` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "accuracy-history.jsonl"


def default_last_game_summary_path() -> Path:
    """Return where the last game's summary is kept when no setting says otherwise.

    Returns:
        `last-game.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "last-game.json"


def default_game_trends_path() -> Path:
    """Return where every recorded game's numbers are kept when no setting says otherwise.

    Returns:
        `game-trends.jsonl` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "game-trends.jsonl"


def default_claude_take_path() -> Path:
    """Return where Claude's take's settings are kept when no setting says otherwise.

    Returns:
        `claude-take.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "claude-take.json"


def default_friends_path() -> Path:
    """Return where the owner's friends list is kept when no setting says otherwise.

    Returns:
        `friends.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "friends.json"


def default_preferences_path() -> Path:
    """Return where the player's preferences are kept when no setting says otherwise.

    Returns:
        `preferences.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "preferences.json"


def default_layout_path() -> Path:
    """Return where the widgets' places are kept when no setting says otherwise.

    Returns:
        `layout.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "layout.json"


def default_tuning_path() -> Path:
    """Return where the owner's changes to the hand-set thresholds are kept by default.

    Returns:
        `tuning.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "tuning.json"


def default_model_weights_path() -> Path:
    """Return where the refit models' weights are kept when no setting says otherwise.

    Returns:
        `model-weights.json` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "model-weights.json"


class Settings(BaseSettings):
    """The service's configuration.

    One `.env` at the repository root holds the keys and settings of every layer. This class reads
    the names that start with its prefix, whatever directory a command runs in, and leaves the other
    layers' names alone. A name with the prefix that is not a field is an error, so a misspelling
    cannot pass unnoticed. An installed app, which has no clone, reads `settings.env` in the
    application's directory instead (`APPLICATION_SETTINGS_FILE`); where both exist, the
    repository's `.env` wins, and a real environment variable wins over either.

    Every field is listed in `.env.example` with the default written here;
    `tests/test_env_example.py` fails when the two drift apart.
    """

    model_config = SettingsConfigDict(
        env_prefix="LEAGUEASYMODE_",
        # Later files win over earlier ones.
        env_file=(APPLICATION_SETTINGS_FILE, ENV_FILE),
        dotenv_filtering="match_prefix",
        env_ignore_empty=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    environment: str = "development"
    log_level: str = "INFO"
    # How often the game's API is asked during a game. Above zero and finite: at zero or below
    # the engine asks without a pause, and at "nan" it asks once and never again.
    poll_interval_seconds: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    # The game's API. A replay (`leagueasymode replay`) serves plain HTTP on another port.
    game_api_base_url: str = DEFAULT_GAME_API_BASE_URL
    # Where recordings are kept; empty for the default (`default_recordings_directory`).
    recordings_directory: Path | None = None
    # The League client's lockfile, when League is installed somewhere other than the default.
    league_client_lockfile: Path | None = None
    # A stand-in for the League client, such as a replay's address; empty to find the running one.
    league_client_base_url: str | None = None
    # League's game settings file (`game.cfg`), for where its minimap is, when League is installed
    # somewhere other than the default.
    league_game_config: Path | None = None
    # The overlay's local web server; 0 picks a free port, which `leagueasymode run` prints.
    overlay_port: int = Field(default=0, ge=0, le=HIGHEST_PORT)
    # Whether `leagueasymode run` also records every game it shows.
    record_while_running: bool = True
    # The pause after each question to the League client about a player, to stay gentle on the
    # client and on Riot: each player is asked about twice per game, one request at a time.
    # Zero asks without a pause; below zero or not finite is refused.
    player_lookup_pause_seconds: float = Field(default=0.25, ge=0, allow_inf_nan=False)
    # Whether the engine may fetch a patch's champion and item stats from Riot's Data Dragon, once
    # a patch, the one request it makes beyond this machine; off, only patches on disk are used.
    download_patch_stats: bool = True
    # Data Dragon's address, or a stand-in's.
    data_dragon_base_url: str = DEFAULT_DATA_DRAGON_BASE_URL
    # Where each patch's Data Dragon files are kept; empty for the default
    # (`default_patch_data_directory`).
    patch_data_directory: Path | None = None
    # The refit models' weights, which `leagueasymode fit --write` writes and the engine reads at
    # its start; empty for the default (`default_model_weights_path`). Without the file, the
    # hand-set weights stand.
    model_weights: Path | None = None
    # Every game's estimator scores, which `leagueasymode run` and `score --keep` add to and
    # `leagueasymode history` reads; empty for the default (`default_accuracy_history_path`).
    accuracy_history: Path | None = None
    # The last game's summary, which `leagueasymode run` writes after each game it records and the
    # post-game window shows; empty for the default (`default_last_game_summary_path`).
    last_game_summary: Path | None = None
    # Every recorded game's numbers, which the trends page has read from the recordings, each once;
    # empty for the default (`default_game_trends_path`).
    game_trends: Path | None = None
    # What the player chose to see, which the settings page changes; empty for the default
    # (`default_preferences_path`).
    preferences: Path | None = None
    # The owner's friends' Riot IDs, which the settings page changes; empty for the default
    # (`default_friends_path`).
    friends: Path | None = None
    # Claude's take's settings, which the settings page changes; empty for the default
    # (`default_claude_take_path`).
    claude_take: Path | None = None
    # The `claude` command; empty to look for it on PATH and where it is usually installed.
    claude_command: Path | None = None
    # Where the player moved the widgets, which the overlay's edit mode changes; empty for the
    # default (`default_layout_path`).
    layout: Path | None = None
    # The hand-set thresholds the owner changed (`tuning.py`), which the engine reads at its
    # start and `leagueasymode tuning --write` writes; empty for the default
    # (`default_tuning_path`).
    tuning: Path | None = None
    # The GitHub repository (`owner/name`) each finished game is sent to, anonymized
    # (`recording/sender.py`); empty sends nothing.
    send_games_to: str = DEFAULT_SEND_GAMES_TO
    # The token that lets the app put games in that repository, when it is not in the macOS
    # Keychain (`security add-generic-password -s LeagueasyMode-GitHub -a recordings -w`).
    github_token: SecretStr | None = None
    # GitHub's API, or a stand-in's.
    github_api_base_url: str = GITHUB_API_BASE_URL
    # The model provider's key, for anything that calls the real model. An empty line in `.env`
    # leaves it unset. To change provider, change this value and the model id; no other place holds
    # a key.
    model_api_key: SecretStr | None = None

    @field_validator("send_games_to")
    @classmethod
    def _require_an_owner_and_a_name(cls, repository: str) -> str:
        """Refuse a repository that is not `owner/name`, which the request's address is built from.

        Args:
            repository: The setting's value.

        Returns:
            The value; empty, which sends nothing, passes.

        Raises:
            ValueError: The value is not empty and not an owner and a name.
        """
        name = repository.rpartition("/")[2]
        is_a_repository = REPOSITORY_PATTERN.fullmatch(repository) and name not in {".", ".."}
        if repository and not is_a_repository:
            message = "the repository games are sent to is written owner/name"
            raise ValueError(message)
        return repository

    @field_validator("github_api_base_url")
    @classmethod
    def _require_https_beyond_this_machine(cls, api_base_url: str) -> str:
        """Refuse an address the GitHub token would travel to unencrypted.

        Args:
            api_base_url: The setting's value.

        Returns:
            The value: HTTPS anywhere, or plain HTTP to this machine, as a stand-in is reached.

        Raises:
            ValueError: The address is neither.
        """
        address = urllib.parse.urlsplit(api_base_url)
        is_local_http = address.scheme == "http" and address.hostname in LOOPBACK_HOST_NAMES
        if not (address.scheme == "https" and address.hostname) and not is_local_http:
            message = "GitHub's API is reached over https; plain http only on this machine"
            raise ValueError(message)
        return api_base_url
