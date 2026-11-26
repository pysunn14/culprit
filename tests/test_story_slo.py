"""Phase 1 RFC tests: cumulative proven context, NAF separation, and E001/E002 linter."""

import copy

from culprit.pack import load_pack
from culprit.story import (
    Game,
    NAF_TEMPLATES,
    StoryCase,
    alibi_default,
    genre_disguise_default,
    lint_story_slo,
    load_story,
    locked_room_default,
)
from culprit.story.judge import card_breaks, judge_word

from conftest import SAMPLE_PACK_DIR

STORY = SAMPLE_PACK_DIR / "story.json"


def _act(game, kind, **fields):
    return game.act({"type": kind, "version": game.snapshot()["version"], **fields})


def _advance_to_choosing(game, *, debate=0):
    for _ in range(50):
        state = game.snapshot()
        if (state["step"], state["debate_index"]) == ("choosing", debate):
            return state
        if state["step"] == "table":
            _act(game, "begin_story")
        elif state["phase"] == "investigation":
            ready = next((p for p in state["piles"] if p["available"]), None)
            _act(game, "investigate", pile=ready["id"]) if ready else _act(game, "begin_trial")
        else:
            _act(game, "next")
    raise AssertionError(f"did not reach choosing for debate {debate}")


def _chained_case_data():
    data = load_story(STORY).model_dump()
    data["core"] = (
        "1 { entry_way(front); entry_way(back) } 1. "
        "1 { time_slot(early); time_slot(late) } 1. "
        "1 { noise; quiet } 1."
    )
    data["open"] = "rain_heavy."
    data["rules"] = {
        "r_front_wet": {"asp": ":- entry_way(front), rain_heavy, hall_dry."},
        "r_back_needs_early": {"asp": ":- entry_way(back), back_locked_late, time_slot(late)."},
    }
    data["cards"] = {
        "출입 기록": {"kind": "record", "role": "negative", "text": "현관 바닥이 완전히 말라 있다.", "asp": "hall_dry."},
        "정산 전표": {"kind": "item", "role": "trick", "text": "늦은 시각에는 뒷문이 잠겨 있었다.", "asp": "back_locked_late."},
    }
    data["scenes"][1]["exposes"] = ["rain_heavy"]
    data["scenes"][4]["before_debate"] = 0
    data["scenes"][4]["pile"] = {"room": "hall"}
    data["debates"] = [
        {
            "agenda": "현관으로 들어왔는가?",
            "speaker": "세인",
            "bridge": [["세인", "현관부터 따져 보자."]],
            "loop_lines": [["아린", "(현관 쪽 말이 어긋난다.)"]],
            "opens": "침입자는 현관이 아니라 뒷문 쪽을 썼다.",
            "establishes": [":- not entry_way(back)."],
            "links": [
                {
                    "word": "현관",
                    "line": "범인은 현관으로 들어왔어.",
                    "claim": ":- not entry_way(front).",
                    "expect": "break",
                    "counter": {"text": "현관으로 들어오지 않았다", "asp": ":- entry_way(front)."},
                    "lead": [["세인", "증거를 대 봐."], ["아린", "이걸 봐."]],
                    "right": [["아린", "폭우인데 현관이 말라 있어."], ["세인", "그럼 현관은 아니네."]],
                    "wrong_card": [["세인", "그건 뒷문 얘기잖아."], ["아린", "다시 볼게."]],
                },
                {
                    "word": "소음",
                    "line": "복도에 소음이 있었어.",
                    "claim": ":- not noise.",
                    "expect": "block",
                    "counter": {"text": "소음은 없었다", "asp": ":- not quiet."},
                    "rebuttal": [["아린", "소음은 없었어."], ["세인", "단정할 수 없지."], ["아린", "그건 그렇네."]],
                },
            ],
        },
        {
            "agenda": "범행 시각은 늦은 시각이었는가?",
            "speaker": "보라",
            "bridge": [["보라", "그럼 시각을 따져 보자."]],
            "loop_lines": [["아린", "(시각과 뒷문 조건이 맞물린다.)"]],
            "opens": "",
            "establishes": [":- not time_slot(early)."],
            "links": [
                {
                    "word": "늦은 시각",
                    "line": "범행은 늦은 시각에 벌어졌어.",
                    "claim": ":- not time_slot(late).",
                    "expect": "break",
                    "counter": {"text": "늦은 시각이 아니다", "asp": ":- time_slot(late)."},
                    "lead": [["보라", "근거가 있어?"], ["아린", "이 전표가 답이야."]],
                    "right": [["아린", "뒷문은 늦은 시각에 잠겨 있었어."], ["보라", "앞 결론과 합치면 성립 안 되네."]],
                    "wrong_card": [["보라", "현관 바닥 얘기는 이미 끝났잖아."], ["아린", "잠깐만."]],
                },
                {
                    "word": "소음",
                    "line": "그때 소음이 났어.",
                    "claim": ":- not noise.",
                    "expect": "block",
                    "counter": {"text": "소음은 없었다", "asp": ":- not quiet."},
                    "rebuttal": [["아린", "조용했어."], ["보라", "증거가 없잖아."], ["아린", "물러설게."]],
                },
            ],
        },
    ]
    return data


