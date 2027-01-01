import re
from typing import Final

import pytest

from leagueasymode.roast.case import (
    CLOSING_OPTION_COUNT,
    Case,
    CaseOptions,
    build_case,
    exhibit_letter,
)
from leagueasymode.roast.exhibits import Exhibit, ExhibitLedger, ExhibitSource
from leagueasymode.roast.rules import RoastRules
from leagueasymode.roast.safety import floor_problems
from leagueasymode.roast.targets import Target, parse_target
from roast_support import DEFENDANT_ID, built_ledger, built_players

# Written here rather than imported, so the check does not share the validator's mistakes.
NUMBER_IN_TEXT: Final = re.compile(r"[-+]?\d[\d,]*(?:[.:]\d+)?%?")


def case_of(
    options: CaseOptions | None = None,
    *,
    rules: RoastRules | None = None,
    friends: frozenset[int] = frozenset(),
    remade: bool = False,
) -> Case:
    return build_case(
        built_players(friends=friends),
        built_ledger(),
        DEFENDANT_ID,
        remade=remade,
        options=options or CaseOptions(),
        rules=rules or RoastRules(),
    )


def named_ids(case: Case) -> set[int]:
    return {
        participant_id for line in case.lines for participant_id in line.champion_participant_ids
    }


@pytest.mark.parametrize("spice_level", [1, 2, 3, 4])
def test_every_number_in_every_line_is_in_an_exhibit_the_line_cites(spice_level: int) -> None:
    case = case_of(CaseOptions(spice=spice_level))
    exhibits = {lettered.exhibit.key: lettered.exhibit for lettered in case.exhibits}
    assert case.lines
    for line in case.lines:
        cited_numbers = {
            number
            for key in line.exhibit_keys
            for number in NUMBER_IN_TEXT.findall(exhibits[key].display)
        }
        assert set(NUMBER_IN_TEXT.findall(line.text)) <= cited_numbers, line.text
        assert floor_problems(line.text) == [], line.text


def test_the_approved_lines_come_out_word_for_word() -> None:
    texts = [line.text for line in case_of(CaseOptions(spice=2)).lines]
    assert "Lee Sin 1,661 gold down by 14:00?? Vi gap fr" in texts


def test_the_chat_line_states_its_numbers_without_letters_or_a_signature() -> None:
    closing = case_of().closing_line
    assert closing.text.startswith("gg team diff. ")
    assert "(A)" not in closing.text
    assert "nothingsmyfault.lol" not in closing.text
    assert len(closing.text) <= RoastRules().chat_line_max_characters


def test_the_letters_and_the_signature_can_be_asked_for() -> None:
    closing = case_of(CaseOptions(cite_letters=True, signature=True)).closing_line
    assert re.search(r"\([A-Z]+\)", closing.text)
    assert closing.text.endswith("nothingsmyfault.lol")


def test_another_take_gives_another_line_and_wraps() -> None:
    first = case_of(CaseOptions(take=0)).closing_line.text
    second = case_of(CaseOptions(take=1)).closing_line.text
    assert first != second
    assert case_of(CaseOptions(take=500)).closing_line.text


def test_the_window_offers_lines_to_pick_from_the_closing_line_first() -> None:
    # The owner, 2026-10-29: at the post-game screen, "a way to see roast options and pick".
    case = case_of(CaseOptions(take=0))
    texts = [option.text for option in case.closing_options]
    assert 1 < len(texts) <= CLOSING_OPTION_COUNT
    assert texts[0] == case.closing_line.text
    assert len(set(texts)) == len(texts)
    assert all(len(text) <= RoastRules().chat_line_max_characters for text in texts)
    # Another take starts the options at the next line.
    next_take = case_of(CaseOptions(take=1))
    assert next_take.closing_options[0].text == texts[1]


def test_the_chat_limit_comes_from_the_tuning() -> None:
    short = RoastRules(chat_line_max_characters=40)
    assert len(case_of(rules=short).closing_line.text) <= 40


def test_a_remake_has_no_lines() -> None:
    case = case_of(remade=True)
    assert case.verdict.title == "REMAKE"
    assert case.lines == ()


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("team", Target(kind="team")),
        ("enemy", Target(kind="enemy")),
        ("lane:JUNGLE", Target(kind="lane", position="JUNGLE")),
        ("player:7", Target(kind="player", participant_id=7)),
    ],
)
def test_a_target_is_read_from_its_text(typed: str, expected: Target) -> None:
    assert parse_target(typed) == expected


