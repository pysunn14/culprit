from math import log2

import pytest

from culprit.story.case import Followup, StoryCase
from culprit.story.difficulty import DifficultyReport, measure_difficulty


def _link(word, claim=None, *, expect="break", counter=None, **options):
    claim = claim or word
    return {
        "word": word, "line": word, "expect": expect, "claim": f":- not {claim}.",
        "counter": {"text": "Record", "asp": counter or f":- {claim}."}, **options,
    }


def _case(*debates, core="{ claim; aside }.", open_asp="", rules=None, cards=None, reveals=None):
    cards = cards or {}
    reveals = cards if reveals is None else reveals
    return StoryCase.model_validate({
        "title": "Record review", "player": "reader",
        "table": {
            "participants": {"reader": "citizen", "wrong": "citizen", "right": "murderer"},
            "start_room": "room", "trial": {"time_budget_s": 60, "penalty_s": 3},
        },
        "core": core, "open": open_asp,
        "rules": {name: {"asp": asp} for name, asp in (rules or {}).items()},
        "cards": {name: {"asp": asp, "text": name} for name, asp in cards.items()},
        "scenes": [{"title": "Records", "before_debate": 0, "lines": [["reader", "Begin"]],
                    "pile": {"room": "room"}, "reveals": list(reveals)}],
        "debates": [{"agenda": "Review", "speaker": "wrong", "links": links} for links in debates],
    })


def _followup(count):
    return {"prompt": "Which record?", "options": [
        {"label": str(index), "correct": index == 0} for index in range(count)
    ]}


def test_single_card_depth_and_legal_hand_are_read_only_and_deterministic():
    case = _case(
        [_link("claim"), _link("aside", expect="block")],
        open_asp="premise. junk.", rules={"proof": ":- claim, premise, exhibit.", "junk": "unrelated."},
        cards={"record": "exhibit. detail.", "filler": "noise.", "hidden": "exhibit."},
        reveals=["record", "filler"],
    )
    snapshot = case.model_dump_json()
    result = measure_difficulty(case, slo=False)
    assert isinstance(result, DifficultyReport)
    assert result.to_dict() == measure_difficulty(case, slo=False).to_dict()
    assert case.model_dump_json() == snapshot
    assert result.guessing_bits == 2
    assert result.support_depth == {"mean_support": 3, "max_support": 3, "board_chain_depth": 0}
    assert result.contraction == {"total_contraction_bits": 0, "naf_reversals": 0}
    assert result.backed_decoy_ratio == {"backed_count": 0, "lack_count": 1, "total_blocked": 1, "ratio": 0}


def test_joint_order_naf_ground_heads_projected_worlds_and_backed_decoy():
    case = _case(
        [_link("claim", "appearance(first)", combo={"mode": "joint"}, establishes=["truth."]),
         _link("aside", expect="block", counter=":- not corroborated.")],
        core="1 { culprit(wrong); culprit(right) } 1. 1 { slot(1..4) } 1 :- culprit(wrong).",
        open_asp="auxiliary :- not truth.",
        rules={
            "defaults": ("appearance(first) :- not truth. appearance(second) :- not truth. "
                         "appearance(second). appearance(third) :- auxiliary."),
            "proof": "truth :- mark, stamp. :- culprit(wrong), truth.",
        }, cards={"marks": "mark.", "stamps": "stamp.", "filler": "noise.", "extra": "aside_note."},
    )
    result = measure_difficulty(case, slo=False)
    assert result.guessing_bits == pytest.approx(log2(12))
    assert result.support_depth["max_support"] == 4
    assert result.contraction == {"total_contraction_bits": 2, "naf_reversals": 1}
    assert result.backed_decoy_ratio == {"backed_count": 1, "lack_count": 0, "total_blocked": 1, "ratio": 1}

    simple = case.model_copy(deep=True)
    simple.debates[0].links[0].combo = None
    simple.debates[0].links[1].counter.asp = ":- aside."
    simple.rules["proof"].asp = "truth :- mark. :- culprit(wrong), truth. :- truth, appearance(first)."
    simple.rules["defaults"].asp = "appearance(second). appearance(third) :- auxiliary."
    simple.core += " { appearance(first); aside }."
    baseline = measure_difficulty(simple, slo=False)
    assert result.guessing_bits > baseline.guessing_bits
    assert result.support_depth["mean_support"] > baseline.support_depth["mean_support"]
    assert result.contraction["naf_reversals"] > baseline.contraction["naf_reversals"]
    assert result.backed_decoy_ratio["ratio"] > baseline.backed_decoy_ratio["ratio"]


