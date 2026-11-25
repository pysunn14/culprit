import json

import pytest

from culprit.compiler.scene_check import check_scenes
from culprit.compiler.scene_prompt import section_prompt
from culprit.compiler.skeleton import build_skeleton, load_shape
from culprit.compiler.write_scenes import draft_scenes


@pytest.fixture
def planned_case(case, cast):
    shape = load_shape()
    case["cards"] = {
        "출입 기록": {"from_debate": 0, "text": "문을 열었던 시각이 적혀 있다."},
        "수리 명세": {"from_debate": 1, "text": "스위치 교체 시각이 적혀 있다."},
    }
    case["roles"] = {"b0": {"role": "준비와 이동", "exposes": ["locked(stairs)"]}}
    case["exposes_by_role"] = {"card:출입 기록": ["clock_stopped"]}
    case["exposes_by_slot"] = {"d1-0": [{"atom": "power_off", "gloss": "복도 전원이 끊겼다."}]}
    case["premise_glosses"] = {
        "locked(stairs)": "계단 문은 잠겨 있다.",
        "clock_stopped": "출입 기록에 쓰인 시계는 멈춰 있었다.",
    }
    slots = build_skeleton(case, case["roles"], shape, cast, "진행")
    return case, shape, slots


def test_skeleton_and_prompt_expose_only_the_planned_facts(planned_case):
    case, shape, slots = planned_case
    intro = slots[1]
    evidence = next(slot for slot in slots if slot["reveals"] == ["출입 기록"])
    later = slots[-1]
    assert intro["exposes"] == ["locked(stairs)"]
    assert intro["expose_glosses"] == {"locked(stairs)": "계단 문은 잠겨 있다."}
    assert "locked(stairs)" in intro["introduce"]
    assert evidence["exposes"] == ["clock_stopped"]
    assert "clock_stopped" not in intro["known"]
    assert "locked(stairs)" in evidence["known"]
    assert later["exposes"] == ["power_off"]
    assert "clock_stopped" in later["known"]
    assert "power_off" not in evidence["known"]

    prompt = section_prompt(case, "intro", [intro], shape, {}, [])
    instructions, payload = prompt.split("\n\n{", 1)
    assert "자연스러운 대사로 말하거나" in instructions
    assert "fact 줄의 refs에 전제 ID" in instructions
    assert json.loads("{" + payload)["slots"][0]["expose_glosses"] == intro["expose_glosses"]
    assert "clock_stopped" not in prompt
    assert "복도 전원이 끊겼다" not in prompt


def test_exposes_follow_card_role_assignments_and_inline_descriptions(planned_case, cast):
    case, shape, _ = planned_case
    case["roles"]["b0"] = {
        "role": "card:출입 기록", "exposes": [{"atom": "sealed", "gloss": "기록은 봉인돼 있었다."}],
    }
    case["cards"]["출입 기록"]["exposes"] = [{"atom": "door_open", "gloss": "문이 열린 적이 있다."}]
    slots = build_skeleton(case, case["roles"], shape, cast, "진행")
    evidence = next(slot for slot in slots if slot["reveals"] == ["출입 기록"])
    assert evidence["exposes"] == ["clock_stopped", "sealed", "door_open"]
    assert "b0" in evidence["introduce"]
    assert "exposes" not in slots[1]


@pytest.mark.parametrize(("mapping", "message"), [
    ({"d9-0": ["clock_stopped"]}, "장면을 하나로 확정"),
    ({"증거 확인": ["clock_stopped"]}, "장면을 하나로 확정"),
    ({"d1-0": ["missing_gloss"]}, "한국어 설명 필요"),
])
def test_reject_invalid_exposure_plan(planned_case, cast, mapping, message):
    case, shape, _ = planned_case
    case["exposes_by_slot"] = mapping
    with pytest.raises(ValueError, match=message):
        build_skeleton(case, case["roles"], shape, cast, "진행")


def test_scene_output_and_check_use_the_slot_reveal_plan(planned_case, cast):
    case, shape, slots = planned_case
    assigned, unassigned = slots[1:3]
    assert "exposes" not in unassigned
    responses = [
        {"slot": slot["id"], "title": "준비", "reveals": [], "exposes": ["invented"], "turns": [
            {"speaker": "탐정", "role": "fact", "text": "계단 문은 잠겼어.", "refs": ["locked(stairs)"], "effect": None},
        ]} for slot in (assigned, unassigned)
    ]
    drafts, errors = draft_scenes({"scenes": responses}, (assigned, unassigned))
    assert not errors
    scene = drafts[assigned["id"]]
    assert scene["exposes"] == assigned["exposes"]
    assert scene["exposes"] is not assigned["exposes"]
    assert "exposes" not in drafts[unassigned["id"]]

    def exposure_findings(*scenes):
        return [finding for finding in check_scenes({**case, "scenes": list(scenes)}, slots, shape, cast, earlier=[])
                if finding.rule in {"전제 공개", "전제 누설"}]

    assert not exposure_findings(scene)
    assert exposure_findings({**scene, "exposes": []})[0].rule == "전제 공개"
    assert "fact 대사 필요" in str(exposure_findings({**scene, "line_roles": ["banter"]})[0])
    assert "fact 대사 필요" in str(exposure_findings({**scene, "lines": [["탐정", ""]]})[0])
    early = {**drafts[unassigned["id"]], "slot": slots[0]["id"]}
    assert exposure_findings(early, scene)[0].rule == "전제 누설"
