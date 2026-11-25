import copy

import pytest
from pydantic import ValidationError

from culprit.pack import load_pack
from culprit.story import Game, StoryCase, lint_story_slo, load_story
from culprit.story.case import AgreeAction
from culprit.story.game import ActionError
from culprit.story.judge import (
    agree_holds,
    card_agrees,
    card_breaks,
    combo_first_hit,
    combo_second_hit,
    encode_agree_countermodel,
    extract_agree_atoms,
    is_consistent,
    judge_action,
    refute_holds,
    zero_evidence_agrees,
    zero_evidence_breaks,
)

from conftest import SAMPLE_PACK_DIR


def _link(word, claim, expect="block", **fields):
    return {
        "word": word,
        "line": word,
        "claim": f":- not {claim}.",
        "counter": {"text": "반론", "asp": f":- {claim}."},
        "expect": expect,
        **fields,
    }


def _case_data():
    data = load_story(SAMPLE_PACK_DIR / "story.json").model_dump()
    data.update(
        core="{ claim; alternative; decoy }. ",
        open="first_piece. second_piece.",
        rules={},
        cards={
            "정답 기록": {"text": "두 조각", "asp": "proof_a. proof_b."},
            "참고 기록": {"text": "한 조각", "asp": "proof_a."},
        },
        chronicle=[],
        opening=[],
    )
    data["scenes"] = data["scenes"][:4]
    data["scenes"][1]["exposes"] = ["first_piece", "second_piece"]
    data["scenes"][2]["reveals"] = ["정답 기록"]
    data["scenes"][3]["reveals"] = ["참고 기록"]
    data["table"]["trial"]["penalty_s"] = 3
    speaker = data["player"]
    alternatives = _link("다른 주장", "decoy", agree={"text": "다른 주장에 동의"})
    data["debates"] = [{
        "agenda": "기록 확인",
        "speaker": speaker,
        "links": [_link("주장", "claim"), alternatives],
    }]
    return data


def _act(game, kind, **fields):
    return game.act({"type": kind, "version": game.snapshot()["version"], **fields})


def _to_choosing(game):
    for _ in range(50):
        state = game.snapshot()
        if state["step"] == "choosing":
            return state
        if state["step"] == "table":
            _act(game, "begin_story")
        elif state["phase"] == "investigation":
            ready = next((pile for pile in state["piles"] if pile["available"]), None)
            if ready:
                _act(game, "investigate", pile=ready["id"])
            else:
                _act(game, "begin_trial")
        else:
            _act(game, "next")
    pytest.fail("did not reach word or followup selection")


def _followup(data, prompt):
    speaker = data["player"]
    witnesses = [person for person, role in data["table"]["participants"].items() if role != "citizen"]
    return {
        "prompt": prompt,
        "options": [
            {"label": "다른 증언", "reply": [[speaker, "그 증언은 맞지 않는다."]]},
            {"label": "증언 확인", "correct": True, "person": witnesses[0],
             "reply": [[speaker, "증언을 확인했다."]]},
        ],
    }


def _zero_data(mode):
    data = _case_data()
    data["rules"]["derive"] = {"asp": (
        ":- claim, first_piece, second_piece."
        if mode == "refute" else "claim :- first_piece, second_piece."
    )}
    debate = data["debates"][0]
    debate["establishes"] = ["debate_finished."]
    debate["followup"] = _followup(data, "라운드 질문")
    link = debate["links"][0]
    link["establishes"] = ["link_finished."]
    link["followup"] = _followup(data, "발언 질문")
    proof = {
        "zero_evidence": True,
        "zero_evidence_mode": "perjury" if mode == "refute" else "lemma",
        "right": [[data["player"], "결론을 기록하자."]],
    }
    if mode == "refute":
        link.update(expect="break", **proof)
    else:
        link["agree"] = {"text": "주장에 동의", "expect": "agree", **proof}
    return data


@pytest.mark.parametrize("fields", [
    {"zero_evidence": True},
    {"zero_evidence_mode": "lemma"},
    {"zero_evidence": "true", "zero_evidence_mode": "lemma"},
    {"zero_evidence": True, "zero_evidence_mode": "other"},
    {"zero_evidence": True, "zero_evidence_mode": "perjury", "combo": {"mode": "joint"}},
])
def test_zero_evidence_mode_requires_a_strict_flag_and_excludes_combo(fields):
    with pytest.raises(ValidationError):
        AgreeAction(text="동의", **fields)
    data = _case_data()
    data["debates"][0]["links"][0].update(fields)
    with pytest.raises(ValidationError):
        StoryCase.model_validate(data)


