import pytest

from culprit.story import LintError, StoryCase, lint_story_slo
from culprit.story.judge import is_consistent
from culprit.story.lint_input import _FactSpec
from culprit.story.lint_worlds import _contraction_error, _escape_worlds, _supports_world_elimination

from test_story_rfc002 import _case_data, _followup, _link


def test_round_without_declared_winning_action_is_invalid():
    data = _case_data()
    data["core"] += "1 { culprit(p3); culprit(p4) } 1."
    data["debates"][0]["links"] = [_link("주장", "claim", expect="block")]
    data["debates"][0]["establishes"] = [":- culprit(p4)."]

    assert lint_story_slo(StoryCase.model_validate(data)) == [
        LintError("E000", "debates[0]", "토론 라운드에 선언된 정답 행동이 최소 하나 필요합니다."),
    ]


@pytest.mark.parametrize(("mode", "fields"), [
    ("refute", {"zero_evidence": True, "zero_evidence_mode": "lemma"}),
    ("refute", {"zero_evidence": True, "zero_evidence_mode": "other"}),
    ("refute", {"zero_evidence": True}),
    ("refute", {"zero_evidence_mode": "lemma"}),
    ("agree", {"zero_evidence": True, "zero_evidence_mode": "lemma"}),
    ("agree", {"zero_evidence": True, "zero_evidence_mode": "perjury"}),
    ("agree", {"zero_evidence": True}),
    ("agree", {"zero_evidence_mode": "perjury"}),
])
def test_raw_lint_rejects_unsupported_cardless_actions_before_proof_search(mode, fields):
    data = _case_data()
    debate = data["debates"][0]
    debate["followup"] = _followup(data, "증언 확인")
    link = debate["links"][0]
    link["establishes"] = ["unsupported."]
    debate["links"] = [link]
    location = "debates[0].주장"
    if mode == "agree":
        data["rules"]["derive"] = {"asp": "claim :- first_piece, second_piece."}
        link["agree"] = {"text": "동의", "expect": "agree", **fields}
        location += ".agree"
    else:
        data["rules"]["derive"] = {"asp": ":- claim, first_piece, second_piece."}
        link.update(expect="break", **fields)

    errors = lint_story_slo(data)
    assert {(error.code, error.location) for error in errors} == {("E000", location), ("E000", "debates[0]")}
    assert all("zero_evidence" in error.message for error in errors if error.location == location)


@pytest.mark.parametrize("uses_rfc002", [False, True])
def test_uncollected_cards_still_count_for_global_consistency(uses_rfc002):
    data = _case_data()
    data["cards"]["미공개 기록"] = {"asp": ":- first_piece.", "text": "미공개 기록", "from_debate": 1}
    if uses_rfc002:
        data["debates"][0]["links"][0]["agree"] = {"text": "동의"}
    else:
        data["debates"][0]["links"][1].pop("agree")
    data["debates"][0]["links"][0].update(zero_evidence=True, zero_evidence_mode="lemma")

    assert {(error.code, error.location) for error in lint_story_slo(data)} == {
        ("E000", "case"), ("E000", "debates[0].주장"), ("E000", "debates[0]"),
    }


def _visible_publication_case():
    data = _case_data()
    data["open"] = "x. secret."
    data["scenes"][1]["exposes"] = ["x"]
    data["cards"]["정답 기록"]["asp"] = "y."
    data["rules"]["derive"] = {"asp": "claim :- x, y. g :- x, y, secret."}
    link = data["debates"][0]["links"][0]
    link["agree"] = {"text": "동의", "expect": "agree"}
    return data


@pytest.mark.parametrize("entailment", ["g.", ":- escape, not g."])
def test_winning_evidence_must_justify_publications_from_visible_premises(entailment):
    data = _visible_publication_case()
    data["core"] += " { escape }."
    data["debates"][0]["links"][0]["establishes"] = [entailment]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {error.code for error in errors} == {"E003"}
    assert "establishes" in errors[0].location

    data["scenes"][1]["exposes"].append("secret")
    assert lint_story_slo(StoryCase.model_validate(data)) == []


def test_inconsistent_visible_evidence_cannot_justify_a_publication():
    data = _visible_publication_case()
    data["rules"]["derive"]["asp"] += " :- y, not secret."
    data["debates"][0]["links"][0]["establishes"] = ["g."]
    errors = lint_story_slo(data)
    assert {error.code for error in errors} == {"E003"}
    assert any(
        error.location == "debates[0].주장.establishes[0]" and "모순" in error.message
        for error in errors
    )


