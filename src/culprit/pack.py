"""Content packs: everything IP- or character-specific lives here, never in code.

A pack is a directory with ``pack.json`` (who takes part and in which role, items, time slots, framing
text, the board and the rules of the game), one ``characters/<id>.json`` per person (name, pictures,
voice and profile), ``table_setting.json`` (the lines every case of the game opens with: the host, the welcome,
the stakes; see ``table_setting.py``), an optional
``dialogue_examples.json`` (a few scenes written in the pack's voices, which the dialogue writer is shown when
it writes with the pack: lines with its people's names cannot sit in the repository's code), optional portrait, art,
title-screen, game-box and music files referenced by file name, and optional ``items/`` and ``backgrounds/`` folders
of item and room pictures. A portrait is either an official illustration or a dot portrait drawn for the game; the character file
says which. Places are the board's rooms; there is no separate place list to drift out of sync with the map.
"""

from __future__ import annotations

import json
import re
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .board import Board
from .items import Item, ItemCategory
from .line import Line
from .types import Rule, RuleKind, RuleSource, is_game_rule
from .table_setting import FILE as TABLE_SETTING_FILE
from .table_setting import TableScript, script_problems


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PersonRole(StrEnum):
    CAST = "cast"  # sits at the table: can be the player or a suspect
    BACKGROUND = "background"  # scenery only (a requester, the one who was robbed)


class Member(_Strict):
    """A ``pack.json`` people entry: who takes part and in which role. Everything else is in the character file."""

    id: str
    role: PersonRole


class Tic(_Strict):
    text: str = Field(min_length=1)
    # A tic without its moment ends up in every other line, so the moment is required.
    when: str = Field(min_length=1)


class ProfileFact(_Strict):
    label: str = Field(min_length=1)  # what the line is about: "생일"
    value: str = Field(min_length=1)


class Profile(_Strict):
    """Who the person is outside the case, shown in the notebook's people tab. Never given to the
    dialogue writer: a voice sheet is built from the voice fields alone (voice.py)."""

    facts: list[ProfileFact]
    bio: str  # a short paragraph, or "" for none


class PortraitStyle(StrEnum):
    """How a portrait was drawn, which decides how the view scales and frames it (web/hud.js portraitBox)."""

    ILLUSTRATION = "illustration"  # an official illustration, a bust on a square canvas, scaled smoothly as drawn
    # A bust of PIXEL_PORTRAIT_DOTS dots square on a transparent ground, the face centred on the middle
    # column; the view draws every dot as a whole number of screen pixels so its edges stay hard.
    PIXEL = "pixel"


# The view frames pixel portraits by their rows and columns (web/hud.js PIXEL_FRAMINGS), so every
# pixel portrait has this one size.
PIXEL_PORTRAIT_DOTS = 64


class Character(_Strict):
    """``characters/<id>.json``: how one person looks and talks. Keys are English, values Korean.

    Every key is required so that a typo or a forgotten field is an error, not a silent blank; a
    background person with little voice leaves the voice fields as "", [] or {}.
    """

    id: str
    name: str  # the full name, family name included, shown wherever the person is named
    # What others call them by name alone, without the family name; the same as name for a one-word
    # name. A voice sheet needs it for calls the file leaves "", where the full name would sound stiff.
    short_name: str = Field(min_length=1)
    portrait: str  # file name inside the pack directory, or "" for none
    portrait_style: PortraitStyle  # "illustration" for a person without a portrait
    # The large original illustration the profile shows, as it is (file name in the pack, or "");
    # the portrait is the cut-out bust the game draws from.
    art: str
    profile: Profile  # no facts and an empty bio for a person with no profile
    first_person: str
    calls: dict[str, str]  # how they address another person, by that person's id
    speech: str
    tics: list[Tic]
    debate: str  # how they argue, press and hold out at the table
    relations: dict[str, str]  # their relationship with another person, by that person's id
    lines: list[str]  # sample lines showing the voice


class Person(Character):
    role: PersonRole


class Named(_Strict):
    id: str
    name: str


