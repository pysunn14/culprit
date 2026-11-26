import json
import shutil

import pytest

from culprit.cli import main
from culprit.pack import load_pack
from culprit.story import Game, StoryCase, load_story
from culprit.story.judge import card_breaks, judge_word

from conftest import SAMPLE_PACK_DIR

STORY = SAMPLE_PACK_DIR / "story.json"
LOG = "출입 기록"
TICKET = "정산 전표"


@pytest.mark.parametrize(("mode", "fields"), [
    ("refute", {"zero_evidence": True, "zero_evidence_mode": "lemma"}),
    ("refute", {"zero_evidence": True, "zero_evidence_mode": "other"}),
    ("agree", {"zero_evidence": True, "zero_evidence_mode": "lemma"}),
    ("agree", {"zero_evidence": True, "zero_evidence_mode": "perjury"}),
    ("agree", {"zero_evidence": True}),
    ("agree", {"zero_evidence_mode": "perjury"}),
])
def test_story_case_rejects_unsupported_cardless_actions(mode, fields):
    data = load_story(STORY).model_dump()
    link = data["debates"][0]["links"][0]
    if mode == "agree":
        link["agree"] = {"text": "동의", **fields}
    else:
        link.update(fields)

    with pytest.raises(ValueError, match="zero_evidence"):
        StoryCase.model_validate(data)


def test_story_case_accepts_explicit_card_agreement_defaults():
    data = load_story(STORY).model_dump()
    data["debates"][0]["links"][0]["agree"] = {
        "text": "동의", "zero_evidence": False, "zero_evidence_mode": None,
    }
    agree = StoryCase.model_validate(data).debates[0].links[0].agree
    assert agree.zero_evidence is False
    assert agree.zero_evidence_mode is None


@pytest.mark.parametrize("source", [
    "scene", "debate", "right", "lead", "opening", "outro", "reveal", "bridge", "loop_lines", "speaker", "reactions",
])
def test_authored_story_speakers_must_be_in_the_pack(source):
    data = load_story(STORY).model_dump()
    debate = data["debates"][0]
    unknown = [("손님", "확인했어요.")]
    if source == "scene":
        data["scenes"][0]["lines"] = unknown
    elif source == "debate":
        debate["speaker"] = "손님"
    elif source in ("opening", "outro", "reveal"):
        data[source] = unknown
    elif source in ("bridge", "loop_lines"):
        debate[source] = unknown
    elif source == "speaker":
        debate["links"][0][source] = "손님"
    else:
        debate["links"][0][source] = unknown
    with pytest.raises(ValueError, match="speakers outside the pack"):
        Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))


def test_the_closing_lines_and_debate_opens_may_be_omitted():
    data = load_story(STORY).model_dump()
    data.pop("outro", None)
    data.pop("reveal", None)
    del data["debates"][-1]["opens"]
    story = StoryCase.model_validate(data)
    assert story.outro == story.reveal == []
    assert story.debates[-1].opens == ""


@pytest.mark.parametrize("value", [-1, False, "0"])
def test_story_penalty_requires_a_nonnegative_integer(value):
    data = json.loads(STORY.read_text(encoding="utf-8"))
    data["table"]["trial"]["penalty_s"] = value
    with pytest.raises(ValueError, match="penalty_s"):
        StoryCase.model_validate(data)


@pytest.mark.parametrize(("kind", "fields", "message"), [
    ("item", {"art": "missing"}, "art"),
    ("place", {"art": "missing"}, "art"),
    ("person", {"art": "missing"}, "art"),
    ("record", {"art": "missing"}, "art"),
    ("place", {"subject": "missing"}, "room"),
    ("person", {"subject": "missing"}, "person"),
    ("record", {"speaker": "missing"}, "speaker"),
    ("record", {"form": "testimony"}, "speaker"),
    ("place", {"form": "testimony", "speaker": "missing"}, "speaker"),
    ("record", {"form": "unknown"}, "form"),
])
def test_story_cards_reject_unknown_pack_references(kind, fields, message):
    data = json.loads(STORY.read_text(encoding="utf-8"))
    data["cards"][LOG] = {"text": "단서", "asp": "", "kind": kind, **fields}
    with pytest.raises(ValueError, match=message):
        StoryCase.model_validate(data).validate_pack(load_pack(SAMPLE_PACK_DIR))