def _perjury_publication_case():
    data = _case_data()
    data["core"] = "{ claim; decoy }. 1 { culprit(p3); culprit(p4) } 1."
    data["open"] = "x. y."
    data["scenes"][1]["exposes"] = ["x", "y"]
    data["rules"]["derive"] = {"asp": ":- claim, x,y. g :- lied(p2). :- culprit(p4), g."}
    debate = data["debates"][0]
    debate["speaker"] = "p4"
    debate["followup"] = _followup(data, "증언 확인")
    link = debate["links"][0]
    link["speaker"] = "증인"
    debate["links"] = [link]
    link.update(
        expect="break", establishes=["lied(p2).", "g."], zero_evidence=True, zero_evidence_mode="perjury",
    )
    return data


@pytest.mark.parametrize("as_model", [False, True])
def test_refute_perjury_marker_binds_to_resolved_link_speaker(as_model):
    data = _perjury_publication_case()
    case = StoryCase.model_validate(data) if as_model else data
    assert lint_story_slo(case, speaker_ids={"증인": "p2"}) == []

    errors = lint_story_slo(case, speaker_ids={"증인": "p4"})
    assert ("E012", "debates[0].주장.establishes[0]") in {
        (error.code, error.location) for error in errors
    }


def test_refute_perjury_marker_binds_to_debate_speaker_id_when_link_omits_speaker():
    data = _perjury_publication_case()
    debate = data["debates"][0]
    debate["links"][0].pop("speaker")
    assert "E012" in {error.code for error in lint_story_slo(data)}
    debate["speaker"] = "p2"
    assert lint_story_slo(data) == []


@pytest.mark.parametrize("extra_marker", ["exposed_lie(p2).", "lied(p2)."])
def test_perjury_cannot_publish_two_markers_across_link_and_round(extra_marker):
    data = _perjury_publication_case()
    data["debates"][0]["establishes"] = [extra_marker]
    errors = lint_story_slo(data)
    assert "E012" in {error.code for error in errors}


def test_perjury_link_cannot_contract_escape_worlds_by_making_its_board_inconsistent():
    data = _perjury_publication_case()
    data.update(
        core="1 { culprit(p2); culprit(p3) } 1. recorded.",
        open="",
        rules={"outcome": {"asp": ":- culprit(p3), not lied(p2). :- culprit(p2), lied(p2)."}},
    )
    debate = data["debates"][0]
    debate["speaker"] = "p2"
    debate["establishes"] = ["lied(p2)."]
    link = debate["links"][0]
    link.pop("speaker")
    link.update(claim=":- recorded.", establishes=[":- culprit(p2)."])

    assert lint_story_slo(data) == [
        LintError("E005", "debates[0].주장", "탈출 가설 축소 실패(NO_CONTRACTION): 위증 링크 단독 게시가 현재 보드와 모순됩니다."),
    ]


def test_contraction_ablation_must_preserve_a_consistent_board():
    base = [
        "1 { culprit(p2); culprit(p3) } 1.",
        ":- culprit(p2), lied(p2). :- culprit(p3), lied(p2), not f.",
    ]
    guilty = "culprit(p3)"
    projection = {("culprit", 1, True)}
    fact = _FactSpec("debates[0].establishes[0]", "f.", True)
    added = _FactSpec("debates[1].establishes[0]", "lied(p2).", False)
    assert is_consistent([*base, fact.asp, added.asp])
    assert not is_consistent([*base, added.asp])
    assert _contraction_error(base, [fact.asp], [added.asp], guilty, "debates[1]", projection=projection) is None
    assert _supports_world_elimination(
        fact, base, [], guilty, "p1", projection, [], {((fact,), (added,)): "debates[1]"}, [],
    )


@pytest.mark.parametrize("entailed", [False, True])
def test_card_agreement_cannot_publish_a_reserved_marker(entailed):
    data = _visible_publication_case()
    data["debates"][0]["links"][0]["establishes"] = ["lied(p2)."]
    if entailed:
        data["rules"]["derive"]["asp"] += " lied(p2) :- x,y."
    errors = lint_story_slo(data)
    assert {error.location for error in errors if error.code == "E012"} == {
        "debates[0].주장.establishes[0]",
    }


def _attributed_publication_case():
    data = _visible_publication_case()
    data["core"] = "{ claim; later_claim; decoy }."
    data["open"] = "x."
    data["cards"]["정답 기록"]["asp"] = "first_card."
    data["cards"]["참고 기록"]["asp"] = "y."
    data["rules"]["derive"]["asp"] = (
        "claim :- x, first_card. f :- first_card. "
        "later_claim :- x,y. k :- f,x,y."
    )
    data["debates"][0]["establishes"] = ["f."]
    data["debates"].append({
        "speaker": data["player"],
        "agenda": "추가 기록 확인",
        "links": [
            _link("추가 주장", "later_claim", agree={"text": "동의", "expect": "agree"}),
            _link("다른 주장", "decoy", agree={"text": "동의"}),
        ],
        "establishes": ["k."],
    })
    return data


