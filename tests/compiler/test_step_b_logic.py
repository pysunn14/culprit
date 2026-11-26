from copy import deepcopy
import json

import pytest

from culprit import llm

from culprit.compiler import generate_logic as synthesis
from culprit.compiler.phase4_contracts import ASP_QUERY, TEXT
from culprit.compiler.phase4_logic import check_blueprint, normalize_to_card_ids, schema_failures
from culprit.compiler.pipeline_support import nullable, object_schema, string_enum
from .test_check_c2_v2 import PACK, logic as base_logic, pack
from .test_phase4_logic import compile_patch, contracts, encode, presentation_patch


def test_openai_contracts_require_every_property_in_order(contracts):
    _, blueprint_schema, _, compile_schema, *_ = contracts

    def check(schema):
        if schema.get("type") == "object":
            assert schema["required"] == list(schema["properties"])
            assert schema["additionalProperties"] is False
            for child in schema["properties"].values():
                check(child)
        for child in schema.get("anyOf", []):
            check(child)
        if "items" in schema:
            check(schema["items"])

    for schema in (blueprint_schema, compile_schema, synthesis.compile_patch_schema(compile_schema),
                   synthesis.t4_patch_schema(compile_schema)):
        assert schema["type"] == "object"
        check(schema)


@pytest.mark.parametrize("source", ["b0", "b4", "card:c0", "card:c1\n", "card:낡은 기록"])
def test_blueprint_rejects_noncanonical_premise_source(contracts, source):
    blueprint, schema, *_ = contracts
    blueprint["premises_plan"][0]["source"] = source
    assert any("premises_plan[0].source" in error for error in check_blueprint(blueprint, schema))


@pytest.mark.parametrize("gloss", ["노출 Exposes: 흔적", "규칙 common = false", "전제 requires : 흔적", "한글\n", "한국어\n두 줄"])
def test_blueprint_gloss_requires_a_player_facing_korean_line(contracts, gloss):
    blueprint, schema, *_ = contracts
    blueprint["premises_plan"][0]["gloss"] = gloss
    assert any("premises_plan[0].gloss" in error for error in check_blueprint(blueprint, schema))


def test_new_card_titles_are_korean_across_model_contracts(contracts):
    blueprint, blueprint_schema, case, compile_schema, *_ = contracts
    blueprint["cards_plan"][0]["title"] = "Old ledger"
    output = encode(case)
    output["cards"][0]["title"] = "Old ledger"
    patch = presentation_patch(card_titles=[{"id": "c1", "title": "Old ledger"}])
    assert any("cards_plan[0].title" in error for error in check_blueprint(blueprint, blueprint_schema))
    assert any("cards[0].title" in error for error in schema_failures(output, compile_schema))
    assert any("card_titles[0].title" in error for error in schema_failures(patch, synthesis.t4_patch_schema(compile_schema)))


def test_compile_link_requires_perjury_mode_and_followup_for_zero_evidence(contracts):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    assert schema_failures(output, schema) == []
    zero = output["debates"][1]["links"][0]
    for field, invalid in [("combo", {"mode": "joint", "claim": None, "prompt": None}),
                           ("zero_evidence_mode", None), ("zero_evidence_mode", "lemma"), ("followup", None)]:
        original = zero[field]
        zero[field] = invalid
        assert any(f"debates[1].links[0].{field}" in failure for failure in schema_failures(output, schema))
        zero[field] = original
    card_link = output["debates"][0]["links"][0]
    card_link["zero_evidence_mode"] = "perjury"
    assert any("debates[0].links[0].zero_evidence_mode" in error for error in schema_failures(output, schema))


@pytest.mark.parametrize("proof_mode", ["perjury", "lemma"])
def test_compile_rejects_zero_evidence_agreement(contracts, proof_mode):
    _, _, case, schema, _, _ = contracts
    output = encode(case)
    agree = output["debates"][2]["links"][0]["agree"]
    agree.update(zero_evidence=True, zero_evidence_mode=proof_mode)
    assert any("debates[2].links[0].agree.zero_evidence" in error for error in schema_failures(output, schema))


