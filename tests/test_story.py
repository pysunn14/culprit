import json
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

from culprit.pack import load_pack
from culprit.story import ActionError, Game, StoryCase, load_story
from culprit.story.app import StoryApp
from culprit.story.game import VersionConflict

from conftest import SAMPLE_PACK_DIR, request_http

STORY = SAMPLE_PACK_DIR / "story.json"
LOG = "출입 기록"
TICKET = "정산 전표"


@pytest.fixture
def case():
    return load_story(STORY)


class ManualClock:
    now = 0

    def __call__(self):
        return self.now

    def advance(self, ms):
        self.now += ms


@pytest.fixture
def clock():
    return ManualClock()


@pytest.fixture
def game(case, clock):
    data = case.model_dump()
    data["table"]["trial"] = {"time_budget_s": 600, "penalty_s": 30}
    return Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR), clock=clock)


def act(game, kind, **fields):
    return game.act({"type": kind, "version": game.snapshot()["version"], **fields})


def pick(game, word, card=None):
    return act(game, "pick", word=word, card=card)


def advance_to(game, step, *, debate=0):
    for _ in range(40):
        state = game.snapshot()
        if (state["step"], state["debate_index"]) == (step, debate):
            return state
        if state["step"] == "table":
            act(game, "begin_story")
        elif state["phase"] == "investigation":
            ready = next((p for p in state["piles"] if p["available"]), None)
            if ready:
                act(game, "investigate", pile=ready["id"])
            else:
                act(game, "begin_trial")
        else:
            assert state["can_next"], state
            act(game, "next")
    pytest.fail(f"did not reach {step!r} in debate {debate + 1}")


def test_opening_reads_table_scenes_before_roles_and_the_role_play(case):
    data = case.model_dump()
    more = {**data["scenes"][0], "title": "카드 뒷면", "lines": [("아린", "알겠습니다.")]}
    data["scenes"].insert(1, more)
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))

    with pytest.raises(ActionError, match="No line"):
        act(game, "next")
    assert act(game, "begin_story")["state"]["step"] == "welcome"
    assert act(game, "next")["state"]["step"] == "board"
    for index, scene in enumerate(game.case.scenes[:2]):
        for line_index, (speaker, text) in enumerate(scene.lines):
            state = act(game, "next")["state"]
            assert (state["phase"], state["step"], state["scene_index"], state["line_index"]) == (
                "table", "scenario", index, line_index
            )
            assert (state["line"]["speaker"], state["line"]["text"]) == (speaker, text)
            assert state["intertitle"] is None and not state["piles"] and not state["evidence"]
            assert game.snapshot() == state
            with pytest.raises(ActionError, match="not_at_table"):
                act(game, "begin_story")
            assert game.snapshot() == state
    for step in ("roles", "win", "start"):
        state = act(game, "next")["state"]
        assert (state["phase"], state["step"]) == ("table", step)
        assert state["scene_index"] is state["line"] is state["intertitle"] is None
    first = act(game, "next")["state"]
    assert (first["phase"], first["scene_index"]) == ("scene", 2)
    assert first["intertitle"] == {"title": "홀", "time_label": "자정", "place": "홀"}


def test_story_app_uses_the_pack_opening_lines(case):
    pack = load_pack(SAMPLE_PACK_DIR)
    state = StoryApp(Game(case, pack), pack).state()
    assert state["scenario_art"] is None
    steps = {step["kind"]: step for step in state["table_setting"]["steps"]}
    for kind, key, source, length in [
        ("board", "lines", "board", 4),
        ("roles", "before", "roles_intro", 2),
        ("roles", "lines", "roles", 5),
        ("start", "lines", "start", 3),
    ]:
        lines = steps[kind][key]
        assert len(lines) == length
        assert lines == [line.model_dump() for line in getattr(pack.table_setting, source)]
    assert [line["speaker"] for line in steps["roles"]["before"]] == [pack.table_setting.host, "p1"]
    win = " ".join(line["text"] for line in steps["win"]["lines"])
    assert "15분" in win and "깎" not in win
    assert any(card.kind != "record" for card in case.cards.values())


def test_advance_lines_checks_version_and_count_before_changing_state(game):
    before = advance_to(game, "scenario")
    run = before["line_run"]
    assert len(run) == len(game.case.scenes[0].lines) == 2
    assert run[0] == before["line"]
    assert [(line["speaker"], line["text"]) for line in run] == game.case.scenes[0].lines
    assert before["log"] == run[:1]
    action = {"type": "advance_lines", "version": before["version"], "count": 1}

    with pytest.raises(VersionConflict):
        game.act({**action, "version": before["version"] + 1})
    for invalid in ({**action, "extra": True}, {"type": action["type"], "version": action["version"]}):
        with pytest.raises(ActionError, match="required fields"):
            game.act(invalid)
        assert game.snapshot() == before
    for count in (0, -1, True, 1.0, len(run) + 1):
        with pytest.raises(ActionError, match="count"):
            game.act({**action, "count": count})
        assert game.snapshot() == before

    response = game.act(action)
    assert response["result"] == "advanced"
    after = response["state"]
    assert after["version"] == before["version"] + 1
    assert after["line_index"] == 1 and after["line_run"] == run[1:]
    assert after["log"] == run
    with pytest.raises(VersionConflict):
        game.act(action)
    assert game.snapshot() == after
    end = act(game, "advance_lines", count=1)["state"]
    assert end["step"] == "roles" and end["line_run"] == []
    with pytest.raises(ActionError, match="count"):
        act(game, "advance_lines", count=1)
    assert game.snapshot() == end


