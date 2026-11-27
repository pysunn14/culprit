import copy
import json

import pytest

from culprit import llm
from culprit.story.lint import lint_story_slo
from culprit.story.naf import NAF_TEMPLATES

from culprit.compiler import generate_logic as synthesis
from culprit.compiler import phase4_logic
from culprit.compiler.phase4_contracts import mark_debate_lines
from culprit.compiler.phase4_logic import Diagnostics, diagnostic_tier, normalize_to_card_ids, survivor_worlds
from .test_check_c2_v2 import PACK, logic as base_logic, pack
from .test_generate_pipeline import encode_logic


@pytest.fixture
def contracts(base_logic):
    _, legacy_schema, context = synthesis.logic_contract(PACK)
    _, blueprint_schema = synthesis.blueprint_contract(
        legacy_schema, context, require_zero_evidence=True, require_agree=True,
    )
    _, compile_schema, compile_data = synthesis.compile_contract(legacy_schema, context)
    case = copy.deepcopy(base_logic)
    case["scenario_art"] = next(iter(context.get("scenario_emblems", ())), None)
    culprit = next(person for person, role in case["table"]["participants"].items() if role == "murderer")
    others = [person for person in case["table"]["participants"] if person not in {culprit, context["table"]["player"]}]
    alpha, beta, gamma = others[:3]
    refuted = case["debates"][1]["links"][0]["speaker"]
    speaker_id = next(person["id"] for person in context["people"] if person["short_name"] == refuted)
    case["core"] = (
        "1 { " + "; ".join(f"culprit({person})" for person in (alpha, beta, gamma, culprit)) + " } 1. { false_witness }."
    )
    case["open"] = "known_time. known_voice."
    case["rules"] = {
        "joint": {"asp": f":- culprit({alpha}), trace(a), trace(b).", "common": False, "requires": ["known_time"]},
        "perjury": {"asp": ":- false_witness, known_time, known_voice. "
                           f":- culprit({beta}), lied({speaker_id}).", "common": False,
                    "requires": ["known_time", "known_voice"]},
        "agree": {"asp": f":- culprit({gamma}), trace(c).", "common": False, "requires": ["trace(c)"]},
        "one_place": {"asp": ":- at(P,R,T), at(P,S,T), R != S.", "common": True, "requires": []},
    }
    card_roles = ["negative", "meta", "trick", "alibi", "context", "alibi", "context"]
    for i, (card, role) in enumerate(zip(case["cards"].values(), card_roles, strict=True)):
        card.update(role=role, map_pin=None, asp=f"trace({chr(97 + i)}).")
    titles = list(case["cards"])
    patterns = ["combo_joint", "zero_perjury", "agree_card"]
    for index, (debate, pattern) in enumerate(zip(case["debates"], patterns, strict=True)):
        debate.update(establishes=[], followup=None)
        fourth = {**debate["links"][2], "word": "자국", "line": "자국도 살펴봤어."}
        debate["links"].append(fourth)
        for link in debate["links"]:
            link.update(establishes=[], combo=None, followup=None, agree=None,
                        zero_evidence=False, zero_evidence_mode=None)
        first, second, *_ = debate["links"]
        if index in (0, 2):
            for link in (first, second):
                link["agree"] = {"text": "그 기록은 살아 있다.", "holds": [f"culprit({culprit})"], "expect": "block",
                                 "combo": None, "zero_evidence": False, "zero_evidence_mode": None}
        if pattern == "combo_joint":
            first.update(claim=f":- not culprit({alpha}).", combo={"mode": "joint", "claim": None, "prompt": None},
                         establishes=[f":- culprit({alpha})."])
        elif pattern == "zero_perjury":
            first.update(claim=":- not false_witness.", zero_evidence=True, zero_evidence_mode="perjury",
                         establishes=[f"lied({speaker_id})."], followup={
                             "prompt": "그 목격자는 누구인가?",
                             "options": [{"label": "첫 목격자", "person": alpha, "correct": True},
                                         {"label": "둘째 목격자", "person": beta, "correct": False}],
                         })
        else:
            first.update(expect="block", block="lack", establishes=[f":- culprit({gamma})."])
            first["agree"]["expect"] = "agree"
    for role in case["roles"].values():
        role["exposes"] = []
    case["roles"]["b1"]["exposes"] = ["known_time", "known_voice"]
    case["premise_glosses"] = {"known_time": "낭독회 시각이 알려졌다.", "known_voice": "낭독회 목소리를 들었다.",
                              "trace(a)": "난간에 작은 흔적이 남았다.", "trace(c)": "탁자에 작은 흔적이 남았다."}
    case["exposes_by_role"] = {f"card:{titles[0]}": ["trace(a)"], f"card:{titles[2]}": ["trace(c)"]}
    room = next(iter(context["rooms"]))
    case["chronicle"] = [
        {"time": "18:30", "place": room, "summary": "낭독회가 문을 열었다.", "source": "scene",
         "after_scene": 0, "after_debate": None, "after_card": None},
        {"time": "18:45", "place": room, "summary": "복도에서 잠금 장치가 내려갔다.", "source": "card",
         "after_scene": None, "after_debate": None, "after_card": titles[0]},
        {"time": "1라운드 논파", "place": None, "summary": "첫 목격은 다른 인물이었다.", "source": "debate",
         "after_scene": None, "after_debate": 0, "after_card": None},
    ]
    case = normalize_to_card_ids(case)
    blueprint = {
        "title": case["title"], "scenario_art": case["scenario_art"], "culprit_id": culprit, "crime_room": room,
        "core_crime": {"method": "습관을 이용한 함정", "time": "18:45", "victim_routine": "낭독회에 문을 잠근다."},
        "cover_up_loops": [
            {"threat": "문이 열린 기록", "operator": "고장으로 위장", "layer": "공간",
             "meta_evidence": "마모된 잠금 장치", "negative_evidence_diff": "가루가 쌓인 경첩이 마르다."},
            {"threat": "연회 시각이 어긋남", "operator": "기록 순서 변경", "layer": "시간",
             "meta_evidence": "구김선 두 줄", "negative_evidence_diff": "뒷장의 눌린 글자가 없다."},
        ],
        "cards_plan": [
            {"id": card_id, "title": card["title"], "observation_summary": card["text"],
             **{key: card[key] for key in ("room", "kind", "art", "subject", "speaker", "map_pin", "role")}}
            for card_id, card in case["cards"].items()
        ],
        "premises_plan": [
            {"source": "b1", "gloss": case["premise_glosses"]["known_time"]},
            {"source": "b1", "gloss": case["premise_glosses"]["known_voice"]},
            {"source": "card:c1", "gloss": case["premise_glosses"]["trace(a)"]},
        ],
        "rounds_plan": [
            {"agenda": debate["agenda"], "speaker": debate["speaker"],
             "eliminated_escape_hypotheses": ["첫 목격 타임스탬프는 정확했다."],
             "establishes_summary": "처음 들은 시각을 좁혔다.", "pattern": pattern,
             "has_followup": i == 1, "dual_button_count": 0 if i == 1 else 2,
             "red_words_plan": [link["word"] for link in debate["links"]]}
            for i, (debate, pattern) in enumerate(zip(case["debates"], patterns, strict=True))
        ],
        "chronicle_plan": [{key: entry[key] for key in ("time", "place", "summary")} for entry in case["chronicle"][:2]],
    }
    return blueprint, blueprint_schema, case, compile_schema, compile_data, (alpha, beta, gamma, culprit)