def test_board_dependencies_and_distinct_move_patterns():
    case = _case(
        [_link("first", establishes=["first_board."])],
        [_link("second", expect="block", establishes=["second_board."],
               agree={"text": "Confirm the entry", "expect": "agree", "holds": ["confirm"]})],
        [_link("third", zero_evidence=True, zero_evidence_mode="perjury", followup=_followup(2))],
        core="{ first; second; third }.", open_asp="start.",
        rules={
            "first": ":- first, start, entry. first_board :- start, entry.",
            "second": "confirm :- first_board, stamp. second_board :- first_board, stamp.",
            "third": ":- third, second_board.",
        }, cards={"entry": "entry.", "stamp": "stamp."},
    )
    # The first two selected moves each have one winning card of two.
    result = measure_difficulty(case, slo=False)
    assert result.guessing_bits == 4
    assert result.support_depth["board_chain_depth"] == 2
    assert result.coupling == {
        "cross_round_edges": 2, "coupling_density": pytest.approx(2 / 3), "move_pattern_diversity": 3,
    }


def test_guessing_uses_success_mass_across_publication_paths_and_link_followup():
    case = _case(
        [_link("first", establishes=["alpha."]), _link("second", establishes=["beta."], followup=_followup(2))],
        [_link("third")], core="{ first; second; third }.",
        rules={"proof": (":- first, a. :- second, b. alpha :- a. beta :- b. "
                         ":- third, c. :- third, alpha, b.")},
        cards={"a": "a.", "b": "b.", "c": "c."},
    )
    case.debates[0].followup = Followup.model_validate(_followup(3))
    result = measure_difficulty(case, slo=False)
    # First branch 1/18 * 2/3, second branch 1/12 * 1/3.
    assert result.guessing_bits == pytest.approx(log2(108 / 7))
    assert result.backed_decoy_ratio == {"backed_count": 0, "lack_count": 0, "total_blocked": 0, "ratio": 0}


def test_shift_counts_only_ordered_pairs_that_preserve_the_first_judgment():
    case = _case(
        [_link("initial", combo={"mode": "shift", "claim": ":- not later."})],
        core="{ initial; later }.",
        rules={"proof": ":- initial, mark, not restoration. :- later, stamp, mark."},
        cards={"first": "mark.", "second": "stamp.", "wrong": "stamp. restoration."},
    )
    result = measure_difficulty(case, slo=False)
    assert result.guessing_bits == pytest.approx(log2(6))
    assert result.support_depth["mean_support"] == 3


def test_repeated_board_statements_can_supply_the_same_later_proof():
    case = _case(
        [_link("first", establishes=["shared. detail."])],
        [_link("second", establishes=["shared."])],
        [_link("third")], core="{ first; second; third }.",
        rules={"proof": (":- first, a. shared :- a. detail :- a. "
                         ":- second, b. shared :- b. :- third, shared, c.")},
        cards={"a": "a.", "b": "b.", "c": "c."},
    )
    result = measure_difficulty(case, slo=False)
    assert result.support_depth == {"mean_support": pytest.approx(7 / 3), "max_support": 3, "board_chain_depth": 0}
    assert result.coupling["cross_round_edges"] == 0


def test_independent_contractions_only_couple_when_the_final_checkmate_uses_them():
    case = _case(
        *([_link(claim, establishes=[f":- slot({index})."])]
          for index, claim in enumerate(("first", "second", "third"), 1)),
        core=("{ first; second; third }. 1 { culprit(wrong); culprit(right) } 1. "
              "1 { slot(1..3) } 1 :- culprit(wrong)."),
        cards={f"card{index}": f"entry({index})." for index in range(1, 4)},
        rules={f"rule{index}": f":- {claim}, entry({index}). :- slot({index}), entry({index})."
               for index, claim in enumerate(("first", "second", "third"), 1)},
    )
    result = measure_difficulty(case, slo=False)
    assert result.contraction["total_contraction_bits"] == pytest.approx(log2(24))
    assert result.coupling["cross_round_edges"] == 2
    assert result.support_depth["board_chain_depth"] == 1


def test_slo_check_and_no_winning_path_are_explicit():
    trivial = _case([_link("claim")], cards={"record": ":- claim."})
    with pytest.raises(ValueError, match="E001"):
        measure_difficulty(trivial)
    impossible = _case([_link("claim")])
    with pytest.raises(ValueError, match="winning"):
        measure_difficulty(impossible, slo=False)
