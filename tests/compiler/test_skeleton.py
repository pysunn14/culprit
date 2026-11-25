import pytest

from culprit.compiler.skeleton import build_skeleton, format_clock_label, load_cast, load_shape
from .test_check_c2_v2 import PACK, logic, pack


def test_intro_order_parts_frame_and_stakes(case, cast):
    shape = load_shape()
    slots = build_skeleton(case, {"b0": "도입과 갈등"}, shape, cast, "진행")
    assert [slot["kind"] for slot in slots] == [
        "도입과 갈등", "준비와 이동", "직전 신호", "발견과 정적", "증거 확인",
    ]
    assert [slot["at_table"] for slot in slots] == [True, False, False, False, False]
    assert slots[0]["stakes"] == ["손님"]
    assert all(len(slot["stakes"]) == 0 for slot in slots[1:])
    assert slots[0]["present"] == cast
    assert slots[2]["present"] == ["탐정", "진행"]
    assert slots[-1]["next_focus"]["type"] == "debate"
    assert [(p["name"], p["lines"]) for p in slots[3]["parts"]] == [
        ("접근", [3, 5]), ("발견과 충격", [6, 12]), ("첫 이상한 점", [4, 8]),
    ]
    assert slots[3]["parts"][1]["allow_new_facts"] is False
    assert slots[0]["min_lines"] == 14
    assert slots[3]["min_lines"] == 13
    assert slots[0]["introduce"] == ["b0"]
    assert slots[1]["known"] == ["b0"]
    assert [slot["last_speaker"] for slot in slots] == [None] * 4 + ["손님"]
    assert slots[0]["facts_per_scene"] == [1, 1]
    assert slots[0]["detective_thoughts_per_scene"] == [0, 2]


def test_evidence_order_budget_deadlines_and_forbidden_ids(case, cast):
    case["cards"] = {
        name: {"from_debate": stage}
        for name, stage in [("가", 0), ("나", 1), ("다", 0), ("라", 0), ("마", 1)]
    }
    slots = build_skeleton(case, {"b0": "증거 확인"}, load_shape(), cast, "진행")
    evidence = [slot for slot in slots if slot["kind"] == "증거 확인"]
    assert len({slot["id"] for slot in slots}) == len(slots)
    assert [s["reveals"] for s in evidence] == [["가"], ["다"], ["라"], ["나"], ["마"]]
    assert [s["before_debate"] for s in evidence] == [0, 0, 0, 1, 1]
    assert evidence[0]["introduce"] == ["b0", "card:가"]
    assert evidence[1]["known"] == ["b0", "card:가"]
    assert set(evidence[0]["forbidden"]) == {"card:나", "card:다", "card:라", "card:마"}
    assert evidence[-1]["forbidden"] == []
    assert [s["last_speaker"] for s in evidence] == [None, None, "손님", None, "진행"]


def test_card_targeted_briefing_and_structured_role_entry(case, cast):
    case["briefing"].append("신호")
    case["cards"] = {
        "첫 카드": {"from_debate": 0},
        "둘째 카드": {"from_debate": 0},
    }
    roles = {
        "b0": "card:둘째 카드",
        "b1": {"role": "직전 신호", "place": "안내석", "present": ["player", "host"]},
    }
    slots = build_skeleton(case, roles, load_shape(), cast, "진행")
    evidence = [slot for slot in slots if slot["kind"] == "증거 확인"]
    signal = next(slot for slot in slots if slot["kind"] == "직전 신호")
    assert signal["place"] == "안내석"
    assert signal["present"] == ["탐정", "진행"]
    assert evidence[0]["introduce"] == ["card:첫 카드"]
    assert evidence[1]["introduce"] == ["b0", "card:둘째 카드"]


def test_briefing_splits_consecutively_in_paragraph_order(case, cast):
    case["briefing"] *= 5
    roles = dict.fromkeys(["b4", "b0", "b2"], "준비와 이동")
    roles.update(b1="직전 신호", b3="직전 신호")
    slots = build_skeleton(case, roles, load_shape(), cast, "진행")
    assert [(slot["kind"], slot["introduce"]) for slot in slots if slot["introduce"]] == [
        ("준비와 이동", ["b0"]), ("준비와 이동", ["b2"]), ("준비와 이동", ["b4"]),
        ("직전 신호", ["b1"]), ("직전 신호", ["b3"]),
    ]


