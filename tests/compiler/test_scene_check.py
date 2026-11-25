import json
from pathlib import Path
import subprocess
import sys

import pytest

from culprit.compiler.scene_check import check_scenes, changed_keys, logic_problem
from culprit.compiler.skeleton import build_skeleton, load_shape


def scene(*lines, before=0, reveals=(), **extra):
    return {"title": "장면", "before_debate": before, "lines": list(lines), "reveals": list(reveals), **extra}


def check(case, cast, host=None):
    shape = load_shape()
    slots = build_skeleton(case, {"b0": "도입과 갈등"}, shape, cast, "진행")
    return check_scenes(case, slots, shape, cast, host=host)


def findings(results, rule, *, skipped=False):
    return [f for f in results if f.rule == rule and f.skipped == skipped]


def test_base_compares_union_of_top_level_keys(case):
    base = {**case, "old": True}
    changed = {**case, "title": "다른 제목", "scenes": [{}], "new": None}
    assert changed_keys(changed, base) == ["new", "old", "title"]


def test_base_detects_card_order_and_json_type_changes(case):
    case["cards"] = {"가": {"from_debate": 0}, "나": {"from_debate": 0}}
    altered = {**case, "cards": dict(reversed(list(case["cards"].items())))}
    assert changed_keys(altered, case) == ["cards"]
    assert changed_keys({"value": True}, {"value": 1}) == ["value"]


@pytest.mark.parametrize(("returncode", "stdout", "ok"), [
    (0, "요약, 실패 0\n", True),
    (0, "실패 0\n실패 1\n", False),
    (0, "확인 안 함 0\n", False),
    (1, "실패 0\n", False),
])
def test_logic_requires_success_status_and_final_summary(monkeypatch, returncode, stdout, ok):
    def run(args, **kwargs):
        assert args[0] == sys.executable
        assert args[-3:-1] == ["-m", "culprit.compiler.check_c2"]
        assert args[-1] == "case.json"
        return subprocess.CompletedProcess(args, returncode, stdout, "")
    monkeypatch.setattr(subprocess, "run", run)
    assert (logic_problem(Path("case.json")) is None) == ok


def test_narrator_run_and_meta_report_line_indexes(case, cast):
    case["scenes"] = [
        scene(["진행", "보드"], ["손님", "말판"], ["", "설명"], ["탐정", "주사위"],
              ["탐정", "말"], ["탐정", "말"], ["탐정", "말"], at_table=True),
        scene(["탐정", "말"], ["진행", "보드"]),
    ]
    result = check(case, cast)
    assert [(f.scene, f.line) for f in findings(result, "서술자")] == [(0, 2)]
    assert [(f.scene, f.line) for f in findings(result, "연속 발언")] == [(0, 6)]
    assert [(f.scene, f.line) for f in findings(result, "극중 메타")] == [(1, 1)]


def test_table_rejects_greetings_and_self_introductions_only_there(case, cast):
    lines = [
        ["진행", "어서 와요. 자리에 앉아 주세요."],
        ["탐정", "안녕~ 명탐정 탐정이야!"],
        ["손님", "제 이름은 손님이에요."],
        ["진행", "다들 잘 부탁해요."],
        ["진행", "시나리오 카드를 읽을게요."],
        ["손님", "잘 부탁할 일이 하나 있어요."],
        ["진행", "탐정이야? 여기로 와요."],
    ]
    case["scenes"] = [scene(*lines, at_table=True), scene(*lines)]
    result = check(case, cast, host="진행")
    assert [(f.scene, f.line) for f in findings(result, "테이블 인사")] == [(0, 0), (0, 1), (0, 3)]
    assert [(f.scene, f.line) for f in findings(result, "테이블 자기소개")] == [(0, 1), (0, 2)]


