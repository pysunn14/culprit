import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import pytest

from culprit.cli import main
from culprit.pack import load_pack
from culprit.story import Game, load_story
from culprit.story.app import StoryApp
from culprit.story.library import ChapterCatalog, StoryLibrary

from conftest import SAMPLE_PACK_DIR, request_http
from test_story import LOG, TICKET, ManualClock, advance_to, pick
from test_story_backgrounds import PNG


def request(app, path, body=None):
    status, headers, payload = request_http(app, path, body)
    return status, json.loads(payload) if headers.get("Content-Type", "").startswith("application/json") else payload


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def pack_dir(tmp_path):
    return shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "sample")


@pytest.fixture
def chapters(pack_dir):
    directory = pack_dir / "chapters"
    directory.mkdir()
    entries = []
    for number in range(1, 4):
        ident = f"ch{number:02}"
        file = f"{ident}.json"
        shutil.copyfile(pack_dir / "story.json", directory / file)
        entries.append({"id": ident, "number": number, "title": f"사건 {number}", "file": file})
    write_json(directory / "index.json", {"chapters": entries})
    return entries


def make_app(pack_dir, tmp_path, clock=None):
    pack = load_pack(pack_dir)
    library = StoryLibrary.load(pack, tmp_path / "state")
    game = Game(load_story(pack_dir / "story.json"), pack, **({"clock": clock} if clock else {}))
    return StoryApp(game, pack, library=library)


def win(app, clock=None):
    def http_act(action):
        status, result = request(app, "/api/act", action)
        assert status == 200, result
        return result

    player = SimpleNamespace(snapshot=app.state, act=http_act)
    for debate, (word, card) in enumerate((("잠겨", LOG), ("비어", TICKET))):
        advance_to(player, "choosing", debate=debate)
        if clock is not None:
            clock.advance(1250)
        pick(player, word)
        advance_to(player, "choosing", debate=debate)
        pick(player, word, card)
    assert advance_to(player, "finished", debate=1)["status"] == "won"


def test_title_layers_and_steady_lights(pack_dir):
    path = pack_dir / "pack.json"
    data = json.loads(path.read_bytes())
    for name in ("scene", "logo", "hero"):
        (pack_dir / f"{name}.png").write_bytes(PNG)
    data["title_screen"] = {
        "art": "scene.png", "logo": "logo.png", "hero": "hero.png", "flicker": False,
        "notices": ["First notice.", "Second notice."],
    }
    write_json(path, data)
    app = make_app(pack_dir, pack_dir)
    screen = app.pack.title_screen
    assert (screen.logo, screen.hero, screen.flicker) == ("logo.png", "hero.png", False)
    assert app.pack.title_logo_path() == pack_dir / "logo.png"
    assert app.pack.title_hero_path() == pack_dir / "hero.png"
    title = app.state()["title_screen"]
    assert (title["logo"], title["hero"], title["flicker"]) == ("/title/logo", "/title/hero", False)
    assert title["notices"] == ["First notice.", "Second notice."]
    for asset in ("logo", "hero"):
        assert request(app, f"/title/{asset}") == (200, PNG)

    data["title_screen"]["logo"] = str(pack_dir / "logo.png")
    write_json(path, data)
    with pytest.raises(ValueError, match="relative to the pack"):
        load_pack(pack_dir)

    data["title_screen"] = {"art": "scene.png"}
    write_json(path, data)
    app = make_app(pack_dir, pack_dir)
    assert app.state()["title_screen"]["flicker"] is True
    assert "notices" not in app.state()["title_screen"]
    for asset in ("logo", "hero"):
        assert request(app, f"/title/{asset}")[0] == 404


def test_catalog_rejects_unsafe_paths_and_duplicate_numbers(pack_dir, chapters):
    directory = pack_dir / "chapters"
    index = directory / "index.json"
    (directory / "outside.json").symlink_to(pack_dir / "story.json")
    for file in ("../story.json", str(pack_dir / "story.json"), "outside.json"):
        write_json(index, {"chapters": [{**chapters[0], "file": file}]})
        with pytest.raises(ValueError, match="chapters"):
            ChapterCatalog.load(load_pack(pack_dir))
    write_json(index, {"chapters": [chapters[0], {**chapters[1], "number": 1}]})
    with pytest.raises(ValueError, match="number"):
        ChapterCatalog.load(load_pack(pack_dir))


def test_progress_keeps_best_time_and_merges_concurrent_clears(pack_dir, tmp_path, chapters):
    pack = load_pack(pack_dir)
    state_dir = tmp_path / "state"
    first = StoryLibrary.load(pack, state_dir)
    second = StoryLibrary.load(pack, state_dir)
    with ThreadPoolExecutor(2) as workers:
        results = [workers.submit(store.progress.record_clear, ident, elapsed)
                   for store, ident, elapsed in [(first, "ch01", 1400), (second, "ch02", 1700)]]
        for result in results:
            result.result()
    second.progress.record_clear("ch01", 1500)
    first.progress.record_clear("ch01", 1200)
    saved = json.loads((state_dir / "progress" / "sample.json").read_bytes())
    assert {ident: entry["best_elapsed_ms"] for ident, entry in saved.items()} == {"ch01": 1200, "ch02": 1700}
    assert all(datetime.fromisoformat(entry["cleared_at"]).tzinfo for entry in saved.values())
    assert all(entry["unlocked"] for entry in StoryLibrary.load(pack, state_dir).snapshot(None)["chapters"])