def test_scene_card_cues_follow_revealed_and_current_pile_cards(case):
    data = case.model_dump()
    pin = {"room": "storeroom", "people": ["p1", "n1"]}
    data["cards"][LOG]["map_pin"] = pin
    data["scenes"][0]["line_refs"] = [[f"card:{LOG}"], []]
    data["scenes"][2]["line_refs"] = [
        ["fact:time", "card:missing", f"card:{TICKET}", f"card:{LOG}"],
        [f"card:{TICKET}"],
    ]
    data["scenes"][3]["lines"] *= 2
    data["scenes"][3]["line_refs"] = [[f"card:{LOG}", f"card:{TICKET}"], [f"card:{TICKET}", f"card:{LOG}"]]
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))
    log_id = game.card_ids[LOG]
    expected = {"id": log_id, "kind": case.cards[LOG].kind, "name": LOG,
                "description": case.cards[LOG].text, "map_pin": pin}

    table = advance_to(game, "scenario")
    assert all("card" not in line for line in table["line_run"])
    assert table["card_cues"] == {}
    board = advance_to(game, "piles")
    assert board["card_cues"] == {}

    first = act(game, "investigate", pile="scene-2")["state"]
    assert first["evidence"] == []
    assert first["line"] == first["line_run"][0]
    assert first["line"]["card"] == log_id
    assert "card" not in first["line_run"][1]
    assert first["card_cues"] == {log_id: expected}

    next_line = act(game, "next")["state"]
    assert next_line["line_run"] == first["line_run"][1:]
    assert next_line["card_cues"] == {}
    revealed = act(game, "next")["state"]
    assert revealed["step"] == "revealed"
    assert revealed["card_cues"] == {}
    assert revealed["evidence"] == revealed["new_evidence"] == [expected]

    act(game, "next")
    second = act(game, "investigate", pile="scene-3")["state"]
    ticket_id = game.card_ids[TICKET]
    assert [line["card"] for line in second["line_run"]] == [log_id, ticket_id]
    assert set(second["card_cues"]) == {log_id, ticket_id}
    assert second["card_cues"][log_id] == expected
    assert second["card_cues"][ticket_id]["name"] == TICKET
    assert second["card_cues"][ticket_id].get("map_pin") is None


@pytest.mark.parametrize("refs", [None, [[f"card:{LOG}"]]])
def test_scene_cues_allow_omitted_fields_and_ignore_misaligned_refs(refs):
    data = json.loads(STORY.read_bytes())
    if refs is not None:
        data["scenes"][2]["line_refs"] = refs
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))
    advance_to(game, "piles")
    scene = act(game, "investigate", pile="scene-2")["state"]
    assert all("card" not in line for line in scene["line_run"])
    assert scene["card_cues"] == {}
    revealed = act(game, "advance_lines", count=len(scene["line_run"]))["state"]
    assert len(revealed["evidence"]) == 1
    assert revealed["evidence"][0].get("map_pin") is None


def test_scene_item_cue_uses_first_available_visual_reference(case, tmp_path):
    directory = shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    (directory / "items").mkdir(exist_ok=True)
    (directory / "items" / "music_box.png").touch()
    pack = load_pack(directory)
    data = case.model_dump()
    scene = data["scenes"][2]
    cue = "item:music_box"
    card = f"card:{LOG}"
    scene["lines"].append(scene["lines"][0])
    scene["line_refs"] = [[cue, card], [card, cue], ["item:jewel", card]]
    game = Game(StoryCase.model_validate(data), pack)

    advance_to(game, "piles")
    first = act(game, "investigate", pile="scene-2")["state"]
    card_id = game.card_ids[LOG]
    assert [line["card"] for line in first["line_run"]] == [cue, card_id, card_id]
    assert first["card_cues"][cue] == {
        "id": cue, "kind": "item", "name": pack.name("item", "music_box"),
        "image": "/items/music_box",
    }
    assert first["evidence"] == []
    assert set(act(game, "next")["state"]["card_cues"]) == {card_id}


def test_discovery_beats_follow_the_scene_line_index_without_refs(case):
    data = case.model_dump()
    scene = data["scenes"][2]
    scene["beats"] = [{"line": 1, "effect": "discovery", "label": "발견"}]
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))
    advance_to(game, "piles")
    run = act(game, "investigate", pile="scene-2")["state"]["line_run"]
    assert "effect" not in run[0]
    assert (run[1]["effect"], run[1]["effect_label"]) == ("discovery", "발견")
    assert act(game, "next")["state"]["line"] == run[1]
    assert act(game, "next")["state"]["line_run"] == []