def encode(case):
    output = encode_logic(copy.deepcopy(case))
    output["debates"] = mark_debate_lines(output["debates"])
    output["premise_glosses"] = [{"id": atom, "gloss": gloss} for atom, gloss in case["premise_glosses"].items()]
    output["exposes_by_role"] = [{"id": source, "exposes": list(atoms)}
                                 for source, atoms in case["exposes_by_role"].items()]
    return output


def offline_model(monkeypatch, model):
    calls = []

    def run(prompt, schema, directory, settings, _heartbeat):
        instructions, data = prompt.split("\n\n{", 1)
        stage = directory.parent.name
        number = int(directory.name)
        context = json.loads("{" + data)
        calls.append((stage, number, context, instructions))
        return llm.ModelResult(model(stage, number, context), {}, 0)

    monkeypatch.setattr(llm, "run_model", run)
    return calls


def generate(tmp_path):
    return synthesis.generate_logic(
        PACK, settings=llm.model_settings("codex", "fixture", "high", 1800), root=tmp_path,
        slo=True, require_zero_evidence=True, require_agree=True, strict_warn=True,
    )


def compile_patch(**updates):
    return {"open": None, "rules_upsert": [], "rules_remove": [], "readings_upsert": [], "readings_remove": [],
            "cards_upsert": [], "debates_replace": [], "truth": None, **updates}


def presentation_patch(**updates):
    return {"card_titles": [], "card_map_pins": [], "exposes_by_role": [], "roles_exposes": [],
            "premise_glosses": [], "rule_scopes": [], "readings": None, "chronicle": None, "briefing": None, **updates}


@pytest.mark.parametrize("repair", [False, True], ids=["compile", "compile-patch"])
def test_compile_prompts_define_what_a_winning_move_can_establish(repair):
    if repair:
        prompt = synthesis.COMPILE_PATCH_INSTRUCTIONS
    else:
        _, schema, context = synthesis.logic_contract(PACK)
        prompt, _, _ = synthesis.compile_contract(schema, context)
    assert "E012" in prompt
    assert "정답 링크와 라운드의 establishes" in prompt
    assert "Gamma_t" in prompt and "실제로 제출한 카드" in prompt
    assert "공개 조건을 충족한 규칙" in prompt
    assert "모든 안정 모델에서" in prompt
    assert "제출하지 않은 카드" in prompt
    assert "양의 ground atom과 무결성 제약" in prompt
    assert "반박 정답 zero_perjury에서만" in prompt
    assert "최대 한 개" in prompt
    assert "lied, perjury, contradicted, false_claim, exposed_lie" in prompt
    assert "첫 인수는 반박당한 고리의 화자 인물 ID" in prompt
    assert "위증 원자를 추가한 문맥" in prompt
    assert "동의 정답에는 카드를 제출한다" in prompt


@pytest.mark.parametrize("repair", [False, True], ids=["compile", "compile-patch"])
def test_compile_prompts_check_final_board_and_last_round_hand(repair):
    if repair:
        prompt = synthesis.COMPILE_PATCH_INSTRUCTIONS
    else:
        _, schema, context = synthesis.logic_contract(PACK)
        prompt, _, _ = synthesis.compile_contract(schema, context)
    assert "Gamma_T" in prompt
    assert "H_{T-1}" in prompt
    assert "마지막 토론 시작 때 실제로 보유한 카드" in prompt


