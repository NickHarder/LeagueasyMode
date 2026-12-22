"""The overlay's objective rules held against every epic monster kill the recorded games show.

`leagueasymode objectives <recording or folder>...` lists, for each standard Rift game, every epic
monster kill with its time and whether the overlay's rules allow it, then says for each rule
whether the kills are consistent with it, contradict it, or never tested it.

Each kill is put to the overlay's own timers (`inference/objectives.py`), given the kills before it
and nothing after: a kill is allowed when the timer would have shown its monster up. So this checks
what a player sees, not a second copy of the rules.

A kill only bounds a rule: a dragon killed at 6:12 says that it had spawned by then, not that it
spawned at 5:00. The summary therefore gives, for each rule, how close to the rule's time the
nearest kill came.

Left out are Swiftplay, which has objective rules of its own that no source here gives, the games
off Summoner's Rift, and remakes and Practice Tool games (`scoring.counts_toward_thresholds`). A
rule is never changed here: a contradiction is for the owner to look at.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from leagueasymode.clock_text import game_time_text
from leagueasymode.finished_games import read_finished_game
from leagueasymode.game_state import EventList, GameEvent, GameSnapshot
from leagueasymode.inference.gold import CHAMPION_KILL_EVENT
from leagueasymode.inference.objectives import (
    DRAGON_KILL_EVENT,
    DRAGON_RULES,
    ELDER_DRAGON_TYPE,
    OBJECTIVE_RULES,
    DragonRules,
    ObjectiveRule,
    dragon_timer,
    objective_timers,
)
from leagueasymode.recording.file_format import RecordingFormatError
from leagueasymode.scoring import counts_toward_thresholds

MONSTER_KILL_SUFFIX: Final = "Kill"
DRAGON: Final = "Dragon"
ELDER_DRAGON: Final = "Elder Dragon"
MONSTER_NAMES: Final = {
    "voidgrubs": "Voidgrubs",
    "rift_herald": "Rift Herald",
    "baron": "Baron",
}

type RuleAspect = Literal["first_spawn", "respawn", "leaves", "comes_once", "after_soul"]


@dataclass(frozen=True)
class CheckedRule:
    """One thing the overlay's rules say of one monster."""

    monster: str
    aspect: RuleAspect
    # When it first spawns or leaves, or how long it takes to come back; the count of dragons that
    # make the soul for "after_soul"; None for "comes_once".
    value: float | None

    def describe(self) -> str:
        """Return the rule in words.

        Returns:
            Such as "Baron: first spawn at 20:00".
        """
        return f"{self.monster}: {self.short_text()}"

    def short_text(self) -> str:
        """Return the rule in words, without its monster.

        Returns:
            Such as "first spawn at 20:00".
        """
        value = int(self.value or 0)
        texts: dict[RuleAspect, str] = {
            "first_spawn": f"first spawn at {game_time_text(value)}",
            "respawn": (
                f"up {game_time_text(value)} after the soul, and after its own death"
                if self.monster == ELDER_DRAGON
                else f"back {game_time_text(value)} after a kill"
            ),
            "leaves": f"gone at {game_time_text(value)}",
            "comes_once": "never back once taken",
            "after_soul": f"only after a team's {value}th dragon",
        }
        return texts[self.aspect]


@dataclass(frozen=True)
class RuleTest:
    """What one kill says of one rule."""

    rule: CheckedRule
    is_allowed: bool
    # How far inside the rule's time the kill came, below zero for one outside it; None for a rule
    # with no time.
    margin_seconds: float | None

    def describe(self) -> str:
        """Return the rule and how far from its time the kill came.

        Returns:
            Such as "first spawn at 5:00, 1:12 after it".
        """
        if self.margin_seconds is None:
            return self.rule.short_text()
        return f"{self.rule.short_text()}, {self.margin_text()}"

    def margin_text(self) -> str:
        """Return how far from the rule's time the kill came; empty for a rule with no time.

        Returns:
            Such as "1:12 after it", "0:38 too early" or, of a leave time, "5:10 before it".
        """
        if self.margin_seconds is None:
            return ""
        distance = game_time_text(int(abs(self.margin_seconds)))
        is_a_leave_time = self.rule.aspect == "leaves"
        if self.is_allowed:
            return f"{distance} {'before' if is_a_leave_time else 'after'} it"
        return f"{distance} too {'late' if is_a_leave_time else 'early'}"