def test_chronicle_unlocks_only_after_completed_scenes_cards_and_debates(case, clock):
    data = case.model_dump()
    data["chronicle"] = [
        {"time": "재판", "summary": "재판에서 확인", "source": "debate", "after_debate": 0},
        {"time": "자정", "summary": "수사에서 확인", "source": "card", "after_scene": 1, "after_card": LOG},
        {"time": "저녁", "summary": "탁자에서 확인", "after_scene": 0},
        {"time": "저녁", "summary": "공개 기록"},
        {"time": "자정", "summary": "현장에서 확인", "after_scene": 1},
    ]
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR), clock=clock)

    def summaries(state):
        return [entry["summary"] for entry in state["chronicle"]]

    assert summaries(advance_to(game, "scenario")) == []
    assert summaries(advance_to(game, "roles")) == ["탁자에서 확인"]
    assert summaries(advance_to(game, "lines")) == ["탁자에서 확인", "공개 기록"]
    assert summaries(advance_to(game, "piles")) == ["탁자에서 확인", "공개 기록", "현장에서 확인"]
    pile = act(game, "investigate", pile="scene-2")["state"]
    assert "수사에서 확인" not in summaries(pile)
    revealed = act(game, "advance_lines", count=len(pile["line_run"]))["state"]
    assert summaries(revealed) == ["수사에서 확인", "탁자에서 확인", "공개 기록", "현장에서 확인"]
    trial = advance_to(game, "trial_opening")
    clock.advance(10_000)
    assert trial["paused"] and game.snapshot()["remaining_ms"] == trial["remaining_ms"]
    assert trial["findings"] == []
    advance_to(game, "choosing")
    word = game.debate.links[0].word
    pick(game, word)
    advance_to(game, "choosing")
    right = pick(game, word, LOG)["state"]
    assert right["findings"] == [] and "재판에서 확인" not in summaries(right)
    solved = act(game, "advance_lines", count=len(right["line_run"]))["state"]
    assert all(line["kind"] != "opened" for line in solved["log"])
    debate = case.debates[0]
    assert solved["findings"] == [{"title": debate.agenda, "answer": debate.opens}]
    assert summaries(solved) == ["재판에서 확인", *summaries(revealed)]
    reset = game.reset()
    assert reset["chronicle"] == reset["findings"] == []


def test_chronicle_fallback_lists_finished_non_pile_scenes_and_findings(game):
    advance_to(game, "lines")
    table_scene, room_scene = game.case.scenes[:2]
    table_entry = {"time": table_scene.time_label, "place": table_scene.place,
                   "summary": table_scene.title, "source": "scene"}
    room_entry = {"time": room_scene.time_label, "place": room_scene.place,
                  "summary": room_scene.title, "source": "scene"}
    assert game.snapshot()["chronicle"] == [table_entry]
    assert advance_to(game, "choosing")["chronicle"] == [table_entry, room_entry]
    word = game.debate.links[0].word
    pick(game, word)
    advance_to(game, "choosing")
    right = pick(game, word, LOG)["state"]
    solved = act(game, "advance_lines", count=len(right["line_run"]))["state"]
    assert solved["chronicle"][:2] == [table_entry, room_entry]
    assert {k: v for k, v in solved["chronicle"][2].items() if v is not None} == {
        "time": "재판", "summary": game.case.debates[0].opens, "source": "debate",
    }


def test_line_runs_stop_at_the_next_intertitle_and_pile_reveal(case):
    data = case.model_dump()
    data["scenes"][1]["lines"] *= 2
    data["scenes"].insert(2, data["scenes"][1].copy())
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))

    first = advance_to(game, "lines")
    assert first["intertitle"] and len(first["line_run"]) == 2
    second = act(game, "advance_lines", count=2)["state"]
    assert second["scene_index"] == first["scene_index"] + 1
    assert second["intertitle"] and second["line_index"] == 0
    assert second["log"] == first["log"] + first["line_run"][1:] + [second["line"]]

    board = act(game, "advance_lines", count=len(second["line_run"]))["state"]
    assert board["phase"] == "investigation" and board["line_run"] == []
    pile = act(game, "investigate", pile=board["piles"][0]["id"])["state"]
    assert pile["intertitle"] and len(pile["line_run"]) == 2 and not pile["evidence"]
    found = act(game, "advance_lines", count=2)["state"]
    assert found["step"] == "revealed" and found["line_run"] == []
    assert found["active_pile"] == pile["active_pile"] and found["evidence"]
    assert found["log"] == pile["log"] + pile["line_run"][1:]


def test_debate_line_runs_stop_at_choices(game):
    advance_to(game, "choosing")
    wrong = pick(game, "발소리")["state"]
    assert [line["kind"] for line in wrong["line_run"]] == ["talk"] * 3
    choosing = act(game, "advance_lines", count=len(wrong["line_run"]))["state"]
    assert choosing["step"] == "choosing" and choosing["line_run"] == []
    assert choosing["log"] == wrong["log"] + wrong["line_run"][1:]

    pick(game, "잠겨")
    advance_to(game, "choosing")
    right = pick(game, "잠겨", LOG)["state"]
    assert [line["kind"] for line in right["line_run"]] == ["card", "talk", "talk"]
    later = act(game, "advance_lines", count=len(right["line_run"]))["state"]
    assert later["debate_index"] == 1 and later["phase"] == "investigation"
    assert later["log"] == right["log"] + right["line_run"][1:]


def test_retort_text_is_available_before_the_engine_judges_the_word(game, clock):
    opening = advance_to(game, "opening")
    assert opening["choices"] == []
    choosing = advance_to(game, "choosing")
    debate = game.case.debates[0]
    assert choosing["debate_speaker"] == debate.speaker
    assert [choice["speaker"] for choice in choosing["choices"]] == ["세인", "세인", "보라"]
    assert any(choice["reactions"] for choice in choosing["choices"])
    for choice, link in zip(choosing["choices"], debate.links, strict=True):
        assert choice == {
            "speaker": link.speaker or debate.speaker, "word": link.word, "text": link.line,
            "counter": link.counter.text, "agree": None,
            "reactions": [{"speaker": s, "text": t} for s, t in link.reactions],
        }
    assert debate.loop_lines
    assert choosing["loop_lines"] == [
        {"speaker": s, "text": t, "inner": True} for s, t in debate.loop_lines
    ]
    assert opening["loop_lines"] == []
    assert choosing["selected_word"] is None
    result = pick(game, "잠겨")
    assert result["result"] == "break" and result["penalty_ms"] == 0
    lead = result["state"]
    assert lead["step"] == "responding" and lead["selected_word"] == "잠겨"
    assert [(line["speaker"], line["text"]) for line in lead["line_run"]] == game.case.debates[0].links[0].lead
    assert len(lead["line_run"]) == 2
    assert_clock(game, clock, "running", True, 600_000)
    card_step = act(game, "advance_lines", count=2)["state"]
    assert card_step["step"] == "choosing" and card_step["selected_word"] == "잠겨"
    assert card_step["line"] is None and card_step["line_run"] == []
    assert card_step["log"] == choosing["log"] + lead["line_run"]
    assert not card_step["paused"]