def test_proven_context_accumulates_across_debates_and_resets():
    case = StoryCase.model_validate(_chained_case_data())
    assert case.uses_proven_context()

    # Debate 1's breaking card CANNOT break Debate 1 before Debate 0 populates proven context.
    debate1_break = case.debates[1].links[0]
    assert not card_breaks(case, debate1_break, "정산 전표", proven=())
    assert judge_word(case, debate1_break, ["출입 기록", "정산 전표"], proven=()) == "lack"

    # Once Debate 0's establishes is in proven, Debate 1 breaks with the second card (and NOT without it).
    proven_after_0 = case.debates[0].establishes
    assert card_breaks(case, debate1_break, "정산 전표", proven=proven_after_0)
    assert not card_breaks(case, debate1_break, "출입 기록", proven=proven_after_0)
    assert judge_word(case, debate1_break, ["출입 기록", "정산 전표"], proven=proven_after_0) == "break"

    # Full Game run: proven starts empty, accumulates after debate 0, wins debate 1, clears on reset.
    game = Game(case, load_pack(SAMPLE_PACK_DIR))
    assert game.proven == []
    _advance_to_choosing(game, debate=0)
    assert _act(game, "pick", word="현관", card=None)["result"] == "break"
    _advance_to_choosing(game, debate=0)
    assert _act(game, "pick", word="현관", card="출입 기록")["result"] == "correct"
    _advance_to_choosing(game, debate=1)
    assert game.proven == [":- not entry_way(back)."]

    assert _act(game, "pick", word="늦은 시각", card=None)["result"] == "break"
    _advance_to_choosing(game, debate=1)
    assert _act(game, "pick", word="늦은 시각", card="출입 기록")["result"] == "wrong_card"
    _advance_to_choosing(game, debate=1)
    assert _act(game, "pick", word="늦은 시각", card=None)["result"] == "break"
    _advance_to_choosing(game, debate=1)
    assert _act(game, "pick", word="늦은 시각", card="정산 전표")["result"] == "correct"
    for _ in range(10):
        if game.snapshot()["finished"]:
            break
        _act(game, "next")
    assert game.snapshot()["status"] == "won"
    assert game.proven == [":- not entry_way(back).", ":- not time_slot(early)."]

    game.reset()
    assert game.proven == []


def test_card_breaks_requires_card_contribution():
    case = StoryCase.model_validate(_chained_case_data())
    debate0_break = case.debates[0].links[0]
    # Claim is already contradicted by proven alone -> no card gets credit for breaking it.
    assert not card_breaks(case, debate0_break, "출입 기록", proven=[":- not entry_way(back)."])


def test_naf_default_rule_not_retracted_by_unplayed_hand_cards():
    data = _chained_case_data()
    data["core"] = "1 { suspect(p2); suspect(p3) } 1."
    data["open"] = "door_locked(study)."
    data["rules"] = {
        "default_locked": {
            "asp": "locked_room(R) :- door_locked(R), not hidden_passage_usable(R)."
        },
        "passage_needs_both": {
            "asp": "hidden_passage_usable(R) :- hidden_passage_found(R), vent_unlocked(R)."
        },
        "cannot_be_locked_if_usable": {
            "asp": ":- locked_room(R), outsider_entered(R)."
        },
    }
    data["cards"] = {
        "출입 기록": {"kind": "record", "text": "환풍구 빗장이 풀려 있었다.", "asp": "vent_unlocked(study)."},
        "정산 전표": {"kind": "item", "text": "벽 뒤에 비밀 통로가 숨겨져 있었다.", "asp": "hidden_passage_found(study)."},
    }
    data["debates"][0]["establishes"] = ["vent_unlocked(study)."]
    data["debates"][0]["links"] = [
        {
            "word": "밀실",
            "line": "서재는 완전한 밀실이야.",
            "claim": ":- not locked_room(study).",
            "expect": "block",
            "counter": {"text": "밀실이 아니다", "asp": ":- locked_room(study)."},
        }
    ]
    data["debates"][1]["establishes"] = ["hidden_passage_found(study)."]
    data["debates"][1]["links"] = [
        {
            "word": "밀실",
            "line": "서재는 여전히 밀실이야.",
            "claim": ":- not locked_room(study).",
            "expect": "break",
            "counter": {"text": "밀실이 아니다", "asp": ":- locked_room(study)."},
        }
    ]
    case = StoryCase.model_validate(data)
    hand = ["출입 기록", "정산 전표"]

    # At debate 0 (proven empty): holding BOTH unplayed cards in hand does NOT combine them
    # to retract locked_room(study); NAF keeps locked_room(study) backed.
    assert judge_word(case, case.debates[0].links[0], hand, proven=()) == "backed"

    # Once debate 0 establishes vent_unlocked(study) onto proven, presenting the second card
    # triggers NAF retraction and breaks locked_room(study).
    proven_1 = case.debates[0].establishes
    assert judge_word(case, case.debates[1].links[0], hand, proven=proven_1) == "break"
    assert card_breaks(case, case.debates[1].links[0], "정산 전표", proven=proven_1)
    assert not card_breaks(case, case.debates[1].links[0], "출입 기록", proven=proven_1)