@dataclass(frozen=True)
class MonsterKill:
    """One epic monster's kill, and what it says of the rules."""

    # Such as "Dragon (Water)", "Elder Dragon" or "Baron".
    monster: str
    game_time_seconds: float
    # Empty for a monster no rule of the overlay's knows, and for a Voidgrub that says nothing new.
    rule_tests: tuple[RuleTest, ...]

    @property
    def is_allowed(self) -> bool:
        """Whether every rule the kill tests allows it.

        Returns:
            True when none forbids it.
        """
        return all(test.is_allowed for test in self.rule_tests)

    def describe(self) -> str:
        """Return the kill's line.

        Returns:
            Such as "6:12 Dragon (Fire): allowed (first spawn at 5:00, 1:12 after it)".
        """
        verdict = "allowed" if self.is_allowed else "NOT ALLOWED"
        told_tests = [test for test in self.rule_tests if test.is_allowed == self.is_allowed]
        reasons = "; ".join(test.describe() for test in told_tests)
        clock = game_time_text(int(self.game_time_seconds))
        return (
            f"{clock} {self.monster}: {verdict} ({reasons})"
            if self.rule_tests
            else f"{clock} {self.monster}: no rule of the overlay's knows it"
        )


@dataclass(frozen=True)
class CheckedGame:
    """One standard Rift game's kills."""

    recording_name: str
    kills: tuple[MonsterKill, ...]


@dataclass(frozen=True)
class ObjectiveRulesReport:
    """The report's lines, and what should make the command fail."""

    lines: tuple[str, ...]
    has_contradiction: bool
    has_unreadable_file: bool


def rules_checked(dragon_rules: DragonRules = DRAGON_RULES) -> list[CheckedRule]:
    """Return every rule the kills are held against, in the order the summary gives them.

    Args:
        dragon_rules: The dragons' spawn rules, as `tuning.json` has them.

    Returns:
        The rules.
    """
    return [
        _dragon_first_spawn(dragon_rules),
        _dragon_respawn(dragon_rules),
        _elder_after_soul(dragon_rules),
        _elder_respawn(dragon_rules),
        *(checked_rule for rule in OBJECTIVE_RULES for checked_rule in _rules_of(rule)),
    ]


def monster_kills(
    last_snapshot: GameSnapshot, dragon_rules: DragonRules = DRAGON_RULES
) -> list[MonsterKill]:
    """Return every epic monster kill of a game, each put to the overlay's timers.

    Args:
        last_snapshot: The game's last answer, whose feed holds the whole game.
        dragon_rules: The dragons' spawn rules.

    Returns:
        The kills, oldest first.
    """
    events = sorted(last_snapshot.event_list.events, key=lambda event: event.event_time_seconds)
    rule_by_event_name = {rule.kill_event_name: rule for rule in OBJECTIVE_RULES}
    kills: list[MonsterKill] = []
    for index, event in enumerate(events):
        if not _is_monster_kill(event):
            continue
        # What the overlay had to go on at the moment of the kill: the feed up to it.
        snapshot_before = last_snapshot.model_copy(
            update={
                "event_list": EventList(Events=events[:index]),
                "game_data": last_snapshot.game_data.model_copy(
                    update={"game_time_seconds": event.event_time_seconds}
                ),
            }
        )
        rule = rule_by_event_name.get(event.event_name)
        if event.event_name == DRAGON_KILL_EVENT:
            is_elder = event.dragon_type == ELDER_DRAGON_TYPE
            monster = ELDER_DRAGON if is_elder else f"{DRAGON} ({event.dragon_type or '?'})"
            rule_tests = _tests_of_a_dragon(snapshot_before, dragon_rules, is_elder=is_elder)
        elif rule is not None:
            monster = MONSTER_NAMES[rule.objective]
            has_later_kill = any(
                later_event.event_name == event.event_name for later_event in events[index + 1 :]
            )
            rule_tests = _tests_of_an_objective(
                snapshot_before, rule, is_last_kill=not has_later_kill
            )
        else:
            monster = event.event_name.removesuffix(MONSTER_KILL_SUFFIX)
            rule_tests = []
        kills.append(
            MonsterKill(
                monster=monster,
                game_time_seconds=event.event_time_seconds,
                rule_tests=tuple(rule_tests),
            )
        )
    return kills