def test_break_without_lead_goes_straight_to_card_selection(case, clock):
    data = case.model_dump()
    del data["debates"][0]["links"][0]["lead"]
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR), clock=clock)
    before = advance_to(game, "choosing")
    after = pick(game, "잠겨")["state"]
    assert after["step"] == "choosing" and after["selected_word"] == "잠겨"
    assert not after["paused"] and after["line_run"] == []
    assert after["log"] == before["log"]


def test_a_blocked_word_without_reply_lines_stays_at_word_selection(case):
    data = case.model_dump()
    data["debates"][0]["links"][1]["rebuttal"] = []
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR))
    choosing = advance_to(game, "choosing")
    result = pick(game, "발소리")
    assert result["result"] == "lack"
    assert result["state"]["step"] == "choosing" and result["state"]["line_run"] == []
    assert result["state"]["log"] == choosing["log"]


def test_legacy_debate_opens_directly_to_word_selection(clock):
    data = json.loads(STORY.read_text(encoding="utf-8"))
    data.pop("opening", None)
    for debate in data["debates"]:
        for field in ("bridge", "loop_lines"):
            debate.pop(field, None)
        for link in debate["links"]:
            for field in ("speaker", "reactions"):
                link.pop(field, None)
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR), clock=clock)
    board = advance_to(game, "piles")
    while pile := next((p for p in board["piles"] if p["available"]), None):
        act(game, "investigate", pile=pile["id"])
        board = advance_to(game, "piles")
    opening = act(game, "begin_trial")["state"]
    assert opening["step"] == "opening"
    assert opening["phase"] == "debate" and opening["line"] is None and opening["line_run"] == []
    choosing = act(game, "next")["state"]
    assert choosing["step"] == "choosing"
    assert choosing["choices"] and choosing["line"] is None and choosing["line_run"] == []
    assert choosing["log"] == opening["log"]
    assert choosing["loop_lines"] == []
    assert all(c["speaker"] == choosing["debate_speaker"] and c["reactions"] == [] for c in choosing["choices"])


def test_intertitle_is_due_on_each_role_play_scene_entry(game):
    assert game.snapshot()["phase"] == "table"
    first = advance_to(game, "lines")
    assert first["intertitle"] == {"title": "홀", "time_label": "자정", "place": "홀"}
    assert game.snapshot() == first
    assert first["log"][-1] == first["line"]

    board = advance_to(game, "piles")
    assert not board["evidence"]
    first_pile, second_pile = board["piles"]
    assert (first_pile["room"], first_pile["available"]) == ("storeroom", True)
    assert (second_pile["room"], second_pile["available"]) == ("hall", False)
    for kind, fields, reason in [
        ("next", {}, "No line"),
        ("begin_trial", {}, "piles_left"),
        ("investigate", {"pile": second_pile["id"]}, "out_of_order"),
    ]:
        with pytest.raises(ActionError, match=reason):
            act(game, kind, **fields)
        assert game.snapshot() == board

    first_scene = act(game, "investigate", pile=first_pile["id"])["state"]
    assert first_scene["intertitle"] == {"title": "보관실 앞", "time_label": "자정", "place": "보관실"}
    assert first_scene["investigation_room"] == "storeroom"
    assert not first_scene["evidence"] and not first_scene["piles"][0]["flipped"]
    with pytest.raises(ActionError, match="not_investigating"):
        act(game, "investigate", pile=first_pile["id"])
    assert game.snapshot() == first_scene
    assert act(game, "next")["state"]["intertitle"] is None
    found = advance_to(game, "revealed")
    assert found["intertitle"] is None
    assert [e["name"] for e in found["evidence"]] == [LOG]
    assert found["piles"][0]["cards"] == [found["evidence"][0]["id"]]
    board = act(game, "next")["state"]
    assert board["piles"][1]["available"]
    with pytest.raises(ActionError, match="already_flipped"):
        act(game, "investigate", pile=first_pile["id"])
    assert game.snapshot() == board

    second_scene = act(game, "investigate", pile=second_pile["id"])["state"]
    assert second_scene["intertitle"] == {"title": "정산대"}
    assert advance_to(game, "revealed")["intertitle"] is None
    while pile := next((p for p in game.snapshot()["piles"] if p["available"]), None):
        act(game, "investigate", pile=pile["id"])
        advance_to(game, "piles")
    assert [(l["speaker"], l["text"]) for l in game.snapshot()["log"] if l["kind"] == "talk"] == [
        line for scene in game.case.scenes if scene.before_debate == 0 for line in scene.lines
    ]
    reset = game.reset()
    assert reset["phase"] == "table" and not reset["evidence"] and not reset["piles"]
    assert reset["version"] > first["version"]


