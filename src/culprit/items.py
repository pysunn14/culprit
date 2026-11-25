"""Pack items, their categories, and the properties they can show."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ItemKind(StrEnum):
    KEY = "key"  # opens a locked door on the board
    VALUABLE = "valuable"  # something worth stealing
    CLUE = "clue"  # can become an evidence card


class ItemCategory(StrEnum):
    """What a thing is, as the table sorts things at a glance; ``ItemKind`` is what the game does with it.

    A wrong option that swaps a thing swaps it for another of its category (``confusion.py``), and a question
    about the weapon offers only things that could be one, or the odd option out gives itself away."""

    BLADE = "blade"  # 날붙이: cuts or stabs (a knife, shears, an ice pick)
    BLUNT = "blunt"  # 둔기: strikes (a poker, a candlestick)
    KEY = "key"
    CLOCKWORK = "clockwork"  # runs once wound or set going: a music box, a clock, a watch
    PHOTO = "photo"
    DOCUMENT = "document"  # written or printed: a note, a ledger, a letter, a transcript
    CLOTHING = "clothing"  # worn or carried about: boots, gloves, a handkerchief, an umbrella
    TABLEWARE = "tableware"  # a cup, a tray
    JEWEL = "jewel"
    # 운반구: takes people or things from room to room (a cart, a trunk, a crate). Only a carrier takes anyone in, and a
    # victim who can no longer walk leaves the room they fell in only in one (``modules.carrier``).
    CARRIER = "carrier"

    @property
    def weapon(self) -> bool:
        """Whether a thing of this category can be the weapon."""
        return self in (ItemCategory.BLADE, ItemCategory.BLUNT)


class Shows(StrEnum):
    PRESENCE = "presence"  # where someone or something was (a photo, mud on boots)
    POSSESSION = "possession"  # who held something (a ledger, a note)
    TRACE = "trace"  # a room's trace left on someone's belongings (mud on boots, ink on gloves)
    STATE = "state"  # what a thing or a room looked like (a stopped music box, a dusty vent, a wound)
    RECORD = "record"  # what someone said or wrote, quoted back (a remark made too early)


class Item(_Strict):
    id: str
    name: str
    kind: ItemKind
    category: ItemCategory
    shows: list[Shows]  # what this item can prove as evidence; empty for non-clues
    # The picture the item is drawn with: a file name, without its folder or extension, in the ``items/`` folder of the
    # pack it is played with (``pack.ITEM_ART``); "" looks up the item's own id there. That folder is a pool of
    # drawings, so items of several cases can name one; an item whose picture is not there is not drawn yet.
    art: str = Field(default="", pattern=r"^[\w-]*$")
    # A timer item keeps running for `lasts` time slots once started, e.g. a music box that
    # "plays" (running) when "wound" (started). 0 for items that are not timers.
    lasts: int = 0
    started: str = ""  # how it is set going, as the rule's sentence says it: "태엽을 감으면"
    running: str = ""  # what it does meanwhile: "울린다"
    once: str = ""  # that it was set going only once tonight: "오늘 밤 태엽을 감은 것은 한 번뿐이다."
    sound: bool = False  # heard one wall away while running
    light: bool = False  # seen through a window while running (lit): a lamp, a candle
    # How many alike pieces the card stands for: four pots of one kind are one item of count 4, a set (more than one).
    # The solver tracks every piece, and the case tells of a set only by how many of it are where (``count_at``,
    # ``count_on``): which pot is which, nobody can tell.
    count: int = 1
