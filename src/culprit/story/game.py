from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from threading import Lock

from ..investigation import Investigation, Pile
from ..pack import LoadedPack
from ..table_setting import opening_table
from ..types import Status, _monotonic_ms
from .case import AgreeAction, Followup, Link, StoryCase
from .chronicle import chronicle_entries
from .judge import PickMode, card_agrees, card_breaks, combo_first_hit, combo_second_hit, judge_action


class ActionError(ValueError):
    """An action the current story state cannot accept."""


class VersionConflict(ActionError):
    """An action sent for an earlier or different state."""


@dataclass(frozen=True)
class Line:
    speaker: str
    text: str
    kind: str = "talk"


def _present_card(name: str) -> str:
    last = ord(name[-1])
    particle = "을" if 0xAC00 <= last <= 0xD7A3 and (last - 0xAC00) % 28 else "를"
    return f"{name}{particle} 봐."


class Game:
    def __init__(self, case: StoryCase, pack: LoadedPack, *, clock: Callable[[], int] = _monotonic_ms,
                 initial_version: int = 0):
        case.validate_pack(pack)
        self.case = case
        self.pack = pack
        self._room_ids_by_name = {place.name: place.id for place in pack.places}
        self.player_id = pack.table_setting.player
        self._lock = Lock()
        self._clock = clock
        self.budget_ms = case.table.trial.time_budget_s * 1000
        self.table_scenes: list[int] = []
        self.scenes_before: dict[int, list[int]] = defaultdict(list)
        self.piles_before: dict[int, list[Pile]] = defaultdict(list)
        self.pile_scenes: dict[str, int] = {}
        for index, scene in enumerate(case.scenes):
            if scene.at_table:
                self.table_scenes.append(index)
                continue
            self.scenes_before[scene.before_debate].append(index)
            if scene.pile is not None:
                pile = Pile(f"scene-{index}", "place" if scene.pile.room else "off_board", tuple(scene.reveals))
                self.piles_before[scene.before_debate].append(pile)
                self.pile_scenes[pile.id] = index
        steps = [{"kind": kind, "lines": []} for kind in ("board", "scenario", "roles")]
        self.table_setting = opening_table(
            pack, case.table.trial, steps, start=pack.table_setting.start,
        )
        self.table_steps = tuple(step["kind"] for step in self.table_setting["steps"])
        self.card_ids = {name: f"card-{index}" for index, name in enumerate(case.cards)}
        self.version = initial_version - 1
        self.reset()

    @property
    def debate(self):
        return self.case.debates[self.debate_index]

    @property
    def scene(self):
        assert self.scene_index is not None
        return self.case.scenes[self.scene_index]

    @property
    def awaiting_followup(self) -> bool:
        return self.active_followup is not None and (
            self.step == "choosing" or self.after_reply == "retry_followup"
        )

    def reset(self) -> dict:
        with self._lock:
            # Requests from before a reset must never match a later game's state.
            self.version += 1
            self.underway = False
            self.scene_index: int | None = None
            self.line_index: int | None = None
            self.line: Line | None = None
            self.selected_word: str | None = None
            self.selected_mode: PickMode | None = None
            self.combo_card: str | None = None
            self.active_followup: Followup | None = None
            self.pending_right: list[Line] | None = None
            self.pending_facts: list[str] = []
            self.replies: list[Line] = []
            self.after_reply = ""
            self.cards: list[str] = []
            self.revealed: list[str] = []
            self.seen_scenes: set[int] = set()
            self.solved_debates: set[int] = set()
            self.proven: list[str] = []
            self.log: list[Line] = []
            self.phase = self.step = "table"
            self.debate_index = 0
            self.investigation: Investigation | None = None
            self.active_pile: str | None = None
            self.investigation_room = self.case.table.start_room
            self._status = Status.INVESTIGATING
            self._time_left_ms = self.budget_ms
            self._running_since_ms: int | None = None
            self._finished_ms: int | None = None
            self._explicit_pause = False
            self._wrong_in_beat = 0
            return self._snapshot(self._clock())

    def _remaining_ms(self, now: int) -> int:
        end = now if self._finished_ms is None else self._finished_ms
        elapsed = 0 if self._running_since_ms is None else end - self._running_since_ms
        return max(0, self._time_left_ms - elapsed)

    def _sync_clock(self, now: int) -> None:
        # Only a word or a card pick can spend time. The pause requested by the view
        # persists across dialogue transitions until the view is ready for input.
        ticking = self._status is Status.RUNNING and self.step == "choosing" and not self._explicit_pause
        if ticking and self._running_since_ms is None:
            self._running_since_ms = now
        elif not ticking and self._running_since_ms is not None:
            self._time_left_ms = self._remaining_ms(now)
            self._running_since_ms = None

    def pause(self) -> dict:
        return self._set_paused(True)

    def resume(self) -> dict:
        return self._set_paused(False)

    def _set_paused(self, paused: bool) -> dict:
        with self._lock:
            now = self._clock()
            self._settle(now)
            if self._status is Status.RUNNING:
                self._explicit_pause = paused
                self._sync_clock(now)
            return self._snapshot(now)

    def _finish(self, status: Status, now: int) -> None:
        self._status = status
        self._finished_ms = now
        self.phase = self.step = "finished"
        self.selected_word = self.combo_card = self.active_pile = None
        self.selected_mode = None
        self.active_followup = None
        self.pending_right = None
        self.pending_facts = []
        self.scene_index = self.line_index = self.line = None

    def _settle(self, now: int) -> bool:
        if self._status is Status.RUNNING and self._remaining_ms(now) == 0:
            self._finish(Status.LOST, now)
            self.version += 1
            return True
        return False

    def _penalty_ms(self, wrong_count: int) -> int:
        return self.case.table.trial.cost_s(wrong_count) * 1000

    def _say(self, line: Line) -> None:
        self.line = line
        self.log.append(line)

    def _start_scene(self, index: int) -> None:
        self.scene_index, self.line_index = index, 0
        self.phase, self.step = ("table", "scenario") if self.scene.at_table else ("scene", "lines")
        self._say(Line(*self.scene.lines[0]))

    def _enter_debate(self, index: int) -> None:
        self.debate_index = index
        self.investigation = None
        scenes = self.scenes_before.get(index)
        if scenes:
            self._enter_scene(scenes[0])
        else:
            self._open_debate()

    def _enter_scene(self, index: int) -> None:
        if self.case.scenes[index].pile is None:
            self._start_scene(index)
        else:
            self.investigation = Investigation(self.piles_before[self.debate_index], ordered=True)
            self._show_board()

    def _show_board(self) -> None:
        self.phase, self.step = "investigation", "piles"
        self.scene_index = self.line_index = self.line = None
        self.active_pile = None

    def _begin_story(self) -> str:
        if self.step != "table":
            raise ActionError("not_at_table")
        self.step = self.table_steps[0]
        return "started"

    def _next_table(self) -> None:
        if self.scene_index is not None:
            if self._advance_scene_line():
                return
            following = self.scene_index + 1
            if following in self.table_scenes:
                self._start_scene(following)
                return
            self.scene_index = self.line_index = self.line = None
        if self.step == "start":
            self._enter_debate(0)
        else:
            self.step = self.table_steps[self.table_steps.index(self.step) + 1]
            if self.step == "scenario" and self.table_scenes:
                self._start_scene(self.table_scenes[0])

    def _turn_pile(self, pile: str) -> str:
        if self.phase != "investigation":
            raise ActionError("not_investigating")
        assert self.investigation is not None
        if reason := self.investigation.refusal(pile):
            raise ActionError(reason)
        self.active_pile = pile
        self._start_scene(self.pile_scenes[pile])
        assert self.scene.pile is not None
        if self.scene.pile.room is not None:
            self.investigation_room = self.scene.pile.room
        return "scene"

    def _begin_trial(self) -> str:
        if self.phase != "investigation":
            raise ActionError("not_investigating")
        assert self.investigation is not None
        if self.investigation.remaining():
            raise ActionError("piles_left")
        self._open_debate()
        return "started"

    def _open_debate(self) -> None:
        self._status = Status.RUNNING
        self._wrong_in_beat = 0
        self.investigation = None
        self.phase = "debate"
        self.scene_index = None
        if self.debate_index == 0 and self.case.opening:
            self._start_line_run("trial_opening", [Line(*pair) for pair in self.case.opening])
        else:
            self._start_bridge()

    def _start_bridge(self) -> None:
        if self.debate.bridge:
            self._start_line_run("bridge", [Line(*pair) for pair in self.debate.bridge])
        else:
            self._start_debate_splash()

    def _start_debate_splash(self) -> None:
        self.step = "opening"
        self.line_index = self.line = None

    def _advance_scene_line(self) -> bool:
        assert self.line_index is not None and self.scene_index is not None
        if self.line_index + 1 == len(self.scene.lines):
            self.seen_scenes.add(self.scene_index)
            return False
        self.line_index += 1
        self._say(Line(*self.scene.lines[self.line_index]))
        return True

    def _next_scene(self) -> None:
        if self.step == "revealed":
            self.revealed = []
        elif self._advance_scene_line():
            return
        elif self.active_pile is not None:
            assert self.investigation is not None
            self.revealed = [card for card in self.investigation.flip(self.active_pile) if card not in self.cards]
            if self.revealed:
                self.cards.extend(self.revealed)
                self.step = "revealed"
                self.line = None
                return
        if self.active_pile is not None:
            self._show_board()
        else:
            assert self.scene_index is not None
            following = self.scene_index + 1
            if following in self.scenes_before[self.debate_index]:
                self._enter_scene(following)
            else:
                self._open_debate()

    def _choose(self) -> None:
        self.step = "choosing"
        self.line_index = self.line = None

    def _start_line_run(self, step: str, lines: list[Line]) -> None:
        self.step, self.replies = step, lines
        self.line_index = 0
        self._say(lines[0])

    def _respond(self, replies: list[Line], after: str) -> None:
        self.after_reply = after
        self._start_line_run("responding", replies)

    def _advance_run_line(self) -> bool:
        assert self.line_index is not None
        if self.line_index + 1 == len(self.replies):
            return False
        self.line_index += 1
        self._say(self.replies[self.line_index])
        return True

    def _next_reply(self) -> None:
        if self._advance_run_line():
            return
        if self.after_reply == "opened":
            self._finish_debate()
        else:
            self._choose()

    def _finish_debate(self) -> None:
        self.solved_debates.add(self.debate_index)
        self.active_followup = None
        self.combo_card = None
        for fact in self.pending_facts:
            if fact not in self.proven:
                self.proven.append(fact)
        self.pending_facts = []
        if self.debate_index + 1 == len(self.case.debates):
            self._finish(Status.WON, self._clock())
        else:
            self._enter_debate(self.debate_index + 1)

    def _next(self) -> str:
        if self.step in ("table", "piles", "choosing", "finished"):
            raise ActionError("No line can be advanced in the current state.")
        if self.phase == "table":
            self._next_table()
        elif self.phase == "scene":
            self._next_scene()
        elif self.step in ("trial_opening", "bridge"):
            if not self._advance_run_line():
                if self.step == "trial_opening":
                    self._start_bridge()
                else:
                    self._start_debate_splash()
        elif self.step == "opening":
            self._choose()
        elif self.step == "responding":
            self._next_reply()
        return "next"

    def _line_run(self) -> list[Line]:
        if self.line is None:
            return []
        assert self.line_index is not None
        following = self.line_index + 1
        if self.scene_index is not None:
            return [self.line, *(Line(*pair) for pair in self.scene.lines[following:])]
        if self.step in ("trial_opening", "bridge", "responding"):
            return [self.line, *self.replies[following:]]
        return [self.line]

    def _advance_lines(self, count: int) -> str:
        if type(count) is not int or not 1 <= count <= len(self._line_run()):
            raise ActionError("Send a positive integer count within the current line run.")
        # Use the single-line transition for logging and for the boundary after the last line.
        for _ in range(count):
            self._next()
        return "advanced"

    def _accept_pick(self, link: Link, followup: Followup | None) -> None:
        self.selected_word = self.selected_mode = self.combo_card = None
        self.active_followup = followup
        self.pending_facts = [*link.establishes, *self.debate.establishes]

    def _select_word(self, link: Link, action: Link | AgreeAction, mode: PickMode) -> str:
        judgment = judge_action(self.case, link, self.cards, self.proven, mode)
        expected_win = action.expect == ("agree" if mode == "agree" else "break")
        if (judgment in ("break", "agree", "zero_break")) != expected_win:
            raise ActionError("The case's dialogue and solver disagree on the word's outcome.")
        if not expected_win:
            if action.rebuttal:
                self._respond([Line(*pair) for pair in action.rebuttal], "retry")
        elif judgment == "zero_break":
            followup = link.followup or self.debate.followup
            if followup is None:
                raise ActionError("A zero-evidence move requires a follow-up question.")
            self._accept_pick(link, followup)
            self.pending_right = [Line(*pair) for pair in action.right]
        else:
            self.selected_word, self.selected_mode = link.word, mode
            if action.lead:
                self._respond([Line(*pair) for pair in action.lead], "card")
        return judgment

    def _pick(self, word: str, card: str | None, mode: PickMode = "refute") -> str:
        if self.step != "choosing":
            raise ActionError("A pick is only allowed while choosing a word or card.")
        if self.awaiting_followup:
            raise ActionError("Answer the follow-up question before picking again.")
        link = next((link for link in self.debate.links if link.word == word), None)
        if link is None:
            raise ActionError("Choose a red word from the current debate.")
        action = link.agree if mode == "agree" else link
        if action is None:
            raise ActionError("Choose a word that offers agreement.")

        if self.selected_word is None:
            if card is not None:
                raise ActionError("Choose a word before presenting a card.")
            return self._select_word(link, action, mode)

        if word != self.selected_word or mode != self.selected_mode:
            raise ActionError("Present a card for the word and action already selected.")
        if card is not None:
            card = self.case.resolve_card_id(card)
        if card is None or card not in self.cards:
            raise ActionError("Choose a card from your hand.")
        replies = [Line(self.case.player, _present_card(self.case.card_title(card)), "card")]
        combo = action.combo
        if combo is not None and self.combo_card is None:
            if combo_first_hit(self.case, link, card, self.cards, self.proven, mode=mode):
                self.combo_card = card
                replies.extend(Line(*pair) for pair in (combo.shift_by_card.get(card) or combo.shift))
                self._respond(replies, "combo_card")
                return "combo_shift"
            correct = False
        elif self.combo_card is not None:
            if card == self.combo_card:
                raise ActionError("Choose a different card for the second combo step.")
            correct = combo_second_hit(self.case, link, self.combo_card, card, self.proven, mode=mode)
        else:
            judge_card = card_agrees if mode == "agree" else card_breaks
            correct = judge_card(self.case, link, card, self.proven)

        if correct:
            followup = link.followup or self.debate.followup
            self._accept_pick(link, followup)
            replies.extend(Line(*pair) for pair in action.right)
            self._respond(replies, "followup" if followup else "opened")
            return "agree_correct" if mode == "agree" else "correct"
        if combo is not None and self.combo_card is not None:
            replies.extend(Line(*pair) for pair in (combo.wrong_card or action.wrong_card))
            self._respond(replies, "combo_card")
        else:
            replies.extend(Line(*pair) for pair in action.wrong_card)
            self.selected_word = self.selected_mode = None
            self._respond(replies, "retry")
        return "wrong_card"

    def _followup(self, option: int) -> str:
        if self.step != "choosing" or not self.awaiting_followup or self.active_followup is None:
            raise ActionError("No follow-up question is active.")
        options = self.active_followup.options
        if type(option) is not int or not 0 <= option < len(options):
            raise ActionError("Choose a valid follow-up option.")
        chosen = options[option]
        if chosen.correct:
            self.active_followup = None
            replies = [*(Line(*pair) for pair in chosen.reply), *(self.pending_right or [])]
            self.pending_right = None
            if replies:
                self._respond(replies, "opened")
            else:
                self._finish_debate()
            return "correct"
        if chosen.reply:
            self._respond([Line(*pair) for pair in chosen.reply], "retry_followup")
        return "wrong_followup"

    def act(self, action: dict) -> dict:
        with self._lock:
            now = self._clock()
            self._settle(now)
            if self._status is Status.LOST:
                raise ActionError("time_up")
            if not isinstance(action, dict) or type(action.get("version")) is not int:
                raise ActionError("Send an action object with the integer state version.")
            kind = action.get("type")
            if kind == "next" and action.keys() == {"type", "version"}:
                run = self._next
            elif kind == "advance_lines" and action.keys() == {"type", "version", "count"}:
                run = lambda: self._advance_lines(action["count"])
            elif kind == "begin_story" and action.keys() == {"type", "version"}:
                run = self._begin_story
            elif kind == "begin_trial" and action.keys() == {"type", "version"}:
                run = self._begin_trial
            elif kind == "investigate" and action.keys() == {"type", "version", "pile"} and isinstance(action["pile"], str):
                run = lambda: self._turn_pile(action["pile"])
            elif kind == "pick" and action.keys() in (
                {"type", "version", "word", "card"}, {"type", "version", "word", "card", "mode"},
            ):
                word, card = action["word"], action["card"]
                if not isinstance(word, str) or (card is not None and not isinstance(card, str)):
                    raise ActionError("A pick needs a word and a card name or null.")
                mode = action.get("mode", "refute")
                if mode not in ("refute", "agree"):
                    raise ActionError("A pick mode must be refute or agree.")
                run = lambda: self._pick(word, card, mode)
            elif kind == "followup" and action.keys() == {"type", "version", "option"}:
                run = lambda: self._followup(action["option"])
            else:
                raise ActionError("Send begin_story, investigate, begin_trial, next, advance_lines, pick or followup with its required fields.")
            if action["version"] != self.version:
                raise VersionConflict(f"State version {action['version']} is stale; current version is {self.version}.")
            if kind in ("pick", "followup") and self.step == "choosing" and self._explicit_pause:
                raise ActionError("paused")
            result = run()
            self._sync_clock(now)
            penalty_ms = 0
            if result in ("backed", "lack", "wrong_card", "wrong_followup"):
                self._wrong_in_beat += 1
                penalty_ms = self._penalty_ms(self._wrong_in_beat)
                self._time_left_ms -= penalty_ms
            if not self._settle(now):
                self.version += 1
            self.underway = True
            return {"result": result, "penalty_ms": penalty_ms, "state": self._snapshot(now)}

    def snapshot(self) -> dict:
        with self._lock:
            now = self._clock()
            self._settle(now)
            return self._snapshot(now)

    def _intertitle(self) -> dict[str, str] | None:
        if (self.phase, self.step, self.line_index) != ("scene", "lines", 0):
            return None
        scene = self.scene
        return scene.model_dump(include={"title", "time_label", "place"}, exclude_none=True)

    def _piles(self) -> list[dict]:
        if self.investigation is None:
            return []
        remaining = self.investigation.remaining()
        next_pile = remaining[0] if remaining and self.phase == "investigation" else None
        piles = self.investigation.snapshot()
        for pile in piles:
            location = self.case.scenes[self.pile_scenes[pile["id"]]].pile
            assert location is not None
            pile.update(room=location.room, place=location.place, available=pile["id"] == next_pile,
                        cards=[self.card_ids[name] for name in pile["cards"]])
        return piles

    def _entry(self, key: str) -> dict:
        card = self.case.cards[key]
        title = self.case.card_title(key)
        entry = {"id": self.card_ids[key], "kind": card.kind, "name": title, "description": card.text}
        if title != key and title in self.case.cards:
            entry["card_key"] = key
        if card.form is not None:
            entry["form"] = card.form
        if card.art is not None:
            entry["image"] = f"/items/{card.art}"
        if card.subject is not None:
            entry["subject"] = card.subject
        if card.speaker is not None:
            entry["speaker"] = card.speaker
        if card.map_pin is not None:
            entry["map_pin"] = card.map_pin.model_dump()
        return entry

    def _line_payload(self) -> tuple[list[dict], dict[str, dict]]:
        lines = [asdict(line) for line in self._line_run()]
        cues = {}
        if not lines or self.scene_index is None:
            return lines, cues
        assert self.line_index is not None
        for beat in self.scene.beats:
            if beat.line >= self.line_index:
                line = lines[beat.line - self.line_index]
                line["effect"] = beat.effect
                if beat.label is not None:
                    line["effect_label"] = beat.label
        refs = self.scene.line_refs
        if refs is None or len(refs) != len(self.scene.lines):
            return lines, cues
        available = {*self.cards, *self.scene.reveals}
        for line, references in zip(lines, refs[self.line_index:]):
            for ref in references:
                if ref.startswith("card:"):
                    key = self.case.resolve_card_id(ref.removeprefix("card:"))
                    if key is not None and key in available:
                        card_id = line["card"] = self.card_ids[key]
                        if card_id not in cues:
                            cues[card_id] = self._entry(key)
                        break
                elif ref.startswith("item:"):
                    item = ref.removeprefix("item:")
                    if self.pack.item_image_path(item) is not None:
                        line["card"] = ref
                        cues[ref] = {"id": ref, "kind": "item", "name": self.pack.name("item", item),
                                     "image": f"/items/{item}"}
                        break
        return lines, cues

    def _scene_background(self) -> str | None:
        if self.phase != "scene" or self.scene.at_table:
            return None
        scene = self.scene
        pile_room = scene.pile.room if scene.pile else None
        room = scene.room or pile_room or self._room_ids_by_name.get(scene.place or "")
        return f"/backgrounds/{room}" if room and self.pack.background_image_path(room) else None

    def _music_scene(self) -> str:
        if self.phase != "debate":
            return "default"
        if self.step == "responding":
            if self.after_reply in ("opened", "followup"):
                return "deduction"
            if self.after_reply == "combo_card":
                return "suspense"
            if self.after_reply == "retry_followup":
                return "suspense" if self.pending_right is not None else "deduction"
        if self.step == "choosing" and (self.combo_card is not None or self.awaiting_followup):
            return "suspense"
        count = len(self.case.debates)
        return "climax" if count >= 2 and self.debate_index >= (count + 1) // 2 else "trial"

    def _snapshot(self, now: int) -> dict:
        def card_faces(keys):
            return [{"name": self.case.card_title(key), "text": self.case.cards[key].text} for key in keys]

        choosing = self.step == "choosing"
        followup = self.active_followup if choosing and self.awaiting_followup else None
        combo_prompt = None
        if choosing and self.combo_card is not None:
            link = next(link for link in self.debate.links if link.word == self.selected_word)
            action = link.agree if self.selected_mode == "agree" else link
            if action is not None and action.combo is not None:
                combo_prompt = action.combo.prompt
        status = Status.INVESTIGATING if self.phase == "investigation" else self._status
        finished = status in (Status.WON, Status.LOST)
        line_run, card_cues = self._line_payload()
        return {
            "format": "story",
            "version": self.version,
            "title": self.case.title,
            "player": {"id": self.player_id, "role": self.case.table.participants[self.player_id]},
            "suspects": list(self.case.table.participants),
            "underway": self.underway and not finished,
            "status": status,
            "paused": status is Status.RUNNING and self._running_since_ms is None,
            "remaining_ms": self._remaining_ms(now),
            "budget_ms": self.budget_ms,
            "wrong_in_beat": self._wrong_in_beat,
            "next_penalty_ms": self._penalty_ms(self._wrong_in_beat + 1),
            "roles": [
                {"person": person, "role": role, "relation": "", "culprit": role != "citizen",
                 "night": [], "knows": [], "memo": []}
                for person, role in self.case.table.participants.items()
            ] if finished else [],
            "reveal": [asdict(Line(*pair)) for pair in self.case.reveal] if finished else [],
            "outro": [asdict(Line(*pair)) for pair in self.case.outro] if status is Status.WON else [],
            "until": None,
            "phase": self.phase,
            "music_scene": self._music_scene(),
            "step": self.step,
            "debate_index": self.debate_index,
            "debate_count": len(self.case.debates),
            "scene_index": self.scene_index,
            "scene_title": self.scene.title if self.scene_index is not None else None,
            "background": self._scene_background(),
            "intertitle": self._intertitle(),
            "line_index": self.line_index,
            "line": line_run[0] if line_run else None,
            "line_run": line_run,
            "card_cues": card_cues,
            "debate_speaker": self.debate.speaker if choosing else None,
            "choices": [
                {"speaker": link.speaker or self.debate.speaker, "word": link.word, "text": link.line,
                 "counter": link.counter.text, "agree": link.agree.text if link.agree else None,
                 "reactions": [{"speaker": s, "text": t} for s, t in link.reactions]}
                for link in self.debate.links
            ] if choosing else [],
            "loop_lines": [
                {"speaker": s, "text": t, "inner": True} for s, t in self.debate.loop_lines
            ] if choosing else [],
            "selected_word": self.selected_word,
            "selected_mode": self.selected_mode,
            "combo_card": self.case.card_title(self.combo_card) if self.combo_card is not None else None,
            "combo_prompt": combo_prompt,
            "followup": (
                {
                    "prompt": followup.prompt,
                    "options": [
                        {"index": i, "label": option.label, "person": option.person}
                        for i, option in enumerate(followup.options)
                    ],
                }
                if followup is not None else None
            ),
            "cards": card_faces(self.cards),
            "revealed": card_faces(self.revealed),
            "evidence": [self._entry(name) for name in self.cards],
            "new_evidence": [self._entry(name) for name in self.revealed],
            "chronicle": chronicle_entries(self.case, phase=self.phase, seen_scenes=self.seen_scenes,
                                           cards=self.cards, solved_debates=self.solved_debates),
            "findings": [{"title": debate.agenda, "answer": debate.opens}
                         for index, debate in enumerate(self.case.debates)
                         if index in self.solved_debates and debate.opens],
            "piles": self._piles(),
            "active_pile": self.active_pile,
            "investigation_room": self.investigation_room,
            "log": [asdict(line) for line in self.log],
            "finished": finished,
            "can_next": self.step not in ("table", "piles", "choosing", "finished"),
        }