def test_testimony_accepts_a_pack_speaker_independent_of_kind():
    data = json.loads(STORY.read_bytes())
    data["cards"][LOG].update(kind="place", form="testimony", speaker="n1")
    case = StoryCase.model_validate(data)
    case.validate_pack(load_pack(SAMPLE_PACK_DIR))
    assert case.cards[LOG].form == "testimony"


@pytest.mark.parametrize(("pin", "error"), [
    ({"room": "hall", "people": ["p1", "n1"]}, None),
    ({"room": "missing", "people": ["p1"]}, "room"),
    ({"room": "hall", "people": ["p1", "missing"]}, "people"),
    ({"room": "hall", "people": []}, "people"),
    ({"room": "hall", "people": ["p1"], "extra": True}, "extra"),
])
def test_story_card_map_pins_require_pack_rooms_and_people(pin, error):
    data = json.loads(STORY.read_bytes())
    data["cards"][LOG]["map_pin"] = pin
    pack = load_pack(SAMPLE_PACK_DIR)
    if error:
        with pytest.raises(ValueError, match=f"map_pin.*{error}"):
            StoryCase.model_validate(data).validate_pack(pack)
    else:
        case = StoryCase.model_validate(data)
        case.validate_pack(pack)
        assert case.cards[LOG].map_pin.model_dump() == pin


def test_story_scenario_art_requires_a_pack_emblem(tmp_path):
    directory = shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    (directory / "scenarios").mkdir()
    (directory / "outside.png").touch()
    (directory / "scenarios" / "link.png").symlink_to(directory / "outside.png")
    pack = load_pack(directory)
    data = json.loads(STORY.read_text(encoding="utf-8"))
    for name in ("missing", "../outside", "link"):
        assert pack.scenario_art_path(name) is None
        with pytest.raises(ValueError, match="scenario_art"):
            StoryCase.model_validate({**data, "scenario_art": name}).validate_pack(pack)


@pytest.mark.parametrize("invalid, message", [
    (lambda d: d.pop("table"), "table"),
    (lambda d: d["table"]["participants"].update(unknown="citizen"), "participants"),
    (lambda d: d["table"]["participants"].update(p1="murderer"), "player"),
    (lambda d: d["table"].update(start_room="unknown"), "start_room"),
    (lambda d: d["scenes"][2]["pile"].update(room="unknown"), "room"),
    (lambda d: d["scenes"][2]["pile"].update(room=None), "place"),
    (lambda d: d["scenes"][2].pop("pile"), "reveals"),
    (lambda d: d["scenes"][3].update(reveals=["unknown"]), "unknown cards"),
    (lambda d: d["scenes"].insert(3, d["scenes"].pop(1)), "after a pile"),
])
def test_playable_story_requires_valid_table_and_piles(invalid, message):
    data = json.loads(STORY.read_text(encoding="utf-8"))
    invalid(data)
    with pytest.raises(ValueError, match=message):
        Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))


@pytest.mark.parametrize("invalid, message", [
    (lambda d: d["scenes"][0].update(at_table="true"), "at_table"),
    (lambda d: d["scenes"][0].update(at_table=1), "at_table"),
    (lambda d: d["scenes"][0].update(at_table=None), "at_table"),
    (lambda d: d["scenes"][0].update(before_debate=1), "first segment"),
    (lambda d: d["scenes"][0].update(pile={"room": "hall"}), "table scene.*pile"),
    (lambda d: d["scenes"][0].update(reveals=[LOG]), "table scene.*reveal"),
    (lambda d: d["scenes"].insert(2, d["scenes"][0].copy()), "table scenes.*contiguous"),
    (lambda d: d.update(scenes=d["scenes"][:1]), "non-table scene"),
])
def test_table_scene_markings_are_strict(invalid, message):
    data = json.loads(STORY.read_text(encoding="utf-8"))
    invalid(data)
    with pytest.raises(ValueError, match=message):
        StoryCase.model_validate(data)


@pytest.mark.parametrize("field", ["time_label", "place"])
@pytest.mark.parametrize("value", [17, "", "  "])
def test_scene_intertitle_metadata_requires_nonblank_text(tmp_path, field, value):
    data = json.loads(STORY.read_text(encoding="utf-8"))
    data["scenes"][0][field] = value
    path = tmp_path / "story.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match=field):
        load_story(path)


