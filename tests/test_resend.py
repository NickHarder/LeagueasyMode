"""Sending games again: the repaired copies replace the ones already in the repository."""

import asyncio
import base64
import json
import lzma
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import aiohttp
import pytest
from aiohttp import web

from leagueasymode.cli import main
from leagueasymode.config import LoadedSettings, Settings
from leagueasymode.recording.anonymize import anonymize_recording
from leagueasymode.recording.resend import RESENT_LOG_NAME, plan_resend
from leagueasymode.recording.sender import (
    SENT_LOG_NAME,
    GameSender,
    SendRefusedError,
    git_blob_sha,
)
from local_servers import serve, unused_local_url
from test_anonymize import identity_strings
from test_sender import REPOSITORY, TOKEN, write_games

OLD_COPY: Final = b"a copy the earlier anonymizer damaged"


class RepositoryOnGitHub:
    """A stand-in for GitHub's contents API that keeps files, and replaces one only by its sha."""

    def __init__(
        self,
        files: dict[str, bytes],
        *,
        answers_before_refusing: int | None = None,
        is_token_refused: bool = False,
        repository: str = REPOSITORY,
    ):
        self.files = dict(files)
        self.repository = repository
        self.is_token_refused = is_token_refused
        self.answers_before_refusing = answers_before_refusing
        self.requests: list[tuple[str, str]] = []
        self.messages: list[str] = []

    def application(self) -> web.Application:
        application = web.Application()

        def refusal(request: web.Request) -> web.Response | None:
            self.requests.append((request.method, request.match_info["path"]))
            is_token_sent = request.headers.get("Authorization") == f"Bearer {TOKEN}"
            if self.is_token_refused or not is_token_sent:
                return web.json_response({"message": "Bad credentials"}, status=401)
            if (
                self.answers_before_refusing is not None
                and len(self.requests) > self.answers_before_refusing
            ):
                return web.json_response({"message": "too many"}, status=429)
            return None

        async def get_contents(request: web.Request) -> web.Response:
            refused = refusal(request)
            path = request.match_info["path"]
            if refused is not None:
                return refused
            if path not in self.files:
                return web.json_response({"message": "Not Found"}, status=404)
            return web.json_response({"path": path, "sha": git_blob_sha(self.files[path])})

        async def put_contents(request: web.Request) -> web.Response:
            refused = refusal(request)
            path = request.match_info["path"]
            if refused is not None:
                return refused
            body = await request.json()
            is_there = path in self.files
            if is_there and "sha" not in body:
                return web.json_response({"message": '"sha" wasn\'t supplied.'}, status=422)
            if is_there and body["sha"] != git_blob_sha(self.files[path]):
                return web.json_response({"message": f"{path} does not match"}, status=409)
            self.files[path] = base64.b64decode(body["content"])
            self.messages.append(body["message"])
            return web.json_response({"content": {"path": path}}, status=200 if is_there else 201)

        contents_route = f"/repos/{self.repository}/contents/{{path:.*}}"
        application.router.add_get(contents_route, get_contents)
        application.router.add_put(contents_route, put_contents)
        return application


def copy_path(name: str) -> str:
    return f"games/{name}-anonymized.jsonl.xz"


def write_sent_log(recordings: Path, sent: Sequence[str], withheld: Sequence[str] = ()) -> None:
    (recordings / SENT_LOG_NAME).write_text(
        json.dumps({"sent": list(sent), "withheld": list(withheld), "withheld_by": "build 1"})
    )


async def run_resend(
    monkeypatch: pytest.MonkeyPatch,
    recordings: Path,
    github: RepositoryOnGitHub,
    *arguments: str,
) -> int:
    """Run the command as the owner does, against the stand-in."""
    async with serve(github.application()) as github_url:
        monkeypatch.setenv("LEAGUEASYMODE_RECORDINGS_DIRECTORY", str(recordings))
        monkeypatch.setenv("LEAGUEASYMODE_SEND_GAMES_TO", github.repository)
        monkeypatch.setenv("LEAGUEASYMODE_GITHUB_API_BASE_URL", github_url)
        monkeypatch.setenv("LEAGUEASYMODE_GITHUB_TOKEN", TOKEN)
        return await asyncio.to_thread(main, ["resend", *arguments])