def test_fact_is_live_when_it_only_justifies_a_later_publication():
    data = _attributed_publication_case()
    assert lint_story_slo(data) == []

    data["rules"]["derive"]["asp"] += " k :- x,y."
    errors = lint_story_slo(data)
    assert {(error.code, error.location) for error in errors} == {("E002", "debates[0].establishes[0]")}


@pytest.mark.parametrize("separate_error", [False, True])
def test_preexisting_unjustified_publication_does_not_make_a_fact_live(separate_error):
    data = _attributed_publication_case()
    invalid_index = 0
    if separate_error:
        data["debates"][1]["establishes"].append("unsupported.")
        invalid_index = 1
    else:
        rule = data["rules"]["derive"]
        rule["asp"] = rule["asp"].replace("k :- f,x,y.", "k :- f,x,y,z.")
    errors = lint_story_slo(data)
    assert {(error.code, error.location) for error in errors} == {
        ("E002", "debates[0].establishes[0]"),
        ("E003", f"debates[1].establishes[{invalid_index}]"),
        ("E012", f"debates[1].establishes[{invalid_index}]"),
    }


def test_checkmate_must_survive_collected_evidence_and_the_guard_fact_is_live():
    data = _attributed_publication_case()
    data["core"] += " 1 { culprit(p2); culprit(p3); culprit(p4) } 1."
    rules = data["rules"]["derive"]
    rules["asp"] = rules["asp"].replace("k :- f,x,y.", "") + (
        " :- culprit(p2), first_card. :- culprit(p4), y, not rescue."
        " :- culprit(p4), rescue, f. :- culprit(p4), antidote."
    )
    rules["asp"] = rules["asp"].replace("f :- first_card.", "initial_report :- first_card, not rescue. f :- initial_report.")
    data["cards"]["구조 기록"] = {"asp": "rescue.", "text": "뒤늦은 기록"}
    data["cards"]["해독 기록"] = {"asp": "antidote.", "text": "미공개 기록"}
    data["scenes"][3]["reveals"].append("구조 기록")
    data["debates"][0]["establishes"].insert(0, ":- culprit(p2).")
    data["debates"][1]["establishes"] = [":- culprit(p4), not rescue."]
    assert lint_story_slo(data) == []

    data["debates"][0]["establishes"].pop()
    errors = lint_story_slo(data)
    assert {(error.code, error.location) for error in errors} == {("E006", "case")}


@pytest.mark.parametrize("availability", ["scenes", "model", "from_debate"])
def test_uncollected_evidence_cannot_rescue_final_checkmate(availability):
    data = _attributed_publication_case()
    data["core"] += " 1 { culprit(p2); culprit(p3); culprit(p4) } 1."
    rules = data["rules"]["derive"]
    rules["asp"] = rules["asp"].replace("f :- first_card.", "").replace("k :- f,x,y.", "") + (
        " :- culprit(p2), first_card, not rescue. :- culprit(p2), rescue, antidote."
        " :- culprit(p4), y."
    )
    data["cards"]["구조 기록"] = {"asp": "rescue.", "text": "구조 기록"}
    data["cards"]["해독 기록"] = {"asp": "antidote.", "text": "해독 기록"}
    data["scenes"][3]["reveals"].append("구조 기록")
    data["debates"][0]["establishes"] = [":- culprit(p2), not rescue."]
    data["debates"][1]["establishes"] = [":- culprit(p4)."]

    board = [data["core"], data["open"], rules["asp"], *(
        fact for debate in data["debates"] for fact in debate["establishes"]
    )]
    collected = [card["asp"] for name, card in data["cards"].items() if name != "해독 기록"]
    assert is_consistent(board)
    assert not is_consistent([*board, ":- culprit(p3)."])
    assert is_consistent([*board, *collected, "antidote."])
    assert not is_consistent([*board, *collected, "antidote.", ":- culprit(p3)."])
    assert is_consistent([*board, *collected, ":- not culprit(p2)."])

    if availability == "from_debate":
        del data["scenes"]
        data["cards"]["해독 기록"]["from_debate"] = len(data["debates"])
    case = StoryCase.model_validate(data) if availability == "model" else data
    errors = lint_story_slo(case)
    assert [(error.code, error.location) for error in errors] == [("E006", "case")]
    assert "U_end" in errors[0].message

    if availability in ("scenes", "model"):
        data["scenes"][3]["before_debate"] = len(data["debates"]) - 1
        data["scenes"][3]["reveals"].append("해독 기록")
    else:
        data["cards"]["해독 기록"]["from_debate"] -= 1
    case = StoryCase.model_validate(data) if availability == "model" else data
    assert lint_story_slo(case) == []


