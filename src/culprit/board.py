"""The board: one fixed map per content pack, the single source of every spatial relation.

Rooms are rectangles on an integer grid; openings (doors, windows, vents, stairs) join two
rooms. Everything spatial is *derived* from this geometry — who can walk where, which
rooms hear each other through a wall, which see each other through a window — so the
drawn board and the deduction rules can never disagree.
"""

from __future__ import annotations

from collections import deque
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from .report import Report

Point = tuple[int, int]
Segment = tuple[Point, Point]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RoomKind(StrEnum):
    ROOM = "room"
    CORRIDOR = "corridor"
    OUTDOOR = "outdoor"
    UNDERGROUND = "underground"


class OpeningKind(StrEnum):
    DOOR = "door"  # people pass
    STAIRS = "stairs"  # people pass; joins rooms that need not touch (e.g. a cellar)
    WINDOW = "window"  # sight passes, people do not
    VENT = "vent"  # only small things pass (abilities may use it)


PASSABLE = {OpeningKind.DOOR, OpeningKind.STAIRS}
WALL_OPENINGS = {OpeningKind.DOOR, OpeningKind.WINDOW, OpeningKind.VENT}


class Room(_Strict):
    id: str
    name: str
    kind: RoomKind
    x: int
    y: int
    w: int
    h: int
    trace: str = ""  # what entering this room leaves on a person (e.g. wet soil); "" for none


class Opening(_Strict):
    id: str
    kind: OpeningKind
    rooms: list[str]
    key: str  # item id that unlocks it, or "" when not lockable
    pos: float  # where along the shared wall it sits, 0..1


class Board(_Strict):
    name: str
    width: int
    height: int
    start: str  # room every other room must be reachable from (ignoring locks)
    rooms: list[Room]
    openings: list[Opening]
    # What the solver needs to know of the game's things beyond their ids, filled in from the pack's items (``Pack``),
    # never written in the pack file: the solver's world is a case and its board. The things that can be the weapon
    # (the arms rule lets nothing else be), the carriers (only they take anyone in) and the sets of alike things, by
    # how many pieces each is.
    weapons: list[str] = []
    carriers: list[str] = []
    sets: dict[str, int] = {}

    def room(self, room_id: str) -> Room:
        return next(r for r in self.rooms if r.id == room_id)


def shared_wall(a: Room, b: Room) -> Segment | None:
    """The wall segment two rooms share, or None if they only touch at a corner or not at all."""
    if a.x + a.w == b.x or b.x + b.w == a.x:
        x = b.x if a.x + a.w == b.x else a.x
        lo, hi = max(a.y, b.y), min(a.y + a.h, b.y + b.h)
        return ((x, lo), (x, hi)) if hi > lo else None
    if a.y + a.h == b.y or b.y + b.h == a.y:
        y = b.y if a.y + a.h == b.y else a.y
        lo, hi = max(a.x, b.x), min(a.x + a.w, b.x + b.w)
        return ((lo, y), (hi, y)) if hi > lo else None
    return None


def opening_segment(board: Board, opening: Opening) -> Segment | None:
    """Where the opening is drawn on the shared wall; None for stairs, which need no wall."""
    if opening.kind is OpeningKind.STAIRS:
        return None
    wall = shared_wall(board.room(opening.rooms[0]), board.room(opening.rooms[1]))
    if wall is None:
        return None
    (x1, y1), (x2, y2) = wall
    span = (x2 - x1) or (y2 - y1)
    width = min(span, 2 if opening.kind is OpeningKind.WINDOW else 1)
    start = round(min(max(opening.pos, 0.0), 1.0) * (span - width))
    if x1 == x2:
        return (x1, y1 + start), (x1, y1 + start + width)
    return (x1 + start, y1), (x1 + start + width, y1)


def connections(board: Board) -> list[tuple[tuple[str, str], OpeningKind]]:
    """Room pairs a door or stairs joins, with the opening kind."""
    return [((o.rooms[0], o.rooms[1]), o.kind) for o in board.openings if o.kind in PASSABLE]


def wall_neighbors(board: Board) -> set[frozenset[str]]:
    """Room pairs that share a wall: sound carries between them."""
    pairs = set()
    for i, a in enumerate(board.rooms):
        for b in board.rooms[i + 1:]:
            if shared_wall(a, b):
                pairs.add(frozenset({a.id, b.id}))
    return pairs


def sightlines(board: Board) -> set[frozenset[str]]:
    """Room pairs that can see each other through a window."""
    return {frozenset(o.rooms) for o in board.openings if o.kind is OpeningKind.WINDOW}


def verify_board(pack) -> Report:
    board: Board = pack.board
    report = Report()
    ids = [r.id for r in board.rooms] + [o.id for o in board.openings]
    for dup in {i for i in ids if ids.count(i) > 1}:
        report.add("board_refs", f"board id '{dup}' is used more than once", dup)
    rooms = {r.id: r for r in board.rooms}
    if board.start not in rooms:
        report.add("board_refs", f"start room '{board.start}' does not exist", board.start)

    for r in board.rooms:
        if r.w < 1 or r.h < 1 or r.x < 0 or r.y < 0 or r.x + r.w > board.width or r.y + r.h > board.height:
            report.add("board_bounds", f"room {r.id} does not fit the {board.width}x{board.height} grid", r.id)
    for i, a in enumerate(board.rooms):
        for b in board.rooms[i + 1:]:
            if a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h:
                report.add("board_overlap", f"rooms {a.id} and {b.id} overlap", a.id, b.id)

    items = pack.ids("item")
    for o in board.openings:
        if len(o.rooms) != 2 or o.rooms[0] == o.rooms[1] or any(r not in rooms for r in o.rooms):
            report.add("board_refs", f"opening {o.id} must join two different existing rooms", o.id)
            continue
        if o.key and o.key not in items:
            report.add("board_refs", f"opening {o.id} is locked by unknown item '{o.key}'", o.id)
        if o.kind in WALL_OPENINGS and shared_wall(rooms[o.rooms[0]], rooms[o.rooms[1]]) is None:
            report.add("board_wall", f"{o.kind} {o.id} joins {o.rooms[0]} and {o.rooms[1]}, which share no wall", o.id)

    if board.start in rooms:
        graph: dict[str, set[str]] = {r: set() for r in rooms}
        for (a, b), _ in connections(board):
            if a in graph and b in graph:
                graph[a].add(b)
                graph[b].add(a)
        seen, queue = {board.start}, deque([board.start])
        while queue:
            for nxt in graph[queue.popleft()] - seen:
                seen.add(nxt)
                queue.append(nxt)
        for room_id in sorted(set(rooms) - seen):
            report.add("board_reach", f"room {room_id} cannot be reached from {board.start}", room_id)
    return report


def board_view(board: Board) -> dict:
    """Geometry for drawing; segments are computed here so the view never re-derives layout."""
    return {
        "name": board.name,
        "width": board.width,
        "height": board.height,
        "rooms": [r.model_dump() for r in board.rooms],
        "openings": [
            {"id": o.id, "kind": o.kind, "rooms": o.rooms, "locked": bool(o.key),
             "segment": opening_segment(board, o)}
            for o in board.openings
        ],
    }