async def test_without_confirm_the_games_are_listed_and_nothing_is_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2", "game-new"])
    write_sent_log(recordings, ["game-0", "game-1", "game-2"])
    files_before = {path.name: path.read_bytes() for path in recordings.iterdir()}
    github = RepositoryOnGitHub({copy_path("game-1"): OLD_COPY})
    assert await run_resend(monkeypatch, recordings, github) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"The recordings in {recordings}:",
        "game-1: would be anonymized again, and its copy replaced",
        "game-2: would be anonymized again, and its copy replaced",
        "game-new: not sent yet, would be anonymized and sent",
        "game-0: sent, but its recording is not on this machine any more: its copy stays as it is",
        "3 games would go to owner/games. Nothing was sent: add --confirm to send them.",
    ]
    assert github.requests == []
    assert {path.name: path.read_bytes() for path in recordings.iterdir()} == files_before


async def test_with_confirm_each_copy_is_replaced_and_nothing_else_is_touched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2", "game-new"])
    write_sent_log(recordings, ["game-0", "game-1"], withheld=["game-2"])
    raw_games = {path.name: path.read_bytes() for path in recordings.glob("*.xz")}
    other_files = {copy_path("game-0"): OLD_COPY, "crash-reports/crash-1.json": b"{}"}
    github = RepositoryOnGitHub(
        {**other_files, copy_path("game-1"): OLD_COPY, copy_path("game-2"): OLD_COPY}
    )
    assert await run_resend(monkeypatch, recordings, github, "--confirm") == 0
    assert capsys.readouterr().out.splitlines() == [
        "1/3 game-1: copy replaced",
        "2/3 game-2: copy replaced",
        "3/3 game-new: sent",
        "game-0: sent, but its recording is not on this machine any more: its copy stays as it is",
        "3 of 3 games up to date in owner/games.",
    ]
    for name in ("game-1", "game-2", "game-new"):
        sent_text = lzma.decompress(github.files.pop(copy_path(name))).decode()
        assert "Player 1#ANON" in sent_text
        assert not [identity for identity in identity_strings() if identity in sent_text]
    assert github.files == other_files
    # Each game asks for its own file and puts it: nothing else is asked, and nothing deleted.
    assert github.requests == [
        (method, copy_path(name))
        for name in ("game-1", "game-2", "game-new")
        for method in ("GET", "PUT")
    ]
    assert github.messages == [
        "Replace game-1-anonymized.jsonl.xz with a copy made again",
        "Replace game-2-anonymized.jsonl.xz with a copy made again",
        "Add game-new-anonymized.jsonl.xz",
    ]
    sent_log = json.loads((recordings / SENT_LOG_NAME).read_text())
    assert sent_log["sent"] == ["game-0", "game-1", "game-2", "game-new"]
    assert sent_log["withheld"] == []
    assert {path.name: path.read_bytes() for path in recordings.glob("*.xz")} == raw_games


async def test_a_stopped_round_goes_on_where_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recordings = tmp_path / "recordings"
    names = ["game-1", "game-2", "game-3"]
    write_games(recordings, names)
    write_sent_log(recordings, names)
    files = {copy_path(name): OLD_COPY for name in names}
    # The fourth request is the second game's put.
    github = RepositoryOnGitHub(files, answers_before_refusing=3)
    assert await run_resend(monkeypatch, recordings, github, "--confirm") == 1
    assert capsys.readouterr().out.splitlines() == [
        "1/3 game-1: copy replaced",
        "2/3 game-2: stopped here: GitHub answered 429: too many requests",
        "1 of 3 games up to date in owner/games. Run it again to go on.",
    ]
    assert [name for name in names if github.files[copy_path(name)] == OLD_COPY] == names[1:]
    # The next run leaves the first game alone.
    later = RepositoryOnGitHub(github.files)
    assert await run_resend(monkeypatch, recordings, later, "--confirm") == 0
    assert capsys.readouterr().out.splitlines() == [
        "1 game already sent again: left alone",
        "1/2 game-2: copy replaced",
        "2/2 game-3: copy replaced",
        "2 of 2 games up to date in owner/games.",
    ]
    assert OLD_COPY not in later.files.values()
    for arguments, first_lines in (([], [f"The recordings in {recordings}:"]), (["--confirm"], [])):
        assert (await run_resend(monkeypatch, recordings, later, *arguments)) == 0
        assert capsys.readouterr().out.splitlines() == [
            *first_lines,
            "3 games already sent again: left alone",
            "Nothing to send again.",
        ]