def _locked_study_checkmate_case():
    return {
        "player": "p1",
        "table": {"participants": {"p1": "citizen", "p2": "citizen", "p3": "murderer"}},
        "core": "1 { cause(accident); cause(murder(p2)); cause(murder(p3)) } 1.",
        "open": "door_locked(study). latch_gap.",
        "rules": {
            "r_naf": {"asp": "appears_locked(R) :- door_locked(R), not key_trick_proven(R)."},
            "r_trick": {
                "asp": "key_trick_proven(study) :- latch_gap, wire_marks, wire_tool_found.",
                "requires": ["latch_gap"],
            },
            "r_no_acc": {"asp": ":- key_trick_proven(study), cause(accident)."},
            "r_dust": {
                "asp": ":- key_trick_proven(study), no_brass_dust(p2), cause(murder(p2)).",
                "requires": ["wire_leaves_dust"],
            },
        },
        "cards": {
            "c1": {"asp": "wire_marks.", "role": "trick"},
            "c2": {"asp": "wire_tool_found.", "role": "meta"},
            "c3": {"asp": "no_brass_dust(p2).", "role": "negative"},
        },
        "scenes": [{
            "before_debate": 0, "reveals": ["c1", "c2", "c3"],
            "exposes": ["door_locked(study)", "latch_gap", "wire_leaves_dust"],
        }],
        "debates": [
            {"links": [_link(
                "밀실", "appears_locked(study)", expect="break", combo={"mode": "joint"},
                establishes=["key_trick_proven(study)."],
            )]},
            {"links": [_link(
                "용의자", "cause(murder(p2))", expect="break", establishes=[":- cause(murder(p2))."],
            )]},
        ],
    }


@pytest.mark.parametrize("source", ["open", "requires"])
@pytest.mark.parametrize("late_exposure", [False, True])
def test_final_checkmate_only_uses_premises_visible_at_the_final_debate(source, late_exposure):
    data = _locked_study_checkmate_case()
    if source == "open":
        data["open"] += " secret."
        data["rules"]["r_no_acc"]["asp"] = ":- key_trick_proven(study), cause(accident), secret."
    else:
        data["rules"]["r_no_acc"]["requires"] = ["secret"]
    scene = {"before_debate": len(data["debates"]), "exposes": ["secret"]}
    if late_exposure:
        data["scenes"].append(scene)

    errors = lint_story_slo(data)
    assert [(error.code, error.location) for error in errors] == [("E003", "debates")] * 2
    assert all("VISIBILITY_SCOPE" in error.message and "'secret'" in error.message for error in errors)
    if source == "requires":
        assert all("r_no_acc requires 'secret'" in error.message for error in errors)

    if not late_exposure:
        data["scenes"].append(scene)
    scene["before_debate"] -= 1
    assert lint_story_slo(data) == []


def test_fact_is_live_when_it_only_exposes_a_rule_for_visible_final_checkmate():
    data = _attributed_publication_case()
    data["core"] += " 1 { culprit(p2); culprit(p3); culprit(p4) } 1."
    derive = data["rules"]["derive"]
    derive["asp"] = derive["asp"].replace("k :- f,x,y.", "done :- y. :- culprit(p4), first_card.")
    data["rules"]["close"] = {"asp": ":- culprit(p2), done.", "requires": ["f", "done"]}
    data["debates"][0]["establishes"].insert(0, ":- culprit(p4).")
    data["debates"][1]["establishes"] = ["done."]
    assert lint_story_slo(data) == []

    data["debates"][0]["establishes"].pop()
    assert [(error.code, error.location) for error in lint_story_slo(data)] == [("E003", "debates")] * 2


def test_visible_final_checkmate_parses_adjacent_open_facts_in_legacy_cases():
    data = _locked_study_checkmate_case()
    data["open"] += " secret.extra."
    data["rules"]["r_no_acc"]["asp"] = ":- key_trick_proven(study), cause(accident), secret."
    for debate in data["debates"]:
        debate["establishes"] = debate["links"][0].pop("establishes")

    assert [(error.code, error.location) for error in lint_story_slo(data)] == [("E003", "debates")] * 2

    data["scenes"][0]["exposes"].append("secret")
    assert lint_story_slo(data) == []


@pytest.mark.parametrize("signatures", [set(), {("culprit", 1, True)}])
def test_e005_distinguishes_an_empty_projected_world_from_no_worlds(signatures):
    base = ["{ culprit(guilty) }."]
    guilty = "culprit(guilty)"
    closing = [f":- not {guilty}."]
    assert _escape_worlds(base, guilty, signatures) == {frozenset()}
    assert _escape_worlds([*base, *closing], guilty, signatures) == set()
    assert _contraction_error(base, [], closing, guilty, "path", projection=signatures) is None
    error = _contraction_error(base, closing, [], guilty, "path", projection=signatures)
    assert error is not None and error.code == "E005"