def test_lint_story_slo_catches_e001_silver_bullet_and_allows_intro_policy():
    case = StoryCase.model_validate(_chained_case_data())

    # Strict default: Debate 0 is a single-card break -> flagged as E001; Debate 1 passes cleanly.
    strict_errors = lint_story_slo(case, allow_intro_silver_bullet=False)
    assert [(e.code, e.location) for e in strict_errors] == [("E001", "debates[0].현관")]

    # Intro policy: Debate 0 exempt, Debate 1 requires proven + card -> 0 errors.
    assert lint_story_slo(case, allow_intro_silver_bullet=True) == []

    # Legacy sample story (independent silver-bullet debates, no establishes) triggers E001 and E002.
    legacy_codes = {e.code for e in lint_story_slo(load_story(STORY))}
    assert {"E001", "E002"} <= legacy_codes


def test_lint_story_slo_catches_e002_dead_fact():
    # Case A: extra unused fact in Debate 0 establishes -> E002 on that specific fact index.
    data = _chained_case_data()
    data["debates"][0]["establishes"].append("unused_marker.")
    data["cards"]["출입 기록"]["asp"] += " unused_marker."
    errors = lint_story_slo(StoryCase.model_validate(data), allow_intro_silver_bullet=True)
    assert [(e.code, e.location) for e in errors] == [("E002", "debates[0].establishes[1]")]

    # Case B: Debate 1 breaks without needing Debate 0's establishes -> E001 (Debate 1) + E002 (Debate 0).
    independent = copy.deepcopy(_chained_case_data())
    independent["rules"]["r_back_needs_early"]["asp"] = ":- back_locked_late, time_slot(late)."
    codes_and_locs = {(e.code, e.location) for e in lint_story_slo(independent, allow_intro_silver_bullet=True)}
    assert ("E001", "debates[1].늦은 시각") in codes_and_locs
    assert ("E002", "debates[0].establishes[0]") in codes_and_locs


