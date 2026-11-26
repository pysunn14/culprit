from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

from ..board import verify_board
from ..types import TrialConfig
from ..pack import LoadedPack, PersonRole
from ..table_setting import table_binding_problems


IntertitleText = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
Identifier = Annotated[str, StringConstraints(strict=True, min_length=1)]


class StoryData(BaseModel):
    # The generator keeps authoring metadata beside the fields the game plays.
    model_config = ConfigDict(extra="ignore")


class CardExposureData(StoryData):
    exposes_by_role: dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    roles: list[Any] | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("exposes_by_role", mode="before")
    @classmethod
    def exposure_mapping(cls, value):
        return value if isinstance(value, Mapping) else None

    @field_validator("roles", mode="before")
    @classmethod
    def role_rows(cls, value):
        # Older stories also use a roles object for metadata outside the linter.
        return value if isinstance(value, list) else None


class Rule(StoryData):
    asp: str
    common: StrictBool = False
    requires: list[IntertitleText] = Field(default_factory=list)


class MapPin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room: Identifier
    people: list[Identifier] = Field(min_length=1)


CardRole = Literal["alibi", "trick", "meta", "negative", "context"]
CardForm = Literal[
    "testimony", "scene_observation", "object", "sign", "note", "envelope", "table", "log", "program", "photo", "video",
]


class Card(StoryData):
    asp: str
    text: str
    title: IntertitleText | None = Field(default=None, exclude_if=lambda title: title is None)
    kind: Literal["item", "place", "person", "record"] = "record"
    form: CardForm | None = Field(default=None, exclude_if=lambda form: form is None)
    role: CardRole | None = None
    art: str | None = None
    subject: str | None = None
    speaker: str | None = None
    map_pin: MapPin | None = None

    def display_name(self, key: str) -> str:
        return self.title or key


def resolve_card_reference(ref: str, titles: Mapping[str, str]) -> str | None:
    if ref in titles:
        return ref
    matches = [key for key, title in titles.items() if title == ref]
    return matches[0] if len(matches) == 1 else None


