import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from culprit.pack import load_pack

PACK = Path(__file__).resolve().parents[2] / "content" / "manor"


@pytest.fixture
def pack():
    return load_pack(PACK)


@pytest.fixture
def logic(pack):
    player = next(p.short_name for p in pack.people if p.id == pack.table_setting.player)
    cast = [p for p in pack.people if p.role == "cast" and p.short_name != player]
    rooms = [r.id for r in pack.places[:4]]
    titles = ["오래된 코트", "진열장 열쇠", "모임 사진", "접힌 봉투", "낡은 탁자", "손님 명단", "방문 기록"]
    kinds = ["item", "item", "record", "record", "place", "person", "record"]
    art = next(item.id for item in pack.items if pack.item_image_path(item.id))
    cards = {
        title: {
            "from_debate": 0, "room": rooms[i % 4], "kind": kind, "text": "표면에 작은 자국이 보인다.",
            "asp": f":- not mark({i},new)." if i < 3 else f"note({i}).",
            "art": art if kind == "item" else None,
            "subject": rooms[0] if kind == "place" else cast[0].id if kind == "person" else None,
            "speaker": cast[0].id if kind == "record" else None,
        }
        for i, (title, kind) in enumerate(zip(titles, kinds, strict=True))
    }
    debates = []
    for i, word in enumerate(["안감", "손잡이", "발자국"]):
        def link(speaker, word, claim, counter, expect, block):
            return {
                "speaker": speaker, "word": word, "line": f"{word}, 내가 확인했어.", "claim": claim,
                "counter": {"text": "흔적은 새로 생겼다.", "asp": counter, "type": "증거"},
                "expect": expect, "block": block, "form": "관찰", "why_blocked": "", "break_note": "",
            }

        debates.append({
            "agenda": "그때 무슨 일이 있었지?", "speaker": cast[i].short_name,
            "opens": "다른 쪽도 살펴보자." if i < 2 else "",
            "links": [
                link(cast[i].short_name, word, f":- not mark({i},old).", f":- mark({i},old).", "break", None),
                link(cast[(i + 1) % len(cast)].short_name, "비밀", ":- not choice.", ":- choice.", "block", "lack"),
                link(cast[i].short_name, "표식", f":- not mark({i},new).", f":- mark({i},new).", "block", "backed"),
            ],
        })
    briefing = ["저택 주인은 정원에서 낭독회를 연다.", "18시 30분, 손님들은 온실로 향했다.",
                "19시 10분, 창문이 덜컥거렸다.", "19시 20분, 주인이 쓰러진 채 발견된다."]
    return {
        "title": "닫힌 창문", "player": player, "scenario_art": None,
        "table": {
            "participants": {p.id: "murderer" if p == cast[-1] else "citizen" for p in pack.people if p.role == "cast"},
            "start_room": rooms[0], "trial": {"time_budget_s": 900, "penalty_s": 0},
        },
        "core": "index(0..2). 1 { mark(I,old); mark(I,new) } 1 :- index(I). { choice; extra }.",
        "open": "", "rules": {"visible": {"asp": "visible(I) :- mark(I,new)."}},
        "readings": {"optional": {"asp": ":- extra."}}, "truth": ["mark(0,new)", "mark(1,new)", "mark(2,new)"],
        "briefing": briefing,
        "roles": {f"b{i}": {"role": kind, "place": rooms[i], "present": "all"} for i, kind in enumerate(
            ["도입과 갈등", "준비와 이동", "직전 신호", "발견과 정적"]
        )},
        "cards": cards, "debates": debates,
    }


@pytest.fixture
def trial(logic):
    case = copy.deepcopy(logic)
    player, other = case["player"], case["debates"][0]["speaker"]
    warmup = [[other, "모두 모였어."], [player, "확인할 게 있어."]]
    retreat = [[player, "내 생각은 달라."], [other, "그렇게 볼 근거가 없잖아."],
               [player, "그 말은 거둘게."]]
    case.update(opening=warmup, outro=warmup, reveal=warmup)
    for debate in case["debates"]:
        debate.update(bridge=warmup, loop_lines=[[player, "(어딘가 어긋난다.)"]])
        for link in debate["links"]:
            link["reactions"] = [[other, "거기서부터 살펴볼까?"]]
            if link["expect"] == "break":
                link.update(lead=warmup, right=warmup, wrong_card=retreat)
            else:
                link["rebuttal"] = retreat
    return copy.deepcopy(case)