def _phase2_full_case_data():
    """3-card, 2-debate case using joint combo (Debate 0) + shift combo (Debate 1) + followup + U_t contraction."""
    data = load_story(STORY).model_dump()
    # Culprit in sample story is p3 ("thief").
    data["core"] = (
        "participant(p1;p2;p3;p4;p5). "
        "1 { cause(murder(P)) : participant(P); cause(external); cause(accident) } 1. "
        "1 { entry_way(front); entry_way(balcony); entry_way(inside) } 1. "
        "1 { weapon(knife); weapon(opener) } 1. "
        "1 { noise; quiet } 1."
    )
    data["open"] = "rain_heavy. :- cause(murder(p1)). :- cause(murder(p2)). :- cause(murder(p4)). :- cause(murder(p5))."
    data["rules"] = {
        "r_weapon_brass": {"asp": ":- weapon(knife), wound_brass, opener_brass."},
        "r_opener_not_accident": {"asp": ":- weapon(opener), cause(accident)."},
        "r_ext_needs_outside": {"asp": ":- cause(external), entry_way(inside)."},
        "r_front_dry": {"asp": ":- entry_way(front), rain_heavy, hall_dry."},
        "r_balcony_locked": {"asp": ":- entry_way(balcony), weapon(opener), balcony_rusted."},
    }
    data["cards"] = {
        "출입 기록": {"kind": "record", "role": "trick", "text": "상처 가장자리에 황동 가루가 묻어 있다.", "asp": "wound_brass."},
        "정산 전표": {"kind": "item", "role": "trick", "text": "서재 편지칼은 황동제이며 날이 가늘다.", "asp": "opener_brass."},
        "현관 메모": {"kind": "record", "role": "negative", "text": "폭우 속 현관 바닥이 완전히 말라 있다.", "asp": "hall_dry."},
        "발코니 점검표": {"kind": "record", "role": "meta", "text": "발코니 걸쇠가 녹슬어 바깥에서 열 수 없다.", "asp": "balcony_rusted."},
    }
    data["scenes"][1]["exposes"] = ["rain_heavy"]
    data["scenes"][3]["reveals"] = ["정산 전표", "현관 메모", "발코니 점검표"]
    data["scenes"][4]["before_debate"] = 0
    data["scenes"][4]["pile"] = {"room": "hall"}
    data["debates"] = [
        {
            "agenda": "단순 사고나 식칼 범행인가?",
            "speaker": "세인",
            "bridge": [["세인", "흉기부터 따져 보자."]],
            "loop_lines": [["아린", "(두 증거를 엮어야 깨진다.)"]],
            "opens": "흉기는 식칼이 아니라 황동 편지칼이었으므로 단순 사고가 아니다.",
            "establishes": [":- not weapon(opener)."],
            "links": [
                {
                    "word": "식칼",
                    "line": "상처는 부엌 식칼로 생긴 거야.",
                    "claim": ":- not weapon(knife).",
                    "expect": "break",
                    "counter": {"text": "식칼이 아니다", "asp": ":- weapon(knife)."},
                    "lead": [["세인", "증거를 대 봐."], ["아린", "먼저 이걸 봐."]],
                    "combo": {
                        "mode": "joint",
                        "prompt": "빠져나갈 구멍을 막을 두 번째 증거를 제시한다.",
                        "shift": [["세인", "그것만으론 식칼이 아니라는 증거가 부족해."]],
                        "shift_by_card": {
                            "출입 기록": [["세인", "황동 가루만으론 서재 물건이라 단정 못 해."]],
                            "정산 전표": [["세인", "편지칼이 황동제여도 상처와 무슨 상관이야?"]],
                        },
                        "wrong_card": [["세인", "그건 상처나 흉기 재질과 무관해."], ["아린", "다시 고를게."]],
                    },
                    "right": [["아린", "황동 가루와 황동 편지칼이 정확히 일치해."], ["세인", "…그럼 단순 사고는 아니네."]],
                    "wrong_card": [["세인", "그걸론 식칼 주장이 안 깨져."], ["아린", "다시 볼게."]],
                },
                {
                    "word": "소음",
                    "line": "복도에 소음이 들렸어.",
                    "claim": ":- not noise.",
                    "expect": "block",
                    "counter": {"text": "소음은 없었다", "asp": ":- not quiet."},
                    "rebuttal": [["아린", "조용했어."], ["세인", "단정할 수 없어."], ["아린", "알았어."]],
                },
            ],
        },
        {
            "agenda": "외부 침입자의 소행인가?",
            "speaker": "보라",
            "bridge": [["보라", "그렇다면 외부인이 들어온 거 아냐?"]],
            "loop_lines": [["아린", "(현관과 발코니 둘 다 막아야 해.)"]],
            "opens": "",
            "establishes": [":- not entry_way(inside)."],
            "followup": {
                "prompt": "외부 침입이 불가능하다면 진범은 누구인가?",
                "options": [
                    {"label": "세인", "person": "p2", "correct": False, "reply": [["보라", "세인은 알리바이가 있어."]]},
                    {"label": "보라", "person": "p3", "correct": True, "reply": [["아린", "내부에서 조작한 건 바로 너야."]]},
                ],
            },
            "links": [
                {
                    "word": "현관",
                    "line": "외부인이 현관으로 침입했어.",
                    "claim": ":- not entry_way(front).",
                    "expect": "break",
                    "counter": {"text": "현관 침입이 아니다", "asp": ":- entry_way(front)."},
                    "lead": [["보라", "현관이 아니라는 증거가 있어?"], ["아린", "이걸 봐."]],
                    "combo": {
                        "mode": "shift",
                        "claim": ":- not entry_way(balcony).",
                        "prompt": "발코니 침입 변명까지 봉쇄할 증거를 제시한다.",
                        "shift": [["보라", "현관이 아니면 발코니로 들어왔겠지!"]],
                        "wrong_card": [["보라", "그걸론 발코니를 막을 수 없어."], ["아린", "잠깐만."]],
                    },
                    "right": [["아린", "발코니 걸쇠도 녹슬어 있었어. 내부인 소행이야."], ["보라", "크윽…"]],
                    "wrong_card": [["보라", "현관 얘기와 안 맞아."], ["아린", "다시 볼게."]],
                },
                {
                    "word": "소음",
                    "line": "그때 소음이 났어.",
                    "claim": ":- not noise.",
                    "expect": "block",
                    "counter": {"text": "소음은 없었다", "asp": ":- not quiet."},
                    "rebuttal": [["아린", "조용했어."], ["보라", "근거가 없잖아."], ["아린", "물러설게."]],
                },
            ],
        },
    ]
    return data