class Scene(StrEnum):
    """Parts of the game that can have their own music."""

    DEFAULT = "default"  # everything outside the trial: title, opening, investigation, result
    TRIAL = "trial"  # from the start of the trial to the verdict, except the interrogation
    # the interrogation round: from its card, once the interlude has cornered the culprit, to its last beat
    INTERROGATION = "interrogation"
    CLIMAX = "climax"
    DEDUCTION = "deduction"
    SUSPENSE = "suspense"


class Cloud(_Strict):
    """A cloud drifting across the title picture: a dot sprite of its own, so the picture stays still."""

    image: str  # file name inside the pack directory, a PNG with a transparent surround
    x: int  # where its left edge starts, in dots of the title picture
    y: int  # its top row, in dots of the title picture
    seconds: int = Field(gt=0)  # how long it takes to drift once across the picture


class Pane(_Strict):
    """One rectangle of lit glass, in dots of the title picture."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class Light(_Strict):
    """A lit window of the title picture that now and then dims for a moment, as a lamp flickers. The
    window's glazing bars split its glass into panes; only the panes dim, so the bars stay drawn."""

    panes: list[Pane] = Field(min_length=1)
    dim: str = Field(pattern=r"^#[0-9a-f]{6}$")  # the one flat color the glass takes while dimmed


class TitleScreen(_Strict):
    """The title screen's key visual: a true low-resolution dot picture of a place of the game, which the
    view scales up by whole steps to cover the screen. Without one the title keeps the board's outside
    dot pattern."""

    art: str  # file name inside the pack directory
    clouds: list[Cloud] = []
    lights: list[Light] = []
    logo: str = ""
    hero: str = ""
    flicker: bool = True
    notices: list[str] = []

    @field_validator("logo", "hero")
    @classmethod
    def relative_layer_path(cls, path: str) -> str:
        if Path(path).is_absolute():
            raise ValueError("title layer path must be relative to the pack")
        return path


Corner = tuple[int, int]  # a dot of a picture: (column, row)


class LidTitle(_Strict):
    """Where the game's title is printed on the lid: the parallelogram its text fills, given by three corners in dots
    of the lid picture (the fourth follows). The box is drawn askew, so the cover leans and slants; the view sets the
    title upright in the game's font and maps it onto these corners (web/gamebox.js)."""

    top_left: Corner
    top_right: Corner
    bottom_left: Corner

    def corners(self) -> list[Corner]:
        (ax, ay), (bx, by), (cx, cy) = self.top_left, self.top_right, self.bottom_left
        return [self.top_left, self.top_right, (bx + cx - ax, by + cy - ay), self.bottom_left]


class GameBox(_Strict):
    """The board game's own box, which the opening sets on the table, opens and unpacks, and the end of the game shows
    again (web/gamebox.js). Two dot pictures of one size on a transparent ground: the lid as it lies on the box, and
    the box with its lid off and the game inside. The lid drawn over the open box is the closed box, so the closed box
    needs no picture of its own and the lid lifts off it without a seam.

    The title is not drawn into the pictures: the view prints the game's title (``Pack.game_title``) in the game's font
    where ``title`` says, so one box picture holds for any game a pack names. The box is the pack's choice, as the
    title picture is: a pack without one opens on the bare table, the board unfolding there as it always has."""

    lid: str  # file name inside the pack directory
    base: str  # file name inside the pack directory
    title: LidTitle


class Slot(_Strict):
    id: str
    label: str  # the clock time ("20:30"): the rules and the cards count time in its steps
    # Optional display name for the slot.
    # and where the case speaks of its slots by clock time.
    name: str = ""

    @property
    def said(self) -> str:
        """How the game speaks of the slot: by the case's name for it, or by its clock time where the case names none."""
        return self.name or self.label


def slot_view(slot: Slot) -> dict:
    """A slot as the views draw it: the name large and the clock time small beside it, the clock time alone where the
    case names none ("" for the name)."""
    return {"label": slot.label, "name": slot.name}


EXAMPLES_FILE = "dialogue_examples.json"
# A longer example hands the writer a whole case to copy facts from: two or three scenes, some forty lines in all.
EXAMPLE_SCENES = 3
EXAMPLE_MAX_LINES = 48