def check_recorded_objectives(
    recording_paths: Sequence[Path], dragon_rules: DragonRules = DRAGON_RULES
) -> ObjectiveRulesReport:
    """Hold the overlay's objective rules against every kill of the recorded games.

    Args:
        recording_paths: The recordings.
        dragon_rules: The dragons' spawn rules, as `tuning.json` has them.

    Returns:
        A line per game left out that the rules might have covered, each checked game with its
        kills, and a line per rule.
    """
    game_lines: list[str] = []
    checked_games: list[CheckedGame] = []
    off_the_rift_count = 0
    has_unreadable_file = False
    for recording_path in recording_paths:
        name = recording_path.name
        try:
            finished_game = read_finished_game(recording_path)
        except (RecordingFormatError, ValueError, OSError) as error:
            # One bad file must not hide the others: it is named, and the rest go on.
            game_lines.append(f"{name}: left out: cannot be read ({type(error).__name__})")
            has_unreadable_file = True
            continue
        last_snapshot = finished_game.last_snapshot
        if last_snapshot is None:
            game_lines.append(f"{name}: left out: it holds no answer of the game")
        elif not last_snapshot.game_data.is_summoners_rift:
            off_the_rift_count += 1
        elif not last_snapshot.game_data.has_standard_rift_objectives:
            game_lines.append(f"{name}: left out: Swiftplay, which has objective rules of its own")
        elif not counts_toward_thresholds(finished_game.game):
            game_lines.append(f"{name}: left out: a remake or a Practice Tool game")
        else:
            checked_game = CheckedGame(name, tuple(monster_kills(last_snapshot, dragon_rules)))
            checked_games.append(checked_game)
            length = game_time_text(int(last_snapshot.game_data.game_time_seconds))
            game_lines.append(f"{name}: {last_snapshot.game_data.game_mode}, {length}")
            game_lines.extend(f"  {kill.describe()}" for kill in checked_game.kills)
    off_the_rift_lines = (
        [f"{off_the_rift_count} game(s) left out: not on Summoner's Rift"]
        if off_the_rift_count
        else []
    )
    kill_count = sum(len(checked_game.kills) for checked_game in checked_games)
    return ObjectiveRulesReport(
        lines=(
            *game_lines,
            *off_the_rift_lines,
            "",
            f"{len(checked_games)} standard Rift game(s), {kill_count} epic monster kill(s)",
            *(_summary_line(rule, checked_games) for rule in rules_checked(dragon_rules)),
        ),
        has_contradiction=any(
            not kill.is_allowed for checked_game in checked_games for kill in checked_game.kills
        ),
        has_unreadable_file=has_unreadable_file,
    )