def test_agree_countermodel_is_compound_and_uses_a_fresh_symbol():
    claim = ":- not proof_a. % 하나\n:- not proof_b(detail(1,2))."
    atoms = extract_agree_atoms(claim)
    assert atoms == ["proof_a", "proof_b(detail(1,2))"]
    with pytest.raises(ValueError, match="ground ASP atom"):
        extract_agree_atoms(":- not proof_b(X).")
    context = "__claim_holds. __claim_holds_. proof_a."
    countermodel = encode_agree_countermodel(atoms, [context])
    assert is_consistent([context, countermodel])
    assert not is_consistent([context, "proof_b(detail(1,2)).", countermodel])


def test_ex_falso_does_not_refute_or_agree():
    data = _case_data()
    data["rules"]["conflict"] = {"asp": ":- proof_a, proof_b."}
    winning = data["debates"][0]["links"][0]
    winning["expect"] = "break"
    winning["agree"] = {"text": "동의", "holds": ["claim"], "expect": "agree"}
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    assert not card_breaks(case, link, "정답 기록")
    assert not card_agrees(case, link, "정답 기록")
    assert not refute_holds(case, link.claim, cards=("정답 기록",))
    assert not agree_holds(case, ("claim",), cards=("정답 기록",))
    errors = lint_story_slo(case)
    assert {error.location for error in errors if error.code == "E010"} == {
        "debates[0].주장", "debates[0].주장.agree",
    }
    sample = load_story(SAMPLE_PACK_DIR / "story.json")
    assert judge_action(sample, sample.debates[0].links[0], (), (":-.",)) != "break"


@pytest.mark.parametrize("mode", ["agree", "refute"])
def test_inconsistent_two_card_context_cannot_win_joint_combo(mode):
    data = _case_data()
    data["rules"]["conflict"] = {"asp": ":- proof_b, extra."}
    data["cards"]["참고 기록"]["asp"] = "extra."
    link = data["debates"][0]["links"][0]
    if mode == "agree":
        link["agree"] = {"text": "동의", "combo": {"mode": "joint"}}
    else:
        link["combo"] = {"mode": "joint"}
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    first, second = case.cards
    assert not combo_first_hit(case, link, first, case.cards, mode=mode)
    assert not combo_second_hit(case, link, first, second, mode=mode)


def test_joint_agreement_second_card_cannot_prove_the_claim_alone():
    data = _case_data()
    data["cards"].update({
        "첫 기록": {"text": "첫 조각", "asp": "proof_a."},
        "둘째 기록": {"text": "둘째 조각", "asp": "proof_b."},
    })
    data["debates"][0]["links"][0]["agree"] = {
        "text": "기록에 동의", "expect": "agree", "holds": ["proof_a", "proof_b"],
        "combo": {"mode": "joint"},
    }
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    assert combo_first_hit(case, link, "첫 기록", case.cards, mode="agree")
    assert combo_second_hit(case, link, "첫 기록", "둘째 기록", mode="agree")
    assert not combo_second_hit(case, link, "첫 기록", "정답 기록", mode="agree")


@pytest.mark.parametrize(("mode", "win"), [
    ("refute", "zero_break"),
    ("agree", "zero_agree"),
])
def test_zero_evidence_followup_queues_right_dialogue_and_facts(mode, win):
    data = _zero_data(mode)
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    judge_zero = zero_evidence_breaks if mode == "refute" else zero_evidence_agrees
    assert judge_zero(case, link)
    assert not judge_zero(case, link, (":- first_piece.",))
    if mode == "agree":
        del data["debates"][0]["links"][0]["followup"]
        prompt = "라운드 질문"
        case = StoryCase.model_validate(data)
    else:
        prompt = "발언 질문"

    game = Game(case, load_pack(SAMPLE_PACK_DIR), clock=lambda: 0)
    _to_choosing(game)
    result = _act(game, "pick", word=link.word, card=None, mode=mode)
    assert result["result"] == win
    assert result["penalty_ms"] == 0
    state = result["state"]
    assert state["step"] == "choosing"
    assert state["selected_word"] is None
    assert state["music_scene"] == "suspense"
    assert state["followup"]["prompt"] == prompt
    assert state["followup"]["options"][1]["person"] in case.table.participants
    assert game.proven == []
    with pytest.raises(ActionError, match="follow-up"):
        _act(game, "pick", word=link.word, card="정답 기록", mode=mode)

    wrong = _act(game, "followup", option=0)
    assert wrong["result"] == "wrong_followup"
    assert wrong["penalty_ms"] > 0
    assert wrong["state"]["music_scene"] == "suspense"
    assert wrong["state"]["line"]["text"] == "그 증언은 맞지 않는다."
    assert _to_choosing(game)["followup"] == state["followup"]
    assert game.proven == []

    correct = _act(game, "followup", option=1)
    assert correct["result"] == "correct"
    assert correct["state"]["music_scene"] == "deduction"
    assert [line["text"] for line in correct["state"]["line_run"]] == [
        "증언을 확인했다.", "결론을 기록하자.",
    ]
    assert game.proven == []
    _act(game, "next")
    assert game.proven == []
    assert _act(game, "next")["state"]["status"] == "won"
    assert game.proven == ["link_finished.", "debate_finished."]


