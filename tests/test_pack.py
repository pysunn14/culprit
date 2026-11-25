import json
import shutil

import pytest
from pydantic import ValidationError

from culprit.types import RuleKind, RuleSource
from culprit.items import Item, ItemCategory
from culprit.pack import MissingArt, PackError, PersonRole, PortraitStyle, load_pack
from culprit.pack_view import PackView

from conftest import ROOT, SAMPLE_PACK_DIR, find, png_header


@pytest.fixture
def pack_dir(tmp_path):
    """A writable copy of the sample pack."""
    return shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")


def _edit(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("extra_scenes", [(), ("interrogation", "climax", "deduction", "suspense")])
def test_pack_music_publishes_the_configured_scenes(pack_dir, extra_scenes):
    tracks = {scene: f"{scene}.mp3" for scene in ("default", "trial", *extra_scenes)}
    _edit(pack_dir / "pack.json", lambda data: data.update(music=tracks))
    for track in tracks.values():
        (pack_dir / track).write_bytes(b"ID3")

    pack = load_pack(pack_dir)
    assert PackView(pack).presentation()["music"] == {scene: f"/music/{scene}" for scene in tracks}
    assert {scene: pack.music_path(scene) for scene in tracks} == {
        scene: (pack_dir / track).resolve() for scene, track in tracks.items()
    }


def test_people_take_their_name_and_voice_from_character_files(pack_dir):
    _edit(pack_dir / "characters" / "p1.json",
          lambda c: c.update(name="한새이름", short_name="새이름", speech="짧게 말한다."))
    pack = load_pack(pack_dir)
    person = next(p for p in pack.people if p.id == "p1")
    assert (person.name, person.short_name, person.role, person.speech) == (
        "한새이름", "새이름", PersonRole.CAST, "짧게 말한다.")
    assert pack.name("person", "p1") == "한새이름"


def test_portrait_comes_from_the_character_file(pack_dir):
    _edit(pack_dir / "characters" / "p2.json", lambda c: c.update(portrait="p2.png"))
    (pack_dir / "p2.png").write_bytes(b"\x89PNG\r\n")
    pack = load_pack(pack_dir)
    assert pack.portrait_path("p2") == (pack_dir / "p2.png").resolve()
    assert pack.portrait_path("p1") is None


def test_pack_json_people_hold_only_id_and_role(pack_dir):
    _edit(pack_dir / "pack.json", lambda d: d["people"][0].update(name="아린", persona="침착하다."))
    with pytest.raises(ValidationError, match="people"):
        load_pack(pack_dir)


def test_missing_character_file_names_the_person_and_the_file(pack_dir):
    (pack_dir / "characters" / "p3.json").unlink()
    with pytest.raises(PackError, match=r"p3.*characters/p3\.json"):
        load_pack(pack_dir)


def test_malformed_character_file_names_the_person_the_file_and_the_field(pack_dir):
    (pack_dir / "characters" / "p3.json").write_text(json.dumps({"id": "p3", "name": "세인"}), encoding="utf-8")
    with pytest.raises(PackError, match=r"(?s)p3.*characters/p3\.json.*first_person"):
        load_pack(pack_dir)


@pytest.mark.parametrize("change", [lambda c: c.pop("short_name"), lambda c: c.update(short_name="")],
                         ids=["missing", "empty"])
def test_short_name_is_required_and_not_empty(pack_dir, change):
    _edit(pack_dir / "characters" / "p3.json", change)
    with pytest.raises(PackError, match=r"(?s)p3.*characters/p3\.json.*short_name"):
        load_pack(pack_dir)


def test_character_file_that_is_not_json_is_reported(pack_dir):
    (pack_dir / "characters" / "p3.json").write_text("{ 이름: 세인", encoding="utf-8")
    with pytest.raises(PackError, match=r"p3.*characters/p3\.json"):
        load_pack(pack_dir)


def test_character_file_must_describe_the_person_it_is_named_after(pack_dir):
    _edit(pack_dir / "characters" / "p3.json", lambda c: c.update(id="p4"))
    with pytest.raises(PackError, match=r"p3.*characters/p3\.json.*p4"):
        load_pack(pack_dir)


@pytest.mark.parametrize("field", ["calls", "relations"])
def test_calls_and_relations_name_only_other_people_of_the_pack(pack_dir, field):
    _edit(pack_dir / "characters" / "p3.json", lambda c: c[field].update(zz="누구"))
    with pytest.raises(PackError, match=rf"p3.*characters/p3\.json.*{field}.*zz"):
        load_pack(pack_dir)
    _edit(pack_dir / "characters" / "p3.json", lambda c: (c[field].pop("zz"), c[field].update(p3="나")))
    with pytest.raises(PackError, match=rf"p3.*{field}.*p3"):
        load_pack(pack_dir)


def test_a_tic_names_the_moment_it_is_used_in(pack_dir):
    _edit(pack_dir / "characters" / "p3.json", lambda c: c.update(tics=[{"text": "흠", "when": ""}]))
    with pytest.raises(PackError, match=r"(?s)p3.*tics"):
        load_pack(pack_dir)


@pytest.mark.parametrize("name", ["sample", "manor"])
def test_committed_packs_give_every_cast_member_a_voice(name):
    pack = load_pack(ROOT / "content" / name)
    for person in pack.people:
        assert person.name
        if person.role is PersonRole.CAST:
            assert person.first_person and person.speech and person.debate and person.lines, person.id


PROFILE = {"facts": [{"label": "생일", "value": "3월 5일"}, {"label": "키", "value": "152cm"}], "bio": "차를 좋아한다."}


def test_art_and_profile_come_from_the_character_file(pack_dir):
    _edit(pack_dir / "characters" / "p2.json", lambda c: c.update(art="p2-art.png", profile=PROFILE))
    (pack_dir / "p2-art.png").write_bytes(b"\x89PNG\r\n")
    pack = load_pack(pack_dir)
    assert next(p for p in pack.people if p.id == "p2").profile.model_dump() == PROFILE
    assert pack.art_path("p2") == (pack_dir / "p2-art.png").resolve()
    assert pack.art_path("p1") is None  # the sample pack ships no art


def test_art_outside_the_pack_is_not_resolved(pack_dir):
    (pack_dir.parent / "elsewhere.png").write_bytes(b"\x89PNG\r\n")
    _edit(pack_dir / "characters" / "p2.json", lambda c: c.update(art="../elsewhere.png"))
    assert load_pack(pack_dir).art_path("p2") is None


@pytest.mark.parametrize("field", ["art", "profile"])
def test_art_and_profile_are_required(pack_dir, field):
    _edit(pack_dir / "characters" / "p3.json", lambda c: c.pop(field))
    with pytest.raises(PackError, match=rf"(?s)p3.*characters/p3\.json.*{field}"):
        load_pack(pack_dir)


def test_a_profile_fact_has_a_label_and_a_value(pack_dir):
    profile = {"facts": [{"label": "", "value": "152cm"}], "bio": ""}
    _edit(pack_dir / "characters" / "p3.json", lambda c: c.update(profile=profile))
    with pytest.raises(PackError, match=r"(?s)p3.*profile"):
        load_pack(pack_dir)


def test_the_pack_holds_the_games_rules_named_by_kind(pack_dir):
    # Every case of the game plays by the same rules: common sense and the principles someone tells, both in the pack.
    pack = load_pack(pack_dir)
    rules = {r.id: r for r in pack.game_rules()}
    assert rules["sound"].kind is RuleKind.SOUND and rules["sound"].source is RuleSource.KNOWLEDGE
    assert rules["one_place"].source is RuleSource.COMMON
    assert all(not r.params and not r.card for r in rules.values())


@pytest.mark.parametrize("rules, field", [({"timer": "knowledge"}, "timer"), ({"sound": "card"}, "sound")])
def test_a_games_rule_holds_for_the_whole_board_and_is_not_told_by_a_card(pack_dir, rules, field):
    # A rule about one thing (this music box) is a card rule of a case, never a rule of the game.
    _edit(pack_dir / "pack.json", lambda d: d["rules"].update(rules))
    with pytest.raises(ValidationError, match=field):
        load_pack(pack_dir)


@pytest.mark.parametrize("change", [lambda c: c.pop("portrait_style"), lambda c: c.update(portrait_style="watercolor")],
                         ids=["missing", "unknown"])
def test_portrait_style_is_required_and_known(pack_dir, change):
    _edit(pack_dir / "characters" / "p3.json", change)
    with pytest.raises(PackError, match=r"(?s)p3.*characters/p3\.json.*portrait_style"):
        load_pack(pack_dir)


def test_a_pixel_portrait_is_a_64_dot_png(pack_dir):
    _edit(pack_dir / "characters" / "p2.json", lambda c: c.update(portrait="p2.png", portrait_style="pixel"))
    (pack_dir / "p2.png").write_bytes(png_header(64, 64))
    person = next(p for p in load_pack(pack_dir).people if p.id == "p2")
    assert person.portrait_style is PortraitStyle.PIXEL
    # The view frames a pixel portrait by its rows and columns, so another size would be cut wrongly.
    (pack_dir / "p2.png").write_bytes(png_header(128, 128))
    with pytest.raises(PackError, match=r"p2.*p2\.png.*128.*128"):
        load_pack(pack_dir)
    (pack_dir / "p2.png").write_bytes(b"GIF89a" + bytes(18))
    with pytest.raises(PackError, match=r"p2.*p2\.png.*PNG"):
        load_pack(pack_dir)


def test_an_illustration_may_be_any_size(pack_dir):
    _edit(pack_dir / "characters" / "p2.json", lambda c: c.update(portrait="p2.png"))
    (pack_dir / "p2.png").write_bytes(png_header(1254, 1254))
    assert next(p for p in load_pack(pack_dir).people if p.id == "p2").portrait_style is PortraitStyle.ILLUSTRATION


def test_a_duration_is_told_in_minutes_of_the_packs_time_slots(pack_dir):
    pack = load_pack(pack_dir)  # 19:00, 19:30, 20:00
    assert pack.slot_minutes == 30
    assert [pack.duration(n) for n in (1, 2, 3, 5)] == ["30분", "1시간", "1시간 30분", "2시간 30분"]


@pytest.mark.parametrize("labels", [["19:00", "19:30", "20:15"], ["19:00", "저녁", "20:00"], ["19:30", "19:00", "18:30"],
                                    ["19:00"]])
def test_time_slots_are_clock_times_an_equal_step_apart(pack_dir, labels):
    # Every duration the rules speak of is counted in this step, so an uneven or unreadable one is refused.
    _edit(pack_dir / "pack.json", lambda d: d.update(slots=[{"id": f"s{n}", "label": label}
                                                             for n, label in enumerate(labels, 1)]))
    with pytest.raises(ValidationError, match="slots"):
        load_pack(pack_dir)


@pytest.mark.parametrize("change", [lambda i: i.pop("category"), lambda i: i.update(category="spoon")],
                         ids=["missing", "unknown"])
def test_every_item_is_of_a_known_category(pack_dir, change):
    _edit(pack_dir / "pack.json", lambda d: change(d["items"][0]))
    with pytest.raises(ValidationError, match="category"):
        load_pack(pack_dir)


@pytest.mark.parametrize("name", ["sample", "manor"])
def test_only_blades_and_blunt_things_can_be_a_weapon_in_the_committed_packs(name):
    items = {i.id: i for i in load_pack(ROOT / "content" / name).items}
    weapons = {i for i, item in items.items() if item.category.weapon}
    assert weapons == {"sample": {"ice_pick", "paper_knife", "candlestick"},
                       "manor": {"shears", "kitchen_knife", "letter_opener", "poker"}}[name]
    assert {c for c in ItemCategory if c.weapon} == {ItemCategory.BLADE, ItemCategory.BLUNT}


def _draw_items(pack_dir, *skip: str) -> None:
    """Put a picture of every item of the pack but ``skip`` in the pack's items folder, each under its item's id."""
    (pack_dir / "items").mkdir(exist_ok=True)
    for item in json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))["items"]:
        if item["id"] not in skip:
            (pack_dir / "items" / f"{item['id']}.png").write_bytes(b"\x89PNG\r\n")


