"""A game's whole kill and objective feed, kept through a reconnect.

The feed of an answer holds everything since the game's start, so what reads it keeps none of it.
After a reconnect the game starts the feed over: in the one recorded reconnect (an ARAM: Mayhem,
silent from 989.8 to 1016.3 on its clock) the 87 entries before it were gone, and the next answer
held a new "GameStart" of the reconnect's time alone, numbered from 0. The scoreboard kept all it
had. Read as it came, an inhibitor down before the reconnect lost its timer, the Rift's dragons
were counted anew, and the last game's page told only the end of the game.
"""

from typing import Final

from pydantic import JsonValue

from leagueasymode.game_state import EventList, GameEvent, GameSnapshot


def feed_entries(payload: JsonValue) -> list[JsonValue]:
    """Return the entries of an answer's feed, from the answer as it came.

    The first stays the same as a feed goes on; another one means the feed was started over.

    Args:
        payload: The game's answer.

    Returns:
        The entries, oldest first; none when the answer has no feed.
    """
    event_list = payload.get("events") if isinstance(payload, dict) else None
    entries = event_list.get("Events") if isinstance(event_list, dict) else None
    return entries if isinstance(entries, list) else []


class FeedTracker:
    """Remembers a game's feed answer by answer, and gives an answer all of it."""

    def __init__(self) -> None:
        """Start with no feed seen."""
        # The game's feeds in order, each as last seen: one, and one more for each time it was
        # started over. None is empty.
        self._feeds: Final[list[list[GameEvent]]] = []

    def with_whole_feed(self, snapshot: GameSnapshot) -> GameSnapshot:
        """Take in one answer, and return it with the game's whole feed.

        A feed that begins with the entry an earlier one began with is that one, gone on: it holds
        all it held then. Any other has been started over, and follows the ones before it. What
        happened while the game was silent is in neither.

        Args:
            snapshot: The game's answer, as it came.

        Returns:
            The answer; when the feed was started over, or came empty, with the entries from
            before, all of them numbered as the game numbers a feed: in order, from 0.
        """
        events = snapshot.event_list.events
        if events:
            known_place = next(
                (place for place, feed in enumerate(self._feeds) if feed[0] == events[0]),
                len(self._feeds),
            )
            self._feeds[known_place:] = [events]
        if self._feeds in ([], [events]):
            return snapshot
        whole_feed = [event for feed in self._feeds for event in feed]
        return snapshot.model_copy(
            update={
                "event_list": EventList(
                    Events=[
                        event.model_copy(update={"event_id": number})
                        for number, event in enumerate(whole_feed)
                    ]
                )
            }
        )