@pytest.mark.parametrize("ref", ["item:", "item:missing"])
def test_scene_item_refs_require_an_item_in_the_pack(ref):
    data = json.loads(STORY.read_bytes())
    data["scenes"][0]["line_refs"] = [[ref], []]
    with pytest.raises(ValueError, match="unknown item"):
        StoryCase.model_validate(data).validate_pack(load_pack(SAMPLE_PACK_DIR))


@pytest.mark.parametrize(("beats", "error"), [
    ([{"line": 0, "effect": "discovery"}, {"line": 0, "effect": "discovery"}], "more than one beat"),
    ([{"line": 2, "effect": "discovery"}], "beat line"),
    ([{"line": False, "effect": "discovery"}], "line"),
    ([{"line": 0, "effect": "other"}], "effect"),
    ([{"line": 0, "effect": "discovery", "label": " "}], "label"),
    ([{"line": 0, "effect": "discovery", "extra": True}], "extra"),
])
def test_scene_beats_require_unique_existing_lines_and_valid_effects(beats, error):
    data = json.loads(STORY.read_bytes())
    data["scenes"][0]["beats"] = beats
    with pytest.raises(ValueError, match=error):
        StoryCase.model_validate(data)


@pytest.mark.parametrize(("fields", "error"), [
    ({"after_scene": 5}, "after_scene"),
    ({"after_card": "missing"}, "after_card"),
    ({"after_debate": 2}, "after_debate"),
    ({"after_scene": False}, "after_scene"),
    ({"after_debate": -1}, "after_debate"),
    ({"time": " "}, "time"),
    ({"extra": True}, "extra"),
])
def test_chronicle_rejects_invalid_entries(fields, error):
    data = json.loads(STORY.read_bytes())
    data["chronicle"] = [{"time": "자정", "summary": "기록", **fields}]
    with pytest.raises(ValueError, match=error):
        StoryCase.model_validate(data)


def test_unmarked_story_has_a_scenario_step_without_scene_lines():
    data = load_story(STORY).model_dump()
    del data["scenes"][0]["at_table"]
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))
    scenario = game.snapshot()
    for kind in ("begin_story", "next", "next"):
        scenario = game.act({"type": kind, "version": scenario["version"]})["state"]
    assert scenario["phase"] == "table" and scenario["line"] is scenario["scene_index"] is None
    assert game.act({"type": "next", "version": scenario["version"]})["state"]["step"] == "roles"


def test_judge_uses_card_and_counter_programs():
    case = load_story(STORY)
    locked, footsteps, open_window = case.debates[0].links
    assert judge_word(case, locked, []) == "lack"
    assert judge_word(case, locked, [LOG, TICKET]) == "break"
    assert judge_word(case, footsteps, [LOG, TICKET]) == "lack"
    assert judge_word(case, open_window, [LOG, TICKET]) == "backed"
    assert not card_breaks(case, locked, TICKET)
    assert card_breaks(case, locked, LOG)


def test_serve_dispatches_by_shape(monkeypatch, tmp_path, capsys):
    from culprit import server

    launches = []
    monkeypatch.setattr(server, "serve", lambda *args: launches.append(args))
    args = ["--pack", str(SAMPLE_PACK_DIR)]
    assert main(["serve", str(STORY), *args]) == 0
    assert launches[0][0].state()["format"] == "story"

    unknown = tmp_path / "unknown.json"
    unknown.write_text('{"title": "unknown"}', encoding="utf-8")
    assert main(["serve", str(unknown), *args]) == 1
    assert "Could not serve Story case" in capsys.readouterr().err
    assert len(launches) == 1


def test_serve_refuses_story_with_no_start_lines(monkeypatch, tmp_path, capsys):
    from culprit import server

    pack_dir = shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    table = pack_dir / "table_setting.json"
    data = json.loads(table.read_bytes())
    data.pop("start")
    table.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(server, "serve", lambda *args: pytest.fail("served a story without start lines"))
    assert main(["serve", str(STORY), "--pack", str(pack_dir)]) == 1
    assert "table_setting.json" in (error := capsys.readouterr().err) and "start" in error