def test_card_agreement_requires_every_atom_and_card_contribution():
    data = _case_data()
    link = data["debates"][0]["links"][0]
    link["agree"] = {
        "text": "기록과 일치한다",
        "holds": ["proof_a", "proof_b"],
        "expect": "agree",
        "right": [[data["player"], "두 조각이 맞는다."]],
        "wrong_card": [[data["player"], "기록이 부족하다."]],
    }
    case = StoryCase.model_validate(data)
    winning, decoy = case.debates[0].links
    assert card_agrees(case, winning, "정답 기록")
    assert not card_agrees(case, winning, "참고 기록")
    assert not card_agrees(case, winning, "정답 기록", ("proof_a. proof_b.",))

    game = Game(case, load_pack(SAMPLE_PACK_DIR), clock=lambda: 0)
    choices = _to_choosing(game)["choices"]
    assert choices[0]["agree"] == winning.agree.text
    assert _act(game, "pick", word=decoy.word, card=None, mode="agree")["result"] == "lack"
    selected = _act(game, "pick", word=winning.word, card=None, mode="agree")
    assert selected["result"] == "agree"
    assert selected["state"]["selected_mode"] == "agree"
    wrong = _act(game, "pick", word=winning.word, card="참고 기록", mode="agree")
    assert wrong["result"] == "wrong_card"
    assert wrong["state"]["line_run"][1]["text"] == "기록이 부족하다."
    _to_choosing(game)
    _act(game, "pick", word=winning.word, card=None, mode="agree")
    right = _act(game, "pick", word=winning.word, card="정답 기록", mode="agree")
    assert right["result"] == "agree_correct"
    assert right["state"]["line_run"][0]["kind"] == "card"
    assert right["state"]["line_run"][1]["text"] == "두 조각이 맞는다."
    assert right["state"]["music_scene"] == "deduction"
    assert _act(game, "advance_lines", count=2)["state"]["status"] == "won"


def test_card_agreement_lint_requires_two_proof_pieces_and_a_rule():
    data = _case_data()
    data["debates"][0]["links"][0]["agree"] = {"text": "주장에 동의", "expect": "agree"}
    data["rules"]["derive"] = {"asp": "claim :- first_piece, proof_b."}
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    data["rules"]["derive"]["asp"] = "claim :- proof_b."
    shallow = StoryCase.model_validate(data)
    assert card_agrees(shallow, shallow.debates[0].links[0], "정답 기록")
    errors = lint_story_slo(shallow)
    assert {(error.code, error.location) for error in errors} == {("E004", "debates[0].주장.agree")}


def _chained_zero_data():
    data = _zero_data("agree")
    participants = data["table"]["participants"]
    culprit = next(person for person, role in participants.items() if role != "citizen")
    first, second, *_ = [person for person, role in participants.items() if role == "citizen"]
    data["core"] = (
        f"{{ claim; decoy; card_claim }}. 1 {{ culprit({culprit}); culprit({first}); culprit({second}) }} 1."
    )
    data["open"] += " { alternative }."
    data["rules"]["reject_alternative"] = {"asp": f":- alternative, link_finished, not culprit({first})."}
    data["rules"]["confirm_card_claim"] = {"asp": "card_claim :- first_piece, proof_b."}
    data["scenes"][1]["exposes"].append("link_finished")
    data["debates"][0]["establishes"] = [f":- culprit({first})."]
    data["debates"][0]["links"].append(_link(
        "기록 확인", "card_claim", establishes=["link_finished."],
        agree={"text": "기록에 동의", "expect": "agree"},
    ))
    data["debates"].append({
        "agenda": "별도 증언 확인",
        "speaker": data["player"],
        "links": [
            _link(
                "별도 증언", "alternative", "break",
                zero_evidence=True, zero_evidence_mode="perjury",
                establishes=[f":- culprit({second})."],
                agree={"text": "증언에 동의"},
            ),
            _link("다른 주장", "decoy", agree={"text": "다른 주장에 동의"}),
        ],
        "followup": _followup(data, "별도 질문"),
    })
    return data