class DialogueExample(_Strict):
    """A scene written in the pack's voices: where it sits in a trial, the stances of the people in it (the shape
    the briefing gives them), and the lines that came out of those stances."""

    scene: str  # where it sits: "토론, 맞받아치기를 맞힌 뒤"
    stances: list[str]
    lines: list[Line]


def things(items: list[Item]) -> dict:
    """What the board knows of the items (``Board.weapons``, ``carriers``, ``sets``): the things that can be the weapon
    (a blade or a blunt thing, the arms rule), the carriers and the sets of alike things."""
    return {"weapons": [i.id for i in items if i.category.weapon],
            "carriers": [i.id for i in items if i.category is ItemCategory.CARRIER],
            "sets": {i.id: i.count for i in items if i.count > 1}}


def furnished(board: Board, items: list[Item]) -> Board:
    """The board with what it knows of these items: wherever a pack's items change, its board follows."""
    return board.model_copy(update=things(items))


class CardFront(_Strict):
    """A PNG frame cut into nine pieces, with an equal slice on each side."""

    image: str
    slice: int = Field(strict=True, gt=0)


class Pack(_Strict):
    title: str
    frame: str  # how the case is framed for the cast (e.g. a board game played at a table)
    people: list[Person]
    items: list[Item]
    slots: list[Slot]  # in chronological order; every rule that runs from one slot to the next relies on it
    board: Board
    # The rules of the game, by kind: common sense, or a principle someone at the table tells. Every case of the game
    # plays by all of them, used or not, so which rules there are gives nothing away.
    rules: dict[RuleKind, RuleSource]
    music: dict[Scene, str] = {}  # file name inside the pack directory per scene
    title_screen: TitleScreen | None = None
    game_box: GameBox | None = None
    card_back: str | None = None  # the file name of the picture a pack prints on every card back
    card_front: CardFront | None = None
    table_setting: TableScript  # read from table_setting.json
    examples: list[DialogueExample] = []  # read from dialogue_examples.json, when the pack has one

    @model_validator(mode="before")
    @classmethod
    def _board_knows_the_things(cls, data):
        """The board knows the weapons, the carriers and the sets, read off the items (``things``)."""
        if not isinstance(data, dict) or "board" not in data:
            return data
        items = [i if isinstance(i, Item) else Item.model_validate(i) for i in data.get("items", [])]
        board = data["board"]
        board = furnished(board, items) if isinstance(board, Board) else {**board, **things(items)}
        return {**data, "board": board}

    @model_validator(mode="after")
    def _examples_short_and_in_the_packs_voices(self) -> Pack:
        ids = {p.id for p in self.people} | {"narrator"}
        strangers = sorted({line.speaker for e in self.examples for line in e.lines} - ids)
        if strangers:
            raise ValueError(f"{EXAMPLES_FILE}: lines are said by the pack's people, not {strangers}")
        lines = sum(len(e.lines) for e in self.examples)
        if len(self.examples) > EXAMPLE_SCENES or lines > EXAMPLE_MAX_LINES:
            raise ValueError(f"{EXAMPLES_FILE}: {len(self.examples)} scenes and {lines} lines; keep to "
                             f"{EXAMPLE_SCENES} scenes and {EXAMPLE_MAX_LINES} lines, or the writer copies the example")
        return self

    @model_validator(mode="after")
    def _fixed_lines_fit_the_pack(self) -> Pack:
        problems = script_problems(self.table_setting, self)
        if problems:
            raise ValueError(f"{TABLE_SETTING_FILE}: " + "; ".join(problems))
        return self

    @field_validator("slots")
    @classmethod
    def _clock_times_an_equal_step_apart(cls, slots: list[Slot]) -> list[Slot]:
        # The rules and the cards tell a span of time slots in minutes (the player never learns what a
        # slot is), which needs every slot to be a clock time one fixed step after the one before.
        minutes = []
        for slot in slots:
            clock = re.fullmatch(r"(\d{1,2}):(\d{2})", slot.label)
            if clock is None:
                raise ValueError(f"time slot {slot.id} '{slot.label}' is not a clock time such as 20:30")
            minutes.append(int(clock[1]) * 60 + int(clock[2]))
        steps = {b - a for a, b in zip(minutes, minutes[1:])}
        if len(steps) != 1 or any(step <= 0 for step in steps):
            raise ValueError(f"time slots must be two or more, running forward one equal step apart, "
                             f"not {[s.label for s in slots]}")
        if named := [s.id for s in slots if s.name]:
            raise ValueError(f"time slots {named} carry names; a pack's slots are clock times, and a case names them")
        return slots

    @property
    def slot_minutes(self) -> int:
        """How many minutes one time slot lasts: the step between two slots."""
        a, b = (int(h) * 60 + int(m) for h, m in (s.label.split(":") for s in self.slots[:2]))
        return b - a

    def duration(self, slots: int) -> str:
        """A span of time slots as a rule's sentence tells it, in minutes: "30분", "1시간", "1시간 15분"."""
        hours, minutes = divmod(slots * self.slot_minutes, 60)
        return " ".join(part for part in (f"{hours}시간" if hours else "", f"{minutes}분" if minutes else "") if part)

    @field_validator("rules")
    @classmethod
    def _rules_of_the_game(cls, rules: dict[RuleKind, RuleSource]) -> dict[RuleKind, RuleSource]:
        for kind, source in rules.items():
            if not is_game_rule(kind):
                raise ValueError(f"{kind} is about one thing and is told by a card in a case, not a rule of the game")
            if source is RuleSource.CARD:
                raise ValueError(f"{kind} holds for the whole board; a rule of the game is common sense or a "
                                 "principle someone tells")
        return rules

    def game_rules(self) -> list[Rule]:
        """The rules of the game, each named by its kind."""
        return [Rule(id=kind.value, kind=kind, params=[], source=source, card="", knower="")
                for kind, source in self.rules.items()]

    @property
    def places(self) -> list[Named]:
        return [Named(id=r.id, name=r.name) for r in self.board.rooms]

    def ids(self, kind: str) -> set[str]:
        return {entry.id for entry in getattr(self, _COLLECTIONS[kind])}

    def game_title(self) -> str:
        """The board game the cast is playing, named after its board: the lid, the card feet, the browser tab, the
        home-screen icon and the host's welcome all carry it."""
        return f"{self.board.name}의 밤"

    def name(self, kind: str, entry_id: str) -> str:
        for entry in getattr(self, _COLLECTIONS[kind]):
            if entry.id == entry_id:
                return entry.said if kind == "slot" else entry.name
        return entry_id