def _name_art(pack_dir, item_id: str, art: str) -> None:
    def name(data):
        find(data["items"], item_id)["art"] = art
    _edit(pack_dir / "pack.json", name)


def test_an_item_may_wait_for_its_picture(pack_dir):
    assert load_pack(pack_dir).item_image_path("ledger") is None
    _draw_items(pack_dir, "music_box")
    pack = load_pack(pack_dir)
    assert pack.item_image_path("ledger") == (pack_dir / "items" / "ledger.png").resolve()
    assert pack.item_image_path("music_box") is None


def test_an_item_can_be_drawn_with_a_picture_of_another_name(pack_dir):
    # The items folder is a pool of pictures: an item that names one (``art``) is drawn with it, so several items,
    # and several cases, can share a drawing.
    _draw_items(pack_dir, "music_box")
    _name_art(pack_dir, "music_box", "ledger")
    pack = load_pack(pack_dir)
    assert pack.item_image_path("music_box") == (pack_dir / "items" / "ledger.png").resolve()
    assert pack.item_image_path("ledger") == (pack_dir / "items" / "ledger.png").resolve()


def test_an_item_picture_that_is_not_in_the_pack_is_named(pack_dir):
    _draw_items(pack_dir)
    _name_art(pack_dir, "ledger", "lost_ledger")
    with pytest.raises(MissingArt, match=r"ledger.*items/lost_ledger\.png"):
        load_pack(pack_dir)


