import pytest

from culprit.pack import load_pack
from culprit.story import Game, StoryCase, judge, lint_story_slo
from culprit.story.game import ActionError

from conftest import SAMPLE_PACK_DIR
from test_story_rfc002 import _act, _case_data, _to_choosing


def test_agreement_query_avoids_a_marker_on_an_unsubmitted_card(monkeypatch):
    data = _case_data()
    data["cards"]["참고 기록"]["asp"] = "__claim_holds."
    data["rules"]["derive"] = {"asp": "claim :- first_piece, proof_b."}
    data["debates"][0]["links"][0]["agree"] = {"text": "동의", "expect": "agree"}
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    encode = judge.encode_agree_countermodel
    queries = []

    def record_query(holds, context):
        query = encode(holds, context)
        queries.append(query)
        return query

    monkeypatch.setattr(judge, "encode_agree_countermodel", record_query)
    assert judge.agree_holds(case, ["claim"], ["정답 기록"])
    assert judge.card_agrees(case, link, "정답 기록")
    assert not judge.agree_holds(case, ["claim"], ["참고 기록"])
    assert not judge.card_agrees(case, link, "참고 기록")
    assert all(query.startswith("__claim_holds_ :-") for query in queries)


@pytest.mark.parametrize("mode", ["refute", "agree"])
def test_blocked_action_with_a_legal_proof_is_reported_by_game_and_lint(mode):
    data = _case_data()
    links = data["debates"][0]["links"]
    if mode == "agree":
        data["rules"]["derive"] = {"asp": "claim :- first_piece, proof_b."}
        links[0]["agree"] = {"text": "동의"}
    else:
        data["rules"]["derive"] = {"asp": ":- claim, first_piece, proof_b."}
        links[1].pop("agree")
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    expected = "agree" if mode == "agree" else "break"
    assert judge.judge_action(case, link, case.cards, mode=mode) == expected

    game = Game(case, load_pack(SAMPLE_PACK_DIR))
    _to_choosing(game)
    with pytest.raises(ActionError, match="dialogue and solver disagree"):
        _act(game, "pick", word=link.word, card=None, mode=mode)

    location = "debates[0].주장.agree" if mode == "agree" else "debates[0].주장"
    assert {(error.code, error.location) for error in lint_story_slo(case)} == {
        ("E000", location), ("E000", "debates[0]"),
    }


@pytest.mark.parametrize("pieces", ["first_piece", "first_piece, proof_a, proof_b"])
def test_card_action_does_not_win_without_a_legal_card_submission(pieces):
    data = _case_data()
    data["cards"]["정답 기록"]["asp"] = "proof_b."
    data["rules"]["derive"] = {"asp": f":- claim, {pieces}."}
    data["debates"][0]["links"][1].pop("agree")
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    assert judge.judge_action(case, link, case.cards) == "lack"
    assert [(error.code, error.location) for error in lint_story_slo(case)] == [("E000", "debates[0]")]


def test_joint_refutation_rejects_a_second_card_that_would_win_alone():
    data = _case_data()
    data["rules"]["derive"] = {"asp": ":- claim, proof_a, proof_b."}
    data["cards"]["추가 기록"] = {"text": "두 번째 조각", "asp": "proof_b."}
    data["debates"][0]["links"][0].update(expect="break", combo={"mode": "joint"})
    case = StoryCase.model_validate(data)
    link = case.debates[0].links[0]
    assert judge.combo_first_hit(case, link, "참고 기록", case.cards)
    assert judge.combo_second_hit(case, link, "참고 기록", "추가 기록")
    assert not judge.combo_second_hit(case, link, "참고 기록", "정답 기록")