def test_joint_combo_is_order_independent_and_uses_shift_by_card():
    case = StoryCase.model_validate(_phase2_full_case_data())
    for first_card, second_card, expected_shift in [
        ("출입 기록", "정산 전표", "황동 가루만으론 서재 물건이라 단정 못 해."),
        ("정산 전표", "출입 기록", "편지칼이 황동제여도 상처와 무슨 상관이야?"),
    ]:
        game = Game(case, load_pack(SAMPLE_PACK_DIR))
        _advance_to_choosing(game, debate=0)
        assert _act(game, "pick", word="식칼", card=None)["result"] == "break"
        _advance_to_choosing(game, debate=0)

        # Wrong 1st card fails cleanly.
        assert _act(game, "pick", word="식칼", card="현관 메모")["result"] == "wrong_card"
        _advance_to_choosing(game, debate=0)
        assert _act(game, "pick", word="식칼", card=None)["result"] == "break"
        _advance_to_choosing(game, debate=0)

        # Hit 1 (either A or B first!) -> combo_shift with card-specific line!
        hit1 = _act(game, "pick", word="식칼", card=first_card)
        assert hit1["result"] == "combo_shift"
        assert hit1["state"]["combo_card"] == first_card
        assert any(line["text"] == expected_shift for line in hit1["state"]["line_run"])

        # Advance past shift dialogue -> still on step 2 with combo_prompt.
        choosing2 = _advance_to_choosing(game, debate=0)
        assert choosing2["selected_word"] == "식칼"
        assert choosing2["combo_card"] == first_card
        assert choosing2["combo_prompt"] == "빠져나갈 구멍을 막을 두 번째 증거를 제시한다."

        # Wrong 2nd card preserves combo_card progress (does not force restarting hit 1).
        wrong2 = _act(game, "pick", word="식칼", card="현관 메모")
        assert wrong2["result"] == "wrong_card"
        choosing2_retry = _advance_to_choosing(game, debate=0)
        assert choosing2_retry["combo_card"] == first_card

        # Partner card completes the joint combo!
        hit2 = _act(game, "pick", word="식칼", card=second_card)
        assert hit2["result"] == "correct"
        assert hit2["state"]["combo_card"] is None


def test_shift_combo_enforces_order_and_followup_completes_debate():
    case = StoryCase.model_validate(_phase2_full_case_data())
    game = Game(case, load_pack(SAMPLE_PACK_DIR))

    # Solve Debate 0 (joint combo).
    _advance_to_choosing(game, debate=0)
    _act(game, "pick", word="식칼", card=None)
    _advance_to_choosing(game, debate=0)
    _act(game, "pick", word="식칼", card="출입 기록")
    _advance_to_choosing(game, debate=0)
    assert _act(game, "pick", word="식칼", card="정산 전표")["result"] == "correct"

    # Reach Debate 1 (shift combo + followup).
    _advance_to_choosing(game, debate=1)
    assert game.proven == [":- not weapon(opener)."]
    assert _act(game, "pick", word="현관", card=None)["result"] == "break"
    _advance_to_choosing(game, debate=1)

    # Reverse order (balcony card first against front-door claim) MUST fail on shift combo.
    assert _act(game, "pick", word="현관", card="발코니 점검표")["result"] == "wrong_card"
    _advance_to_choosing(game, debate=1)
    assert _act(game, "pick", word="현관", card=None)["result"] == "break"
    _advance_to_choosing(game, debate=1)

    # Correct order: front-door card breaks claim_1 -> culprit shifts to balcony claim_2.
    shift_res = _act(game, "pick", word="현관", card="현관 메모")
    assert shift_res["result"] == "combo_shift"
    assert shift_res["state"]["combo_card"] == "현관 메모"
    _advance_to_choosing(game, debate=1)

    # Second card blocks balcony claim_2 -> transitions into followup question!
    assert _act(game, "pick", word="현관", card="발코니 점검표")["result"] == "correct"
    followup_state = _advance_to_choosing(game, debate=1)
    assert followup_state["followup"] == {
        "prompt": "외부 침입이 불가능하다면 진범은 누구인가?",
        "options": [
            {"index": 0, "label": "세인", "person": "p2"},
            {"index": 1, "label": "보라", "person": "p3"},
        ],
    }

    # Wrong followup option returns wrong_followup and stays in followup.
    wrong_fu = _act(game, "followup", option=0)
    assert wrong_fu["result"] == "wrong_followup"
    assert wrong_fu["state"]["wrong_in_beat"] >= 1
    assert _advance_to_choosing(game, debate=1)["followup"] is not None

    # Correct followup finishes the debate and wins the game.
    assert _act(game, "followup", option=1)["result"] == "correct"
    for _ in range(10):
        if game.snapshot()["finished"]:
            break
        _act(game, "next")
    assert game.snapshot()["status"] == "won"