@pytest.mark.parametrize(("count", "excluded", "included"), [
    (5, ("네 분이 받으세요.", "손님 넷만 와요.", "네 사람은 각자 가요.", "손님 4명도 와요."), "우리 다섯 사람"),
    (7, ("여섯 분이 받으세요.", "손님 여섯만 와요.", "6명이 갔어요."), "우리 일곱 명"),
    (3, ("두 사람이 받으세요.", "손님 둘만 와요.", "2명이 갔어요."), "우리 세 명"),
])
def test_host_guest_count_follows_the_case_table(case, cast, count, excluded, included):
    case["table"] = {"participants": {str(i): "citizen" for i in range(count)}}
    case["scenes"] = [
        scene(*(["진행", text] for text in excluded), at_table=True),
        scene(*(["진행", text] for text in excluded),
              ["탐정", excluded[0]], ["진행", included], ["진행", "잠깐, 4분만 기다려요."]),
    ]
    result = check(case, cast, host="진행")
    assert [(f.scene, f.line) for f in findings(result, "진행자 손님 수")] == [
        (index, i) for index in range(2) for i in range(len(excluded))
    ]


def test_host_report_tone_and_24h_time_rejected(case, cast):
    case["scenes"] = [
        scene(
            ["진행", "어서 오세요."],
            ["탐정", "잘 부탁해."],
            ["진행", "영상이 재생됩니다."],
            ["진행", "저녁 8시예요."],
            ["손님", "20시 2분쯤이었어."],
        ),
    ]
    result = check(case, cast, host="진행")
    assert [(f.scene, f.line) for f in findings(result, "진행자 말투")] == [(0, 2)]
    assert [(f.scene, f.line) for f in findings(result, "시각 표기")] == [(0, 4)]


def test_pacing_presence_discovery_confirm_and_comprehension_roles(case, cast):
    shape = load_shape()
    case["briefing"] += ["신호", "발견"]
    case["cards"] = {"단서": {"from_debate": 0}}
    slots = build_skeleton(
        case,
        {"b0": "도입과 갈등", "b1": "직전 신호", "b2": "발견과 정적"},
        shape, cast, "진행",
    )
    intro_lines = [[cast[i % len(cast)], "가" * (shape["max_line_chars"] + 5) if i == 0 else "말"] for i in range(6)]
    signal_lines = [["탐정", "말"], ["손님", "방 밖 발언"]] + [["진행", "말"]] * 7
    disc_lines = [["탐정", "주인님?"], ["진행", "조용해요."], ["진행", "숨진 주인을 봐요."]] + [
        [cast[i % len(cast)], "쓰러졌어"] for i in range(15)
    ]
    disc_refs = [[], [], ["b2"]] + [[] for _ in range(15)]
    ev_lines = [[cast[i % len(cast)], "말"] for i in range(11)]
    ev_refs = [["card:단서"], ["card:단서"], ["card:단서"], [], [], [], [], [], [], [], []]
    ev_roles = ["fact", "fact", "fact", "banter", "banter", "banter", "banter", "banter", "banter", "banter", "banter"]
    case["scenes"] = [
        scene(*intro_lines, slot=slots[0]["id"], line_refs=[["b0"]] * len(intro_lines)),
        scene(*signal_lines, slot=slots[2]["id"], line_refs=[["b1"]] + [[]] * 8),
        scene(*disc_lines, slot=slots[3]["id"], line_refs=disc_refs),
        scene(*ev_lines, slot=slots[4]["id"], reveals=["단서"], line_refs=ev_refs, line_roles=ev_roles),
    ]
    result = check_scenes(case, slots, shape, cast, host="진행")
    assert findings(result, "장면 길이")[0].scene == 0
    assert [(f.scene, f.line) for f in findings(result, "말풍선 길이")] == [(0, 0)]
    assert [(f.scene, f.line) for f in findings(result, "장면 참석자")] == [(1, 1)]
    assert [(f.scene, f.line) for f in findings(result, "발견 접근")] == [(2, 2)]
    assert [f.scene for f in findings(result, "발견 확인")] == [2]
    assert [(f.scene, f.line) for f in findings(result, "호흡 밀도")] == [(3, 2)]
    assert len(findings(result, "이해 흐름")) == 3