def test_logic_export(logic):
    from culprit.compiler.check_c2 import check_case

    assert check_case(logic, stage="logic", v2=True, pack_dir=PACK) == []


@pytest.mark.parametrize(("pin", "invalid_field"), [
    (None, None),
    ({"room": "hall", "people": ["p4", "p5", "n1"]}, None),
    ({"room": "missing", "people": ["p4"]}, "room"),
    ({"room": "hall", "people": ["missing"]}, "people"),
    ({"room": "hall", "people": []}, "people"),
    ({"room": "hall", "people": "p4"}, "people"),
    ({"room": "hall", "people": [{}]}, "people"),
    ({"people": ["p4"]}, "room"),
    ("hall", "map_pin"),
])
def test_card_map_pin_contract(logic, pack, pin, invalid_field):
    from culprit.compiler.case_v2_checks import check_cards

    title = "낡은 탁자"
    logic["cards"][title]["asp"] = "at(p4,hall). at(p5,hall). at(n1,hall)."
    logic["cards"][title]["map_pin"] = pin
    failures = check_cards(logic["cards"], pack)
    if invalid_field:
        assert len(failures) == 1
        path = "map_pin" if invalid_field == "map_pin" else f"map_pin.{invalid_field}"
        assert failures[0].startswith((f"cards[{title!r}].{path}:", f"cards[{title!r}].{path}."))
    else:
        assert failures == []


def test_card_map_pin_rejects_people_absent_from_asp(logic, pack):
    from culprit.compiler.case_v2_checks import check_cards

    title = "낡은 탁자"
    logic["cards"][title]["asp"] = "surface_scratch."
    logic["cards"][title]["map_pin"] = {"room": "hall", "people": ["n1"]}
    failures = check_cards(logic["cards"], pack)
    assert any("카드 ASP에 없는 인물 표시" in item for item in failures), failures


