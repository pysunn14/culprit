import shutil
from base64 import b64decode
from io import BytesIO
from unittest.mock import Mock

import pytest

from culprit.pack import load_pack
from culprit.server import make_handler
from culprit.story import Game, StoryCase, load_story
from culprit.story.app import StoryApp

from conftest import SAMPLE_PACK_DIR
from test_story import ManualClock, act, advance_to


PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lS8AAAAASUVORK5CYII=")


@pytest.fixture
def illustrated_pack(tmp_path):
    directory = shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    backgrounds = directory / "backgrounds"
    backgrounds.mkdir()
    for room in ("hall", "study", "storeroom"):
        (backgrounds / f"{room}.png").write_bytes(PNG)
    (directory / "secret.png").write_bytes(PNG)
    (backgrounds / "garden.png").symlink_to(directory / "secret.png")
    return load_pack(directory)


def test_room_backgrounds_resolve_inside_the_backgrounds_directory(illustrated_pack):
    pack = illustrated_pack
    assert pack.background_image_path("hall") == pack.directory / "backgrounds" / "hall.png"
    assert pack.background_image_path("kitchen") is None
    assert pack.background_image_path("../secret") is None
    assert pack.background_image_path("garden") is None


@pytest.mark.parametrize(("path", "status"), [
    ("/backgrounds/hall", b"200"),
    ("/backgrounds/kitchen", b"404"),
    ("/backgrounds/../secret", b"404"),
    ("/backgrounds/%2e%2e%2fsecret", b"404"),
    ("/backgrounds/garden", b"404"),
])
def test_background_http_response(illustrated_pack, path, status):
    game = Game(load_story(SAMPLE_PACK_DIR / "story.json"), illustrated_pack)
    request = Mock()
    request.makefile.return_value = BytesIO(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    output = BytesIO()
    request.sendall.side_effect = output.write
    make_handler(StoryApp(game, illustrated_pack))(request, ("127.0.0.1", 0), None)

    headers, _, body = output.getvalue().partition(b"\r\n\r\n")
    assert headers.splitlines()[0].split()[1] == status
    if status == b"200":
        assert b"Content-Type: image/png" in headers.splitlines()
        assert body == PNG


def test_scene_room_must_be_on_the_pack_board(pack):
    data = load_story(SAMPLE_PACK_DIR / "story.json").model_dump()
    data["scenes"][1]["room"] = "study"
    case = StoryCase.model_validate(data)
    assert case.scenes[1].room == "study"
    case.validate_pack(pack)

    data["scenes"][1]["room"] = "unknown"
    with pytest.raises(ValueError, match="scene 1 room 'unknown' is not on the board"):
        StoryCase.model_validate(data).validate_pack(pack)


@pytest.mark.parametrize("with_art", [True, False])
def test_background_follows_story_and_investigation_scenes(illustrated_pack, pack, with_art):
    data = load_story(SAMPLE_PACK_DIR / "story.json").model_dump()
    table, role_play, first_pile, second_pile, *_ = data["scenes"]
    table["room"] = "hall"
    data["scenes"].insert(1, {**role_play, "room": "study"})
    first_pile["place"] = "홀"
    second_pile["room"] = "study"
    clock = ManualClock()
    game = Game(StoryCase.model_validate(data), illustrated_pack if with_art else pack, clock=clock)

    def expected(room):
        return f"/backgrounds/{room}" if with_art else None

    assert game.snapshot()["background"] is None
    assert advance_to(game, "scenario")["background"] is None
    first = advance_to(game, "lines")
    assert first["background"] == expected("study")
    named = act(game, "advance_lines", count=len(first["line_run"]))["state"]
    assert named["background"] == expected("hall")

    for room in ("storeroom", "study"):
        board = advance_to(game, "piles")
        assert board["background"] is None
        ready = next(pile for pile in board["piles"] if pile["available"])
        scene = act(game, "investigate", pile=ready["id"])["state"]
        assert scene["background"] == expected(room)
        reveal = advance_to(game, "revealed")
        assert reveal["background"] == expected(room)

    assert advance_to(game, "piles")["background"] is None
    assert advance_to(game, "choosing")["background"] is None
    clock.advance(game.budget_ms)
    finished = game.snapshot()
    assert finished["phase"] == "finished" and finished["background"] is None