_COLLECTIONS = {"person": "people", "place": "places", "item": "items", "slot": "slots"}


# The folder of a pack that holds the pictures of the items, one PNG each, which an item finds by its id or by the name
# it gives (``Item.art``). It is a pool: a picture drawn for one case is there for the next case that names it.
ITEM_ART = "items"


class LoadedPack(Pack):
    directory: Path

    def portrait_path(self, person_id: str) -> Path | None:
        person = next((p for p in self.people if p.id == person_id), None)
        return self._asset(person.portrait) if person else None

    def art_path(self, person_id: str) -> Path | None:
        person = next((p for p in self.people if p.id == person_id), None)
        return self._asset(person.art) if person else None

    def item_image_path(self, item_id: str) -> Path | None:
        item = next((i for i in self.items if i.id == item_id), None)
        return self._asset(item_art_file(item)) if item else None

    def scenario_art_path(self, name: str) -> Path | None:
        if name in ("", ".", "..") or Path(name).name != name or "\\" in name or "\0" in name:
            return None
        image = self._asset(f"scenarios/{name}.png")
        return image if image and image.is_relative_to(self.directory.resolve() / "scenarios") else None

    def background_image_path(self, room_id: str) -> Path | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", room_id):
            return None
        image = self._asset(f"backgrounds/{room_id}.png")
        return image if image and image.is_relative_to(self.directory.resolve() / "backgrounds") else None

    def music_path(self, scene: str) -> Path | None:
        return self._asset(self.music.get(scene, ""))

    def title_art_path(self) -> Path | None:
        return self._asset(self.title_screen.art) if self.title_screen else None

    def title_logo_path(self) -> Path | None:
        return self._asset(self.title_screen.logo) if self.title_screen else None

    def title_hero_path(self) -> Path | None:
        return self._asset(self.title_screen.hero) if self.title_screen else None

    def title_cloud_path(self, index: int) -> Path | None:
        clouds = self.title_screen.clouds if self.title_screen else []
        return self._asset(clouds[index].image) if 0 <= index < len(clouds) else None

    def box_path(self, part: str) -> Path | None:
        """The picture of the game box's ``lid`` or open ``base``."""
        if self.game_box is None or part not in ("lid", "base"):
            return None
        return self._asset(getattr(self.game_box, part))

    def card_back_path(self) -> Path | None:
        """The picture of the cards' back a pack prints; None where the pack keeps the cards' own back."""
        return self._asset(self.card_back) if self.card_back else None

    def card_front_path(self) -> Path | None:
        return self._asset(self.card_front.image) if self.card_front else None

    def _asset(self, file_name: str) -> Path | None:
        """A file the pack names, only if it exists inside the pack directory."""
        if not file_name:
            return None
        path = (self.directory / file_name).resolve()
        return path if path.is_file() and path.is_relative_to(self.directory.resolve()) else None