def test_play_through_two_debates(game):
    assert game.snapshot()["phase"] == "table"
    advance_to(game, "revealed")
    assert game.snapshot()["revealed"] == [{"name": LOG, "text": "아린이 문을 열고 들어간 시간이 적혀 있다."}]
    choosing = advance_to(game, "choosing")
    assert [c["word"] for c in choosing["choices"]] == ["잠겨", "발소리", "창문"]
    assert {card["name"] for card in choosing["cards"]} == {LOG, TICKET}
    for word, judgment in [("발소리", "lack"), ("창문", "backed")]:
        reply = pick(game, word)
        assert reply["result"] == judgment
        assert reply["state"]["line"]["kind"] == "talk"
        challenge, response, retreat = reply["state"]["line_run"]
        assert challenge["speaker"] == retreat["speaker"] == game.case.player
        assert response["speaker"] != game.case.player
        advance_to(game, "choosing")
        assert game.snapshot()["log"][-1]["kind"] == "talk"

    assert pick(game, "잠겨")["result"] == "break"
    assert advance_to(game, "choosing")["selected_word"] == "잠겨"
    wrong = pick(game, "잠겨", TICKET)
    assert wrong["result"] == "wrong_card"
    assert [line["kind"] for line in wrong["state"]["line_run"]] == ["card", "talk", "talk"]
    assert wrong["state"]["line_run"][-1]["speaker"] == game.case.player
    assert advance_to(game, "choosing")["selected_word"] is None
    assert pick(game, "잠겨")["result"] == "break"
    advance_to(game, "choosing")
    right = pick(game, "잠겨", LOG)
    assert right["result"] == "correct"
    later = act(game, "advance_lines", count=len(right["state"]["line_run"]))["state"]
    assert all(line["kind"] != "opened" for line in later["log"])
    assert later["findings"] == [{"title": game.case.debates[0].agenda, "answer": game.case.debates[0].opens}]
    assert later["phase"] == "investigation" and later["debate_index"] == 1
    assert len(later["piles"]) == 1 and later["piles"][0]["available"]
    assert later["piles"][0]["room"] is None
    scene = act(game, "investigate", pile=later["piles"][0]["id"])["state"]
    assert scene["intertitle"] == {"title": "창가", "time_label": "자정", "place": "창가"}
    assert scene["investigation_room"] == later["investigation_room"]
    advance_to(game, "choosing", debate=1)
    assert pick(game, "비어")["result"] == "break"
    advance_to(game, "choosing", debate=1)
    assert pick(game, "비어", TICKET)["result"] == "correct"
    state = advance_to(game, "finished", debate=1)
    assert state["finished"] and state["phase"] == "finished"
    assert {line["speaker"] for line in state["log"]} <= {
        person.short_name for person in load_pack(SAMPLE_PACK_DIR).people
    }
    assert not state["can_next"]
    with pytest.raises(ActionError, match="No line"):
        act(game, "next")
    assert game.snapshot() == state


def test_empty_opens_skips_the_spoken_step_between_debates_and_at_the_end(case, clock):
    data = case.model_dump()
    for debate in data["debates"]:
        debate["opens"] = ""
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR), clock=clock)
    for index, (word, card) in enumerate([("잠겨", LOG), ("비어", TICKET)]):
        advance_to(game, "choosing", debate=index)
        assert pick(game, word)["result"] == "break"
        advance_to(game, "choosing", debate=index)
        right = pick(game, word, card)
        assert right["result"] == "correct"
        run = right["state"]["line_run"]
        assert [line["kind"] for line in run] == ["card"] + ["talk"] * len(game.debate.links[0].right)
        assert right["state"]["reveal"] == right["state"]["outro"] == []
        state = act(game, "advance_lines", count=len(run))["state"]
        assert all(line["kind"] != "opened" for line in state["log"])
        if index == 0:
            assert (state["debate_index"], state["step"]) == (1, "piles")
    assert_ending(state, game.case, "won", game.budget_ms)


def test_single_investigation_flows_through_trial_opening_and_both_debates(case, clock):
    data = case.model_dump()
    for scene in data["scenes"]:
        scene["before_debate"] = 0
    game = Game(StoryCase.model_validate(data), load_pack(SAMPLE_PACK_DIR), clock=clock)
    board = advance_to(game, "piles")
    assert len(board["piles"]) == 3
    while pile := next((p for p in board["piles"] if p["available"]), None):
        act(game, "investigate", pile=pile["id"])
        board = advance_to(game, "piles")
    state = act(game, "begin_trial")["state"]

    def advance_run(state, step, authored):
        assert state["phase"] == "debate" and state["step"] == step
        assert state["line_index"] == 0 and state["line"] == state["line_run"][0]
        assert not state["piles"] and not state["choices"] and not state["loop_lines"]
        assert [(line["speaker"], line["text"]) for line in state["line_run"]] == authored
        after = act(game, "advance_lines", count=len(authored))["state"]
        assert after["log"][:len(state["log"]) + len(authored) - 1] == state["log"] + state["line_run"][1:]
        return after

    state = advance_run(state, "trial_opening", game.case.opening)
    for index, (word, card) in enumerate([("잠겨", LOG), ("비어", TICKET)]):
        assert state["debate_index"] == index
        state = advance_run(state, "bridge", game.case.debates[index].bridge)
        assert state["step"] == "opening" and state["line_run"] == []
        assert act(game, "next")["state"]["step"] == "choosing"
        assert pick(game, word)["result"] == "break"
        advance_to(game, "choosing", debate=index)
        right = pick(game, word, card)
        assert right["result"] == "correct"
        state = act(game, "advance_lines", count=len(right["state"]["line_run"]))["state"]
    assert state["status"] == "won" and state["step"] == "finished" and not state["piles"]
    logged = [(line["speaker"], line["text"]) for line in state["log"]]
    for pair in game.case.opening:
        assert logged.count(pair) == 1