def test_compile_exposes_a_single_nullable_combo_object(contracts):
    _, _, _, schema, *_ = contracts
    debate = schema["properties"]["debates"]["items"]["properties"]
    _, ordinary_refute, winning_agree, _ = debate["links"]["items"]["anyOf"]
    expected = nullable(object_schema(mode=string_enum(("shift", "joint")), claim=nullable(ASP_QUERY),
                                      prompt=nullable(TEXT)))
    assert ordinary_refute["properties"]["combo"] == expected
    assert winning_agree["properties"]["agree"]["properties"]["combo"] == expected


@pytest.mark.parametrize("in_agree", [False, True])
@pytest.mark.parametrize(("combo", "diagnostic"), [
    (None, None),
    ({"mode": "joint", "claim": None, "prompt": None}, None),
    ({"mode": "shift", "claim": ":- observed.", "prompt": "기록 확인"}, None),
    ({"mode": "joint", "claim": ":- observed.", "prompt": None}, ".claim: joint combo must set claim=null"),
    ({"mode": "shift", "claim": None, "prompt": None}, ".claim: shift combo requires claim"),
    ({"mode": "shift", "claim": ":- 관찰.", "prompt": None}, ".claim: ASCII ASP 무결성 제약(:- ... .) 형식 불일치 (':- 관찰.')"),
    ({"mode": "joint", "claim": None, "prompt": ""}, ".prompt: 문자열이 비어 있거나 너무 김"),
    ({"mode": "unknown", "claim": None, "prompt": None}, ".mode: 허용 목록에 없는 값 'unknown'"),
    ({"mode": "joint", "prompt": None}, ": 키 누락 ['claim'], 여분 []"),
    ({"mode": "joint", "claim": None, "prompt": None, "extra": None}, ": 키 누락 [], 여분 ['extra']"),
])
def test_compile_and_patch_validate_combo_fields(contracts, in_agree, combo, diagnostic):
    blueprint, _, case, schema, compile_data, _ = contracts
    output = encode(case)
    round_index = 2 if in_agree else 0
    debate = output["debates"][round_index]
    link = debate["links"][0]
    owner = link["agree"] if in_agree else link
    owner["combo"] = combo
    patch = compile_patch(debates_replace=[{"index": round_index, "debate": debate}])
    combo_path = "links[0].agree.combo" if in_agree else "links[0].combo"
    patch_failures = schema_failures(patch, synthesis.compile_patch_schema(schema), "patch")
    if diagnostic is None:
        assert schema_failures(output, schema) == patch_failures == []
        return
    assert patch_failures == [f"schema patch.debates_replace[0].debate.{combo_path}{diagnostic}"]
    compiled, report = synthesis.cegis_diagnostics(output, schema, blueprint, compile_data, PACK, strict_warn=True)
    assert compiled is None
    assert report.active == [f"schema output.debates[{round_index}].{combo_path}{diagnostic}"]
    assert not report.solver_checked


def test_decode_preserves_display_title_and_accepts_legacy_title_key(contracts):
    _, _, case, _, context, _ = contracts
    output = encode(case)
    fields = {"scenario_emblems": context.get("scenario_emblems", ()), "slo": True}
    assert synthesis.decode_logic(output, 3, **fields) == case
    first = output["cards"][0]
    first.pop("id")
    decoded = synthesis.decode_logic(output, 3, **fields)
    assert decoded["cards"][first["title"]] == {key: value for key, value in first.items() if key != "title"}
    assert decoded["cards"]["c2"]["title"] == case["cards"]["c2"]["title"]
    first["id"] = "c01"
    with pytest.raises(ValueError, match="올바른 카드 ID"):
        synthesis.decode_logic(output, 3, **fields)


