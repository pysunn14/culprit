import json

import pytest

from culprit.compiler import repair_lines
from culprit.compiler.case_v2_checks import card_titles
from .compare import comparison
from culprit.compiler.scene_check import Finding, check_scenes
from culprit.compiler.scene_prompt import section_prompt
from culprit.compiler.skeleton import build_skeleton, load_shape
from culprit.compiler.write_scenes import draft_scenes, list_slots, select_slots


@pytest.fixture
def titled_case(case, cast):
    case["table"] = {"start_room": "hall", "participants": {}}
    case["cards"] = {
        "c1": {"title": "봉인 일지", "text": "봉인을 직접 확인했다.", "kind": "record", "speaker": "손님",
               "room": "hall", "from_debate": 0},
        "c2": {"title": "창문 사진", "text": "창문에 빗금이 있다.", "room": "archive", "from_debate": 0},
    }
    case["roles"] = {"b0": "card:봉인 일지"}
    case["exposes_by_role"] = {"card:c1": ["sealed"], "card:창문 사진": ["marked"]}
    case["premise_glosses"] = {"sealed": "봉인돼 있었다.", "marked": "빗금이 남았다."}
    shape = load_shape()
    shape.update(v2=True, board_rooms={"hall": "홀", "archive": "보관실"}, people_names=cast,
                 line_bounds={shape["evidence_kind"]: (6, 10), shape["stakes_kind"]: (8, 12)})
    slots = build_skeleton(case, case["roles"], shape, cast, "진행")
    evidence = [slot for slot in slots if slot["reveals"]]
    return case, shape, evidence


def test_skeleton_and_prompt_use_id_tags_with_korean_titles(titled_case):
    case, shape, (first, second) = titled_case
    assert first["reveals"] == ["c1"]
    assert first["introduce"] == ["b0", "card:c1", "sealed"]
    assert first["forbidden"] == ["card:c2"]
    assert second["introduce"] == ["card:c2", "marked"]
    assert second["known"] == first["introduce"]
    instructions, encoded = section_prompt(case, "수사", [first], shape, {}, []).split("\n\n{", 1)
    data = json.loads("{" + encoded)
    assert "card:c1" in instructions
    assert "자연스러운 한국어" in instructions
    assert data["cards"] == {"c1": {"text": "봉인을 직접 확인했다.", "title": "봉인 일지", "ref": "card:c1",
                                      "kind": "record", "speaker": "손님"}}
    assert data["card_titles"] == {"card:c2": "창문 사진"}
    assert "창문에 빗금이 있다" not in encoded


@pytest.mark.parametrize("reveal", ["c1", "봉인 일지"])
def test_scene_validation_and_drafting_resolve_card_references(titled_case, cast, reveal):
    case, shape, (slot, _) = titled_case
    lines = [
        ("손님", "fact", "제가 봉인을 직접 확인했어요.", ["b0", f"card:{reveal}", "sealed"]),
        ("탐정", "question", "직접 봤어?", []),
        ("손님", "meaning", "눈으로 봤어요.", []),
        ("진행", "meaning", "잘 들었어요.", []),
        ("탐정", "banter", "이상하네.", []),
        ("진행", "handoff", "다른 흔적도 살펴봐요.", []),
    ]
    response = {"slot": slot["id"], "title": "일지를 확인하다", "reveals": [reveal], "turns": [
        {"speaker": speaker, "role": role, "text": text, "refs": refs, "effect": None}
        for speaker, role, text, refs in lines
    ]}
    raw, problems = draft_scenes({"scenes": [response]}, [slot])
    assert not problems
    assert not check_scenes({**case, "scenes": list(raw.values())}, [slot], shape, cast, host="진행", earlier=[])
    drafts, problems = draft_scenes({"scenes": [response]}, [slot], card_titles(case["cards"]))
    assert not problems
    assert drafts[slot["id"]]["reveals"] == ["c1"]
    assert drafts[slot["id"]]["line_refs"][0] == ["b0", "card:c1", "sealed"]
    assert drafts[slot["id"]]["place"] == "홀"


def test_name_leak_and_wrong_room_diagnostics_use_title(titled_case, cast):
    case, shape, (first, second) = titled_case
    case["scenes"] = [
        {"slot": first["id"], "title": "홀", "before_debate": 0, "reveals": ["봉인 일지"],
         "lines": [["손님", "창문 사진을 보자."], ["탐정", "c2라는 표기인가?"]],
         "pile": {"room": second["pile"]["room"]}, "place": second["place"], "time_label": "수사 중"},
    ]
    findings = check_scenes(case, [first, second], shape, cast, host="진행", earlier=[])
    assert [(f.line, f.message) for f in findings if f.rule == "카드 이름 누설"] == [(0, "창문 사진")]
    assert [f.message for f in findings if f.rule == "말판 방"] == ["'봉인 일지' 카드의 room과 pile.room이 다름"]
    case["scenes"][0]["line_refs"] = [["card:창문 사진"], []]
    findings = check_scenes(case, [first, second], shape, cast, host="진행", earlier=[])
    assert [(f.line, f.message) for f in findings if f.rule == "참조 누설"] == [(0, "창문 사진 (card:c2)")]


def test_select_slots_prefers_a_card_key_to_title_and_requires_unique_alias():
    slots = [
        {"id": "d0-0", "reveals": ["c1"], "introduce": ["card:c1"]},
        {"id": "d0-1", "reveals": ["c2"], "introduce": ["card:c2"]},
    ]
    assert select_slots(slots, ["card:c2"], {"c1": "c2", "c2": "창문 사진"}) == {"d0-1"}
    assert select_slots(slots, ["card:창문 사진"], {"c1": "c2", "c2": "창문 사진"}) == {"d0-1"}
    with pytest.raises(ValueError, match="같은 제목"):
        select_slots(slots, ["card:같은 제목"], {"c1": "같은 제목", "c2": "같은 제목"})


def test_compare_and_list_show_card_titles(titled_case, capsys):
    case, _, (slot, _) = titled_case
    case["scenes"] = [{"slot": slot["id"], "title": "확인", "before_debate": 0, "reveals": ["봉인 일지"],
                       "lines": [["손님", "봉인을 봤어."]], "line_refs": [["card:봉인 일지"]]}]
    report = comparison(case, [slot])
    assert "카드 봉인 일지" in report and "공개 봉인 일지" in report
    assert "c1" not in report and "카드 묶음이나 순서" not in report
    list_slots({"수사": [slot]}, card_titles(case["cards"]))
    assert "reveals=봉인 일지" in capsys.readouterr().out


def test_repair_prompt_looks_up_legacy_title_ref_in_id_keyed_deck(titled_case, monkeypatch):
    case, shape, _ = titled_case
    case["scenes"] = [{"lines": [["손님", "봉인을 봤어."]], "line_refs": [["card:봉인 일지"]]}]
    monkeypatch.setattr(repair_lines, "board_connections", lambda _: {})
    prompt = repair_lines.repair_prompt(case, {(0, 0): [Finding("말풍선", 0, 0, "줄임")]}, shape,
                                       {"host": "진행"}, "")
    data = json.loads(prompt.split("\n\n", 1)[1])
    assert data["reference_text"] == {"card:봉인 일지": "봉인을 직접 확인했다."}
    assert data["card_titles"] == {"card:봉인 일지": "봉인 일지"}