def test_unsupported_establishes_is_a_tier_one_compile_error():
    location = "debates[0].기록.establishes[0]"
    finding = f"E012 {location}: 제출한 카드에서 도출되지 않습니다."
    report = Diagnostics(["E005 debates[0]: 수축", finding])
    repair = synthesis.repair_context(report, None, None)
    assert repair["tier"] == "T1"
    assert repair["failures"] == [finding]
    assert repair["locations"] == [location]


def test_t4_readings_contract_allows_null_or_nonempty_id_asp_records(contracts):
    _, _, _, compile_schema, *_ = contracts
    schema = synthesis.t4_patch_schema(compile_schema)
    assert synthesis.schema_failures(presentation_patch(), schema) == []
    reading = {"id": "optional", "asp": ":- extra."}
    assert synthesis.schema_failures(presentation_patch(readings=[reading]), schema) == []
    for malformed in ([], [{"id": "optional"}], [{**reading, "common": False}], [{**reading, "asp": ""}]):
        assert any("readings" in failure for failure in synthesis.schema_failures(
            presentation_patch(readings=malformed), schema,
        ))


@pytest.mark.parametrize("omit_common", [False, True], ids=["explicit-false", "missing"])
def test_t4_applier_rejects_promoting_conditional_rules(contracts, omit_common):
    _, _, case, *_ = contracts
    if omit_common:
        del case["rules"]["joint"]["common"]
    patch = presentation_patch(rule_scopes=[{"id": "joint", "common": True, "requires": []}])

    with pytest.raises(ValueError, match=r"^rule_scopes: 'joint'.*common=false.*common=true"):
        synthesis.apply_t4_patch(case, patch)


@pytest.mark.parametrize("rule_id", ["one_place", "joint"], ids=["narrow-common", "update-conditional"])
def test_t4_applier_can_update_conditional_rule_requirements(contracts, rule_id):
    _, _, case, *_ = contracts
    updates = {"common": False, "requires": ["known_voice"]}
    patch = presentation_patch(rule_scopes=[{"id": rule_id, **updates}])
    original = copy.deepcopy(case)
    expected = copy.deepcopy(case)
    expected["rules"][rule_id].update(updates)

    assert synthesis.apply_t4_patch(case, patch) == expected
    assert case == original


@pytest.mark.parametrize("patch", [False, True], ids=["compile", "t4-patch"])
def test_chronicle_contract_limits_after_debate_to_existing_rounds(contracts, patch):
    _, _, case, compile_schema, data, _ = contracts
    output = encode(case)
    schema = compile_schema
    if patch:
        output = presentation_patch(chronicle=output["chronicle"])
        schema = synthesis.t4_patch_schema(compile_schema)

    count = data["debate_count"]
    for index in (None, 0, count - 1):
        output["chronicle"][2]["after_debate"] = index
        assert synthesis.schema_failures(output, schema) == []
    output["chronicle"][2]["after_debate"] = count
    failure, = synthesis.schema_failures(output, schema)
    assert failure.startswith("schema output.chronicle[2].after_debate:")


@pytest.mark.parametrize(("failures", "field"), [
    (["읽어 넣기 optional: 카드 없이도 지우는 세계가 없음(사건 원자를 건드리지 않음)"], "readings"),
    (["chronicle[1].after_card: 사건 카드 ID 필요"], "chronicle"),
    (["briefing[1] (b1): 사건 속 문단에 말판 표현을 쓸 수 없음"], "briefing"),
    (["재판 전 사건 경위(briefing)가 없음"], "briefing"),
    (["E003 briefing.exposes: 도입 전체 포석 최대 4개"], None),
    (["읽어 넣기 optional: 켜면 사건이 모순"], None),
])
def test_t4_applier_replaces_only_arrays_with_a_matching_t4_failure(contracts, failures, field):
    _, _, case, *_ = contracts
    original = copy.deepcopy(case)
    readings = {"replacement": {"asp": ":- extra."}}
    chronicle = [{**case["chronicle"][0], "summary": "낭독회가 시작됐다."}]
    briefing = [*case["briefing"][:-1], "주인이 쓰러져 있었다."]
    patch = presentation_patch(readings=[{"id": "replacement", **readings["replacement"]}],
                               chronicle=chronicle, briefing=briefing)
    expected = copy.deepcopy(case)
    if field is not None:
        expected[field] = {"readings": readings, "chronicle": chronicle, "briefing": briefing}[field]
    assert synthesis.apply_t4_patch(case, patch, active_failures=failures) == expected
    assert synthesis.apply_t4_patch(case, presentation_patch(), active_failures=failures) == case == original