async def test_a_trial_run_on_another_repository_leaves_the_real_one_to_be_repaired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The log said which games were sent again, but not where to: after a trial on another
    # repository, the real one was reported as done and kept its damaged copies.
    recordings = tmp_path / "recordings"
    names = ["game-1", "game-2"]
    write_games(recordings, names)
    write_sent_log(recordings, names)
    trial = RepositoryOnGitHub({}, repository="owner/try-out")
    assert await run_resend(monkeypatch, recordings, trial, "--confirm") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "2 of 2 games up to date in owner/try-out."
    real = RepositoryOnGitHub({copy_path(name): OLD_COPY for name in names})
    assert await run_resend(monkeypatch, recordings, real) == 0
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "game-1: would be anonymized again, and its copy replaced",
        "game-2: would be anonymized again, and its copy replaced",
        "2 games would go to owner/games. Nothing was sent: add --confirm to send them.",
    ]
    assert await run_resend(monkeypatch, recordings, real, "--confirm") == 0
    assert capsys.readouterr().out.splitlines() == [
        "1/2 game-1: copy replaced",
        "2/2 game-2: copy replaced",
        "2 of 2 games up to date in owner/games.",
    ]
    assert real.files == trial.files
    # What was sent again to the real one is known there, whatever was tried before.
    assert plan_resend(recordings, real.repository).games_to_send == ()


async def test_a_copy_that_is_the_repaired_one_already_makes_no_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # As when a run was stopped between GitHub's taking a copy and the note of it here.
    recordings = tmp_path / "recordings"
    [raw_game] = write_games(recordings, ["game-1"])
    write_sent_log(recordings, ["game-1"])
    repaired = anonymize_recording(raw_game, tmp_path / "repaired.jsonl", is_strict=False)
    github = RepositoryOnGitHub({copy_path("game-1"): repaired.read_bytes()})
    assert await run_resend(monkeypatch, recordings, github, "--confirm") == 0
    assert capsys.readouterr().out.splitlines() == [
        "1/1 game-1: its copy was this one already",
        "1 of 1 game up to date in owner/games.",
    ]
    assert github.messages == []
    assert plan_resend(recordings, REPOSITORY).games_to_send == ()


