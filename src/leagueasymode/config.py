"""Settings, read from the environment and from the `.env` file at the repository root.

`Settings()` refuses a value the engine could not run with. `load_settings` goes on without it, on
the setting's default, and says what was refused: the macOS app starts the engine with nobody
there to read an error, and a typing mistake must not cost the player the overlay.
"""

import difflib
import logging
import re
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import (
    Field,
    SecretStr,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    InitSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from leagueasymode.build_info import BUILD_VARIABLE, ENGINE_LOG_VARIABLE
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
ENVIRONMENT_PREFIX: Final = "LEAGUEASYMODE_"
SEND_GAMES_TO_FIELD: Final = "send_games_to"
# The settings that say where games go. With one of them refused no game is sent: its default is
# a place the player may have meant to turn away from.
SENDING_FIELDS: Final = frozenset({SEND_GAMES_TO_FIELD, "github_api_base_url"})
# What pydantic calls a name that is no setting's, and puts before a check's own message.
UNKNOWN_NAME_ERROR: Final = "extra_forbidden"
CHECK_MESSAGE_PREFIX: Final = "Value error, "
# Settings nothing read, now gone. `.env.example` listed them and is there to be copied, so a
# player's file may still hold them: they are passed over, where any other unknown name is an error.
RETIRED_SETTINGS: Final = frozenset({"environment", "model_api_key"})
# The names with the prefix that the environment may hold and that are no settings: what the macOS
# app hands to its engine, the clone the app is pointed at (`RepositoryLocator.swift`), and the
# recorded games the tests may read (`tests/test_rift_invariants.py`).
OTHER_VARIABLES: Final = frozenset(
    {
        BUILD_VARIABLE,
        ENGINE_LOG_VARIABLE,
        "LEAGUEASYMODE_REPOSITORY",
        "LEAGUEASYMODE_RECORDED_GAMES_DIRECTORY",
    }
)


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
# The files the settings are read from; a later one wins over an earlier one.
SETTINGS_FILES: Final = (APPLICATION_SETTINGS_FILE, ENV_FILE)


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


def default_lessons_path() -> Path:
    """Return where what each recording teaches the models is kept when no setting says otherwise.

    Returns:
        `lessons.jsonl` in the application's directory (`default_application_directory`).
    """
    return default_application_directory() / "lessons.jsonl"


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
    cannot pass unnoticed; the misspellings this class cannot see, the environment's among them,
    `load_settings` finds. An installed app, which has no clone, reads `settings.env` in the
    application's directory instead (`APPLICATION_SETTINGS_FILE`); where both exist, the
    repository's `.env` wins, and a real environment variable wins over either.

    An empty value counts as not set, so the default stands; but an empty `send_games_to` turns
    sending off, as an empty value is how the documents say to.

    Every field is listed in `.env.example` with the default written here;
    `tests/test_env_example.py` fails when the two drift apart.
    """

    model_config = SettingsConfigDict(
        env_prefix=ENVIRONMENT_PREFIX,
        env_file=SETTINGS_FILES,
        dotenv_filtering="match_prefix",
        env_ignore_empty=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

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
    # Whether the engine may fetch a patch's champion and item stats and its pictures of the
    # summoner spells from Riot's Data Dragon, once a patch: all it asks beyond this machine; off,
    # only patches on disk are used.
    download_patch_stats: bool = True
    # Data Dragon's address, or a stand-in's.
    data_dragon_base_url: str = DEFAULT_DATA_DRAGON_BASE_URL
    # Where each patch's Data Dragon files are kept; empty for the default
    # (`default_patch_data_directory`).
    patch_data_directory: Path | None = None
    # The refit models' weights, which `leagueasymode fit --write` writes and the engine reads at
    # its start; empty for the default (`default_model_weights_path`). Without the file, the
    # built-in weights stand.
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
    # What each recording teaches the models, which `leagueasymode run` trains them on after each
    # game; empty for the default (`default_lessons_path`).
    lessons: Path | None = None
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

    @model_validator(mode="before")
    @classmethod
    def _pass_over_retired_settings(cls, values: dict[str, object]) -> dict[str, object]:
        """Leave out the settings that are gone, which an older `.env` may still hold.

        Args:
            values: What the files and the environment give, by setting.

        Returns:
            The same without `RETIRED_SETTINGS`.
        """
        return {name: value for name, value in values.items() if name not in RETIRED_SETTINGS}

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Return where the settings come from, an earlier source winning over a later one.

        The usual sources drop an empty value, which would leave an empty `send_games_to` at its
        default, sending games the player turned off; so that one is looked for first.

        Args:
            settings_cls: The settings' class.
            init_settings: The values given in code.
            env_settings: The environment.
            dotenv_settings: The settings' files.
            file_secret_settings: The secrets' files, of which there are none.

        Returns:
            The sources.
        """
        turned_off_values = (
            {SEND_GAMES_TO_FIELD: ""}
            if _is_sending_turned_off(settings_cls, dotenv_settings)
            else {}
        )
        return (
            init_settings,
            InitSettingsSource(settings_cls, init_kwargs=turned_off_values),
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    @field_validator("log_level")
    @classmethod
    def _require_a_level_logging_knows(cls, level_name: str) -> str:
        """Refuse a log level that `logging` does not know, which would stop every command.

        Args:
            level_name: The setting's value.

        Returns:
            The level's name as `logging` writes it, in capitals.

        Raises:
            ValueError: There is no such level.
        """
        known_level_name = level_name.strip().upper()
        if known_level_name not in logging.getLevelNamesMapping():
            message = "a log level is DEBUG, INFO, WARNING, ERROR or CRITICAL"
            raise ValueError(message)
        return known_level_name

    @field_validator("send_games_to")
    @classmethod
    def _require_an_owner_and_a_name(cls, repository: str) -> str:
        """Refuse a repository that is not `owner/name`, which the request's address is built from.

        Args:
            repository: The setting's value.

        Returns:
            The value without the spaces around it; empty, which sends nothing, passes.

        Raises:
            ValueError: The value is not empty and not an owner and a name.
        """
        trimmed_repository = repository.strip()
        name = trimmed_repository.rpartition("/")[2]
        is_a_repository = REPOSITORY_PATTERN.fullmatch(trimmed_repository) and name not in {
            ".",
            "..",
        }
        if trimmed_repository and not is_a_repository:
            message = (
                "the repository games are sent to is written owner/name, or left empty to send "
                "nothing"
            )
            raise ValueError(message)
        return trimmed_repository

    @field_validator("github_api_base_url")
    @classmethod
    def _require_https_beyond_this_machine(cls, api_base_url: str) -> str:
        """Refuse an address the GitHub token would travel to unencrypted.

        Args:
            api_base_url: The setting's value.

        Returns:
            The value without the spaces around it: HTTPS anywhere, or plain HTTP to this
            machine, as a stand-in is reached.

        Raises:
            ValueError: The address is neither.
        """
        trimmed_base_url = api_base_url.strip()
        address = urllib.parse.urlsplit(trimmed_base_url)
        is_local_http = address.scheme == "http" and address.hostname in LOOPBACK_HOST_NAMES
        if not (address.scheme == "https" and address.hostname) and not is_local_http:
            message = "GitHub's API is reached over https; plain http only on this machine"
            raise ValueError(message)
        return trimmed_base_url


def _is_sending_turned_off(
    settings_cls: type[BaseSettings], dotenv_settings: PydanticBaseSettingsSource
) -> bool:
    """Return whether the repository games are sent to is named and left empty.

    The first place that names it decides: the environment, then the last settings file.

    Args:
        settings_cls: The settings' class.
        dotenv_settings: The source that reads the settings' files, for which files those are.

    Returns:
        Whether that place leaves it empty; False when none names it.
    """
    env_file = (
        dotenv_settings.env_file if isinstance(dotenv_settings, DotEnvSettingsSource) else None
    )
    # The sources give names in lower case, as a setting's name counts in any.
    variable_name = (ENVIRONMENT_PREFIX + SEND_GAMES_TO_FIELD).lower()
    for source in (
        EnvSettingsSource(settings_cls, env_ignore_empty=False),
        DotEnvSettingsSource(settings_cls, env_file=env_file, env_ignore_empty=False),
    ):
        if variable_name in source.env_vars:
            return not source.env_vars[variable_name]
    return False


class _ForgivingSettings(Settings):
    """The settings with each refused value at its default, and unknown names passed over."""

    model_config = SettingsConfigDict(extra="ignore")

    @field_validator("*", mode="wrap")
    @classmethod
    def _use_the_default_of_a_refused_value(
        cls, value: object, handler: ValidatorFunctionWrapHandler, info: ValidationInfo
    ) -> object:
        """Return a setting's value as the checks take it, or its default when they refuse it.

        Args:
            value: The value as it was read.
            handler: The setting's own checks.
            info: Which setting it is.

        Returns:
            The value to run with.
        """
        try:
            return handler(value)
        except ValidationError:
            return cls.model_fields[str(info.field_name)].get_default()


@dataclass(frozen=True)
class SettingProblem:
    """A setting the checks refused, a name that is no setting's, or a file that cannot be read."""

    # As the player wrote it: the variable's name, or the settings file's.
    name: str
    # What is wrong with it, never the value: that may be a key.
    reason: str
    # What the engine does without it.
    consequence: str
    # Whether it says, or may say, where games go: then none is sent.
    stops_sending: bool

    def describe(self) -> str:
        """Return the setting's name and what is wrong with it.

        Returns:
            One line.
        """
        return f"{self.name}: {self.reason}"


@dataclass(frozen=True)
class LoadedSettings:
    """The settings to run with, and what was refused on the way."""

    settings: Settings
    problems: tuple[SettingProblem, ...]


def load_settings(settings_files: tuple[Path, ...] = SETTINGS_FILES) -> LoadedSettings:
    """Read the settings, each refused value left at its default and named.

    With a refused value that says where games go, a misspelled name that may be meant to, in a
    file or in the environment, or a settings file that cannot be read and may have turned sending
    off, the settings send no game.

    Args:
        settings_files: The files to read, a later one winning over an earlier one.

    Returns:
        The settings, and each problem found.
    """
    file_problems = {path: _file_problem(path) for path in settings_files}
    readable_files = tuple(path for path, problem in file_problems.items() if problem is None)
    unreadable_file_problems = tuple(
        problem for problem in file_problems.values() if problem is not None
    )
    try:
        settings = Settings(_env_file=readable_files)
        value_problems: tuple[SettingProblem, ...] = ()
    except ValidationError as error:
        settings = _ForgivingSettings(_env_file=readable_files)
        value_problems = _value_problems(error)
    # A name misspelled the same way in a file and in the environment is one problem.
    problems = tuple(
        dict.fromkeys(
            (
                *unreadable_file_problems,
                *value_problems,
                *_unchecked_name_problems(readable_files),
            )
        )
    )
    if not any(problem.stops_sending for problem in problems):
        return LoadedSettings(settings=settings, problems=problems)
    return LoadedSettings(
        settings=settings.model_copy(update={SEND_GAMES_TO_FIELD: ""}), problems=problems
    )


def _file_problem(settings_file: Path) -> SettingProblem | None:
    """Return why a settings file cannot be read, if it cannot.

    Args:
        settings_file: The file, which need not be there.

    Returns:
        The problem, naming the file without its folder; None when it can be read or is missing.
    """
    try:
        # Only a plain file is tried: reading a pipe, which a password manager may put in a
        # settings file's place, would leave nothing for the settings to read.
        if settings_file.is_file():
            settings_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return SettingProblem(
            name=settings_file.name,
            reason=f"the file cannot be read ({type(error).__name__})",
            consequence="its settings are not used, and no game is sent",
            stops_sending=True,
        )
    return None


def _value_problems(error: ValidationError) -> tuple[SettingProblem, ...]:
    """Return what the checks refused, one problem for each setting or unknown name.

    Args:
        error: What reading the settings raised.

    Returns:
        The problems, none holding a value.
    """
    problems: list[SettingProblem] = []
    for refusal in error.errors(include_url=False, include_input=False, include_context=False):
        field_name = str(refusal["loc"][0]) if refusal["loc"] else ""
        if refusal["type"] == UNKNOWN_NAME_ERROR:
            problems.append(_unknown_name_problem(field_name))
            continue
        stops_sending = field_name in SENDING_FIELDS
        problems.append(
            SettingProblem(
                name=ENVIRONMENT_PREFIX + field_name.upper(),
                reason=refusal["msg"].removeprefix(CHECK_MESSAGE_PREFIX),
                consequence="no game is sent" if stops_sending else "its default is used",
                stops_sending=stops_sending,
            )
        )
    return tuple(problems)


def _unknown_name_problem(field_name: str) -> SettingProblem:
    """Return the problem of a name that is no setting's.

    A misspelled name stands for the setting it is closest to, so that one meant to turn sending
    off does not leave it on.

    Args:
        field_name: The name without its prefix, in lower case.

    Returns:
        The problem.
    """
    meant_field_names = difflib.get_close_matches(field_name, Settings.model_fields, n=1)
    stops_sending = not SENDING_FIELDS.isdisjoint(meant_field_names)
    return SettingProblem(
        name=ENVIRONMENT_PREFIX + field_name.upper(),
        reason="no setting has this name",
        consequence="no game is sent" if stops_sending else "it is passed over",
        stops_sending=stops_sending,
    )


def _unprefixed_name_problem(field_name: str) -> SettingProblem:
    """Return the problem of a setting named in a settings file without the prefix.

    Args:
        field_name: The setting's name, in lower case.

    Returns:
        The problem.
    """
    stops_sending = field_name in SENDING_FIELDS
    return SettingProblem(
        name=field_name.upper(),
        reason=f"a setting's name starts with {ENVIRONMENT_PREFIX}",
        consequence="no game is sent" if stops_sending else "it is passed over",
        stops_sending=stops_sending,
    )


def _unchecked_name_problems(settings_files: tuple[Path, ...]) -> tuple[SettingProblem, ...]:
    """Return the names that are no setting's and that reading the settings passes over.

    Reading takes only the settings' own names from the environment, drops an empty value, its
    name with it, and leaves a file's names without the prefix alone; so no check sees a name
    misspelled in one of those ways, which may be the one meant to turn sending off.

    Args:
        settings_files: The files to look in, each of them readable.

    Returns:
        The problems; a name left empty that says nothing of where games go changes nothing and
        is none.
    """
    file_values = DotEnvSettingsSource(
        Settings, env_file=settings_files, env_ignore_empty=False
    ).env_vars
    environment_values = EnvSettingsSource(Settings, env_ignore_empty=False).env_vars
    # The sources give names in lower case, as a setting's name counts in any.
    prefix = ENVIRONMENT_PREFIX.lower()
    other_variable_names = {variable_name.lower() for variable_name in OTHER_VARIABLES}
    environment_field_names = {
        variable_name.removeprefix(prefix): value
        for variable_name, value in environment_values.items()
        if variable_name.startswith(prefix) and variable_name not in other_variable_names
    }
    empty_file_field_names = {
        variable_name.removeprefix(prefix): value
        for variable_name, value in file_values.items()
        if variable_name.startswith(prefix) and not value
    }
    problems_and_values = [
        *(
            (_unknown_name_problem(field_name), value)
            for field_names in (empty_file_field_names, environment_field_names)
            for field_name, value in field_names.items()
            if field_name not in Settings.model_fields and field_name not in RETIRED_SETTINGS
        ),
        *(
            (_unprefixed_name_problem(variable_name), value)
            for variable_name, value in file_values.items()
            if variable_name in Settings.model_fields
        ),
    ]
    return tuple(
        problem for problem, value in problems_and_values if value or problem.stops_sending
    )