@pytest.mark.parametrize(("n", "changes", "code"), [
    (1, {"has_followup": False}, "E008"),
    (1, {"pattern": "zero_lemma"}, "schema"),
    (2, {"pattern": "agree_zero_lemma"}, "schema"),
    (2, {"pattern": "agree_zero_perjury"}, "schema"),
    (0, {"dual_button_count": 1}, "E009"),
    (0, {"dual_button_count": 0}, "W001"),
])
def test_guard_blocks_compile_until_blueprint_is_repaired(contracts, tmp_path, monkeypatch, n, changes, code):
    blueprint, blueprint_schema, case, *_ = contracts
    invalid = copy.deepcopy(blueprint)
    invalid["rounds_plan"][n].update(changes)
    assert any(failure.startswith(code) for failure in synthesis.check_blueprint(invalid, blueprint_schema))
    assert synthesis.check_blueprint(blueprint, blueprint_schema, require_zero_evidence=True, require_agree=True) == []
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kwargs: [])

    def model(stage, number, data):
        if stage == "logic-blueprint":
            if number == 1:
                return invalid
            assert data["repair"]["previous_output"] == invalid
            assert any(failure.startswith(code) for failure in data["repair"]["failures"])
            return blueprint
        assert data["blueprint"] == blueprint
        assert data["naf_templates"] == NAF_TEMPLATES
        return encode(case)

    calls = offline_model(monkeypatch, model)
    assert generate(tmp_path) == case
    assert [stage for stage, *_ in calls] == ["logic-blueprint", "logic-blueprint", "logic-compile"]


def test_blueprint_pack_display_chronicle_and_mandatory_mix(contracts):
    blueprint, schema, *_ = contracts
    invalid = copy.deepcopy(blueprint)
    invalid["cards_plan"][0]["room"] = "missing_room"
    assert any("cards_plan[0].room" in issue for issue in synthesis.check_blueprint(invalid, schema))
    invalid = copy.deepcopy(blueprint)
    invalid["cards_plan"][0].update(role="context", observation_summary="따라서 범인은 손님이다.")
    invalid["premises_plan"][0].update(source="card:c99", gloss="no translation")
    invalid["rounds_plan"][1]["pattern"] = "card"
    invalid["rounds_plan"][2]["pattern"] = "card"
    invalid["chronicle_plan"].reverse()
    invalid["chronicle_plan"][0]["summary"] = "수사  중"
    problems = synthesis.check_blueprint(invalid, schema, require_zero_evidence=True, require_agree=True)
    for term in ("observation_summary", "negative", "premises_plan[0].source", ".gloss", "zero_perjury",
                 "agree_*", "오름차순", "수사 시점"):
        assert any(term in problem for problem in problems), (term, problems)


def test_blueprint_repair_budget_stops_before_compile(contracts, tmp_path, monkeypatch):
    blueprint, *_ = contracts
    invalid = copy.deepcopy(blueprint)
    invalid["rounds_plan"][0]["dual_button_count"] = 1
    calls = offline_model(monkeypatch, lambda stage, number, data: invalid)
    with pytest.raises(ValueError, match="logic-blueprint 복구 2회 소진"):
        generate(tmp_path)
    assert [stage for stage, *_ in calls] == ["logic-blueprint"] * (synthesis.MAX_BLUEPRINT_REPAIRS + 1)


def test_slo_rejects_impossible_required_patterns_before_model(tmp_path):
    with pytest.raises(ValueError, match="토론 3개 이상 필요"):
        synthesis.generate_logic(PACK, debates=2, root=tmp_path, slo=True,
                                 require_zero_evidence=True, require_agree=True)


def test_clean_diagnostics_and_failure_tiers(contracts, monkeypatch):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kwargs: [])
    actual, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert actual == case and report.score == (0, 0)
    _, report = synthesis.cegis_diagnostics({}, schema, blueprint, data, PACK, strict_warn=True)
    assert report.tier == 1 and report.active[0].startswith("schema output")
    invalid = encode(case)
    invalid["rules"].append(invalid["rules"][0])
    _, report = synthesis.cegis_diagnostics(invalid, schema, blueprint, data, PACK, strict_warn=True)
    assert report.tier == 1 and "중복" in report.active[0]
    errors = ["E003 b1: exposure", "E004 debates[0].a: shallow", "E006 case: escape", "W001 case: button"]
    report = Diagnostics(errors)
    assert report.score == (3, 4)
    assert report.active == ["E006 case: escape"]
    assert report.score < Diagnostics(["E010 debates[0]: contradiction"]).score
    assert Diagnostics(["E006 case: escape"]).score < report.score


def test_actual_clingo_worlds_include_cumulative_and_perjury_deltas(contracts, pack):
    _, _, case, _, _, (alpha, beta, gamma, culprit) = contracts
    link = case["debates"][1]["links"][0]
    speaker_ids = {person.short_name: person.id for person in pack.people}
    unrelated_event = f"lied({speaker_ids[link['speaker']]},other_claim)."
    link["establishes"] = [unrelated_event]
    case["debates"][2]["establishes"] = [f":- culprit({gamma})."]
    findings = [f"{issue.code} {issue.location}: {issue.message}" for issue in lint_story_slo(case, speaker_ids=speaker_ids)
                if issue.code in {"E005", "E006"}]
    worlds = survivor_worlds(case, findings)
    word = case["debates"][1]["links"][0]["word"]
    for location in ("debates[1]", f"debates[1].{word}"):
        step, = worlds[location]
        assert step["proven_before"] == (f":- culprit({alpha}).",)
        assert step["added"] == (unrelated_event,)
        assert step["before"] == step["after"] == {
            "count": 2, "examples": sorted([(f"culprit({beta})",), (f"culprit({gamma})",)]),
        }
    assert worlds["case"] == [{
        "proven": (f":- culprit({alpha}).", unrelated_event, f":- culprit({gamma})."),
        "count": 1, "examples": [(f"culprit({beta})",)],
        "with_held_cards": {"count": 1, "examples": [(f"culprit({beta})",)]},
    }]
    assert all(f"culprit({culprit})" not in str(step) for step in worlds.values())