@pytest.mark.parametrize("roles", [
    [], {}, {"b0": "없는 역할"}, {"b0": "card:없는 카드"}, {"b0": "도입과 갈등", "b1": "도입과 갈등"},
    {"b0": {"role": "직전 신호", "present": ["없는사람"]}},
])
def test_roles_must_cover_exactly_the_briefing(case, cast, roles):
    with pytest.raises(ValueError):
        build_skeleton(case, roles, load_shape(), cast, "진행")


def test_unplayable_card_deadline_rejected(case, cast):
    case["cards"]["카드"] = {"from_debate": len(case["debates"])}
    with pytest.raises(ValueError, match="from_debate"):
        build_skeleton(case, {"b0": "도입과 갈등"}, load_shape(), cast, "진행")


def test_intertitle_metadata_follows_briefing_and_keeps_first_roleplay_place(case, cast):
    from culprit.compiler.skeleton import scene_intertitle

    case["briefing"] = [
        "19시 50분, 문서철을 배부했다.",
        "19시 51분, 배부대에 공용 철을 뒀다.",
        "20시 3분, 전화가 왔다. 20시 6분까지 자리를 지켰다.",
        "20시 4분 무렵 입구 영상에 형체가 찍혔다.",
    ]
    case["cards"] = {"영상": {"from_debate": 0}}
    roles = {
        "b0": {"role": "도입과 갈등", "place": "배부대"},
        "b1": {"role": "준비와 이동", "place": "배부대"},
        "b2": {"role": "직전 신호", "place": "안내석"},
        "b3": {"role": "card:영상", "place": "서고 입구"},
    }
    slots = build_skeleton(case, roles, load_shape(), cast, "진행")
    assert slots[1]["place"] == "배부대"
    assert [scene_intertitle(slot) for slot in slots] == [
        {"time_label": "저녁 7시 50분", "place": "배부대"},
        {"time_label": "저녁 7시 51분", "place": "배부대"},
        {"time_label": "저녁 8시 3분", "place": "안내석"},
        {},
        {"time_label": "저녁 8시 4분 무렵", "place": "서고 입구"},
    ]


@pytest.mark.parametrize(("clock", "label"), [
    ("00:00", "오전 12시"), ("09:05", "오전 9시 5분"), ("12:00", "오후 12시"),
    ("17:30", "오후 5시 반"), ("18:00", "저녁 6시"), ("23:59", "저녁 11시 59분"),
])
def test_format_clock_label(clock, label):
    assert format_clock_label(clock) == label


@pytest.mark.parametrize(("table_briefing", "table_label"), [
    ("낭독회를 연다.", "사건 당일"), ("16시 30분, 낭독회를 연다.", "오후 4시 반"),
])
def test_v2_intro_times_use_earliest_matching_chronicle_time(logic, table_briefing, table_label):
    shape = load_shape(v2=True, pack_dir=PACK)
    cast, host = load_cast(shape)
    logic["briefing"][0] = table_briefing
    logic["briefing"][1] = "손님들은 온실로 향했다."
    logic["briefing"][3] = "주인님이 쓰러진 채 발견된다."
    logic["briefing"].append("06시 0분, 코트를 걸었다.")
    logic["roles"]["b4"] = f"card:{next(iter(logic['cards']))}"
    logic["chronicle"] = [
        {"time": time, "source": source, "after_scene": after_scene}
        for time, source, after_scene in [
            ("07:00", "scene", 0),
            ("20:38", "scene", 1), ("20:32", "scene", 1),
            ("02:00", "card", 1), ("01:00", "debate", 1), ("00:60", "scene", 1),
            ("19:00", "scene", 2),
            ("20:51", "scene", 3), ("발견 직후", "scene", 3),
            ("08:30", "scene", 4),
        ]
    ]

    slots = build_skeleton(logic, logic["roles"], shape, cast, host)

    assert [slot["time_label"] for slot in slots if not slot.get("pile")] == [
        table_label, "저녁 8시 32분", "저녁 7시 10분", "저녁 8시 51분",
    ]
    assert {slot["time_label"] for slot in slots if slot.get("pile")} == {"수사 중"}