def test_music_scene_follows_story_progress():
    case = StoryCase.model_validate(_phase2_full_case_data())
    game = Game(case, load_pack(SAMPLE_PACK_DIR), clock=lambda: 0)

    assert game.snapshot()["phase"] == "table"
    assert game.snapshot()["music_scene"] == "default"
    state = _act(game, "begin_story")["state"]
    for _ in range(50):
        assert state["music_scene"] == "default"
        if state["phase"] == "investigation":
            break
        state = _act(game, "next")["state"]
    assert state["phase"] == "investigation"

    assert _advance_to_choosing(game)["music_scene"] == "trial"
    assert _act(game, "pick", word="식칼", card=None)["state"]["music_scene"] == "trial"
    assert _advance_to_choosing(game)["music_scene"] == "trial"
    pivot = _act(game, "pick", word="식칼", card="출입 기록")
    assert (pivot["result"], pivot["state"]["step"], pivot["state"]["music_scene"]) == (
        "combo_shift", "responding", "suspense")
    assert _advance_to_choosing(game)["music_scene"] == "suspense"
    shatter = _act(game, "pick", word="식칼", card="정산 전표")
    assert (shatter["result"], shatter["state"]["step"], shatter["state"]["music_scene"]) == (
        "correct", "responding", "deduction")

    assert _advance_to_choosing(game, debate=1)["music_scene"] == "climax"
    assert _act(game, "pick", word="현관", card=None)["state"]["music_scene"] == "climax"
    _advance_to_choosing(game, debate=1)
    assert _act(game, "pick", word="현관", card="현관 메모")["state"]["music_scene"] == "suspense"
    assert _advance_to_choosing(game, debate=1)["music_scene"] == "suspense"
    assert _act(game, "pick", word="현관", card="발코니 점검표")["state"]["music_scene"] == "deduction"
    followup = _advance_to_choosing(game, debate=1)
    assert followup["followup"] is not None
    assert followup["music_scene"] == "suspense"
    correct = _act(game, "followup", option=1)
    assert (correct["result"], correct["state"]["step"], correct["state"]["music_scene"]) == (
        "correct", "responding", "deduction")
    finished = _act(game, "next")["state"]
    assert (finished["phase"], finished["music_scene"]) == ("finished", "default")


def test_lint_story_slo_e004_e005_e006():
    # Valid Phase 2 case passes ALL checks (E001, E002, E004, E005, E006) with 0 errors!
    valid = _phase2_full_case_data()
    assert lint_story_slo(StoryCase.model_validate(valid)) == []

    # E004: direct contradiction without any rule in case.rules (|MUS_rules| == 0).
    shallow = copy.deepcopy(valid)
    shallow["cards"]["현관 메모"]["asp"] = ":- entry_way(front)."
    shallow["rules"].pop("r_front_dry")
    shallow_codes = {(e.code, e.location) for e in lint_story_slo(shallow)}
    assert ("E004", "debates[1].현관") in shallow_codes

    # E005: Debate 0 establishes a non-contracting fact -> U_t does not shrink!
    no_contract = copy.deepcopy(valid)
    no_contract["rules"]["r_opener_not_accident"]["asp"] = ":- dummy_never_true."
    no_contract_codes = {(e.code, e.location) for e in lint_story_slo(no_contract)}
    assert ("E005", "debates[0]") in no_contract_codes

    # E006: Escape model (cause(accident)) remains alive after final debate -> INCOMPLETE_CHECKMATE!
    assert ("E006", "case") in no_contract_codes


def test_lint_story_slo_e003_undefined_premise_and_late_planting():
    # Missing exposes for rain_heavy -> E003 on Debate 1 where rain_heavy is essential!
    unseen = _phase2_full_case_data()
    unseen["scenes"][1]["exposes"] = []
    unseen_codes = {(e.code, e.location) for e in lint_story_slo(StoryCase.model_validate(unseen))}
    assert ("E003", "debates[1].현관") in unseen_codes

    # Late planting: rain_heavy only exposed in a scene AFTER Debate 0 (before_debate=1) -> E003 if needed at Debate 0!
    late = _chained_case_data()
    late["scenes"][1]["exposes"] = []
    late["scenes"][4]["before_debate"] = 1
    late["scenes"][4]["pile"] = {"room": None, "place": "복도"}
    late["scenes"][4]["exposes"] = ["rain_heavy"]
    late_codes = {(e.code, e.location) for e in lint_story_slo(StoryCase.model_validate(late), allow_intro_silver_bullet=True)}
    assert ("E003", "debates[0].현관") in late_codes

    # Explicit rule.requires check: non-common rule requiring unexposed premise triggers E003.
    req_case = _phase2_full_case_data()
    req_case["rules"]["r_weapon_brass"]["requires"] = ["brass_dust_rule_explained"]
    req_codes = {(e.code, e.location) for e in lint_story_slo(StoryCase.model_validate(req_case))}
    assert ("E003", "debates[0].식칼") in req_codes
    req_case["scenes"][1]["exposes"].append("brass_dust_rule_explained")
    assert lint_story_slo(StoryCase.model_validate(req_case)) == []