def test_e006_repair_reports_escape_worlds_reopened_by_collected_cards():
    ends_escape = ":- culprit(guest), not spare."
    case = {
        "core": "1 { culprit(guard); culprit(guest) } 1. { claim }.",
        "rules": {"proof": {"asp": ":- claim, key. :- culprit(guest), key, not spare."}},
        "cards": {"key": {"asp": "key."}, "spare": {"asp": "spare."}},
        "table": {"participants": {"guard": "murderer", "guest": "citizen"}},
        "debates": [{"links": [{"word": "단서", "expect": "break", "claim": ":- not claim.",
                                "establishes": [ends_escape]}]}],
    }
    escape, = [issue for issue in lint_story_slo(case) if issue.code == "E006"]
    assert "수집한 카드를 포함한 최종 문맥" in escape.message
    report = Diagnostics([f"{escape.code} {escape.location}: {escape.message}"])
    repair = synthesis.repair_context(report, None, case)
    assert repair["survivor_worlds"]["case"] == [{
        "proven": (ends_escape,), "count": 0, "examples": [],
        "with_held_cards": {"count": 1, "examples": [("culprit(guest)",)]},
    }]


@pytest.mark.parametrize("late_reveal", [None, 1])
def test_e006_repair_excludes_cards_missing_from_the_final_round_hand(late_reveal):
    ends_escape = ":- culprit(guest), not spare."
    case = {
        "core": "1 { culprit(guard); culprit(guest) } 1. { claim }.",
        "rules": {"proof": {"asp": ":- claim, key."}},
        "cards": {"key": {"asp": "key."}, "spare": {"asp": "spare."}},
        "table": {"participants": {"guard": "murderer", "guest": "citizen"}},
        "debates": [{"links": [{"word": "단서", "expect": "break", "claim": ":- not claim.",
                                "establishes": [ends_escape]}]}],
        "scenes": [{"before_debate": 0, "reveals": ["key"]}],
    }
    if late_reveal is not None:
        case["scenes"].append({"before_debate": late_reveal, "reveals": ["spare"]})

    worlds = survivor_worlds(case, ["E006 case: 탈출 모델이 남았습니다."])
    assert worlds["case"] == [{
        "proven": (ends_escape,), "count": 0, "examples": [],
        "with_held_cards": {"count": 0, "examples": []},
    }]


def test_compiler_repair_rolls_back_with_the_best_diagnostics_and_worlds(contracts, tmp_path, monkeypatch):
    blueprint, _, case, _, _, (alpha, beta, gamma, _) = contracts
    checks = [
        ["E005 debates[1]: 수축", "E004 debates[2]: 깊이"],
        ["E000 case: 모순", "E010 debates[0]: 모순"],
        ["E004 debates[2]: 깊이"],
        [],
    ]

    def check(case, **kwargs):
        assert kwargs == {"stage": "logic", "v2": True, "pack_dir": PACK, "slo": True, "strict_warn": True}
        return checks.pop(0)

    monkeypatch.setattr(synthesis, "check_case", check)

    def model(stage, number, data):
        if stage == "logic-blueprint":
            return blueprint
        if stage == "logic-compile":
            return {**encode(case), "open": case["open"] + " % candidate 1"}
        assert stage == "logic-compile-patch"
        repair = data["repair"]
        expected_baseline = 1 if number <= 2 else 3
        assert repair["previous_output"]["open"].endswith(f"candidate {expected_baseline}")
        if number <= 2:
            assert repair["tier"] == "T2" and repair["failures"] == ["E005 debates[1]: 수축"]
            assert repair["locations"] == ["debates[1]"]
            step, = repair["survivor_worlds"]["debates[1]"]
            assert step["proven_before"] == [f":- culprit({alpha})."]
            assert step["before"]["examples"] == sorted([[f"culprit({beta})"], [f"culprit({gamma})"]])
            assert step["after"]["examples"] == [[f"culprit({gamma})"]]
        else:
            assert repair["tier"] == "T3" and repair["failures"] == ["E004 debates[2]: 깊이"]
            assert "survivor_worlds" not in repair
        return compile_patch(open=case["open"] + f" % candidate {number + 1}")

    calls = offline_model(monkeypatch, model)
    final = generate(tmp_path)
    assert final["open"].endswith("candidate 4")
    assert not checks and len(calls) == 5


@pytest.mark.parametrize("patch", [compile_patch(), dict.fromkeys(compile_patch()), {}],
                         ids=["schema-shaped", "all-null", "empty-object"])
def test_empty_compile_patch_goes_directly_to_full_compile(contracts, tmp_path, monkeypatch, patch):
    blueprint, _, case, *_ = contracts
    checks = [["E001 debates[0]: 은탄환"], []]
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kwargs: checks.pop(0))

    def model(stage, number, data):
        if stage == "logic-blueprint":
            return blueprint
        if stage == "logic-compile-patch":
            return patch
        if number == 2:
            assert data["repair"]["previous_output"] == encode(case)
            assert data["repair"]["failures"] == ["E001 debates[0]: 은탄환"]
        return encode(case)

    calls = offline_model(monkeypatch, model)
    assert generate(tmp_path) == case
    assert not checks
    assert [stage for stage, *_ in calls] == [
        "logic-blueprint", "logic-compile", "logic-compile-patch", "logic-compile",
    ]