def test_cli_legacy_composite_case():
    result = subprocess.run(
        [sys.executable, "-m", "culprit.compiler.check_c2", str(PACK.with_name("sample") / "story.json")],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().endswith("실패 0")


def test_cli_v2_logic_then_full(logic, tmp_path):
    path = tmp_path / "logic.json"
    path.write_text(json.dumps(logic, ensure_ascii=False))
    command = [sys.executable, "-m", "culprit.compiler.check_c2", str(path), "--v2", "--pack", str(PACK)]
    good = subprocess.run([*command, "--stage", "logic"], capture_output=True, text=True)
    assert good.returncode == 0, good.stdout + good.stderr
    bad = subprocess.run([*command, "--stage", "full"], capture_output=True, text=True)
    assert bad.returncode == 1 and "FAIL opening:" in bad.stdout


def set_value(case, path, value):
    *parents, key = path
    owner = case
    for part in parents:
        owner = owner[part]
    owner[key] = value


@pytest.mark.parametrize(("path", "value", "expected"), [
    (("open",), ":-.", "사건 전체가 모순"),
    (("briefing",), [], "briefing"),
    (("debates", 1, "speaker"), "보라", "토론 발언자가 겹침"),
    (("debates", 0, "speaker"), "아린", "플레이어 아린가 토론 발언자"),
    (("debates", 0, "links", 0, "form"), "결론", "결론 고리가 깨지는 고리"),
    (("debates", 0, "links", 1, "expect"), "break", "깨질 고리가 2개"),
    (("debates", 0, "links", 0, "claim"), ":- mark(0,new), note(3).", "카드 한 장"),
    (("debates", 0, "links", 0, "counter", "text"), "그렇게 안 보여", "평서형"),
    (("debates", 0, "links", 0, "counter", "type"), "추측", "반론 유형"),
    (("debates", 0, "links", 0, "counter", "asp"), ":- extra.", "주장과 반론이 함께"),
    (("debates", 0, "links", 1, "block"), "backed", "적힌 판정 backed, 엔진 판정 lack"),
    (("debates", 0, "links", 2, "block"), "lack", "적힌 판정 lack, 엔진 판정 backed"),
    (("readings", "optional", "asp"), ":- imaginary.", "지우는 세계가 없음"),
    (("readings", "optional", "asp"), ":- not choice.", "판정이 바뀜"),
    (("readings", "optional", "asp"), ":- mark(0,new).", "켜면 사건이 모순"),
    (("rules", "visible", "asp"), "visible(0).", "3분의 1 미만"),
    (("truth",), ["mark(0,old)"], "증거로 정해지지 않음"),
    (("cards", "오래된 코트", "from_debate"), 1, "from_debate"),
    (("cards", "오래된 코트", "room"), "off_board", "말판 방 ID"),
    (("cards", "오래된 코트", "art"), "missing_art", "아이템 이미지"),
    (("cards", "오래된 코트", "text"), "   ", "관찰 1–2줄"),
    (("cards", "오래된 코트", "text"), "첫 줄\n둘째 줄\n셋째 줄", "관찰 1–2줄"),
    (("cards", "오래된 코트", "text"), "따라서 방을 나간 범인은 두 번째 손님이다.", "관찰만 기록"),
    (("cards", "오래된 코트", "text"), "긴" * 121, "120자 이하"),
    (("cards", "낡은 탁자", "subject"), "off_board", "subject"),
    (("cards", "손님 명단", "subject"), "unknown_person", "subject"),
    (("cards", "방문 기록", "speaker"), "unknown_person", "speaker"),
    (("debates", 0, "links", 1, "speaker"), "아린", "플레이어 외 출연진"),
    (("debates", 2, "opens"), "다른 쪽을 더 보자.", "마지막 토론"),
    (("table", "trial", "penalty_s"), 10, "table.trial"),
    (("table", "trial", "time_budget_s"), 899, "table.trial"),
    (("table", "start_room"), "off_board", "table.start_room"),
    (("table", "participants", "p1"), "murderer", "citizen"),
    (("table", "participants", "n1"), "citizen", "팩 출연진 밖"),
    (("roles", "b2", "place"), "off_board", "roles"),
])
def test_logic_rule_mutations(logic, path, value, expected):
    from culprit.compiler.check_c2 import check_case

    set_value(logic, path, value)
    failures = check_case(logic, stage="logic", v2=True, pack_dir=PACK)
    assert any(expected in item for item in failures), failures


@pytest.mark.parametrize("mode", ["too_few_cards", "too_many_cards", "too_few_rooms", "too_many_rooms",
                                 "too_few_kinds", "no_item_art", "lead_only", "duplicate_answer", "rule_only"])
def test_logic_limits(logic, pack, mode):
    from culprit.compiler.check_c2 import check_case

    cards = logic["cards"]
    if mode == "too_few_cards":
        cards.pop("방문 기록")
        expected = "카드 수 7–9장"
    elif mode == "too_many_cards":
        cards.update({f"메모 {i}": cards["방문 기록"] for i in range(3)})
        expected = "카드 수 7–9장"
    elif mode in {"too_few_rooms", "too_many_rooms"}:
        for i, card in enumerate(cards.values()):
            card["room"] = pack.places[0 if mode == "too_few_rooms" else i].id
        expected = "말판 방 4–6곳"
    elif mode == "too_few_kinds":
        for card in cards.values():
            card["kind"] = "item" if card["art"] else "record"
        expected = "종류가 3개 이상"
    elif mode == "no_item_art":
        for card in cards.values():
            card["art"] = None
        expected = "유효한 art"
    elif mode == "lead_only":
        for debate in logic["debates"]:
            for link in debate["links"]:
                link["speaker"] = debate["speaker"]
        expected = "대표 화자 이외"
    elif mode == "duplicate_answer":
        cards["방문 기록"]["asp"] = cards["오래된 코트"]["asp"]
        expected = "정답 카드가 2장"
    else:
        logic["rules"]["forced"] = {"asp": cards["오래된 코트"]["asp"]}
        expected = "카드 없이도 깨짐"
    failures = check_case(logic, stage="logic", v2=True, pack_dir=PACK)
    assert any(expected in item for item in failures), failures


def test_later_card_is_held_during_debate_zero(logic):
    from culprit.compiler.check_c2 import check_case

    card = logic["cards"]["방문 기록"]
    card.update(from_debate=2, asp=":- not choice.")
    assert not any("토론 0 '비밀'" in item for item in check_case(logic, stage="logic"))
    failures = check_case(logic, stage="logic", v2=True, pack_dir=PACK)
    assert any("from_debate" in item for item in failures)
    assert "토론 0 '비밀': 적힌 판정 lack, 엔진 판정 backed" in failures


@pytest.mark.parametrize("title", ["안감 솔기 확대", "솔기 확대"])
def test_break_word_and_counter_title_leak(logic, title):
    from culprit.compiler.check_c2 import check_case

    logic["cards"][title] = logic["cards"].pop("오래된 코트")
    logic["debates"][0]["links"][0]["counter"]["text"] = "솔기는 새로 꿰맸다."
    assert any("제목에 단서가 노출됨" in item for item in check_case(logic, stage="logic", v2=True, pack_dir=PACK))


def test_neutral_title_and_stop_words_pass(logic):
    from culprit.compiler.check_c2 import check_case

    logic["cards"]["사람 기록"] = logic["cards"].pop("오래된 코트")
    logic["cards"]["진열장 열쇠"]["text"] = "표면이 닳았다.\n끝이 무디다."
    logic["debates"][0]["links"][0]["counter"]["text"] = "사람이 없었다."
    assert check_case(logic, stage="logic", v2=True, pack_dir=PACK) == []


@pytest.mark.parametrize(("path", "value", "expected"), [
    (("opening",), [], "opening: 2줄"),
    (("debates", 0, "bridge"), [], ".bridge: 2줄"),
    (("debates", 0, "loop_lines"), [["아린", "(걸린다.)"]] * 2, ".loop_lines: 1줄"),
    (("debates", 0, "loop_lines"), [["보라", "(걸린다.)"]], "플레이어의 괄호"),
    (("debates", 0, "loop_lines"), [["아린", "걸린다."]], "플레이어의 괄호"),
    (("debates", 0, "loop_lines"), [["아린", "(한 바퀴.)"]], "금지 표현"),
    (("debates", 0, "loop_lines"), [["아린", "(숨 좀.)"]], "금지 표현"),
    (("debates", 0, "loop_lines"), [["아린", "(오래된 코트.)"]], "정답 힌트"),
    (("debates", 0, "links", 1, "rebuttal"), [["아린", "아니야."], ["보라", "근거가 없어."]], ".rebuttal: 3줄"),
    (("debates", 0, "links", 1, "rebuttal", 1), ["아린", "근거가 없어."], "상대 반박"),
    (("debates", 0, "links", 1, "rebuttal", 1), ["보라", "대신 문서를 봐."], "정답 힌트"),
    (("debates", 0, "links", 1, "rebuttal", 1), ["보라", "오래된 코트도 있잖아."], "정답 힌트"),
    (("debates", 0, "links", 0, "lead"), [], ".lead: 2줄"),
    (("debates", 0, "links", 0, "right"), [], ".right: 2줄"),
    (("debates", 0, "links", 0, "wrong_card"), [], ".wrong_card: 3줄"),
    (("debates", 0, "links", 0, "wrong_card", 2), ["보라", "아니야."], "플레이어 철회"),
    (("debates", 0, "links", 0, "wrong_card", 2), ["아린", "그래도 내 말이 맞아."], "주장을 철회"),
    (("debates", 0, "links", 0, "wrong_card", 1), ["보라", "대신 문서를 봐."], "정답 힌트"),
    (("outro",), [], "outro: 2줄"),
    (("reveal",), [["아린", "끝났어."]] * 5, "reveal: 2–4줄"),
    (("opening", 0, 0), "", "화자, 내용"),
    (("opening", 0, 0), "방문자", "팩에 없는 화자"),
])
def test_trial_rule_mutations(trial, path, value, expected):
    from culprit.compiler.check_c2 import check_case

    set_value(trial, path, value)
    assert check_case(trial, stage="logic", v2=True, pack_dir=PACK) == []
    failures = check_case(trial, stage="full", v2=True, pack_dir=PACK)
    assert any(expected in item for item in failures), failures


def test_trial_spoken_time_is_opt_in(trial, tmp_path):
    from culprit.compiler.check_c2 import check_case, main

    player = trial["player"]
    trial["opening"] = [[player, "20시 20분에 들어왔어."], [player, "21:00에 돌아왔어."]]
    trial["outro"] = [[player, "저녁 8시 20분에 들어왔어."], [player, "밤 아홉 시에 돌아왔어."]]
    path = tmp_path / "trial.json"
    path.write_text(json.dumps(trial, ensure_ascii=False), encoding="utf-8")
    assert main([str(path), "--v2", "--pack", str(PACK)]) == 0

    checks = {"v2": True, "pack_dir": PACK, "check_spoken_time": True}
    assert check_case(trial, stage="logic", **checks) == []
    failures = check_case(trial, **checks)
    assert len(failures) == 2
    for failure, time in zip(failures, ("20시 20분", "21:00"), strict=True):
        assert failure.startswith("opening: 24시간제 시각") and time in failure


def test_trial_reactions_and_engine_pack(trial):
    from culprit.compiler.check_c2 import check_case

    assert check_case(trial, v2=True, pack_dir=PACK) == []
    for link in trial["debates"][0]["links"]:
        link["reactions"] = []
    assert any("반응 대사" in item for item in check_case(trial, v2=True, pack_dir=PACK))
    trial["scenes"] = [{
        "title": "조사", "before_debate": 0, "lines": [[trial["player"], "무늬가 남았어."]],
        "pile": {"room": "imaginary"}, "reveals": [next(iter(trial["cards"]))],
    }]
    assert any("StoryCase.validate_pack: scene 0 pile room" in item
               for item in check_case(trial, v2=True, pack_dir=PACK))


def test_slo_flags_silver_bullets_and_accepts_chained_establishes(logic):
    from culprit.compiler.check_c2 import check_case

    # Legacy fixture has 3 independent single-card breaks -> slo catches E001 and E002.
    legacy_slo = check_case(logic, stage="logic", v2=True, pack_dir=PACK, slo=True)
    assert any(item.startswith("E001 ") for item in legacy_slo), legacy_slo
    assert any(item.startswith("E002 ") for item in legacy_slo), legacy_slo

    # Chain debates 0 -> 1 -> 2 via establishes so debates 1 and 2 require proven + card.
    chained = copy.deepcopy(logic)
    chained["core"] = (
        "index(0..2). 1 { mark(I,old); mark(I,new) } 1 :- index(I). "
        "{ choice; extra }."
    )
    chained["open"] = "clock_aligned."
    chained["rules"] = {
        "r0": {"asp": ":- clock_aligned, clue(0), mark(0,old)."},
        "r1": {"asp": ":- mark(0,new), clue(1), mark(1,old)."},
        "r2": {"asp": ":- mark(1,new), clue(2), mark(2,old)."},
        "vis": {"asp": "visible(I) :- mark(I,new)."},
    }
    titles = list(chained["cards"])
    chained["cards"][titles[0]]["asp"] = "clue(0)."
    chained["cards"][titles[1]]["asp"] = "clue(1)."
    chained["cards"][titles[2]]["asp"] = "clue(2)."
    chained["debates"][0]["establishes"] = [":- not mark(0,new)."]
    chained["debates"][1]["establishes"] = [":- not mark(1,new)."]
    chained["debates"][2]["establishes"] = [":- not mark(2,new)."]
    # Update backed links in debates 1 and 2 so they depend on proven facts (not single-card only).
    for i in range(3):
        chained["debates"][i]["links"][2]["claim"] = f":- not note({i + 3})."
        chained["debates"][i]["links"][2]["counter"]["asp"] = f":- note({i + 3})."

    # Strict slo flags only debate 0 (intro single-card), intro-allowed passes completely.
    strict_fails = check_case(chained, stage="logic", v2=True, pack_dir=PACK, slo=True)
    assert [f for f in strict_fails if f.startswith("E001")] == [strict_fails[0]] and len(strict_fails) == 1
    assert check_case(
        chained, stage="logic", v2=True, pack_dir=PACK, slo=True, allow_intro_silver_bullet=True,
    ) == []