def test_actions_require_current_state_and_are_safe_to_retry(game):
    first = game.snapshot()
    for action in [None, {"type": "next"}, {"type": "next", "version": True},
                   {"type": "pick", "word": "잠겨", "card": None, "version": first["version"]}]:
        with pytest.raises(ActionError):
            game.act(action)
        assert game.snapshot() == first
    request = {"type": "begin_story", "version": first["version"]}
    after = game.act(request)["state"]
    with pytest.raises(ActionError, match="version"):
        game.act(request)
    assert game.snapshot() == after
    reset = game.reset()
    assert reset["version"] > after["version"]
    assert reset["line"] == first["line"] and not reset["underway"]
    with pytest.raises(ActionError, match="version"):
        game.act({"type": "next", "version": after["version"]})

    at_word = advance_to(game, "choosing")
    for kind, fields in [("next", {}), ("pick", {"word": "잠겨", "card": LOG}),
                         ("pick", {"word": "없는 단어", "card": None})]:
        with pytest.raises(ActionError):
            act(game, kind, **fields)
        assert game.snapshot() == at_word
    pick(game, "잠겨")
    at_card = advance_to(game, "choosing")
    for word, card in [("창문", LOG), ("잠겨", "없는 카드"), ("잠겨", None)]:
        with pytest.raises(ActionError):
            pick(game, word, card)
        assert game.snapshot() == at_card


@pytest.fixture
def endpoint(game):
    return StoryApp(game, load_pack(SAMPLE_PACK_DIR))


def request(app, path, body=None):
    status, _, payload = request_http(app, path, body)
    return status, json.loads(payload)


def test_shared_endpoints_and_concurrent_duplicate(endpoint, game):
    status, before = request(endpoint, "/api/state")
    assert status == 200 and before["format"] == "story"
    assert before["phase"] == "table" and before["intertitle"] is None
    assert before["player"] == {"id": "p1", "role": "citizen"}
    assert before["suspects"] == ["p1", "p2", "p3", "p4", "p5"]
    assert [step["kind"] for step in before["table_setting"]["steps"]] == [
        "welcome", "board", "scenario", "roles", "win", "start"
    ]
    assert before["table_setting"]["steps"][-1]["lines"][0]["speaker"] == "p4"
    assert before["debate_count"] == len(game.case.debates)
    assert before["cast"]["p1"]["name"] == "아린"
    assert before["game_title"] == request(endpoint, "/manifest.webmanifest")[1]["name"]
    malformed = request(endpoint, "/api/act", {"type": "next"})
    assert malformed[0] == 400 and "version" in malformed[1]["error"]
    advance = {"type": "begin_story", "version": before["version"]}
    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(lambda _: request(endpoint, "/api/act", advance), range(2)))
    assert sorted(status for status, _ in replies) == [200, 409]
    after = request(endpoint, "/api/state")[1]
    assert after["version"] == before["version"] + 1
    assert after["step"] == "welcome" and after["intertitle"] is None
    assert next(reply["state"] for status, reply in replies if status == 409) == after

    status, stale = request(endpoint, "/api/act", advance)
    assert status == 409 and "version" in stale["error"]
    status, moved = request(endpoint, "/api/act", {"type": "next", "version": after["version"]})
    assert status == 200 and moved["result"] == "next"

    board = request(endpoint, "/api/state")[1]
    assert board["step"] == "board"
    while board["phase"] != "investigation":
        status, reply = request(endpoint, "/api/act", {"type": "next", "version": board["version"]})
        assert status == 200
        board = reply["state"]
    turn = {"type": "investigate", "pile": "scene-2", "version": board["version"]}
    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(lambda _: request(endpoint, "/api/act", turn), range(2)))
    assert sorted(status for status, _ in replies) == [200, 409]
    opened = request(endpoint, "/api/state")[1]
    assert opened["version"] == board["version"] + 1 and opened["active_pile"] == "scene-2"
    assert not opened["evidence"] and not any(p["available"] for p in opened["piles"])
    status, reset = request(endpoint, "/api/reset", {})
    assert status == 200 and reset["line"] == before["line"]


def test_story_hud_metadata(game):
    pack = load_pack(SAMPLE_PACK_DIR)
    speakers = StoryApp(game, pack).state()["speakers"]
    assert {name: speaker["id"] for name, speaker in speakers.items()} == {p.short_name: p.id for p in pack.people}
    assert game.snapshot()["debate_count"] == len(game.case.debates)


def assert_clock(game, clock, status, paused, remaining):
    for _ in range(2):
        state = game.snapshot()
        assert (state["status"], state["paused"], state["remaining_ms"]) == (status, paused, remaining)
        assert state["budget_ms"] == 600_000 and state["roles"] == [] and not state["finished"]
        assert state["reveal"] == state["outro"] == [] and state["until"] is None
        clock.advance(123_000)


