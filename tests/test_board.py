import copy

import pytest

from culprit.board import connections, opening_segment, shared_wall, sightlines, verify_board, wall_neighbors
from culprit.pack import Pack


def checks(report) -> set[str]:
    return {issue.check for issue in report.issues}


@pytest.fixture
def board_dict(pack) -> dict:
    return copy.deepcopy(pack.model_dump()["board"])


def with_board(pack, board: dict) -> Pack:
    data = pack.model_dump(exclude={"directory"})
    data["board"] = board
    return Pack.model_validate(data)


def find(items, item_id):
    return next(i for i in items if i["id"] == item_id)


def test_sample_board_passes(pack):
    report = verify_board(pack)
    assert report.ok, report.issues


def test_places_come_from_the_board(pack):
    assert pack.ids("place") == {"hall", "study", "kitchen", "garden", "attic", "storeroom"}
    assert pack.name("place", "study") == "서재"


def test_overlapping_rooms_are_reported(pack, board_dict):
    find(board_dict["rooms"], "kitchen")["x"] = 6
    assert "board_overlap" in checks(verify_board(with_board(pack, board_dict)))


def test_room_outside_the_grid_is_reported(pack, board_dict):
    find(board_dict["rooms"], "hall")["w"] = 40
    assert "board_bounds" in checks(verify_board(with_board(pack, board_dict)))


def test_door_needs_a_shared_wall(pack, board_dict):
    board_dict["openings"].append({"id": "o9", "kind": "door", "rooms": ["study", "garden"], "key": "", "pos": 0.5})
    board_dict["rooms"].append({"id": "tower", "name": "탑", "kind": "room", "x": 13, "y": 5, "w": 2, "h": 2})
    board_dict["openings"].append({"id": "o10", "kind": "door", "rooms": ["tower", "study"], "key": "", "pos": 0.5})
    assert "board_wall" in checks(verify_board(with_board(pack, board_dict)))


def test_unreachable_room_is_reported(pack, board_dict):
    board_dict["rooms"].append({"id": "tower", "name": "탑", "kind": "room", "x": 13, "y": 5, "w": 2, "h": 2})
    assert "board_reach" in checks(verify_board(with_board(pack, board_dict)))


def test_lock_key_must_be_an_item(pack, board_dict):
    find(board_dict["openings"], "o1")["key"] = "golden_key"
    assert "board_refs" in checks(verify_board(with_board(pack, board_dict)))


def test_shared_wall_and_door_segment(pack):
    rooms = {r.id: r for r in pack.board.rooms}
    assert shared_wall(rooms["hall"], rooms["study"]) == ((4, 4), (8, 4))
    door = next(o for o in pack.board.openings if o.id == "o1")
    (x1, y1), (x2, y2) = opening_segment(pack.board, door)
    assert y1 == y2 == 4 and 4 <= x1 < x2 <= 8


def test_derived_relations(pack):
    moves = {frozenset(pair) for pair, _ in connections(pack.board)}
    assert frozenset({"hall", "study"}) in moves
    assert frozenset({"study", "kitchen"}) not in moves  # a vent is not a path for people
    assert frozenset({"study", "kitchen"}) in wall_neighbors(pack.board)
    assert frozenset({"study", "garden"}) in sightlines(pack.board)