def test_zero_evidence_lint_requires_two_proof_pieces_and_a_rule():
    data = _chained_zero_data()
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    one_piece = copy.deepcopy(data)
    one_piece["rules"]["derive"]["asp"] = "claim :- first_piece."
    errors = lint_story_slo(StoryCase.model_validate(one_piece))
    assert ("E004", "debates[0].주장.agree") in {(error.code, error.location) for error in errors}

    no_rule = copy.deepcopy(data)
    del no_rule["rules"]["derive"]
    no_rule["open"] += " claim."
    no_rule["scenes"][1]["exposes"].append("claim")
    errors = lint_story_slo(StoryCase.model_validate(no_rule))
    assert ("E004", "debates[0].주장.agree") in {(error.code, error.location) for error in errors}


def test_noncontracting_lemma_with_contracting_card_link_passes():
    data = _chained_zero_data()
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    data["debates"][0]["links"][0]["agree"]["zero_evidence_mode"] = "perjury"
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {error.location for error in errors if error.code == "E005"} == {"debates[0].주장.agree"}


@pytest.mark.parametrize("provable", [True, False])
def test_lemma_cannot_be_the_rounds_only_winning_link(provable):
    data = _chained_zero_data()
    data["debates"][0]["links"].pop()
    if not provable:
        del data["rules"]["derive"]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert any(
        error.code == "E005" and error.location == "debates[0].주장.agree"
        and "단독 lemma 라운드 금지" in error.message
        for error in errors
    )


def test_lemma_round_requires_escape_worlds_to_contract():
    data = _chained_zero_data()
    data["debates"][0]["establishes"] = []
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert "debates[0]" in {error.location for error in errors if error.code == "E005"}
    assert "debates[0].주장.agree" in {error.location for error in errors if error.code == "E005"}


def test_lemma_fact_must_contribute_to_a_later_proof():
    data = _chained_zero_data()
    rule = data["rules"]["reject_alternative"]
    rule["asp"] = rule["asp"].replace("link_finished", "first_piece")
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {
        ("E002", "debates[0].주장.establishes[0]"),
        ("E002", "debates[0].기록 확인.establishes[0]"),
    }


def _world_elimination_data():
    data = _case_data()
    participants = data["table"]["participants"]
    culprit = next(person for person, role in participants.items() if role != "citizen")
    suspects = [person for person in participants if person not in ("p1", culprit)]
    candidates = "; ".join(f"culprit({person})" for person in (culprit, *suspects))
    data["core"] = f"{{ claim; final_claim; decoy; alternative }}. 1 {{ {candidates} }} 1."
    data["rules"]["confirm"] = {
        "asp": "claim :- first_piece, first_proof. final_claim :- second_piece, final_proof.",
    }
    data["cards"]["정답 기록"]["asp"] = "first_proof."
    data["cards"]["참고 기록"]["asp"] = "final_proof."
    data["debates"][0]["links"][0]["agree"] = {"text": "첫 주장에 동의", "expect": "agree"}
    exclusions = [f":- culprit({person})." for person in suspects]
    data["debates"][0]["establishes"] = exclusions[:2]
    data["debates"].append({
        "agenda": "최종 기록 확인",
        "speaker": data["player"],
        "links": [
            _link("최종 주장", "final_claim", agree={"text": "최종 주장에 동의", "expect": "agree"}),
            _link("다른 주장", "decoy", agree={"text": "다른 주장에 동의"}),
        ],
        "establishes": exclusions[2:],
    })
    return data, exclusions


def test_extra_fact_unused_by_proofs_and_world_elimination_is_dead():
    data, _ = _world_elimination_data()
    data["debates"][0]["establishes"].append("unused_marker.")
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {("E002", "debates[0].establishes[2]")}