@pytest.mark.parametrize("art", ["ledger.png", "items/ledger", "../p1"])
def test_an_item_names_its_picture_without_folder_or_extension(art):
    with pytest.raises(ValidationError, match="art"):
        Item(id="ledger", name="장부", kind="clue", category="document", shows=[], art=art)


def _set_title_screen(pack_dir, size=(320, 180), **screen):
    """Give the pack a title picture of ``size`` dots, plus whatever else ``screen`` names."""
    (pack_dir / "title").mkdir(exist_ok=True)
    (pack_dir / "title" / "scene.png").write_bytes(png_header(*size))
    _edit(pack_dir / "pack.json", lambda d: d.update(title_screen={"art": "title/scene.png", **screen}))


def test_the_title_picture_is_optional_and_resolves_inside_the_pack(pack_dir):
    # Without one the title keeps the board's outside dot pattern.
    assert load_pack(pack_dir).title_screen is None
    _set_title_screen(pack_dir, clouds=[{"image": "title/scene.png", "x": 10, "y": 4, "seconds": 200}],
                      lights=[{"panes": [{"x": 100, "y": 90, "width": 3, "height": 4}], "dim": "#6b4a2a"}])
    pack = load_pack(pack_dir)
    assert pack.title_art_path() == (pack_dir / "title" / "scene.png").resolve()
    assert pack.title_cloud_path(0) == (pack_dir / "title" / "scene.png").resolve()
    assert pack.title_cloud_path(1) is None