class PackError(ValueError):
    """A pack file is missing or malformed; the message names the file and, for a character, the person."""


class MissingArt(PackError):
    """An item names a picture that is not in the items folder of the pack it is played with."""


def item_art_file(item: Item) -> str:
    """Where in its pack an item's picture is: the one it names, else the one under its id."""
    return f"{ITEM_ART}/{item.art or item.id}.png"


def check_item_art(pack: LoadedPack) -> None:
    """A picture an item names must be in the pack. An item that names none is looked up by its id and, without such a
    picture, is not drawn yet and plays with the view's placeholder (pictures are drawn later for all cards at once).
    A named picture must be present when the pack is loaded."""
    for item in pack.items:
        if item.art and pack.item_image_path(item.id) is None:
            raise MissingArt(f"picture of item {item.id} ({item_art_file(item)}) is not a file inside {pack.directory}")


class _Roster(BaseModel):
    """The people part of ``pack.json``. The rest is validated as a Pack once the characters are filled in."""

    model_config = ConfigDict(extra="ignore", title="pack.json")
    people: list[Member]


def load_pack(directory: Path | str) -> LoadedPack:
    directory = Path(directory)
    data = json.loads((directory / "pack.json").read_text(encoding="utf-8"))
    members = _Roster.model_validate(data).people
    ids = [m.id for m in members]
    data["people"] = [Person(**_character(directory, m.id, ids).model_dump(), role=m.role) for m in members]
    script = directory / TABLE_SETTING_FILE
    if not script.is_file():
        raise PackError(f"{script} is missing: the host and the lines every case of the game opens with")
    data["table_setting"] = json.loads(script.read_text(encoding="utf-8"))
    examples = directory / EXAMPLES_FILE
    if examples.is_file():
        data["examples"] = json.loads(examples.read_text(encoding="utf-8"))
    pack = LoadedPack.model_validate({**data, "directory": directory})
    for person in pack.people:
        if person.portrait_style is PortraitStyle.PIXEL:
            _check_pixel_portrait(person.id, pack.portrait_path(person.id))
    check_item_art(pack)
    _check_title_screen(pack)
    _check_game_box(pack)
    _check_card_back(pack)
    _check_card_front(pack)
    return pack