def test_cast_share_includes_absent_speakers(case, cast):
    case["scenes"] = [scene(["탐정", "말"], ["진행", "말"])]
    assert [f.message.split()[0] for f in findings(check(case, cast), "발언 비중")] == ["손님"]


def test_reveal_deadline_and_fallback_name_leaks(case, cast):
    case["cards"] = {"늦은 카드": {"from_debate": 0}, "제때 카드": {"from_debate": 1}}
    case["scenes"] = [
        scene(["진행", "늦은 카드와 제때 카드"], reveals=["제때 카드"]),
        scene(["손님", "늦은 카드"], before=1, reveals=["늦은 카드"]),
        scene(["탐정", "늦은 카드"], before=1),
    ]
    result = check(case, cast)
    assert findings(result, "카드 공개")[0].scene == 1
    assert [(f.scene, f.line) for f in findings(result, "카드 이름 누설")] == [(0, 0)]
    assert findings(result, "참조 누설", skipped=True)
    assert findings(result, "사실 커버리지", skipped=True)
    assert findings(result, "발견 충격", skipped=True)


def test_checked_refs_use_actual_reveals(case, cast):
    case["cards"] = {"지금": {"from_debate": 0}, "다음": {"from_debate": 1}}
    case["scenes"] = [
        scene(["진행", "말"], ["탐정", "말"], line_refs=[["b0"], ["card:다음"]]),
        scene(["손님", "말"], reveals=["지금"], line_refs=[["card:지금"]]),
        scene(["진행", "말"], reveals=["다음"], before=1, line_refs=[["card:지금", "card:다음"]]),
    ]
    result = check(case, cast)
    assert [(f.scene, f.line, f.message) for f in findings(result, "참조 누설")] == [
        (0, 1, "card:다음"),
    ]
    assert not findings(result, "사실 커버리지")


def test_coverage_fails_for_late_refs_and_passes_earlier_refs(case, cast):
    shape = load_shape()
    slots = build_skeleton(case, {"b0": "도입과 갈등"}, shape, cast, "진행")
    case["cards"] = {"증거": {"from_debate": 0}}
    case["scenes"] = [
        scene(["진행", "말"], slot=slots[0]["id"], line_refs=[[]]),
        scene(["탐정", "말"], reveals=["증거"], line_refs=[[]]),
        scene(["손님", "말"], line_refs=[["b0", "card:증거"]]),
    ]
    assert len(findings(check(case, cast), "사실 커버리지")) == 2
    case["scenes"][0]["line_refs"][0] = ["b0"]
    case["scenes"][1]["line_refs"][0] = ["card:증거"]
    assert not findings(check(case, cast), "사실 커버리지")


def test_partial_metadata_does_not_silently_pass(case, cast):
    case["scenes"] = [
        scene(["진행", "말"]),
        scene(["탐정", "말"], ["손님", "말"], line_refs=[[], []]),
    ]
    result = check(case, cast)
    assert findings(result, "사실 커버리지", skipped=True)
    assert findings(result, "참조 누설", skipped=True)
    assert findings(result, "발견 충격", skipped=True)


@pytest.mark.parametrize(("new_line", "fails"), [(2, False), (5, True), (11, True), (16, False)])
def test_discovery_shock_uses_legal_part_lengths(case, cast, new_line, fails):
    shape = load_shape()
    slots = build_skeleton(case, {"b0": "도입과 갈등"}, shape, cast, "진행")
    case["briefing"].append("발견")
    refs = [[] for _ in range(21)]
    refs[5].append("b0")
    refs[new_line].append("b1")
    case["scenes"] = [
        scene(["진행", "말"], slot=slots[0]["id"], line_refs=[["b0"]]),
        scene(*([cast[index % len(cast)], "돌아가셨어" if index == 6 else "말"] for index in range(len(refs))),
              slot=slots[3]["id"], line_refs=refs),
    ]
    slots = build_skeleton(case, {"b0": "도입과 갈등", "b1": "발견과 정적"}, shape, cast, "진행")
    result = check_scenes(case, slots, shape, cast)
    assert bool(findings(result, "발견 충격")) is fails