def test_story_clock_only_ticks_when_choosing(game, clock):
    assert_clock(game, clock, "investigating", False, 600_000)
    for step in ("scenario", "lines", "piles", "revealed"):
        advance_to(game, step)
        assert_clock(game, clock, "investigating", False, 600_000)
    for step in ("trial_opening", "bridge", "opening"):
        advance_to(game, step)
        assert_clock(game, clock, "running", True, 600_000)
        game.resume()
        assert_clock(game, clock, "running", True, 600_000)
    advance_to(game, "choosing")
    clock.advance(2_000)
    assert game.snapshot()["remaining_ms"] == 598_000
    wrong = pick(game, "창문")
    assert wrong["penalty_ms"] == 30_000
    assert_clock(game, clock, "running", True, 568_000)
    advance_to(game, "choosing")
    pick(game, "잠겨")
    assert_clock(game, clock, "running", True, 568_000)
    advance_to(game, "choosing")
    clock.advance(3_000)
    assert game.snapshot()["remaining_ms"] == 565_000
    pick(game, "잠겨", LOG)
    assert_clock(game, clock, "running", True, 565_000)

    advance_to(game, "piles", debate=1)
    assert_clock(game, clock, "investigating", False, 565_000)
    advance_to(game, "lines", debate=1)
    assert_clock(game, clock, "running", True, 565_000)
    later = advance_to(game, "bridge", debate=1)
    assert (later["wrong_in_beat"], later["next_penalty_ms"]) == (0, 30_000)
    assert_clock(game, clock, "running", True, 565_000)
    advance_to(game, "opening", debate=1)
    assert_clock(game, clock, "running", True, 565_000)
    advance_to(game, "choosing", debate=1)
    clock.advance(1_000)
    assert game.snapshot()["remaining_ms"] == 564_000
    pick(game, "비어")
    advance_to(game, "choosing", debate=1)
    pick(game, "비어", TICKET)
    won = advance_to(game, "finished", debate=1)
    assert_ending(won, game.case, "won", 564_000)
    clock.advance(123_000)
    assert game.snapshot() == game.pause() == game.resume() == won


def test_progressive_penalty_is_shared_by_words_and_cards(game, clock):
    advance_to(game, "choosing")
    remaining = 600_000
    for count, (word, card, verdict, cost, next_cost) in enumerate([
        ("발소리", None, "lack", 30_000, 60_000),
        ("창문", None, "backed", 60_000, 90_000),
        ("잠겨", TICKET, "wrong_card", 90_000, 90_000),
        ("발소리", None, "lack", 90_000, 90_000),
    ], 1):
        if card:
            pick(game, word)
            advance_to(game, "choosing")
        wrong = pick(game, word, card)
        assert (wrong["result"], wrong["penalty_ms"]) == (verdict, cost)
        remaining -= cost
        state = wrong["state"]
        assert (state["wrong_in_beat"], state["next_penalty_ms"]) == (count, next_cost)
        assert_clock(game, clock, "running", True, remaining)
        advance_to(game, "choosing")


def test_zero_penalty_keeps_wrong_pick_dialogue_and_still_times_out(case, clock):
    assert (case.table.trial.time_budget_s, case.table.trial.penalty_s) == (900, 0)
    game = Game(case, load_pack(SAMPLE_PACK_DIR), clock=clock)
    for count, (word, card, verdict) in enumerate([
        ("발소리", None, "lack"), ("창문", None, "backed"), ("잠겨", TICKET, "wrong_card"),
    ], 1):
        advance_to(game, "choosing")
        if card:
            pick(game, word)
            advance_to(game, "choosing")
        clock.advance(250)
        reply = pick(game, word, card)
        assert (reply["result"], reply["penalty_ms"]) == (verdict, 0)
        state = reply["state"]
        assert (state["step"], state["paused"]) == ("responding", True)
        assert state["line_run"]
        assert (state["wrong_in_beat"], state["next_penalty_ms"]) == (count, 0)
        assert state["remaining_ms"] == 900_000 - count * 250
        clock.advance(5_000)
        assert game.snapshot()["remaining_ms"] == state["remaining_ms"]
    choosing = advance_to(game, "choosing")
    clock.advance(choosing["remaining_ms"])
    assert_ending(game.snapshot(), case, "lost", 0)