def test_a_title_picture_that_is_not_in_the_pack_is_named(pack_dir):
    _set_title_screen(pack_dir)
    (pack_dir / "title" / "scene.png").unlink()
    with pytest.raises(PackError, match=r"title/scene\.png"):
        load_pack(pack_dir)


def test_a_cloud_picture_that_is_not_in_the_pack_is_named(pack_dir):
    _set_title_screen(pack_dir, clouds=[{"image": "title/cloud.png", "x": 0, "y": 4, "seconds": 200}])
    with pytest.raises(PackError, match=r"title/cloud\.png"):
        load_pack(pack_dir)


@pytest.mark.parametrize("pane", [
    {"x": 318, "y": 10, "width": 3, "height": 4},
    {"x": 10, "y": 178, "width": 3, "height": 4},
], ids=["past the right edge", "past the bottom"])
def test_a_window_light_off_the_title_picture_is_refused(pack_dir, pane):
    # A light is drawn over a lit window of the picture; one off the picture is a slip in its numbers.
    inside = {"x": 1, "y": 1, "width": 1, "height": 1}
    _set_title_screen(pack_dir, lights=[{"panes": [inside, pane], "dim": "#6b4a2a"}])
    with pytest.raises(PackError, match="320x180"):
        load_pack(pack_dir)