def test_malformed_optional_metadata_is_reported(case, cast):
    case["scenes"] = [scene(["진행", "말"], slot="없는 슬롯", line_refs="b0")]
    result = check(case, cast)
    assert findings(result, "슬롯")
    assert findings(result, "참조 형식")


def test_testimony_requires_present_witness_to_state_own_card(case, cast, tmp_path):
    (tmp_path / "pack.json").write_text(json.dumps({"people": [{"id": "guest", "role": "cast"}]}))
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "guest.json").write_text(json.dumps({"short_name": "손님"}))
    shape = load_shape(pack_dir=tmp_path)
    case["briefing"] = []
    case["cards"] = {"복도 진술": {"from_debate": 1, "kind": "record", "speaker": "guest"}}
    case["scenes"] = [scene(
        ["진행", "저녁에 복도를 지나갔다고 해요."],
        ["손님", "그것도 봤는지 궁금해."],
        ["진행", "그때 문은 닫혀 있었대요."],
        ["탐정", "아까 정원에도 사람이 있었다고 해요."],
        before=1, reveals=["복도 진술"], line_refs=[["card:복도 진술"], [], ["card:복도 진술"], []],
    )]
    result = check_scenes(case, [], shape, cast)
    assert [(f.rule, f.scene, f.line) for f in result] == [
        ("진술 전언", 0, 0), ("진술 화자", 0, 1), ("진술 전언", 0, 2), ("진술 화자", 0, None),
    ]


@pytest.mark.parametrize("missing_pack", [False, True])
def test_first_person_testimony_passes(case, cast, tmp_path, missing_pack):
    shape = load_shape()
    if missing_pack:
        shape["pack"] = tmp_path / "missing"
    else:
        del shape["pack"]
    case["briefing"] = []
    case["cards"] = {"복도 진술": {"from_debate": 1, "kind": "record", "speaker": "손님"}}
    case["scenes"] = [scene(
        ["진행", "저녁에 어디에 계셨어요?"],
        ["손님", "저는 저녁에 복도를 지나갔어요."],
        ["탐정", "그때 문은 열려 있었어?"],
        ["손님", "아뇨, 제가 지나갈 때는 닫혀 있었어요."],
        ["손님", "탐정님도 닫힌 문을 봤는지 궁금해요."],
        before=1, reveals=["복도 진술"], line_refs=[[], ["card:복도 진술"], [], ["card:복도 진술"], []],
    )]
    assert check_scenes(case, [], shape, cast) == []


@pytest.mark.parametrize("present", [None, ["진행", "탐정"]])
def test_unannotated_testimony_respects_slot_presence(case, cast, present):
    shape = load_shape()
    case["briefing"] = []
    case["cards"] = {"복도 진술": {"from_debate": 1, "kind": "record", "speaker": "손님"}}
    slot = {"id": "d1-0", "before_debate": 1, "kind": "증거 확인", "parts": [], "min_lines": 0,
            "introduce": ["card:복도 진술"]}
    if present is not None:
        slot["present"] = present
    case["scenes"] = [scene(
        ["진행", "저녁에 복도를 지나갔다고 해요."], ["탐정", "그때 문은 열려 있었어?"],
        before=1, reveals=["복도 진술"], slot=slot["id"],
    )]
    result = check_scenes(case, [slot], shape, cast)
    assert bool(findings(result, "진술 화자")) is (present is None)
    assert bool(findings(result, "진술 전언")) is (present is None)
    if present is None:
        case["scenes"][0]["lines"] = [["손님", "제가 저녁에 복도를 지나갔어요."]]
        result = check_scenes(case, [slot], shape, cast)
        assert not findings(result, "진술 화자")
        assert not findings(result, "진술 전언")