@pytest.mark.parametrize("typed", ["", "lane:MOON", "player:11", "player:x", "everyone"])
def test_a_target_that_is_not_one_is_refused(typed: str) -> None:
    with pytest.raises(ValueError, match="target"):
        parse_target(typed)


def test_any_of_the_ten_players_can_be_the_target() -> None:
    for participant_id in range(1, 11):
        case = case_of(CaseOptions(target=f"player:{participant_id}", spice=2))
        assert named_ids(case) <= {participant_id, (participant_id + 4) % 10 + 1}


def test_a_lane_target_names_only_that_lane() -> None:
    ids = named_ids(case_of(CaseOptions(target="lane:JUNGLE")))
    assert ids
    assert ids <= {2, 7}


def test_friends_are_roasted_unless_the_pact_spares_them() -> None:
    assert 2 in named_ids(case_of(friends=frozenset({2})))
    assert 2 not in named_ids(case_of(CaseOptions(spare_friends=True), friends=frozenset({2})))


def test_exhibits_are_lettered_in_order_from_the_verdict() -> None:
    case = case_of()
    assert [lettered.letter for lettered in case.exhibits] == [
        exhibit_letter(index) for index in range(len(case.exhibits))
    ]
    assert case.exhibits[0].exhibit.key == case.verdict.exhibit_keys[0]
    assert exhibit_letter(26) == "AA"


LEE_SIN_ID: Final = 2
GAREN_ID: Final = 1


def stats_exhibit(name: str, participant_id: int, value: int, display: str, unit: str) -> Exhibit:
    """An exhibit of one player, as the game's end stats give it."""
    return Exhibit(
        key=f"{name}/p{participant_id}",
        label=f"Participant {participant_id}'s {name}",
        value=value,
        display=display,
        unit=unit,
        source=ExhibitSource(
            kind="game", path=f"teams[0].players[{participant_id - 1}].stats.{name}"
        ),
        participant_id=participant_id,
    )


def lines_of_the_team_case(more_exhibits: list[Exhibit], *, spice: int = 1) -> list[str]:
    """The lines of the team's case on the built game, with more exhibits in its ledger."""
    ledger = built_ledger()
    case = build_case(
        built_players(),
        ExhibitLedger(
            game_id=ledger.game_id,
            exhibits={**ledger.exhibits, **{exhibit.key: exhibit for exhibit in more_exhibits}},
        ),
        DEFENDANT_ID,
        remade=False,
        options=CaseOptions(target="team", spice=spice),
        rules=RoastRules(),
    )
    return [line.text for line in case.lines]


def test_a_teammate_with_three_lines_gives_their_later_line_to_the_next_teammate() -> None:
    # Lee Sin died 9 times and Garen 6; both had a short longest life.
    short_lives = [
        stats_exhibit("longest_alive", LEE_SIN_ID, 200, "3:20", "alive"),
        stats_exhibit("longest_alive", GAREN_ID, 300, "5:00", "alive"),
    ]
    assert lines_of_the_team_case(short_lives)[-2:] == [
        "Lee Sin died 9 times, rough game",
        "Lee Sin's longest life was 3:20",
    ]
    # A teammate is named in at most three lines of a team's case, and the templates are tried in
    # their order. So a line that comes in ahead, here the time Lee Sin spent dead, takes the
    # place of a later one about them, which goes to the next teammate it fits.
    time_dead = stats_exhibit("time_dead", LEE_SIN_ID, 300, "5:00", "dead")
    assert lines_of_the_team_case([*short_lives, time_dead])[-3:] == [
        "Lee Sin died 9 times, rough game",
        "Lee Sin spent 5:00 dead",
        "Garen's longest life was 5:00",
    ]


@pytest.mark.parametrize("spice_level", [1, 2, 3, 4])
def test_the_carry_index_writes_its_line_in_a_game_the_team_lost(spice_level: int) -> None:
    # The index needs the teammates' time dead, which a full case has once it reads the game's
    # end stats: from then on this line can show in one.
    carry_index = Exhibit(
        key=f"carry_impossibility_index/p{DEFENDANT_ID}",
        label="Ahri's Carry Impossibility Index",
        value=61,
        display="61",
        unit="points",
        source=ExhibitSource(kind="computation", formula="made up by this overlay"),
        participant_id=DEFENDANT_ID,
    )
    carry_line = "carry impossibility 61. not even faker carries this"
    assert carry_line not in lines_of_the_team_case([], spice=spice_level)
    assert carry_line in lines_of_the_team_case([carry_index], spice=spice_level)