def test_a_window_light_dims_to_one_flat_color(pack_dir):
    _set_title_screen(pack_dir, lights=[{"panes": [{"x": 1, "y": 1, "width": 1, "height": 1}], "dim": "orange"}])
    with pytest.raises(ValidationError, match="dim"):
        load_pack(pack_dir)


def _set_game_box(pack_dir, lid=(150, 120), base=(150, 120), **box):
    """Give the pack a box: a lid and an open box of the sizes given, with the title printed where ``box`` says or
    across the lid's top."""
    (pack_dir / "box").mkdir(exist_ok=True)
    (pack_dir / "box" / "lid.png").write_bytes(png_header(*lid))
    (pack_dir / "box" / "base.png").write_bytes(png_header(*base))
    title = {"top_left": [30, 10], "top_right": [120, 30], "bottom_left": [20, 40]}
    _edit(pack_dir / "pack.json", lambda d: d.update(game_box={"lid": "box/lid.png", "base": "box/base.png",
                                                               "title": title, **box}))


def test_the_game_box_is_optional_and_resolves_inside_the_pack(pack_dir):
    # Without one the opening sets out the board on the bare table.
    assert load_pack(pack_dir).game_box is None
    _set_game_box(pack_dir)
    pack = load_pack(pack_dir)
    assert pack.box_path("lid") == (pack_dir / "box" / "lid.png").resolve()
    assert pack.box_path("base") == (pack_dir / "box" / "base.png").resolve()
    assert pack.box_path("cover") is None


def test_a_box_picture_that_is_not_in_the_pack_is_named(pack_dir):
    _set_game_box(pack_dir)
    (pack_dir / "box" / "base.png").unlink()
    with pytest.raises(PackError, match=r"box/base\.png"):
        load_pack(pack_dir)


def test_the_lid_lies_on_an_open_box_of_its_own_size(pack_dir):
    # The lid drawn over the open box is the closed box, so the two pictures share one canvas.
    _set_game_box(pack_dir, base=(150, 118))
    with pytest.raises(PackError, match="150x120.*150x118"):
        load_pack(pack_dir)


@pytest.mark.parametrize("title", [
    {"top_left": [30, 10], "top_right": [151, 30], "bottom_left": [20, 40]},
    {"top_left": [30, 10], "top_right": [120, 30], "bottom_left": [-1, 40]},
    {"top_left": [30, 90], "top_right": [120, 110], "bottom_left": [20, 125]},
], ids=["past the right edge", "past the left edge", "past the bottom"])
def test_a_title_off_the_lid_is_refused(pack_dir, title):
    _set_game_box(pack_dir, title=title)
    with pytest.raises(PackError, match="title.*150x120"):
        load_pack(pack_dir)