def test_official_win_unlocks_only_next_chapter_across_restart(pack_dir, tmp_path, chapters):
    clock = ManualClock()
    app = make_app(pack_dir, tmp_path, clock)
    assert app.state()["has_library"] is True
    select = "/api/library/select"
    assert request(app, select, {"kind": "chapter", "id": "ch02"})[0] == 403
    assert request(app, select, {"kind": "chapter", "id": "ch03"})[0] == 403
    old_version = app.state()["version"]
    status, chosen = request(app, select, {"kind": "chapter", "id": "ch01"})
    assert status == 200
    assert chosen["state"]["active_entry"] == {"kind": "chapter", "id": "ch01", "label": "사건 1"}
    assert chosen["library"]["active"] == chosen["state"]["active_entry"]
    assert chosen["state"]["step"] == "table" and not chosen["state"]["underway"]
    assert request(app, "/api/act", {"type": "begin_story", "version": old_version})[0] == 409

    app.game._clock = clock
    win(app, clock)
    status, library = request(app, "/api/library")
    assert status == 200
    assert [entry["unlocked"] for entry in library["chapters"]] == [True, True, False]
    assert library["chapters"][0]["best_elapsed_ms"] == 2500
    restarted = make_app(pack_dir, tmp_path)
    assert request(restarted, select, {"kind": "chapter", "id": "ch02"})[0] == 200
    assert request(restarted, select, {"kind": "chapter", "id": "ch03"})[0] == 403
    win(restarted)
    assert request(restarted, select, {"kind": "chapter", "id": "ch03"})[0] == 200


def test_custom_lifecycle_is_separate_from_official_progress(pack_dir, tmp_path, chapters):
    app = make_app(pack_dir, tmp_path)
    payload = json.loads((pack_dir / "story.json").read_bytes())
    importing = "/api/library/custom/import"
    assert request(app, importing, b"{")[0] == 400
    assert request(app, importing, b"null")[0] == 400
    status, error = request(app, importing, {**payload, "outro": [["unknown speaker", "말"]]})
    assert status == 400 and "speakers outside the pack" in error["error"]
    assert request(app, "/api/library")[1]["custom"] == []
    status, imported = request(app, importing, {"case": payload})
    assert status == 200
    entry = imported["entry"]
    assert imported["library"]["custom"] == [entry]
    assert entry["title"] == payload["title"] and "created_at" in entry
    ident = entry["id"]
    assert request(app, importing, payload)[1]["entry"] == entry
    assert (tmp_path / "state" / "custom" / "sample" / f"{ident}.json").is_file()
    app = make_app(pack_dir, tmp_path)
    status, selected = request(app, "/api/library/select", {"kind": "custom", "id": ident})
    assert status == 200 and selected["state"]["active_entry"]["kind"] == "custom"
    status, opened = request(app, "/api/act", {"type": "begin_story", "version": selected["state"]["version"]})
    assert status == 200 and opened["state"]["step"] == "welcome"
    win(app)
    assert not app.library.progress.path.exists()
    assert request(app, "/api/library/select", {"kind": "chapter", "id": "ch02"})[0] == 403
    assert request(app, "/api/library/custom/delete", {"id": "../sample"})[0] == 400
    status, result = request(app, "/api/library/custom/delete", {"id": ident})
    assert status == 200 and result["library"]["custom"] == []
    assert result["library"]["active"]["kind"] == "chapter" and not app.state()["underway"]
    assert request(make_app(pack_dir, tmp_path), "/api/library/select", {"kind": "custom", "id": ident})[0] == 404


def test_serve_selects_first_chapter_and_preserves_standalone(pack_dir, tmp_path, monkeypatch):
    served = []
    monkeypatch.setattr("culprit.server.serve", lambda app, host, port: served.append(app))
    flags = ["--pack", str(pack_dir), "--state-dir", str(tmp_path / "state")]
    story = str(pack_dir / "story.json")
    assert main(["serve", *flags]) == 0
    assert main(["serve", story, *flags]) == 0
    assert not served[-1].state().get("has_library")
    assert request(served[-1], "/api/library")[0] == 404
    assert request(served[-1], "/api/library/select", {"kind": "chapter", "id": "ch01"})[0] == 404
    directory = pack_dir / "chapters"
    directory.mkdir()
    shutil.copyfile(story, directory / "ch01.json")
    write_json(directory / "index.json", {"chapters": [
        {"id": "ch01", "number": 1, "title": "첫 사건", "file": "ch01.json"},
    ]})
    for args in ([], [str(directory / "ch01.json")]):
        assert main(["serve", *args, *flags]) == 0
        assert served[-1].state()["active_entry"] == {"kind": "chapter", "id": "ch01", "label": "첫 사건"}
        assert served[-1].library.progress.path.parent == tmp_path / "state" / "progress"
    assert main(["serve", story, *flags]) == 0
    assert served[-1].state()["has_library"] is True