def test_lint_story_slo_e007_simple_elimination():
    # Alibi-only cards already eliminate every other suspect -> E007 SIMPLE_ELIMINATION!
    data = _phase2_full_case_data()
    data["core"] = (
        "participant(p1;p2;p3;p4;p5). "
        "1 { cause(murder(P)) : participant(P) } 1. "
        "1 { weapon(knife); weapon(opener) } 1. "
        "1 { noise; quiet } 1."
    )
    data["open"] = ":- cause(murder(p1))."
    data["rules"] = {
        "r_alibi": {"asp": ":- alibi_clear(P), cause(murder(P))."},
        "r_weapon": {"asp": ":- weapon(knife), wound_brass, opener_brass."},
    }
    data["cards"] = {
        "출입 기록": {"kind": "record", "role": "alibi", "text": "p2, p4, p5는 함께 있었다.", "asp": "alibi_clear(p2). alibi_clear(p4). alibi_clear(p5)."},
        "정산 전표": {"kind": "item", "role": "trick", "text": "상처에 황동 가루가 있다.", "asp": "wound_brass."},
        "현관 메모": {"kind": "record", "role": "trick", "text": "편지칼은 황동제다.", "asp": "opener_brass."},
    }
    data["scenes"][3]["reveals"] = ["정산 전표", "현관 메모"]
    data["debates"] = [data["debates"][0]]
    codes = {e.code for e in lint_story_slo(StoryCase.model_validate(data))}
    assert "E007" in codes


def test_naf_templates_and_hard_fact_contamination_guard():
    assert locked_room_default() == "locked_room(R) :- door_locked(R), not hidden_passage_usable(R), not key_trick_proven(R)."
    assert alibi_default() == "alibi_valid(P,T) :- alibi_claimed(P,T), not alibi_faked(P,T), not clock_tampered(T), not decoy_signal_proven(T)."
    assert genre_disguise_default("appears_external", "forced_entry_staged", exceptions=("hall_dry",)) == (
        "appears_external :- forced_entry_staged, not hall_dry."
    )
    assert {"locked_room", "alibi_valid", "appears_external", "appears_accident", "appears_suicide"} <= set(NAF_TEMPLATES)

    # Hard-asserting a NAF default head (`locked_room(study).`) into establishes triggers E000 contamination error!
    data = _phase2_full_case_data()
    data["open"] += " door_locked(study)."
    data["rules"]["r_naf_locked"] = {"asp": locked_room_default()}
    data["debates"][0]["establishes"].append("locked_room(study).")
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert any(e.code == "E000" and "NAF 하드 팩트 오염" in e.message for e in errors), errors

    # A claim targeting a NAF default head (`:- not alibi_valid(p3,2020).`) depends on case.rules to be SAT
    # and must NOT false-positive E004 when retracted via a card + proven rule!
    naf_claim = _chained_case_data()
    naf_claim["open"] += " alibi_claimed(p3,2020)."
    naf_claim["rules"]["r_alibi_naf"] = {"asp": alibi_default()}
    naf_claim["rules"]["r_alibi_break"] = {"asp": "alibi_faked(p3,2020) :- entry_way(back), back_locked_late."}
    naf_claim["debates"][1]["links"][0]["claim"] = ":- not alibi_valid(p3,2020)."
    naf_claim["debates"][1]["links"][0]["counter"]["asp"] = ":- alibi_valid(p3,2020)."
    naf_claim["debates"][1]["establishes"] = ["alibi_faked(p3,2020)."]
    naf_claim["scenes"][1]["exposes"].append("alibi_claimed(p3,2020)")
    assert lint_story_slo(StoryCase.model_validate(naf_claim), allow_intro_silver_bullet=True) == []


def _publication_case_data():
    return {
        "core": "{ culprit(p3) }.",
        "rules": {"joint": {"asp": "a :- x, y."}},
        "cards": {
            "c1": {"asp": "x."},
            "c2": {"asp": "y."},
            "other": {"asp": "held_only."},
        },
        "debates": [{"links": [{
            "word": "단서", "claim": ":- a.", "expect": "break", "combo": {"mode": "joint"},
        }]}],
    }