def _set_card_back(pack_dir):
    (pack_dir / "table").mkdir(exist_ok=True)
    (pack_dir / "table" / "card_back.png").write_bytes(png_header(150, 120))
    _edit(pack_dir / "pack.json", lambda d: d.update(card_back="table/card_back.png"))


def test_the_card_back_is_optional_and_resolves_inside_the_pack(pack_dir):
    # Without one the cards keep the dot-drawn back; a pack with one prints its picture on every back.
    assert load_pack(pack_dir).card_back is None
    _set_card_back(pack_dir)
    pack = load_pack(pack_dir)
    assert pack.card_back_path() == (pack_dir / "table" / "card_back.png").resolve()


def test_a_card_back_picture_that_is_not_in_the_pack_is_named(pack_dir):
    _set_card_back(pack_dir)
    (pack_dir / "table" / "card_back.png").unlink()
    with pytest.raises(PackError, match=r"table/card_back\.png"):
        load_pack(pack_dir)


def _set_card_front(pack_dir, *, image="table/card_front.png", slice_size=4):
    (pack_dir / "table").mkdir()
    path = pack_dir / "table" / "card_front.png"
    path.write_bytes(png_header(23, 32))
    _edit(pack_dir / "pack.json", lambda d: d.update(card_front={"image": image, "slice": slice_size}))
    return path


def test_the_card_front_frame_is_optional_and_resolves_inside_the_pack(pack_dir):
    assert load_pack(pack_dir).card_front is None
    path = _set_card_front(pack_dir)
    pack = load_pack(pack_dir)
    assert pack.card_front_path() == path.resolve()
    assert pack.card_front.slice == 4


def test_a_missing_card_front_frame_is_named(pack_dir):
    _set_card_front(pack_dir).unlink()
    with pytest.raises(PackError, match=r"table/card_front\.png.*not a file inside"):
        load_pack(pack_dir)


def test_a_card_front_frame_cannot_point_outside_the_pack(pack_dir):
    _set_card_front(pack_dir, image="../outside.png")
    (pack_dir.parent / "outside.png").write_bytes(png_header(23, 32))
    with pytest.raises(PackError, match=r"outside\.png.*not a file inside"):
        load_pack(pack_dir)


@pytest.mark.parametrize("slice_size", [0, -1, "4", 4.5, True])
def test_the_card_front_slice_is_a_positive_integer(pack_dir, slice_size):
    _set_card_front(pack_dir, slice_size=slice_size)
    with pytest.raises(ValidationError, match=r"card_front\.slice"):
        load_pack(pack_dir)


@pytest.mark.parametrize("size", [(8, 16), (16, 8), (7, 7)])
def test_the_card_front_slice_leaves_room_for_the_center(pack_dir, size):
    _set_card_front(pack_dir).write_bytes(png_header(*size))
    with pytest.raises(PackError, match=r"slice 4.*card_front\.png"):
        load_pack(pack_dir)


def test_a_pack_may_carry_a_few_example_scenes_in_its_voices(pack_dir):
    assert load_pack(SAMPLE_PACK_DIR).examples, "the sample pack shows the writer its own example scenes"
    (pack_dir / "dialogue_examples.json").unlink()
    assert load_pack(pack_dir).examples == []


@pytest.mark.parametrize("change, why", [
    (lambda scenes: scenes[0]["lines"].append({"speaker": "p9", "text": "누구?"}), "pack's people"),
    (lambda scenes: scenes[0]["lines"].extend([{"speaker": "p2", "text": "또."}] * 40), "copies the example"),
])
def test_example_scenes_are_short_and_in_the_packs_voices(pack_dir, change, why):
    path = pack_dir / "dialogue_examples.json"
    scenes = json.loads(path.read_text(encoding="utf-8"))
    change(scenes)
    path.write_text(json.dumps(scenes, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(Exception, match=why):
        load_pack(pack_dir)