def test_compile_patch_can_clear_nonempty_open(contracts, tmp_path, monkeypatch):
    blueprint, _, case, *_ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda candidate, **kwargs:
                        ["E001 debates[0]: 은탄환"] if candidate["open"] else [])

    def model(stage, number, data):
        if stage == "logic-blueprint":
            return blueprint
        if stage == "logic-compile-patch":
            return compile_patch(open="")
        return {**encode(case), "open": "first_piece."}

    calls = offline_model(monkeypatch, model)
    assert generate(tmp_path)["open"] == ""
    assert [stage for stage, *_ in calls] == ["logic-blueprint", "logic-compile", "logic-compile-patch"]


@pytest.mark.parametrize(("field", "index", "key", "value"), [
    ("chronicle", 2, "after_debate", 3),
    ("roles", 0, "role", "잘못된 역할"),
    ("briefing", 0, None, ""),
])
def test_unpatchable_t1_error_goes_directly_to_full_compile(
    contracts, tmp_path, monkeypatch, field, index, key, value,
):
    blueprint, _, case, *_ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kwargs: [])

    def model(stage, number, data):
        if stage == "logic-blueprint":
            return blueprint
        assert stage == "logic-compile"
        output = encode(case)
        if number == 1:
            if key is None:
                output[field][index] = value
            else:
                output[field][index][key] = value
        else:
            repair = data["repair"]
            assert repair["tier"] == "T1"
            assert any(location.startswith(f"output.{field}[") for location in repair["locations"])
        return output

    calls = offline_model(monkeypatch, model)
    assert generate(tmp_path) == case
    assert [stage for stage, *_ in calls] == ["logic-blueprint", "logic-compile", "logic-compile"]


def test_compiler_retries_malformed_response_then_draws_one_new_blueprint(contracts, tmp_path, monkeypatch):
    blueprint, _, case, *_ = contracts
    new_blueprint = {**blueprint, "title": "다른 설계"}

    def check(case, **kwargs):
        return [] if case["title"] == new_blueprint["title"] else ["E001 debates[0]: 은탄환"]

    monkeypatch.setattr(synthesis, "check_case", check)

    def model(stage, number, data):
        if stage == "logic-blueprint":
            if number == 2:
                assert data["redraw"]["reason"] == "T3 E001 debates[0]: 은탄환"
                assert "previous_output" not in data["redraw"]
                return new_blueprint
            return blueprint
        if stage == "logic-compile-patch":
            if number == 1:
                raise llm.ModelError("siwc output is not a valid JSON object (fixture)")
            return compile_patch()
        if number == 1:
            raise llm.ModelError("codex output is not JSON (fixture)")
        if number == 2:
            assert data["repair"]["tier"] == "T1"
            assert data["repair"]["failures"][0].startswith("parse logic-compile:")
        if number <= 3:
            return encode(case)
        assert data["blueprint"] == new_blueprint and "repair" not in data
        return encode({**case, "title": new_blueprint["title"]})

    calls = offline_model(monkeypatch, model)
    assert generate(tmp_path)["title"] == new_blueprint["title"]
    assert [stage for stage, *_ in calls] == [
        "logic-blueprint", "logic-compile", "logic-compile", "logic-compile-patch", "logic-compile-patch",
        "logic-compile", "logic-blueprint", "logic-compile",
    ]


def test_compiler_prefers_solver_tier_before_surgical_presentation(contracts, tmp_path, monkeypatch):
    blueprint, _, case, *_ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda candidate, **kw:
                        ["E000 case: 모순"] if candidate["open"].endswith("candidate 1") else [])

    def model(stage, number, data):
        if stage == "logic-blueprint":
            return blueprint
        if stage == "logic-compile":
            output = encode(case)
            output["open"] += " % candidate 1"
            output["roles"][0]["exposes"] = ["known_time"]
            return output
        if stage == "logic-compile-patch":
            assert data["repair"]["failures"] == ["E000 case: 모순"]
            return compile_patch(open=case["open"] + " % candidate 2")
        assert stage == "logic-t4-patch"
        assert any("b0.exposes" in failure for failure in data["failures"])
        assert data["replacement_fields"] == []
        return presentation_patch(roles_exposes=[{"id": "b0", "exposes": []}], readings=[],
                                  briefing=["바꿀 필요가 없는 문단."], chronicle=[{"summary": "불필요한 변경"}])

    offline_model(monkeypatch, model)
    assert generate(tmp_path) == {**case, "open": case["open"] + " % candidate 2"}


@pytest.mark.parametrize(("finding", "tier"), [
    ("E003 debates[2].첫 촬영: 미선언 전제(UNDEFINED_PREMISE): "
     "카드 없는 정답의 확정 사실 'attack_at(2110)'에 선행 근거가 없습니다.", 3),
    ("E003 debates[2].첫 촬영.agree: 미선언 전제(UNDEFINED_PREMISE): "
     "카드 없는 정답의 확정 사실 'attack_at(2110)'에 선행 근거가 없습니다.", 3),
    ("E003 debates[2].첫 촬영: 미선언 전제(UNDEFINED_PREMISE): "
     "규칙 'sequence'의 필수 포석 'trace(a)'가 토론 전 exposes(V_t)에 없습니다.", 4),
    ("E003 card:c1: 포석 'trace(a)'의 premise_glosses 필요", 4),
    ("E003 roles['b1'].exposes: 포석 누락", 4),
    ("E003 exposes_by_role: 존재하는 카드만 허용", 4),
    ("E003 premise_glosses['trace(a)']: 작성 메모 없이 자연스러운 한국어 한 줄 필요", 4),
    ("E003 rules['sequence']: common=false 규칙에는 requires가 필요함", 4),
    ("E003 rules['sequence']: requires 포석 'trace(a)'를 exposes에 배치해야 함", 4),
    ("E003 briefing.exposes: 도입 전체 포석 최대 4개", 4),
])
def test_tier_of_undeclared_premise_depends_on_the_repair_location(finding, tier):
    assert diagnostic_tier(finding) == tier