def _summary_line(rule: CheckedRule, checked_games: Sequence[CheckedGame]) -> str:
    """Return what every kill together says of one rule.

    Args:
        rule: The rule.
        checked_games: The games checked.

    Returns:
        The rule and "never tested", "consistent" with the kill nearest its time, or
        "CONTRADICTED" with each kill that does.
    """
    tests_of_kills = [
        (checked_game.recording_name, kill, test)
        for checked_game in checked_games
        for kill in checked_game.kills
        for test in kill.rule_tests
        if test.rule == rule
    ]
    if not tests_of_kills:
        return f"{rule.describe()}: never tested"
    contradictions = [
        f"{name} at {game_time_text(int(kill.game_time_seconds))}"
        for name, kill, test in tests_of_kills
        if not test.is_allowed
    ]
    if contradictions:
        return (
            f"{rule.describe()}: CONTRADICTED by {len(contradictions)} of "
            f"{_counted(len(tests_of_kills), 'kill')} ({', '.join(contradictions)})"
        )
    nearest_test = min((test for _, _, test in tests_of_kills), key=_distance_from_the_time)
    game_count = len({name for name, _, _ in tests_of_kills})
    evidence = f"{_counted(len(tests_of_kills), 'kill')} in {_counted(game_count, 'game')}"
    nearest_text = (
        f", the closest {nearest_test.margin_text()}" if nearest_test.margin_text() else ""
    )
    return f"{rule.describe()}: consistent ({evidence}{nearest_text})"


def _distance_from_the_time(test: RuleTest) -> float:
    """Return how far from the rule's time a kill came.

    Args:
        test: What the kill says of the rule.

    Returns:
        The seconds; 0 for a rule with no time.
    """
    return abs(test.margin_seconds or 0.0)


def _counted(count: int, noun: str) -> str:
    """Return a count with its noun, plural but for one.

    Args:
        count: How many.
        noun: The noun, singular.

    Returns:
        Such as "1 kill" or "3 kills".
    """
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _is_monster_kill(event: GameEvent) -> bool:
    """Return whether a feed event is an epic monster's death.

    Every such event of the feed is named "<monster>Kill", as a champion's death is; a monster no
    rule knows is thus seen too, on the day a season brings one.

    Args:
        event: The event.

    Returns:
        Whether it is.
    """
    return event.event_name.endswith(MONSTER_KILL_SUFFIX) and (
        event.event_name != CHAMPION_KILL_EVENT
    )


def _tests_of_a_dragon(
    snapshot_before: GameSnapshot, rules: DragonRules, *, is_elder: bool
) -> list[RuleTest]:
    """Return what a dragon's kill says of the dragons' rules.

    Args:
        snapshot_before: The game at the moment of the kill, its feed ending before it.
        rules: The dragons' spawn rules.
        is_elder: Whether the dragon killed is the Elder Dragon.

    Returns:
        Whether the right kind of dragon came, where the soul or the Elder is concerned, and, when
        it did, whether it could be up by then.
    """
    timer = dragon_timer(snapshot_before, rules)
    is_elder_due = timer.objective == "elder_dragon"
    is_right_kind = is_elder == is_elder_due
    kind_tests = (
        [RuleTest(_elder_after_soul(rules), is_right_kind, margin_seconds=None)]
        if is_elder or is_elder_due
        else []
    )
    if not is_right_kind:
        return kind_tests
    has_earlier_kill = any(
        event.event_name == DRAGON_KILL_EVENT for event in snapshot_before.event_list.events
    )
    time_rule = (
        _elder_respawn(rules)
        if is_elder_due
        else _dragon_respawn(rules)
        if has_earlier_kill
        else _dragon_first_spawn(rules)
    )
    kill_seconds = snapshot_before.game_data.game_time_seconds
    return [
        *kind_tests,
        RuleTest(
            time_rule,
            timer.status == "alive",
            margin_seconds=kill_seconds - timer.spawns_at_game_time_seconds,
        ),
    ]


