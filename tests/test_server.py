import json
import re
import mimetypes
import shutil
import struct

import pytest
from pydantic import ValidationError

from culprit.pack import Pack, load_pack
from culprit.server import WEB_DIR
from culprit.story import Game, load_story
from culprit.story.app import StoryApp

from conftest import SAMPLE_PACK_DIR, png_header, request_http


def story_app(pack):
    case = load_story(SAMPLE_PACK_DIR / "story.json")
    return StoryApp(Game(case, pack), pack)


def pack_with_item_art(tmp_path):
    """The sample pack with a picture for every item."""
    shutil.copytree(SAMPLE_PACK_DIR, tmp_path, dirs_exist_ok=True)
    (tmp_path / "items").mkdir(exist_ok=True)
    for item in json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))["items"]:
        (tmp_path / "items" / f"{item['id']}.png").write_bytes(b"\x89PNG\r\n")
    return load_pack(tmp_path)


def test_item_art_resolves_inside_the_pack(tmp_path):
    pack = pack_with_item_art(tmp_path)
    assert pack.item_image_path("ledger") == (tmp_path / "items" / "ledger.png").resolve()
    assert load_pack(SAMPLE_PACK_DIR).item_image_path("ledger") is None


def pack_with_trial_music(tmp_path):
    data = json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))
    data["music"] = {"trial": "trial.mp3"}
    (tmp_path / "pack.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(SAMPLE_PACK_DIR / "characters", tmp_path / "characters")
    shutil.copy(SAMPLE_PACK_DIR / "table_setting.json", tmp_path)
    (tmp_path / "trial.mp3").write_bytes(bytes(range(256)) * 4)
    return load_pack(tmp_path)


def test_trial_music_resolves_inside_the_pack(tmp_path):
    pack = pack_with_trial_music(tmp_path)
    assert pack.music_path("trial") == (tmp_path / "trial.mp3").resolve()
    assert load_pack(SAMPLE_PACK_DIR).music_path("trial") is None


def test_pack_music_only_names_known_scenes(tmp_path):
    data = load_pack(SAMPLE_PACK_DIR).model_dump(exclude={"directory"})
    data["music"] = {"lobby": "x.mp3"}
    with pytest.raises(ValidationError):
        Pack.model_validate(data)


def test_state_points_the_view_at_the_music(tmp_path):
    assert story_app(pack_with_trial_music(tmp_path)).state()["music"] == {"trial": "/music/trial"}
    assert story_app(load_pack(SAMPLE_PACK_DIR)).state()["music"] == {}


def test_default_music_plays_outside_the_trial(tmp_path):
    data = json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))
    data["music"] = {"default": "home.mp3", "trial": "trial.mp3"}
    (tmp_path / "pack.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(SAMPLE_PACK_DIR / "characters", tmp_path / "characters")
    shutil.copy(SAMPLE_PACK_DIR / "table_setting.json", tmp_path)
    for name in ("home.mp3", "trial.mp3"):
        (tmp_path / name).write_bytes(b"ID3")
    app = story_app(load_pack(tmp_path))
    assert app.state()["music"] == {"default": "/music/default", "trial": "/music/trial"}


def test_interrogation_music_is_its_own_scene(tmp_path):
    data = json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))
    data["music"] = {"trial": "trial.mp3", "interrogation": "press.mp3"}
    (tmp_path / "pack.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(SAMPLE_PACK_DIR / "characters", tmp_path / "characters")
    shutil.copy(SAMPLE_PACK_DIR / "table_setting.json", tmp_path)
    for name in ("trial.mp3", "press.mp3"):
        (tmp_path / name).write_bytes(b"ID3")
    app = story_app(load_pack(tmp_path))
    assert app.state()["music"] == {"trial": "/music/trial", "interrogation": "/music/interrogation"}


def _get(app, path, headers=None, *, method="GET"):
    return request_http(app, path, method=method, headers=headers)


@pytest.mark.parametrize("path,method", [("/", "GET"), ("/index.html", "GET"), ("/api/state", "GET"),
                                         ("/api/reset", "POST")])
def test_page_and_game_state_are_never_stored(path, method):
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    status, headers, _ = _get(app, path, {"If-None-Match": "*"}, method=method)
    assert status == 200
    assert headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("path", ["/hud.js", "/fonts/Galmuri14.woff2"])
def test_web_assets_can_be_revalidated(path):
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    status, headers, _ = _get(app, path)
    assert (status, headers["Cache-Control"]) == (200, "private, no-cache")
    status, renewed, body = _get(app, path, {"If-None-Match": headers["ETag"]})
    assert (status, renewed["ETag"], renewed["Cache-Control"], body) == (304, headers["ETag"], "private, no-cache", b"")


def test_music_is_served_whole_and_by_range(tmp_path):
    # Safari on iOS plays <audio> only from a server that answers byte-range requests.
    app = story_app(pack_with_trial_music(tmp_path))
    whole = (tmp_path / "trial.mp3").read_bytes()
    status, headers, body = _get(app, "/music/trial")
    assert (status, headers["Content-Type"], headers["Accept-Ranges"], body) == (200, mimetypes.guess_type("trial.mp3")[0], "bytes", whole)
    assert headers.get("Cache-Control") == "private, no-cache"
    tag = headers["ETag"]
    status, headers, body = _get(app, "/music/trial", {"Range": "bytes=0-1", "If-Range": tag})
    assert (status, headers["Content-Range"], body) == (206, f"bytes 0-1/{len(whole)}", whole[:2])
    assert (headers["Cache-Control"], headers["ETag"]) == ("private, no-cache", tag)
    status, headers, body = _get(app, "/music/trial", {"Range": "bytes=0-1", "If-Range": '"old"'})
    assert (status, body) == (200, whole)
    status, headers, body = _get(app, "/music/trial", {"Range": "bytes=0-1", "If-None-Match": tag})
    assert (status, headers["ETag"], body) == (304, tag, b"")
    status, headers, body = _get(app, "/music/trial", {"Range": "bytes=1000-"})
    assert (status, headers["Content-Range"], body) == (206, f"bytes 1000-{len(whole) - 1}/{len(whole)}", whole[1000:])
    assert _get(app, "/music/lobby")[0] == 404


def pack_with_title_screen(tmp_path):
    data = json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))
    data["title_screen"] = {"art": "scene.png", "clouds": [{"image": "cloud.png", "x": 40, "y": 6, "seconds": 300}],
                            "lights": [{"panes": [{"x": 100, "y": 90, "width": 2, "height": 3}], "dim": "#6b4a2a"}]}
    (tmp_path / "pack.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(SAMPLE_PACK_DIR / "characters", tmp_path / "characters")
    shutil.copy(SAMPLE_PACK_DIR / "table_setting.json", tmp_path)
    (tmp_path / "scene.png").write_bytes(png_header(320, 180) + b"scene")
    (tmp_path / "cloud.png").write_bytes(png_header(30, 6) + b"cloud")
    return load_pack(tmp_path)


def test_state_points_the_title_at_its_picture(tmp_path):
    state = story_app(pack_with_title_screen(tmp_path)).state()
    assert not state.get("has_library")
    assert state["title_screen"] == {
        "art": "/title/art", "clouds": [{"image": "/title/clouds/0", "x": 40, "y": 6, "seconds": 300}],
        "lights": [{"panes": [{"x": 100, "y": 90, "width": 2, "height": 3}], "dim": "#6b4a2a"}],
        "logo": None, "hero": None, "flicker": True}
    assert story_app(load_pack(SAMPLE_PACK_DIR)).state()["title_screen"] is None


def test_title_pictures_are_served_from_the_pack(tmp_path):
    app = story_app(pack_with_title_screen(tmp_path))
    status, headers, body = _get(app, "/title/art")
    assert (status, headers["Content-Type"], body) == (200, "image/png", (tmp_path / "scene.png").read_bytes())
    status, headers, body = _get(app, "/title/clouds/0")
    assert (status, headers["Content-Type"], body) == (200, "image/png", (tmp_path / "cloud.png").read_bytes())
    assert _get(app, "/title/clouds/1")[0] == 404
    assert _get(app, "/title/clouds/x")[0] == 404
    bare = story_app(load_pack(SAMPLE_PACK_DIR))
    assert _get(bare, "/title/art")[0] == 404


def pack_with_game_box(tmp_path):
    data = json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))
    data["game_box"] = {"lid": "lid.png", "base": "base.png",
                        "title": {"top_left": [30, 10], "top_right": [120, 30], "bottom_left": [20, 40]}}
    (tmp_path / "pack.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(SAMPLE_PACK_DIR / "characters", tmp_path / "characters")
    shutil.copy(SAMPLE_PACK_DIR / "table_setting.json", tmp_path)
    (tmp_path / "lid.png").write_bytes(png_header(150, 120) + b"lid")
    (tmp_path / "base.png").write_bytes(png_header(150, 120) + b"base")
    return load_pack(tmp_path)


def test_state_points_the_opening_at_the_game_box(tmp_path):
    assert story_app(pack_with_game_box(tmp_path)).state()["game_box"] == {
        "lid": "/box/lid", "base": "/box/base",
        "title": {"top_left": [30, 10], "top_right": [120, 30], "bottom_left": [20, 40]}}
    assert story_app(load_pack(SAMPLE_PACK_DIR)).state()["game_box"] is None


def test_box_pictures_are_served_from_the_pack(tmp_path):
    app = story_app(pack_with_game_box(tmp_path))
    for part in ("lid", "base"):
        status, headers, body = _get(app, f"/box/{part}")
        assert (status, headers["Content-Type"], body) == (200, "image/png", (tmp_path / f"{part}.png").read_bytes())
    assert _get(app, "/box/cover")[0] == 404
    assert _get(story_app(load_pack(SAMPLE_PACK_DIR)), "/box/lid")[0] == 404


def pack_with_card_back(tmp_path):
    data = json.loads((SAMPLE_PACK_DIR / "pack.json").read_text(encoding="utf-8"))
    data["card_back"] = "table/card_back.png"
    (tmp_path / "pack.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(SAMPLE_PACK_DIR / "characters", tmp_path / "characters")
    shutil.copy(SAMPLE_PACK_DIR / "table_setting.json", tmp_path)
    (tmp_path / "table").mkdir()
    (tmp_path / "table" / "card_back.png").write_bytes(png_header(150, 120) + b"back")
    return load_pack(tmp_path)


def test_state_points_the_cards_at_the_pack_s_back(tmp_path):
    app = story_app(pack_with_card_back(tmp_path))
    assert app.state()["card_back"] == "/card-back"
    status, headers, body = _get(app, "/card-back")
    assert (status, headers["Content-Type"], body) == (200, "image/png", (tmp_path / "table" / "card_back.png").read_bytes())
    assert story_app(load_pack(SAMPLE_PACK_DIR)).state()["card_back"] is None


def test_state_points_the_cards_at_the_pack_s_front_frame(tmp_path):
    pack = shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    manifest = pack / "pack.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["card_front"] = {"image": "front.png", "slice": 4}
    manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    image = png_header(23, 32)
    (pack / "front.png").write_bytes(image)
    app = story_app(load_pack(pack))
    assert app.state()["card_front"] == {"image": "/card-front", "slice": 4}
    status, headers, body = _get(app, "/card-front")
    assert (status, headers["Content-Type"], body) == (200, "image/png", image)
    neutral = story_app(load_pack(SAMPLE_PACK_DIR))
    assert neutral.state()["card_front"] is None
    assert _get(neutral, "/card-front")[0] == 404


def test_the_state_shows_no_rule():
    # The player never reads a rule: what a rule says comes as common sense or from someone at the table.
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    state = app.state()
    assert "rulebook" not in state
    assert [step["kind"] for step in state["table_setting"]["steps"]] == ["welcome", "board", "scenario", "roles", "win", "start"]


def test_scene_names_the_room_the_case_is_presented_in():
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    assert app.state()["scene"] == {"place_id": "storeroom", "place": "창고"}


def pack_with_profile(tmp_path):
    shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    path = tmp_path / "pack" / "characters" / "p2.json"
    character = json.loads(path.read_text(encoding="utf-8"))
    character.update(art="p2-art.png", profile={"facts": [{"label": "생일", "value": "3월 5일"}], "bio": "차를 좋아한다."})
    path.write_text(json.dumps(character, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "pack" / "p2-art.png").write_bytes(b"\x89PNG\r\n")
    return load_pack(tmp_path / "pack")


def test_cast_carries_each_persons_art_and_profile(tmp_path):
    app = story_app(pack_with_profile(tmp_path))
    cast = app.state()["cast"]
    assert (cast["p2"]["art"], cast["p2"]["profile"]) == (
        "/art/p2", {"facts": [{"label": "생일", "value": "3월 5일"}], "bio": "차를 좋아한다."})
    assert (cast["p3"]["art"], cast["p3"]["profile"]) == (None, {"facts": [], "bio": ""})


@pytest.fixture
def portrait_app(tmp_path):
    shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    path = tmp_path / "pack" / "characters" / "p2.json"
    character = json.loads(path.read_text(encoding="utf-8"))
    character.update(portrait="p2.png", portrait_style="pixel")
    path.write_text(json.dumps(character, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "pack" / "p2.png").write_bytes(png_header(64, 64) + b"original")
    return story_app(load_pack(tmp_path / "pack"))


def test_cast_and_speakers_say_how_each_portrait_is_drawn(portrait_app):
    state = portrait_app.state()
    speakers = {row["id"]: row for row in state["speakers"].values()}
    for drawn in (state["cast"], speakers):
        assert (drawn["p2"]["portrait"], drawn["p2"]["portrait_style"]) == ("/portraits/p2", "pixel")
        assert (drawn["p3"]["portrait"], drawn["p3"]["portrait_style"]) == (None, "illustration")


def test_portrait_revalidation_detects_file_changes(portrait_app):
    url = portrait_app.state()["cast"]["p2"]["portrait"]
    status, headers, original = _get(portrait_app, url)
    assert (status, headers["Content-Type"], headers["Cache-Control"]) == (200, "image/png", "private, no-cache")
    tag = headers["ETag"]
    status, headers, body = _get(portrait_app, url, {"If-None-Match": f'"other", W/{tag}'})
    assert (status, headers["ETag"], headers["Cache-Control"], body) == (304, tag, "private, no-cache", b"")
    replacement = original.replace(b"original", b"modified")
    portrait_app.pack.portrait_path("p2").write_bytes(replacement)
    status, headers, body = _get(portrait_app, url, {"If-None-Match": tag})
    assert (status, body) == (200, replacement)
    assert headers["ETag"] != tag


def test_art_is_served_from_the_pack(tmp_path):
    app = story_app(pack_with_profile(tmp_path))
    status, headers, body = _get(app, "/art/p2")
    assert (status, headers["Content-Type"], body) == (200, "image/png", b"\x89PNG\r\n")
    assert _get(app, "/art/p3")[0] == 404


def test_state_names_the_game_after_the_board():
    # The lid, the card feet and the browser tab all show this one title.
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    assert app.state()["game_title"] == "샘플 저택의 밤"


def test_manifest_installs_the_game_under_its_title():
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    status, headers, body = _get(app, "/manifest.webmanifest")
    assert (status, headers["Content-Type"]) == (200, "application/manifest+json; charset=utf-8")
    manifest = json.loads(body)
    assert (manifest["name"], manifest["short_name"]) == ("샘플 저택의 밤", "샘플 저택의 밤")
    assert (manifest["start_url"], manifest["display"]) == ("/", "standalone")
    assert manifest["background_color"] == manifest["theme_color"] == "#120a0d"
    assert [i["purpose"] for i in manifest["icons"] if "purpose" in i] == ["maskable"]


def _png_size(body: bytes) -> tuple[int, int]:
    assert body[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", body[16:24])


def test_manifest_icons_are_served_at_their_sizes():
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    for icon in json.loads(_get(app, "/manifest.webmanifest")[2])["icons"]:
        status, headers, body = _get(app, icon["src"])
        assert (status, headers["Content-Type"].split(";")[0], icon["type"]) == (200, "image/png", "image/png")
        assert "x".join(map(str, _png_size(body))) == icon["sizes"]


def test_page_head_points_at_served_icons_and_manifest():
    # The tab favicons, the iPhone home-screen icon and the manifest, each a real file of its size.
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    head = (WEB_DIR / "index.html").read_text(encoding="utf-8").split("</head>", 1)[0]
    links = [dict(re.findall(r'([\w-]+)="([^"]*)"', attrs)) for attrs in re.findall(r"<link ([^>]*)>", head)]
    named = {(link["rel"], link.get("sizes")): link["href"] for link in links
             if link["rel"] in ("icon", "apple-touch-icon", "manifest")}
    assert set(named) == {("icon", "16x16"), ("icon", "32x32"), ("apple-touch-icon", "180x180"), ("manifest", None)}
    for (rel, sizes), href in named.items():
        status, _, body = _get(app, href)
        assert status == 200, href
        if sizes:
            assert "x".join(map(str, _png_size(body))) == sizes


def test_viewer_serves_all_index_assets():
    app = story_app(load_pack(SAMPLE_PACK_DIR))
    markup = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert "/app.js" in markup and "/story.js" in markup
    for path in sorted(set(re.findall(r'(?:href|src)="(/[^"]+)"', markup))):
        assert (WEB_DIR / path[1:]).is_file() or path == "/manifest.webmanifest"
        assert _get(app, path)[0] == 200, path