@pytest.mark.parametrize("dead_fact", [False, True], ids=["undeclared-fact", "dead-fact-in-truth"])
def test_compiler_patches_debate_findings_before_t4_freeze(contracts, tmp_path, monkeypatch, dead_fact):
    blueprint, _, case, *_ = contracts
    invalid = copy.deepcopy(case)
    link = invalid["debates"][1]["links"][0]
    location = f"debates[1].{link['word']}"
    atom = "lied(p4,first_capture_2118)" if dead_fact else "attack_at(2110)"
    fact = f"{atom}."
    if dead_fact:
        location += f".establishes[{len(link['establishes'])}]"
        finding = f"E002 {location}: 미사용 확정 사실(DEAD_FACT): {fact!r}가 이후 라운드 증명에 기여하지 않습니다."
        invalid["truth"].append(atom)
    else:
        finding = (f"E003 {location}: 미선언 전제(UNDEFINED_PREMISE): "
                   f"카드 없는 정답의 확정 사실 {atom!r}에 선행 근거가 없습니다.")
    link["establishes"].append(fact)

    def check(candidate, **kwargs):
        if fact in candidate["debates"][1]["links"][0]["establishes"]:
            return [finding]
        if atom in candidate["truth"]:
            return [f"진상 {atom!r}이 증거로 정해지지 않음"]
        return []

    monkeypatch.setattr(synthesis, "check_case", check)
    monkeypatch.setattr(phase4_logic, "check_case", check)

    def model(stage, number, data):
        if stage == "logic-blueprint":
            return blueprint
        if stage == "logic-compile":
            return encode(invalid)
        assert stage == "logic-compile-patch"
        assert data["repair"]["tier"] == "T3"
        assert data["repair"]["failures"] == [finding]
        assert data["repair"]["locations"] == [location]
        assert data["repair"]["previous_output"] == encode(invalid)
        return compile_patch(
            debates_replace=[{"index": 1, "debate": encode(case)["debates"][1]}],
            truth=case["truth"] if dead_fact else None,
        )

    calls = offline_model(monkeypatch, model)
    assert generate(tmp_path) == case
    assert [stage for stage, *_ in calls] == ["logic-blueprint", "logic-compile", "logic-compile-patch"]


def test_valid_checker_cannot_hide_removed_blueprint_action_or_chronicle_copy(contracts, monkeypatch):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kwargs: [])
    invalid = encode(case)
    invalid["debates"][1]["links"][0].update(zero_evidence=False, zero_evidence_mode=None)
    invalid["chronicle"][1]["summary"] = invalid["cards"][0]["text"]
    actual, report = synthesis.cegis_diagnostics(invalid, schema, blueprint, data, PACK, strict_warn=True)
    assert report.tier == 1
    assert any("설계도의 정답 패턴" in failure for failure in report.active)
    assert any("관찰 카드 복사" in failure for failure in report.failures)
    assert synthesis.action_requirement_failures(actual, require_zero_evidence=True, require_agree=True) == [
        "zero_perjury 반박 정답 최소 하나 필요",
    ]


def test_illegal_zero_evidence_actions_do_not_satisfy_action_requirements(contracts):
    _, _, case, *_ = contracts
    case["debates"][1]["links"][0]["zero_evidence_mode"] = "lemma"
    case["debates"][2]["links"][0]["agree"].update(zero_evidence=True, zero_evidence_mode="perjury")
    failures = synthesis.action_requirement_failures(case, require_zero_evidence=True, require_agree=True)
    assert failures == ["zero_perjury 반박 정답 최소 하나 필요", "agree_* 동의 정답 최소 하나 필요"]


def test_compile_rejects_core_without_detectable_culprit_even_without_zero_evidence(contracts, monkeypatch):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kwargs: [])
    blueprint["rounds_plan"][1]["pattern"] = "card"
    case["debates"][1]["links"][0].update(zero_evidence=False, zero_evidence_mode=None)
    case["core"] = "1 { hypothesis(first); hypothesis(second) } 1."
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert report.tier == 1
    assert len(report.active) == 1 and report.active[0].startswith("E000 core:")
    assert f"culprit({blueprint['culprit_id']})" in report.active[0]