def test_normalize_preserves_existing_ids_and_converts_all_card_references():
    raw = {
        "cards": {"상자": {"asp": "box."}, "c1": {"title": "벽시계", "asp": "clock."},
                  "옛 장부 이름": {"title": "장부", "asp": "book."}},
        "roles": {"b4": {"role": "card:상자"}, "b5": "card:벽시계"},
        "exposes_by_role": {"card:장부": ["book"]},
        "chronicle": [{"after_card": "장부"}, {"after_card": None}],
        "scenes": [{"reveals": ["상자", "벽시계"], "line_refs": [["card:상자", "b1", "item:book"]],
                    "roles": [{"role": "card:옛 장부 이름"}], "exposes_by_slot": {"card:벽시계": ["clock"]}}],
        "debates": [{"links": [{"word": "기록", "combo": {"shift_by_card": {"상자": [["A", "상자"]]}},
                               "agree": {"combo": {"shift_by_card": {"장부": [["A", "장부"]]}}}}]}],
    }
    original = deepcopy(raw)
    normalized = normalize_to_card_ids(raw)
    assert raw == original
    assert list(normalized["cards"]) == ["c2", "c1", "c3"]
    assert [card["title"] for card in normalized["cards"].values()] == ["상자", "벽시계", "장부"]
    assert normalized["roles"] == {"b4": {"role": "card:c2"}, "b5": "card:c1"}
    assert normalized["exposes_by_role"] == {"card:c3": ["book"]}
    assert normalized["chronicle"] == [{"after_card": "c3"}, {"after_card": None}]
    scene = normalized["scenes"][0]
    assert scene["reveals"] == ["c2", "c1"] and scene["line_refs"] == [["card:c2", "b1", "item:book"]]
    assert scene["roles"] == [{"role": "card:c3"}] and scene["exposes_by_slot"] == {"card:c1": ["clock"]}
    link = normalized["debates"][0]["links"][0]
    assert link["combo"]["shift_by_card"] == {"c2": [["A", "상자"]]}
    assert link["agree"]["combo"]["shift_by_card"] == {"c3": [["A", "장부"]]}
    assert normalize_to_card_ids(normalized) == normalized


@pytest.mark.parametrize("effort", [None, "low"])
def test_t4_patch_uses_dialogue_effort_and_rejects_frozen_fields(contracts, monkeypatch, tmp_path, effort):
    blueprint, _, case, schema, data, _ = contracts
    changed_title = "손때 묻은 기념품"
    original = deepcopy(case)
    stages = []

    def model(prompt, patch_schema, directory, settings, _heartbeat):
        assert "core, open" in prompt
        info = json.loads("{" + prompt.split("\n\n{", 1)[1])
        assert info["candidate"] == original
        assert settings.effort == (effort or "medium")
        stages.append(directory.parent.name)
        if len(stages) == 1:
            return llm.ModelResult(presentation_patch(core="changed."), {}, 0)
        assert any("core" in failure for failure in info["previous_patch_failures"])
        return llm.ModelResult(presentation_patch(card_titles=[{"id": "c1", "title": changed_title}]), {}, 0)

    def verify(candidate, **kwargs):
        if candidate["cards"]["c1"]["title"] == changed_title:
            return []
        return ["토론 0 '단어': 정답 카드 제목에 단서가 노출됨"]

    monkeypatch.setattr(llm, "run_model", model)
    monkeypatch.setattr(synthesis, "check_case", verify)
    kwargs = {"dialogue_effort": effort} if effort is not None else {}
    repaired = synthesis.repair_t4_patch(case, PACK, blueprint=blueprint, compile_schema=schema, root=tmp_path,
                                         settings=llm.model_settings("codex", "fixture", "high", 1800), **kwargs)
    assert stages == ["logic-t4-patch", "logic-t4-patch"]
    assert case == original
    assert repaired["cards"]["c1"]["title"] == changed_title
    assert synthesis._frozen_logic(repaired) == synthesis._frozen_logic(case)
    assert repaired["chronicle"] == case["chronicle"]


def test_localized_patch_keeps_other_logic_and_applies_ordered_updates(contracts):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    original = deepcopy(output)
    rule = {**output["rules"][0], "asp": "updated."}
    new_rule = {**rule, "id": "added"}
    changed = {**output["debates"][2], "agenda": "마지막 의제"}
    patch = compile_patch(open="new_open.", rules_upsert=[rule, new_rule], rules_remove=["perjury"],
                          debates_replace=[{"index": 2, "debate": changed}], truth=["new_truth"])
    assert schema_failures(patch, synthesis.compile_patch_schema(schema)) == []
    candidate = synthesis.apply_compile_patch(output, patch)
    assert output == original
    assert candidate["core"] == original["core"] and candidate["cards"] == original["cards"]
    assert candidate["open"] == "new_open." and candidate["truth"] == ["new_truth"]
    assert [rule["id"] for rule in candidate["rules"]] == ["joint", "agree", "one_place", "added"]
    assert candidate["rules"][0] == rule and candidate["debates"] == [*original["debates"][:2], changed]
    with pytest.raises(ValueError, match="지원하지 않는 필드"):
        synthesis.apply_compile_patch(output, compile_patch(core="bad."))