def _check_title_screen(pack: LoadedPack) -> None:
    """The title pictures a pack names must be in it, and every window light must sit on the picture: the
    view would quietly fall back to the dot pattern, or draw a light over the sky."""
    screen = pack.title_screen
    if screen is None:
        return
    art = pack.title_art_path()
    if art is None:
        raise PackError(f"title picture ({screen.art}) is not a file inside {pack.directory}")
    for layer, path in (("logo", pack.title_logo_path()), ("hero", pack.title_hero_path())):
        if getattr(screen, layer):
            if path is None:
                raise PackError(f"title {layer} picture is not a file inside {pack.directory}")
            _png_size(path, f"title {layer} picture")
    for i, cloud in enumerate(screen.clouds):
        if pack.title_cloud_path(i) is None:
            raise PackError(f"title cloud picture ({cloud.image}) is not a file inside {pack.directory}")
    width, height = _png_size(art, "title picture")
    for pane in (pane for light in screen.lights for pane in light.panes):
        if pane.x + pane.width > width or pane.y + pane.height > height:
            raise PackError(f"title window pane at ({pane.x}, {pane.y}) {pane.width}x{pane.height} "
                            f"runs off the {width}x{height} title picture")


def _check_game_box(pack: LoadedPack) -> None:
    """The box pictures a pack names must be in it, on one canvas so the lid lies on the open box, with the title
    printed on the picture: the view would otherwise show the box without its lid or print the title in the air."""
    box = pack.game_box
    if box is None:
        return
    sizes = {}
    for part in ("lid", "base"):
        path = pack.box_path(part)
        if path is None:
            raise PackError(f"box picture ({getattr(box, part)}) is not a file inside {pack.directory}")
        sizes[part] = _png_size(path, f"box {part} picture")
    (width, height), base = sizes["lid"], sizes["base"]
    if base != (width, height):
        raise PackError(f"the box lid is {width}x{height} and the open box {base[0]}x{base[1]}: the lid lies on the "
                        "open box, so both pictures share one canvas")
    for x, y in box.title.corners():
        if not (0 <= x <= width and 0 <= y <= height):
            raise PackError(f"the box title's corner ({x}, {y}) runs off the {width}x{height} lid picture")


def _check_card_back(pack: LoadedPack) -> None:
    """The card back picture a pack names must be in it: the view would otherwise show the back the cards
    always drew, and nobody would notice the slip."""
    if pack.card_back is None:
        return
    if pack.card_back_path() is None:
        raise PackError(f"card back picture ({pack.card_back}) is not a file inside {pack.directory}")


def _check_card_front(pack: LoadedPack) -> None:
    frame = pack.card_front
    if frame is None:
        return
    path = pack.card_front_path()
    if path is None:
        raise PackError(f"card front frame ({frame.image}) is not a file inside {pack.directory}")
    width, height = _png_size(path, "card front frame")
    if 2 * frame.slice >= min(width, height):
        raise PackError(f"card front slice {frame.slice} leaves no center in {width}x{height} frame ({frame.image})")


def _png_size(path: Path, what: str) -> tuple[int, int]:
    with path.open("rb") as file:
        head = file.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise PackError(f"{what} ({path}) is not a PNG")
    return int.from_bytes(head[16:20]), int.from_bytes(head[20:24])


def _check_pixel_portrait(person_id: str, path: Path | None) -> None:
    """A pixel portrait must be a PNG of the one size the view frames; a missing file is no portrait."""
    if path is None:
        return
    size = _png_size(path, f"pixel portrait of {person_id}")
    if size != (PIXEL_PORTRAIT_DOTS, PIXEL_PORTRAIT_DOTS):
        raise PackError(f"pixel portrait of {person_id} ({path}) is {size[0]}x{size[1]}, "
                        f"not {PIXEL_PORTRAIT_DOTS}x{PIXEL_PORTRAIT_DOTS}")


def _character(directory: Path, person_id: str, ids: list[str]) -> Character:
    path = directory / "characters" / f"{person_id}.json"
    where = f"character file of {person_id} ({path})"
    try:
        character = Character.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PackError(f"{where} is missing") from None
    except ValidationError as exc:
        raise PackError(f"{where} is malformed:\n{exc}") from None
    if character.id != person_id:
        raise PackError(f"{where} describes '{character.id}'")
    for field in ("calls", "relations"):
        strangers = sorted(set(getattr(character, field)) - (set(ids) - {person_id}))
        if strangers:
            raise PackError(f"{where}: {field} must name other people of the pack, not {strangers}")
    return character