def test_lint_publication_requires_justification_for_each_winning_proof():
    data = _publication_case_data()
    debate = data["debates"][0]
    debate["establishes"] = ["culprit(p3).", "held_only."]
    assert {(e.code, e.location) for e in lint_story_slo(data)} == {
        ("E012", "debates[0].establishes[0]"),
        ("E012", "debates[0].establishes[1]"),
    }

    debate["establishes"] = ["x."]
    assert lint_story_slo(data) == []
    data["cards"].update(c3={"asp": "z."}, c4={"asp": "w."})
    data["rules"]["alternative"] = {"asp": "a :- z, w."}
    assert {(e.code, e.location) for e in lint_story_slo(data)} == {
        ("E012", "debates[0].establishes[0]"),
    }


def test_lint_publication_accepts_entailed_facts_and_integrity_constraints():
    data = _publication_case_data()
    data["rules"]["joint"]["asp"] += " :- a, culprit(p3)."
    data["core"] += " __publication_violation."
    data["debates"][0]["links"][0]["establishes"] = [
        "a. :- culprit(p3).",
        ":- culprit(P), P = p3.",
    ]
    assert lint_story_slo(data) == []


def test_lint_publication_rejects_statements_other_than_ground_atoms_and_constraints():
    data = _publication_case_data()
    invalid = [
        "-negated.", "variable(X).", "left; right.", "{ chosen }.",
        "pooled(one;two).", "ranged(1..2).", "derived :- a.", "#program base.", "#show a/0.", "#include <incmode>.",
    ]
    data["debates"][0]["establishes"] = invalid
    assert {(e.code, e.location) for e in lint_story_slo(data)} >= {
        ("E012", f"debates[0].establishes[{index}]") for index in range(len(invalid))
    }


def test_lint_locked_study_uses_two_cards_to_defeat_the_default():
    data = {
        "core": "",
        "open": "door_locked(study).",
        "rules": {
            "default": {"asp": "appears_locked(R) :- door_locked(R), not key_trick_proven(R)."},
            "trick": {"asp": "key_trick_proven(R) :- thread_found(R), spare_key_found(R)."},
        },
        "cards": {"c1": {"asp": "thread_found(study)."}, "c2": {"asp": "spare_key_found(study)."}},
        "debates": [{"links": [{
            "word": "밀실", "claim": ":- not appears_locked(study).",
            "expect": "break", "combo": {"mode": "joint"},
        }]}],
    }
    assert lint_story_slo(data) == []
    del data["debates"][0]["links"][0]["combo"]
    data["cards"]["c1"]["asp"] = "key_trick_proven(study)."
    assert {(e.code, e.location) for e in lint_story_slo(data)} >= {
        ("E004", "debates[0].밀실"),
    }


def test_lint_replays_proofs_without_redundant_unexposed_open_facts():
    data = {
        "core": "{ claim }.",
        "open": "h1. h2.",
        "rules": {"clues": {"asp": ":- e, h1, claim. :- e, h2, claim."}},
        "cards": {"c1": {"asp": "e."}},
        "scenes": [{"reveals": ["c1"]}],
        "debates": [{"links": [{"word": "증언", "claim": ":- not claim.", "expect": "break"}]}],
    }
    errors = [e for e in lint_story_slo(data, allow_intro_silver_bullet=True) if e.code == "E003"]
    assert len(errors) == 1
    assert errors[0].location == "debates[0].증언"
    assert "h1" in errors[0].message and "h2" in errors[0].message

    data["cards"]["c2"] = {"asp": "e2."}
    data["scenes"][0]["reveals"].append("c2")
    data["rules"]["clues"]["asp"] += " :- e2, h1, claim."
    errors = [e for e in lint_story_slo(data, allow_intro_silver_bullet=True) if e.code == "E003"]
    assert len(errors) == 2
    assert sum("h2" in error.message for error in errors) == 1


def test_lint_replays_final_shift_even_without_rfc002():
    data = {
        "core": "",
        "open": "shield.",
        "rules": {"shift": {
            "asp": "claim :- not x. claim :- y, not shield. fallback :- x, not y.",
        }},
        "cards": {"c1": {"asp": "x."}, "c2": {"asp": "y."}},
        "scenes": [{"reveals": ["c1", "c2"]}],
        "debates": [{"links": [{
            "word": "증언", "claim": ":- not claim.", "expect": "break",
            "combo": {"mode": "shift", "claim": ":- not fallback."},
        }]}],
    }
    errors = [e for e in lint_story_slo(data) if e.code == "E003"]
    assert len(errors) == 1
    assert errors[0].location == "debates[0].증언"
    assert "shield" in errors[0].message


