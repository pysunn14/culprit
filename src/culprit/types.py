"""Shared runtime values and pack metadata types."""

import time
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

PENALTY_CAP = 3


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Status(StrEnum):
    INVESTIGATING = "investigating"
    RUNNING = "running"
    WON = "won"
    LOST = "lost"


def _monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


class TrialConfig(_Strict):
    time_budget_s: int
    penalty_s: int

    def cost_s(self, nth: int) -> int:
        return self.penalty_s * min(nth, PENALTY_CAP)


class RuleKind(StrEnum):
    """Rule identifiers accepted in pack metadata."""

    ONE_PLACE = "one_place"  # a person is in at most one place per slot
    SIGHT = "sight"  # seeing someone needs the same room or a window
    TRACE = "trace"  # a room's trace comes only from being in that room
    TIMER = "timer"  # [item, count]: once started, the item runs for count slots
    SOUND = "sound"  # what is heard is running, in the same room or one wall away
    CHIME = "chime"  # [item, count]: it sounds every count slots from the first, and only then
    LATCH = "latch"  # a room's inside latch goes on from inside; nobody passes while it is on
    DUST = "dust"  # going through an opening wipes its dust
    POOL = "pool"  # blood pools where the victim was attacked
    WOUND = "wound"  # the wound shows the weapon's edge
    ARMS = "arms"  # only a thing that cuts or strikes (``ItemCategory.weapon``) can be the weapon
    STAGGER = "stagger"  # [count]: the victim moves for count slots after the attack, then lies still but in a carrier
    FALL = "fall"  # what fell in the struggle stopped at the attack
    WITNESS = "witness"  # only someone at the attack knew the weapon early
    LOCKED = "locked"  # [place, item]: being in the place requires holding the item (its door's key)
    SINGLE_HOLDER = "single_holder"  # one holder of a thing per slot
    ITEM_ONE_PLACE = "item_one_place"  # a thing is in at most one place per slot
    HELD = "held"  # a thing someone holds is in the room they are in
    CARRY = "carry"  # a thing that changes rooms is held after by someone who was with it before
    RIDE = "ride"  # what is in a carrier is in its room, and whoever holds the carrier holds what is in it
    CAPACITY = "capacity"  # [item, count, count]: the carrier holds that many things, a person taking the room of so many
    STAIN = "stain"  # blood inside a carrier: the victim lay in it after the attack
    COVER = "cover"  # nobody sees who is in a covered carrier
    SIGN = "sign"  # a mark on a thing was left by someone who can make it, while with the thing
    CRAFT = "craft"  # [word, person]: that person alone can make the mark
    ORDER = "order"  # what lies under a thing (a thing, a trace, the pool of blood) was there no later than it
    POINT = "point"  # [item, word]: the end of the thing's edge leaves that shape at the end of a wound
    SUICIDE = "suicide"  # one who took their own life held the weapon at the attack
    ACCIDENT = "accident"  # in an accident nobody held the weapon at the attack
    NOTICE = "notice"  # what made a phenomenon was within its reach of whoever noticed it, and a thing was running
    VOICE = "voice"  # the victim made no phenomenon after the attack
    HELPLESS = "helpless"  # once attacked, the victim sets nothing going, but while the stagger rule lets them move


PARAMETERIZED_RULES = frozenset({
    RuleKind.TIMER, RuleKind.CHIME, RuleKind.STAGGER, RuleKind.LOCKED, RuleKind.CAPACITY,
    RuleKind.CRAFT, RuleKind.POINT,
})


def is_game_rule(kind: RuleKind) -> bool:
    return kind not in PARAMETERIZED_RULES


class RuleSource(StrEnum):
    """How the pack presents a rule to the player."""

    COMMON = "common"  # common sense (one place at a time, blood where stabbed, a latch put on from inside): always known
    CARD = "card"  # a thing's property shown on its card: known once its card is found
    KNOWLEDGE = "knowledge"


class Rule(_Strict):
    """A rule declared in pack metadata."""

    id: str
    kind: RuleKind
    params: list[str]
    source: RuleSource
    card: str
    knower: str