async def test_a_game_no_copy_can_be_made_of_is_left_out_and_the_rest_go(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    recordings = tmp_path / "recordings"
    cut_game, whole_game = write_games(recordings, ["game-1", "game-2"])
    cut_game.write_bytes(cut_game.read_bytes()[:-40])
    anonymize_recording(whole_game, recordings / "game-3.jsonl")
    write_sent_log(recordings, ["game-1", "game-2", "game-3"])
    github = RepositoryOnGitHub(
        {copy_path(name): OLD_COPY for name in ("game-1", "game-2", "game-3")}
    )
    assert await run_resend(monkeypatch, recordings, github, "--confirm") == 1
    assert capsys.readouterr().out.splitlines() == [
        "1/3 game-1: left out, could not be read",
        "2/3 game-2: copy replaced",
        "3/3 game-3: left out, already an anonymized copy",
        "1 of 3 games up to date in owner/games.",
    ]
    assert github.files[copy_path("game-1")] == github.files[copy_path("game-3")] == OLD_COPY
    assert [record.exc_info for record in caplog.records] == [None, None]
    # What was sent once stays noted as sent: the engine does not send it again by itself.
    sent_log = json.loads((recordings / SENT_LOG_NAME).read_text())
    assert sent_log["sent"] == ["game-1", "game-2", "game-3"]


@pytest.mark.parametrize(
    ("repository", "problem"),
    [
        ("", "LEAGUEASYMODE_SEND_GAMES_TO is empty: games go nowhere"),
        (REPOSITORY, "no GitHub token in the Keychain: nothing was sent"),
    ],
)
def test_without_a_repository_or_a_token_one_line_says_so(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    repository: str,
    problem: str,
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    settings = Settings(
        recordings_directory=recordings,
        send_games_to=repository,
        github_token=None,
        github_api_base_url=unused_local_url(),
    )
    # The settings files of the machine the test runs on must never be read here.
    monkeypatch.setattr(
        "leagueasymode.cli.load_settings",
        lambda _files: LoadedSettings(settings=settings, problems=()),
    )
    # On the owner's Mac the Keychain holds a real token, which a test must never use.
    monkeypatch.setattr("leagueasymode.cli.keychain_token", lambda: None)
    assert main(["resend", "--confirm"]) == 1
    printed = capsys.readouterr()
    assert printed.err == f"leagueasymode: {problem}\n"
    assert printed.out == ""
    assert not (recordings / RESENT_LOG_NAME).exists()


@pytest.mark.parametrize("arguments", [[], ["--confirm"]], ids=["preview", "confirm"])
@pytest.mark.parametrize("is_folder_there", [False, True])
async def test_a_folder_without_a_recording_is_refused_by_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    *,
    is_folder_there: bool,
) -> None:
    # "Nothing to send again." and a success, with the folder never named: an owner whose app keeps
    # its recordings elsewhere would believe that there was nothing to repair.
    recordings = tmp_path / "recordings"
    if is_folder_there:
        recordings.mkdir()
        write_sent_log(recordings, ["game-1"])
        # Still being written, and a copy: neither is a recording to send again.
        (recordings / "game-2.jsonl").write_text("{}\n")
        (recordings / "game-1-anonymized.jsonl.xz").write_bytes(b"")
    github = RepositoryOnGitHub({copy_path("game-1"): OLD_COPY})
    assert await run_resend(monkeypatch, recordings, github, *arguments) == 1
    printed = capsys.readouterr()
    problem = "no finished recording in" if is_folder_there else "there is no recordings folder"
    assert printed.err == (
        f"leagueasymode: {problem} {recordings}:"
        " LEAGUEASYMODE_RECORDINGS_DIRECTORY says where the recordings are\n"
    )
    assert printed.out == ""
    assert github.requests == []


async def test_a_refused_token_is_said_and_never_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1", "game-2"])
    github = RepositoryOnGitHub({}, is_token_refused=True)
    assert await run_resend(monkeypatch, recordings, github, "--confirm") == 1
    printed = capsys.readouterr()
    assert printed.out.splitlines() == [
        "1/2 game-1: stopped here: GitHub refused the token (401): nothing sent to owner/games",
        "0 of 2 games up to date in owner/games. Run it again to go on.",
    ]
    assert TOKEN not in printed.out + printed.err
    assert github.files == {}
    assert len(github.requests) == 1


async def test_the_engine_never_replaces_a_copy_by_itself(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    write_games(recordings, ["game-1"])
    github = RepositoryOnGitHub({copy_path("game-1"): OLD_COPY})
    async with (
        serve(github.application()) as github_url,
        aiohttp.ClientSession() as session,
    ):
        await GameSender(
            session,
            recordings,
            REPOSITORY,
            token_source=lambda: TOKEN,
            api_base_url=github_url,
        ).send_unsent()
    assert github.files == {copy_path("game-1"): OLD_COPY}
    assert github.requests == [("PUT", copy_path("game-1"))]
    # The copy there may be a damaged one, so the game is still one to send again.
    assert [path.name for path in plan_resend(recordings, REPOSITORY).games_to_send] == [
        "game-1.jsonl.xz"
    ]


async def test_a_copy_that_changed_meanwhile_is_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recordings = tmp_path / "recordings"
    [raw_game] = write_games(recordings, ["game-1"])
    github = RepositoryOnGitHub({copy_path("game-1"): OLD_COPY})
    async with (
        serve(github.application()) as github_url,
        aiohttp.ClientSession() as session,
    ):
        sender = GameSender(
            session,
            recordings,
            REPOSITORY,
            token_source=lambda: TOKEN,
            api_base_url=github_url,
        )

        async def a_sha_out_of_date(_repository_path: str, _token: str) -> str:
            return git_blob_sha(b"what was there before")

        monkeypatch.setattr(sender, "_sha_of", a_sha_out_of_date)
        with pytest.raises(SendRefusedError, match="409"):
            await sender.send_again(raw_game, TOKEN)
    assert github.files == {copy_path("game-1"): OLD_COPY}


def test_a_files_sha_is_the_one_git_gives_it() -> None:
    # `printf 'hello\n' | git hash-object --stdin`
    assert git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"
