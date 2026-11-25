from threading import Lock
from urllib.parse import quote

from ..board import board_view
from ..pack import LoadedPack
from ..pack_view import PackView
from ..types import Status
from .case import StoryCase
from .game import Game
from .library import ActiveEntry, StoryLibrary


class StoryApp(PackView):
    def __init__(self, game: Game, pack: LoadedPack, library: StoryLibrary | None = None, *,
                 active_entry: ActiveEntry | None = None):
        super().__init__(pack)
        self.lock = Lock()
        self.library = library
        self.active_entry = (
            active_entry or ActiveEntry(kind="standalone", id="standalone", label=game.case.title)
        ) if library else None
        self._pending_clear: tuple[str, int] | None = None
        self.board = board_view(pack.board)
        self.speakers = {
            p.short_name: {"id": p.id, "name": p.short_name, **self._portrait(p.id)} for p in pack.people
        }
        self._set_game(game)

    def _set_game(self, game: Game) -> None:
        table = game.case.table
        first = game.piles_before[0][0].id
        location = game.case.scenes[game.pile_scenes[first]].pile
        assert location is not None
        room = location.room or table.start_room
        cast = {person: self._person_view(person, "suspect") for person in table.participants}
        emblem = game.case.scenario_art
        self.scenario_art = f"/scenarios/{quote(emblem, safe='')}" if emblem is not None else None
        self.scene = {"place_id": room, "place": self.pack.name("place", room)}
        self.cast = cast
        self.game = game

    def _state(self, snapshot: dict) -> dict:
        piles = [{**pile, "name": pile["place"] or self.pack.name("place", pile["room"])}
                 for pile in snapshot["piles"]]
        library = {"has_library": True, "active_entry": self.active_entry.model_dump()} if self.active_entry else {}
        return {**snapshot, **self.presentation(), "cast": self.cast, "speakers": self.speakers, "piles": piles,
                "board": self.board, "scene": self.scene, "scenario_art": self.scenario_art,
                "table_setting": self.game.table_setting, "timeline": [], **library,
                "whereabouts": {"slots": [], "items": [], "marks": [], "people": list(self.cast)}}

    def state(self) -> dict:
        with self.lock:
            self._save_clear()
            return self._state(self.game.snapshot())

    def act(self, action: dict) -> dict:
        with self.lock:
            self._save_clear()
            result = self.game.act(action)
            snapshot = result["state"]
            if self.active_entry and self.active_entry.kind == "chapter" and snapshot["status"] == Status.WON:
                self._pending_clear = (self.active_entry.id, snapshot["budget_ms"] - snapshot["remaining_ms"])
                self._save_clear()
            return {**result, "state": self._state(snapshot)}

    def _save_clear(self) -> None:
        if self._pending_clear is not None:
            assert self.library is not None
            self.library.progress.record_clear(*self._pending_clear)
            self._pending_clear = None

    def reset(self) -> dict:
        with self.lock:
            self._save_clear()
            return self._state(self.game.reset())

    def pause(self) -> dict:
        with self.lock:
            self._save_clear()
            return self._state(self.game.pause())

    def resume(self) -> dict:
        with self.lock:
            self._save_clear()
            return self._state(self.game.resume())

    def _new_game(self, case: StoryCase) -> Game:
        # A request still carrying the old case's version cannot act on the new opening.
        return Game(case, self.pack, initial_version=self.game.version + 1)

    def library_state(self) -> dict:
        assert self.library is not None
        with self.lock:
            self._save_clear()
            return self.library.snapshot(self.active_entry)

    def select_entry(self, kind: str, ident: str) -> dict:
        assert self.library is not None
        with self.lock:
            self._save_clear()
            case, active = self.library.select(kind, ident)
            self._set_game(self._new_game(case))
            self.active_entry = active
            return {"state": self._state(self.game.snapshot()), "library": self.library.snapshot(active)}

    def import_custom(self, payload: dict) -> dict:
        assert self.library is not None
        with self.lock:
            self._save_clear()
            entry = self.library.custom.import_case(payload)
            return {"entry": entry, "library": self.library.snapshot(self.active_entry)}

    def delete_custom(self, ident: str) -> dict:
        assert self.library is not None
        with self.lock:
            self._save_clear()
            active = self.active_entry
            if active and active.kind == "custom" and active.id == ident:
                case, first = self.library.select("chapter", self.library.catalog.chapters[0].id)
                game = self._new_game(case)
                self.library.custom.delete_case(ident)
                self._set_game(game)
                self.active_entry = first
            else:
                self.library.custom.delete_case(ident)
            return {"library": self.library.snapshot(self.active_entry)}

    def heartbeat(self) -> str:
        with self.lock:
            state = self.game.snapshot()
        return (f"heartbeat version={state['version']} phase={state['phase']} step={state['step']} "
                f"debate={state['debate_index']} scene={state['scene_index']} line={state['line_index']} "
                f"status={state['status']} paused={state['paused']} remaining_ms={state['remaining_ms']}")