def test_story_evidence_uses_shared_entry_fields_and_serves_the_emblem(case, tmp_path):
    directory = shutil.copytree(SAMPLE_PACK_DIR, tmp_path / "pack")
    assets = {"items/study_key.png": b"item art", "scenarios/도장.png": b"scenario art"}
    for file, body in assets.items():
        image = directory / file
        image.parent.mkdir(exist_ok=True)
        image.write_bytes(body)
    data = case.model_dump()
    data.update(scenario_art="도장", cards={
        "key": {"kind": "item", "art": "study_key", "text": "열쇠", "asp": "door_opened."},
        "hall": {"kind": "place", "subject": "hall", "form": "photo", "art": "study_key", "text": "홀", "asp": ""},
        "guest": {"kind": "person", "subject": "n1", "text": "손님", "asp": ""},
        "statement": {"form": "testimony", "speaker": "p2", "text": "진술", "asp": ""},
    })
    data["scenes"][2]["reveals"] = list(data["cards"])
    data["scenes"][2]["line_refs"] = [["card:hall"], ["card:statement"]]
    data["scenes"][3]["reveals"] = []
    pack = load_pack(directory)
    game = Game(StoryCase.model_validate(data), pack)
    app = StoryApp(game, pack)
    assert pack.scenario_art_path("도장") == directory / "scenarios/도장.png"
    assert pack.scenario_art_path("missing") is None
    advance_to(game, "piles")
    scene = act(game, "investigate", pile="scene-2")["state"]
    advance_to(game, "revealed")
    state = app.state()
    fields = [
        {"kind": "item", "name": "key", "description": "열쇠", "image": "/items/study_key"},
        {"kind": "place", "name": "hall", "description": "홀", "subject": "hall", "form": "photo", "image": "/items/study_key"},
        {"kind": "person", "name": "guest", "description": "손님", "subject": "n1"},
        {"kind": "record", "name": "statement", "description": "진술", "speaker": "p2", "form": "testimony"},
    ]
    assert state["evidence"] == state["new_evidence"]
    assert [entry["id"] for entry in state["evidence"]] == state["piles"][0]["cards"]
    assert [{key: value for key, value in entry.items() if key != "id"} for entry in state["evidence"]] == fields
    assert [scene["card_cues"][line["card"]] for line in scene["line_run"]] == [state["evidence"][1], state["evidence"][3]]
    for path, status, body in [
        (state["scenario_art"], 200, assets["scenarios/도장.png"]),
        (state["evidence"][1]["image"], 200, assets["items/study_key.png"]),
        ("/scenarios/missing", 404, None),
        ("/scenarios/../items/study_key", 404, None),
    ]:
        actual, headers, payload = request_http(app, path)
        assert actual == status
        if body is not None:
            assert headers["Content-Type"] == "image/png"
            assert payload == body
    act(game, "next")
    assert app.state()["evidence"] == state["evidence"]
    assert app.state()["new_evidence"] == []


def assert_ending(state, case, status, remaining):
    assert (state["status"], state["phase"], state["step"]) == (status, "finished", "finished")
    assert state["finished"] and not state["paused"] and not state["can_next"] and not state["underway"]
    assert state["remaining_ms"] == remaining
    assert state["selected_word"] is state["line"] is state["line_index"] is state["active_pile"] is None
    assert state["roles"] == [
        {"person": pid, "role": role, "relation": "", "culprit": role != "citizen",
         "night": [], "knows": [], "memo": []}
        for pid, role in case.table.participants.items()
    ]
    assert len(case.outro) == 2 and len(case.reveal) == 3
    outro = [
        {"speaker": speaker, "text": text, "kind": "talk"} for speaker, text in case.outro
    ]
    assert state["outro"] == (outro if status == "won" else [])
    assert state["reveal"] == [
        {"speaker": speaker, "text": text, "kind": "talk"} for speaker, text in case.reveal
    ]


@pytest.mark.parametrize("settle_on", ["snapshot", "pause", "act"])
def test_clock_expiration_rejects_picks(game, clock, settle_on):
    choosing = advance_to(game, "choosing")
    action = {"type": "pick", "version": choosing["version"], "word": "잠겨", "card": None}
    clock.advance(600_000)
    if settle_on != "act":
        assert_ending(getattr(game, settle_on)(), game.case, "lost", 0)
    with pytest.raises(ActionError, match="^time_up$"):
        game.act(action)
    lost = game.snapshot()
    assert_ending(lost, game.case, "lost", 0)
    assert lost["log"] == choosing["log"] and lost["version"] == choosing["version"] + 1
    clock.advance(100)
    assert game.snapshot() == lost
    reset = game.reset()
    assert (reset["status"], reset["remaining_ms"], reset["roles"]) == ("investigating", 600_000, [])


def test_penalty_expires_the_clock_before_any_reply_can_play(game, clock):
    choosing = advance_to(game, "choosing")
    clock.advance(571_000)
    result = pick(game, "발소리")
    assert (result["result"], result["penalty_ms"]) == ("lack", 30_000)
    assert_ending(result["state"], game.case, "lost", 0)
    assert result["state"]["line_run"] == [] and result["state"]["version"] == choosing["version"] + 1


def test_pause_resume_and_timeout_through_http(game, clock, endpoint):
    opening = advance_to(game, "opening")
    assert request(endpoint, "/api/pause", {})[1]["paused"]
    choosing = act(game, "next")["state"]
    assert choosing["paused"]
    assert_clock(game, clock, "running", True, 600_000)
    action = {"type": "pick", "version": choosing["version"], "word": "잠겨", "card": None}
    status, refused = request(endpoint, "/api/act", action)
    assert status == 400 and refused["error"] == "paused"

    for op, paused in [("resume", False), ("pause", True), ("resume", False)]:
        status, state = request(endpoint, f"/api/{op}", {})
        expected = {"version": opening["version"] + 1, "status": "running", "paused": paused,
                    "remaining_ms": 600_000, "phase": "debate", "step": "choosing"}
        assert status == 200
        assert {key: state[key] for key in expected} == expected
    clock.advance(2000)
    status, passed = request(endpoint, "/api/act", action)
    assert status == 200 and passed["state"]["remaining_ms"] == 598_000
    at_card = advance_to(game, "choosing")
    assert at_card["selected_word"] == "잠겨"
    clock.advance(598_000)
    card = {**action, "version": at_card["version"], "card": LOG}
    status, refused = request(endpoint, "/api/act", card)
    assert status == 400 and refused["error"] == "time_up"
    assert_ending(refused["state"], game.case, "lost", 0)
    assert request(endpoint, "/api/shown", {"marks": []})[0] == 400
    status, state = request(endpoint, "/api/reset", {})
    expected = {"version": refused["state"]["version"] + 1, "status": "investigating", "paused": False,
                "remaining_ms": 600_000, "phase": "table", "step": "table"}
    assert status == 200
    assert {key: state[key] for key in expected} == expected