@pytest.mark.parametrize(("counts", "expected"), [
    ((1, 0, 0, 0), "b0.exposes"),
    ((0, 3, 0, 0), "b1.exposes"),
    ((0, 2, 2, 1), "도입 전체"),
])
def test_intro_exposure_budgets_apply_to_blueprint_and_compile(contracts, monkeypatch, counts, expected):
    blueprint, blueprint_schema, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    original_atoms = iter(("known_time", "known_voice", "a", "b", "c"))
    blueprint["premises_plan"] = [premise for premise in blueprint["premises_plan"] if premise["source"].startswith("card:")]
    for index, count in enumerate(counts):
        source = f"b{index}"
        atoms = [next(original_atoms) for _ in range(count)]
        case["roles"][source]["exposes"] = atoms
        for atom in atoms:
            gloss = case["premise_glosses"].setdefault(atom, f"{atom} 기록을 관찰했다.")
            blueprint["premises_plan"].append({"source": source, "gloss": gloss})
    blueprint_expected = "'b0'" if counts[0] else expected
    assert any(blueprint_expected in failure for failure in synthesis.check_blueprint(blueprint, blueprint_schema))
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert any(expected in failure for failure in report.active)


@pytest.mark.parametrize("phrase", ["말판에서", "온실 칸에서", "역할 카드", "플레이한다", "보드게임"])
def test_non_table_briefing_rejects_meta_terms(contracts, monkeypatch, phrase):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    case["briefing"][1] = f"손님이 {phrase} 말을 꺼냈다."
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert len(report.active) == 1 and "briefing[1]" in report.active[0]


@pytest.mark.parametrize("paragraph", [
    "쓰러진 주인과 접촉한 사람은 한 명이다.",
    "외부 침입 가설에서 외부인은 폭우가 시작된 뒤 정원에서 출발한다.",
])
def test_table_briefing_rejects_solver_conditions(contracts, monkeypatch, paragraph):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    case["briefing"][0] = paragraph
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert len(report.active) == 1 and "briefing[0]" in report.active[0]


def test_intro_exposure_limits_preserve_boundaries_and_follow_roles(contracts, monkeypatch):
    blueprint, blueprint_schema, case, schema, data, _ = contracts
    case["briefing"][1] = "저녁 6시 반, 손님들은 흩어졌다. 한 사람은 회랑 문 옆에서 봉인을 확인했다."
    case["premise_glosses"].update({
        "door_opened(gallery,kitchen)": "손님이 회랑에서 주방으로 들어오며 문을 열었다.",
        "seal_intact(gallery)": "회랑 문에 붙인 봉인이 그대로 있었다.",
    })
    extra = ["door_opened(gallery,kitchen)", "seal_intact(gallery)"]
    case["roles"]["b2"]["exposes"] = extra
    blueprint["premises_plan"].extend({"source": "b2", "gloss": case["premise_glosses"][atom]} for atom in extra)
    assert synthesis.check_blueprint(blueprint, blueprint_schema) == []
    case["rules"]["board"] = {"asp": "connected(garden,kitchen). board_connection(garden,kitchen).",
                             "common": True, "requires": []}
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert report.active == []

    case["briefing"].append("모임이 계속됐다.")
    case["roles"]["b4"] = {**case["roles"]["b0"], "exposes": ["seal_intact(gallery)"]}
    report = phase4_logic.diagnose_compiled(case, PACK, blueprint=blueprint, strict_warn=True,
                                            verify=lambda *args, **kw: [])
    assert any("b0.exposes" in failure for failure in report.active)


def test_compile_checks_individual_plants_and_common_rules(contracts, monkeypatch):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    case["roles"]["b1"]["exposes"].remove("known_voice")
    case["rules"]["perjury"].update(common=True, requires=[])
    case["rules"]["device_protocol"] = {"common": True, "requires": [], "asp": "seal_breaks(R) :- door_opens(R)."}
    case["rules"]["hidden_witness"] = {"common": True, "requires": [], "asp": ":- witness_at(p2, hall, 2030), culprit(p3)."}
    case["rules"]["false_topology"] = {"common": True, "requires": [], "asp": ":- board_connection(p2, 2030)."}
    victim = next(person["id"] for person in data["people"] if not person["cast"])
    case["rules"]["named_victim"] = {"common": True, "requires": [], "asp": f":- present({victim}), noisy."}
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    for term in ("낭독회 목소리를 들었다.", "perjury", "device_protocol", "hidden_witness", "false_topology", "named_victim"):
        assert any(term in failure and "common=" in failure for failure in report.active)

    for rule in case["rules"].values():
        rule.update(common=True, requires=[])
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert any("common=false 사건 규칙이 최소 하나" in failure for failure in report.active)


@pytest.mark.parametrize("atom", [
    "connected(garden, kitchen).", "garden_kitchen_only", "greenhouse_gallery_only", "cellar_key_required",
])
def test_exposes_cannot_repeat_map_topology(contracts, monkeypatch, atom):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    source = next(iter(case["exposes_by_role"]))
    case["exposes_by_role"][source].append(atom)
    case["premise_glosses"][atom] = "두 방의 출입 경로가 정해져 있다."
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert any(source in failure and atom in failure and "board_connections" in failure for failure in report.active)


@pytest.mark.parametrize("clock", ["19:40", "22시 5분"])
def test_compile_repairs_24_hour_speech_before_trial(contracts, monkeypatch, clock):
    blueprint, _, case, schema, data, _ = contracts
    monkeypatch.setattr(synthesis, "check_case", lambda *args, **kw: [])
    case["debates"][0]["links"][0]["line"] += f" {clock}였어."
    _, report = synthesis.cegis_diagnostics(encode(case), schema, blueprint, data, PACK, strict_warn=True)
    assert len(report.active) == 1 and "debates[0].links[0].line" in report.active[0]
