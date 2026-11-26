import pytest

from culprit.story import LintError, StoryCase, lint_story_slo
from culprit.story.judge import is_consistent
from culprit.story.lint_worlds import _contraction_error, _escape_worlds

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