def test_proof_unused_fact_can_be_required_for_final_checkmate():
    data, _ = _world_elimination_data()
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    data["debates"][0]["establishes"].pop(0)
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {("E006", "case")}


def test_preexisting_checkmate_failure_does_not_make_a_fact_load_bearing():
    data, _ = _world_elimination_data()
    data["debates"][1]["establishes"] = [":- alternative."]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {
        ("E002", "debates[0].establishes[0]"),
        ("E002", "debates[0].establishes[1]"),
        ("E006", "case"),
    }


def test_proof_unused_fact_can_be_required_for_its_round_to_contract():
    data, exclusions = _world_elimination_data()
    data["debates"][0]["establishes"] = [exclusions[0]]
    data["debates"][1]["establishes"] = exclusions
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    # Keep an established fact so this only tests the loss of contraction.
    data["debates"][0]["establishes"] = ["unused_marker."]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {
        ("E002", "debates[0].establishes[0]"),
        ("E005", "debates[0]"),
    }


def test_proof_unused_fact_can_prevent_a_later_winning_card_sweep():
    data, exclusions = _world_elimination_data()
    data["rules"]["confirm"]["asp"] = (
        "claim :- first_piece, first_proof. final_claim :- phase_started, final_proof."
        " :- phase_started, alternative."
    )
    data["debates"][0]["establishes"] = [exclusions[0], "phase_started."]
    data["debates"][1]["establishes"] = exclusions
    data["cards"]["참고 기록"]["asp"] += " " + " ".join(exclusions)
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    data["debates"][0]["establishes"].pop(0)
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {("E011", "debates[1].최종 주장.agree")}
    assert "용의자 3명" in errors[0].message


def test_final_lemma_fact_still_requires_proof_use():
    data, exclusions = _world_elimination_data()
    data["rules"]["derive_lemma"] = {"asp": "alternative :- first_piece, second_piece."}
    final = data["debates"][1]
    final["establishes"] = []
    final["links"][0]["establishes"] = [exclusions[2]]
    final["links"].append(_link(
        "보조 결론", "alternative", establishes=[exclusions[2]],
        followup=_followup(data, "보조 결론 확인"),
        agree={"text": "보조 결론에 동의", "expect": "agree", "zero_evidence": True, "zero_evidence_mode": "lemma"},
    ))
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {("E002", "debates[1].보조 결론.establishes[0]")}


@pytest.mark.parametrize(("index", "location"), [(0, "debates[0].주장.agree"), (1, "debates[1].별도 증언")])
@pytest.mark.parametrize("shared", [False, True])
def test_zero_evidence_cannot_assert_invisible_unentailed_facts(index, location, shared):
    data = _chained_zero_data()
    data["open"] += ' { observation("hall door") }.'
    debate = data["debates"][index]
    target = debate if shared else debate["links"][0]
    target.setdefault("establishes", []).append('observation("hall door"). % 기록')
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {error.location for error in errors if error.code == "E003"} == {location}


def test_zero_evidence_can_assert_visible_or_entailed_facts_and_perjury_can_record_a_lie():
    data = _chained_zero_data()
    data["rules"]["subsequent_deduction"] = {"asp": "inferred :- first_piece, second_piece."}
    final_link = data["debates"][1]["links"][0]
    final_link["establishes"].extend(["inferred.", "lied(witness)."])
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    data["debates"][0]["links"][0]["establishes"].append("lied(witness).")
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {error.location for error in errors if error.code == "E003"} == {"debates[0].주장.agree"}


def test_lint_requires_followup_and_more_than_one_agreement_choice():
    data = _chained_zero_data()
    first = data["debates"][0]
    del first["followup"]
    del first["links"][0]["followup"]
    del data["debates"][1]["links"][1]["agree"]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {
        ("E008", "debates[0].주장.agree"),
        ("E009", "debates[1]"),
    } == {(error.code, error.location) for error in errors}


def test_other_rounds_warn_without_agreement_decoys():
    data = _chained_zero_data()
    links = data["debates"][1]["links"]
    decoys = [link.pop("agree") for link in links]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location, error.severity) for error in errors} == {
        ("W001", "case", "WARN"),
    }

    for link, decoy in zip(links, decoys, strict=True):
        link["agree"] = decoy
    assert lint_story_slo(StoryCase.model_validate(data)) == []