class Combo(StoryData):
    mode: Literal["shift", "joint"]
    claim: IntertitleText | None = None
    prompt: IntertitleText | None = None
    shift: list[tuple[str, str]] = Field(default_factory=list)
    shift_by_card: dict[Identifier, list[tuple[str, str]]] = Field(default_factory=dict)
    wrong_card: list[tuple[str, str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_mode_claim(self):
        if self.mode == "shift" and self.claim is None:
            raise ValueError("shift combo requires a second claim")
        if self.mode == "joint" and self.claim is not None:
            raise ValueError("joint combo reuses link.claim and must not define claim")
        return self


class FollowupOption(StoryData):
    label: IntertitleText
    correct: StrictBool = False
    person: Identifier | None = None
    reply: list[tuple[str, str]] = Field(default_factory=list)


class Followup(StoryData):
    prompt: IntertitleText
    options: list[FollowupOption] = Field(min_length=2)

    @model_validator(mode="after")
    def exactly_one_correct(self):
        labels = {option.label for option in self.options}
        if len(labels) != len(self.options):
            raise ValueError("followup option labels must be unique")
        if sum(option.correct for option in self.options) != 1:
            raise ValueError("followup requires exactly one correct option")
        return self


ProofMode = Literal["perjury"]


def _validate_zero_evidence(
    zero_evidence: bool, mode: str | None, *, has_combo: bool, agree: bool = False,
) -> None:
    if type(zero_evidence) is not bool:
        raise ValueError("zero_evidence must be a boolean")
    if agree and (zero_evidence or mode is not None):
        raise ValueError("agree requires zero_evidence false and zero_evidence_mode null")
    if mode is not None and mode != "perjury":
        raise ValueError('zero_evidence_mode must be "perjury"')
    if zero_evidence != (mode is not None):
        raise ValueError("zero_evidence and zero_evidence_mode must be set together")
    if zero_evidence and has_combo:
        raise ValueError("zero_evidence cannot use a combo")


class AgreeAction(StoryData):
    text: IntertitleText
    holds: list[IntertitleText] = Field(default_factory=list)
    expect: Literal["agree", "block"] = "block"
    zero_evidence: StrictBool = False
    zero_evidence_mode: ProofMode | None = None
    combo: Combo | None = None
    lead: list[tuple[str, str]] = Field(default_factory=list)
    right: list[tuple[str, str]] = Field(default_factory=list)
    rebuttal: list[tuple[str, str]] = Field(default_factory=list)
    wrong_card: list[tuple[str, str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_mode(self):
        _validate_zero_evidence(
            self.zero_evidence, self.zero_evidence_mode, has_combo=self.combo is not None, agree=True,
        )
        return self


class Link(StoryData):
    word: str = Field(min_length=1)
    line: str
    speaker: str | None = None
    reactions: list[tuple[str, str]] = Field(default_factory=list)
    claim: str
    counter: Card
    expect: str
    rebuttal: list[tuple[str, str]] = Field(default_factory=list)
    lead: list[tuple[str, str]] = Field(default_factory=list)
    combo: Combo | None = None
    right: list[tuple[str, str]] = Field(default_factory=list)
    wrong_card: list[tuple[str, str]] = Field(default_factory=list)
    zero_evidence: StrictBool = False
    zero_evidence_mode: ProofMode | None = None
    establishes: list[IntertitleText] = Field(default_factory=list)
    followup: Followup | None = None
    agree: AgreeAction | None = None

    @model_validator(mode="after")
    def validate_mode(self):
        _validate_zero_evidence(self.zero_evidence, self.zero_evidence_mode, has_combo=self.combo is not None)
        return self


class Debate(StoryData):
    agenda: str
    speaker: str
    bridge: list[tuple[str, str]] = Field(default_factory=list)
    loop_lines: list[tuple[str, str]] = Field(default_factory=list)
    links: list[Link] = Field(min_length=1)
    opens: str = ""
    establishes: list[IntertitleText] = Field(default_factory=list)
    followup: Followup | None = None

    @model_validator(mode="after")
    def unique_words(self):
        words = {link.word for link in self.links}
        if len(words) != len(self.links):
            raise ValueError("debate words must be unique")
        if any(link.word not in link.line for link in self.links):
            raise ValueError("each debate word must occur in its line")
        return self


class StoryTrialConfig(TrialConfig):
    time_budget_s: int = Field(gt=0, strict=True)
    penalty_s: int = Field(ge=0, strict=True)


class Table(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participants: dict[Identifier, Literal["citizen", "murderer", "thief"]] = Field(min_length=2)
    start_room: Identifier
    trial: StoryTrialConfig


class ScenePile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room: Identifier | None
    place: IntertitleText | None = None

    @model_validator(mode="after")
    def needs_place(self):
        if self.room is None and self.place is None:
            raise ValueError("a pile without a board room needs a place label")
        return self


class SceneBeat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line: int = Field(ge=0, strict=True)
    effect: Literal["discovery"]
    label: IntertitleText | None = None


class Scene(CardExposureData):
    title: str
    at_table: StrictBool = False
    time_label: IntertitleText | None = None
    place: IntertitleText | None = None
    room: Identifier | None = None
    before_debate: int = Field(ge=0, strict=True)
    lines: list[tuple[str, str]] = Field(min_length=1)
    line_refs: list[list[str]] | None = None
    beats: list[SceneBeat] = Field(default_factory=list)
    reveals: list[str] = Field(default_factory=list)
    exposes: list[IntertitleText] = Field(default_factory=list)
    pile: ScenePile | None = None


class ChronicleEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time: IntertitleText
    place: IntertitleText | None = None
    summary: IntertitleText
    source: Literal["scene", "card", "debate"] = "scene"
    after_scene: int | None = Field(default=None, ge=0, strict=True)
    after_card: Identifier | None = None
    after_debate: int | None = Field(default=None, ge=0, strict=True)


class StoryCase(CardExposureData):
    title: str
    scenario_art: str | None = None
    player: str
    table: Table
    core: str
    open: str
    rules: dict[str, Rule]
    cards: dict[str, Card]
    scenes: list[Scene]
    chronicle: list[ChronicleEntry] = Field(default_factory=list)
    opening: list[tuple[str, str]] = Field(default_factory=list)
    debates: list[Debate] = Field(min_length=1)
    outro: list[tuple[str, str]] = Field(default_factory=list)
    reveal: list[tuple[str, str]] = Field(default_factory=list)

    def card_title(self, card_key: str) -> str:
        return self.cards[card_key].display_name(card_key)

    def resolve_card_id(self, ref: str) -> str | None:
        if ref in self.cards:
            return ref
        return resolve_card_reference(ref, {key: card.display_name(key) for key, card in self.cards.items()})

    def uses_proven_context(self) -> bool:
        return any(
            debate.establishes or any(
                link.zero_evidence or link.establishes or link.followup or link.agree
                for link in debate.links
            )
            for debate in self.debates
        )

    @model_validator(mode="after")
    def scene_references(self):
        if "" in self.cards:
            raise ValueError("card names must not be empty")
        titles = {self.card_title(key) for key in self.cards}
        if len(titles) != len(self.cards):
            raise ValueError("card display names must be unique")
        previous = -1
        pile_seen = False
        role_play_seen = False
        for scene in self.scenes:
            if scene.at_table:
                if role_play_seen:
                    raise ValueError("table scenes must be contiguous at the beginning")
                if scene.before_debate != 0:
                    raise ValueError("table scenes belong to the first segment")
                if scene.pile is not None or scene.reveals:
                    raise ValueError("a table scene cannot have a pile or reveal cards")
            else:
                role_play_seen = True
            if scene.before_debate >= len(self.debates):
                raise ValueError(f"scene {scene.title!r} refers to a debate outside the case")
            if scene.before_debate < previous:
                raise ValueError("scenes must appear in debate order")
            if scene.before_debate != previous:
                previous, pile_seen = scene.before_debate, False
            reveals = [self.resolve_card_id(ref) or ref for ref in scene.reveals]
            unknown = set(reveals) - self.cards.keys()
            if unknown:
                raise ValueError(f"scene {scene.title!r} reveals unknown cards: {sorted(unknown)}")
            if scene.pile is None and scene.reveals:
                raise ValueError(f"scene {scene.title!r} reveals cards without a pile")
            if scene.pile is None and pile_seen:
                raise ValueError(f"scene {scene.title!r} is after a pile in the same segment")
            if len(set(reveals)) != len(reveals):
                raise ValueError(f"scene {scene.title!r} reveals a card more than once")
            scene.reveals = reveals
            beat_lines = set()
            for beat in scene.beats:
                if beat.line >= len(scene.lines):
                    raise ValueError(f"scene {scene.title!r} beat line {beat.line} is outside the scene")
                if beat.line in beat_lines:
                    raise ValueError(f"scene {scene.title!r} has more than one beat on line {beat.line}")
                beat_lines.add(beat.line)
            pile_seen |= scene.pile is not None
        if not role_play_seen:
            raise ValueError("the story needs a non-table scene")
        if not any(scene.before_debate == 0 and scene.pile for scene in self.scenes):
            raise ValueError("the first investigation needs a pile")
        for index, entry in enumerate(self.chronicle):
            if entry.after_scene is not None and entry.after_scene >= len(self.scenes):
                raise ValueError(f"chronicle entry {index} after_scene is outside the case")
            if entry.after_card is not None:
                card_id = self.resolve_card_id(entry.after_card)
                if card_id is None:
                    raise ValueError(f"chronicle entry {index} after_card refers to an unknown card {entry.after_card!r}")
                entry.after_card = card_id
            if entry.after_debate is not None and entry.after_debate >= len(self.debates):
                raise ValueError(f"chronicle entry {index} after_debate is outside the case")
        return self

    @model_validator(mode="after")
    def combo_card_references(self):
        for debate in self.debates:
            for link in debate.links:
                for action in (link, link.agree):
                    if action is None or action.combo is None or not action.combo.shift_by_card:
                        continue
                    combo = action.combo
                    refs = {ref: self.resolve_card_id(ref) for ref in combo.shift_by_card}
                    if unknown := sorted(ref for ref, key in refs.items() if key is None):
                        raise ValueError(f"combo shift_by_card refers to unknown cards: {unknown}")
                    lines_by_card = {key: combo.shift_by_card[ref] for ref, key in refs.items() if key is not None}
                    if len(lines_by_card) != len(refs):
                        raise ValueError(f"combo shift_by_card for {link.word!r} refers to a card more than once")
                    combo.shift_by_card = lines_by_card
        return self

    def validate_pack(self, pack: LoadedPack) -> None:
        if pack.table_setting.start is None:
            raise ValueError("story cases require start lines in table_setting.json")
        participants = self.table.participants
        cast = {p.id: p for p in pack.people if p.role is PersonRole.CAST}
        if unknown := participants.keys() - cast.keys():
            raise ValueError(f"participants outside the pack's cast: {sorted(unknown)}")
        player = pack.table_setting.player
        if player not in participants or cast[player].short_name != self.player or participants[player] != "citizen":
            raise ValueError("the story player must match the pack's table player and have the citizen role")
        if problems := table_binding_problems(player, set(participants), pack, trial=self.table.trial, include_start=True):
            raise ValueError("; ".join(problems))
        self.combo_card_references()
        speakers = {scene_speaker for scene in self.scenes for scene_speaker, _ in scene.lines}
        speakers.update(speaker for speaker, _ in (*self.opening, *self.outro, *self.reveal))
        followups = []
        for debate in self.debates:
            speakers.add(debate.speaker)
            speakers.update(speaker for speaker, _ in (*debate.bridge, *debate.loop_lines))
            if debate.followup is not None:
                followups.append(debate.followup)
            for link in debate.links:
                if link.speaker is not None:
                    speakers.add(link.speaker)
                speakers.update(speaker for speaker, _ in link.reactions)
                if link.followup is not None:
                    followups.append(link.followup)
                for action in (link, link.agree):
                    if action is None:
                        continue
                    speakers.update(speaker for speaker, _ in (
                        *action.rebuttal, *action.lead, *action.right, *action.wrong_card,
                    ))
                    combo = action.combo
                    if combo is None:
                        continue
                    speakers.update(speaker for speaker, _ in (*combo.shift, *combo.wrong_card))
                    for lines in combo.shift_by_card.values():
                        speakers.update(speaker for speaker, _ in lines)
        for followup in followups:
            for option in followup.options:
                speakers.update(speaker for speaker, _ in option.reply)
        if unknown := speakers - {person.short_name for person in pack.people}:
            raise ValueError(f"story speakers outside the pack: {sorted(unknown)}")
        rooms = pack.ids("place")
        items = pack.ids("item")
        people = pack.ids("person")
        for followup in followups:
            for option in followup.options:
                if option.person is not None and option.person not in people:
                    raise ValueError(f"followup option {option.label!r} person {option.person!r} is not in the pack")
        if self.table.start_room not in rooms:
            raise ValueError(f"start_room {self.table.start_room!r} is not on the board")
        for index, scene in enumerate(self.scenes):
            if scene.room is not None and scene.room not in rooms:
                raise ValueError(f"scene {index} room {scene.room!r} is not on the board")
            if scene.pile and scene.pile.room is not None and scene.pile.room not in rooms:
                raise ValueError(f"scene {index} pile room {scene.pile.room!r} is not on the board")
            for references in scene.line_refs or []:
                for ref in references:
                    if ref.startswith("item:") and ref.removeprefix("item:") not in items:
                        raise ValueError(f"scene {index} refers to an unknown item: {ref!r}")
        if self.scenario_art is not None and pack.scenario_art_path(self.scenario_art) is None:
            raise ValueError(f"scenario_art {self.scenario_art!r} has no image in the pack")
        people = pack.ids("person")
        for name, card in self.cards.items():
            if card.art is not None and pack.item_image_path(card.art) is None:
                raise ValueError(f"card {name!r} art {card.art!r} has no item image in the pack")
            if card.kind == "place" and card.subject is not None and card.subject not in rooms:
                raise ValueError(f"card {name!r} subject {card.subject!r} is not a board room")
            if card.kind == "person" and card.subject is not None and card.subject not in people:
                raise ValueError(f"card {name!r} subject {card.subject!r} is not a person in the pack")
            check_speaker = card.form == "testimony" or (card.kind == "record" and card.speaker is not None)
            if check_speaker and card.speaker not in people:
                raise ValueError(f"card {name!r} speaker {card.speaker!r} is not a person in the pack")
            if card.map_pin is not None:
                if card.map_pin.room not in rooms:
                    raise ValueError(f"card {name!r} map_pin room {card.map_pin.room!r} is not on the board")
                if unknown := set(card.map_pin.people) - people:
                    raise ValueError(f"card {name!r} map_pin people outside the pack: {sorted(unknown)}")
        board = verify_board(pack)
        if not board.ok:
            raise ValueError(f"invalid story board: {board.to_dict()}")


def load_story(path: Path) -> StoryCase:
    return StoryCase.model_validate_json(path.read_text(encoding="utf-8"))