def _tests_of_an_objective(
    snapshot_before: GameSnapshot, rule: ObjectiveRule, *, is_last_kill: bool
) -> list[RuleTest]:
    """Return what the kill of a monster other than a dragon says of its rules.

    Args:
        snapshot_before: The game at the moment of the kill, its feed ending before it.
        rule: The monster's rule.
        is_last_kill: Whether the game shows no later kill of the monster.

    Returns:
        A test of its first spawn or its respawn, where this kill is the first after one; of its
        leave time; and of whether it comes back, once it is taken.
    """
    timer = objective_timers(snapshot_before, (rule,))[0]
    earlier_kill_count = sum(
        1 for event in snapshot_before.event_list.events if event.event_name == rule.kill_event_name
    )
    was_taken_before = earlier_kill_count >= rule.kills_to_take
    if was_taken_before and rule.respawn_seconds is None:
        return [RuleTest(_comes_once(rule), is_allowed=False, margin_seconds=None)]
    kill_seconds = snapshot_before.game_data.game_time_seconds
    leave_tests = (
        [
            RuleTest(
                _leaves(rule, rule.leaves_at_seconds),
                timer.status != "gone",
                margin_seconds=rule.leaves_at_seconds - kill_seconds,
            )
        ]
        if rule.leaves_at_seconds is not None
        else []
    )
    if timer.spawns_at_game_time_seconds is None:
        return leave_tests
    spawn_rules = (
        [_first_spawn(rule)]
        if earlier_kill_count == 0
        else [_respawn(rule, rule.respawn_seconds)]
        if was_taken_before and rule.respawn_seconds is not None
        else []
    )
    is_taken_for_good = (
        rule.respawn_seconds is None
        and is_last_kill
        and earlier_kill_count + 1 >= rule.kills_to_take
    )
    return [
        *(
            RuleTest(
                spawn_rule,
                timer.status == "alive",
                margin_seconds=kill_seconds - timer.spawns_at_game_time_seconds,
            )
            for spawn_rule in spawn_rules
        ),
        *leave_tests,
        *(
            [RuleTest(_comes_once(rule), is_allowed=True, margin_seconds=None)]
            if is_taken_for_good
            else []
        ),
    ]


def _rules_of(rule: ObjectiveRule) -> list[CheckedRule]:
    """Return what a monster's rule says, a rule for each thing it says.

    Args:
        rule: The monster's rule.

    Returns:
        Its first spawn, its leave time when it has one, and its respawn or that it has none.
    """
    return [
        _first_spawn(rule),
        *([_leaves(rule, rule.leaves_at_seconds)] if rule.leaves_at_seconds is not None else []),
        _comes_once(rule) if rule.respawn_seconds is None else _respawn(rule, rule.respawn_seconds),
    ]


def _first_spawn(rule: ObjectiveRule) -> CheckedRule:
    """Return a monster's first spawn as a checked rule."""
    return CheckedRule(MONSTER_NAMES[rule.objective], "first_spawn", rule.first_spawn_seconds)


def _respawn(rule: ObjectiveRule, respawn_seconds: float) -> CheckedRule:
    """Return a monster's respawn as a checked rule."""
    return CheckedRule(MONSTER_NAMES[rule.objective], "respawn", respawn_seconds)


def _leaves(rule: ObjectiveRule, leaves_at_seconds: float) -> CheckedRule:
    """Return a monster's leave time as a checked rule."""
    return CheckedRule(MONSTER_NAMES[rule.objective], "leaves", leaves_at_seconds)


def _comes_once(rule: ObjectiveRule) -> CheckedRule:
    """Return that a monster does not come back as a checked rule."""
    return CheckedRule(MONSTER_NAMES[rule.objective], "comes_once", None)


def _dragon_first_spawn(rules: DragonRules) -> CheckedRule:
    """Return the first dragon's spawn as a checked rule."""
    return CheckedRule(DRAGON, "first_spawn", rules.first_spawn_seconds)


def _dragon_respawn(rules: DragonRules) -> CheckedRule:
    """Return the elemental dragons' respawn as a checked rule."""
    return CheckedRule(DRAGON, "respawn", rules.respawn_seconds)


def _elder_after_soul(rules: DragonRules) -> CheckedRule:
    """Return that the Elder comes once a team has the soul, and only then, as a checked rule."""
    return CheckedRule(ELDER_DRAGON, "after_soul", float(rules.dragons_for_soul))


def _elder_respawn(rules: DragonRules) -> CheckedRule:
    """Return the Elder's spawn after the soul and after its own death as a checked rule."""
    return CheckedRule(ELDER_DRAGON, "respawn", rules.elder_respawn_seconds)