def _final_combo_data(*, player_is_candidate=False):
    data = _case_data()
    participants = data["table"]["participants"]
    culprit = next(person for person, role in participants.items() if role != "citizen")
    suspects = [person for person in participants if person not in ("p1", culprit)]
    candidates = [f"culprit({person})" for person in (culprit, *suspects)]
    if player_is_candidate:
        candidates.append("culprit(p1)")
    candidates = "; ".join(candidates)
    data["core"] += f"1 {{ {candidates}; cause(accident) }} 1. cause(murder(P)) :- culprit(P)."
    data["rules"]["confirm"] = {"asp": "claim :- first_piece, proof_a, proof_b."}
    data["cards"]["정답 기록"].update(asp="proof_b.", role="alibi")
    data["cards"]["참고 기록"]["role"] = "alibi"
    debate = data["debates"][0]
    debate["establishes"] = [f":- not culprit({culprit})."]
    debate["links"][0]["agree"] = {"text": "동의", "expect": "agree", "combo": {"mode": "joint"}}
    return data, suspects


@pytest.mark.parametrize("role", ["meta", "alibi"])
def test_one_winning_card_cannot_remove_three_suspects_even_in_a_combo(role):
    data, suspects = _final_combo_data()
    data["cards"]["정답 기록"].update(
        asp="proof_b. " + " ".join(f":- culprit({person})." for person in suspects), role=role,
    )
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert any(
        error.code == "E011" and error.location == "debates[0].주장.agree"
        and "용의자 3명" in error.message
        for error in errors
    )


def test_final_combo_cannot_use_alibi_cards_only():
    data, _ = _final_combo_data()
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {("E011", "debates[0]")}


def test_final_combo_can_mix_meta_and_alibi_without_counting_combined_removals():
    data, suspects = _final_combo_data()
    first, second, third = suspects
    data["cards"]["정답 기록"].update(asp=f"proof_b. :- culprit({first}).", role="meta")
    data["cards"]["참고 기록"]["asp"] += f" :- culprit({second}). :- culprit({third})."
    assert lint_story_slo(StoryCase.model_validate(data)) == []


def test_bulk_elimination_does_not_count_the_player():
    data, suspects = _final_combo_data(player_is_candidate=True)
    first, second, *_ = suspects
    data["cards"]["정답 기록"].update(
        asp=f"proof_b. :- culprit(p1). :- culprit({first}). :- culprit({second}).", role="meta",
    )
    case = StoryCase.model_validate(data)
    assert {error.code for error in lint_story_slo(case)} == {"E011"}
    assert lint_story_slo(case, player_id="p1") == []


def test_final_perjury_win_keeps_round_from_being_alibi_only():
    data, _ = _final_combo_data()
    data["rules"]["reject_decoy"] = {"asp": ":- decoy, first_piece, second_piece."}
    debate = data["debates"][0]
    debate["links"].append(_link(
        "번복한 증언", "decoy", "break", zero_evidence=True, zero_evidence_mode="perjury",
        followup=_followup(data, "번복 확인"), establishes=[*debate["establishes"], "lied(witness)."],
    ))
    assert lint_story_slo(StoryCase.model_validate(data)) == []

    del debate["links"][-1]["followup"]
    errors = lint_story_slo(StoryCase.model_validate(data))
    assert {(error.code, error.location) for error in errors} == {
        ("E008", "debates[0].번복한 증언"), ("E011", "debates[0]"),
    }


@pytest.mark.parametrize("zero", [False, True])
def test_lint_finds_simultaneous_refute_and_agree_even_with_blocked_dialogue(zero):
    data = _case_data()
    data["rules"]["reject_and_confirm"] = {"asp": (
        ":- claim, first_piece, evidence. support :- first_piece, evidence."
    )}
    data["cards"]["정답 기록"]["asp"] = "evidence."
    link = data["debates"][0]["links"][0]
    link["expect"] = "break"
    link["agree"] = {"text": "재구성에 동의", "holds": ["support"]}
    if zero:
        data["open"] += " evidence."
        data["scenes"][1]["exposes"].append("evidence")
        link.update(zero_evidence=True, zero_evidence_mode="perjury")
        link["agree"].update(zero_evidence=True, zero_evidence_mode="lemma")
    case = StoryCase.model_validate(data)
    assert judge_action(case, case.debates[0].links[0], case.cards, mode="agree") in ("backed", "lack")
    errors = lint_story_slo(case)
    assert ("E010", "debates[0].주장") in {(error.code, error.location) for error in errors}
