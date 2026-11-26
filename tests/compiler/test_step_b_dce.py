from copy import deepcopy

import pytest

from culprit.compiler import phase4_logic
from culprit.compiler.phase4_logic import Diagnostics, diagnose_compiled, normalize_to_card_ids, prune_t4_deterministic
from .test_check_c2_v2 import PACK, logic as base_logic, pack
from .test_generate_pipeline import logic, mixed_logic


@pytest.fixture
def candidate_case(mixed_logic):
    case = normalize_to_card_ids(mixed_logic)
    case["readings"] = {"unused": {"asp": ":- note(0)."}}
    return case


def dead_facts(diagnostics):
    return [issue for issue in diagnostics.failures if issue.startswith("E002 ")]


def unused_readings(diagnostics):
    return [issue for issue in diagnostics.failures
            if issue.startswith("읽어 넣기 ") and "카드 없이도 지우는 세계가 없음" in issue]


def test_clingo_rolls_back_fact_removal_that_causes_a_bulk_alibi_sweep(candidate_case):
    first, _, final = candidate_case["debates"]
    # A card that would eliminate all three alternatives without previously proved exclusions.
    guilty, = (person for person, role in candidate_case["table"]["participants"].items() if role == "murderer")
    candidate_case["cards"]["c2"]["asp"] += f" :- not culprit({guilty})."
    # The second refutation still has a proof if the first publication is removed.
    candidate_case["rules"]["exclude"]["asp"] += " :- alternative, first_piece, second_piece."
    candidate_case["rules"]["confirm"]["asp"] += " observed_texture :- first_piece, note(0)."
    first["links"][0]["establishes"].append("observed_texture.")
    original = deepcopy(candidate_case)
    before = diagnose_compiled(candidate_case, PACK)
    assert before.solver_checked and before.tier == 4
    assert dead_facts(before)

    pruned, notes = prune_t4_deterministic(candidate_case, PACK)

    assert candidate_case == original
    assert any(note.endswith("observed_texture.") for note in notes)
    assert pruned["debates"][-1] == final
    after = diagnose_compiled(pruned, PACK)
    assert after.solver_checked and not any(issue.startswith("E011 ") for issue in after.failures)

    forced = deepcopy(pruned)
    for debate in forced["debates"][:-1]:
        debate["links"][0]["establishes"] = []
        debate["establishes"] = []
    rejected = diagnose_compiled(forced, PACK)
    assert rejected.solver_checked and any(issue.startswith("E011 ") for issue in rejected.failures)

def test_clingo_prunes_unused_reading_if_a_valid_reading_remains(candidate_case):
    candidate = deepcopy(candidate_case)
    unused, = candidate["readings"]
    candidate["core"] += "\n{ spare_world }."
    candidate["readings"]["spare"] = {"asp": ":- spare_world."}
    before = diagnose_compiled(candidate, PACK)
    assert before.solver_checked and before.tier == 4
    assert len(unused_readings(before)) == 1 and unused_readings(before)[0].startswith(f"읽어 넣기 {unused}:")

    pruned, notes = prune_t4_deterministic(candidate, PACK)

    assert f"readings[{unused!r}]: 미사용" in notes
    assert pruned["readings"] == {"spare": {"asp": ":- spare_world."}}
    after = diagnose_compiled(pruned, PACK)
    assert after.solver_checked and after.tier == 0
    assert not unused_readings(after)
    assert not any(issue.startswith("읽어 넣기 ") for issue in after.failures)


@pytest.mark.parametrize("in_truth", [False, True], ids=["unused", "required-by-truth"])
def test_clingo_prunes_only_a_genuinely_dead_zero_evidence_fact(candidate_case, in_truth):
    candidate = deepcopy(candidate_case)
    debate_index, link_index = next(
        (debate_index, link_index)
        for debate_index, debate in enumerate(candidate["debates"][:-1])
        for link_index, link in enumerate(debate["links"])
        if link["expect"] == "break" and link["zero_evidence_mode"] == "perjury"
    )
    link = candidate["debates"][debate_index]["links"][link_index]
    event, = (entry.removesuffix(".") for entry in link["establishes"])
    atom = "disputed_label_on_record"
    fact = f"{atom}."
    # The registry defeats the default with all cards present, so the truth
    # assertion, when present, depends on the explicit publication.
    candidate["cards"]["c4"]["asp"] += " comparison_registry."
    candidate["rules"]["exclude"]["asp"] += (
        f" provisional_label :- {event}, not comparison_registry. {atom} :- provisional_label."
    )
    link["establishes"].append(fact)
    if in_truth:
        candidate["truth"].append(atom)
    location = f"debates[{debate_index}].{link['word']}.establishes["
    before = diagnose_compiled(candidate, PACK)
    assert before.solver_checked and before.tier == 4
    assert any(issue.startswith(f"E002 {location}") and fact in issue for issue in dead_facts(before))

    pruned, notes = prune_t4_deterministic(candidate, PACK)

    assert fact in link["establishes"]
    result = pruned["debates"][debate_index]["links"][link_index]
    assert set(result["establishes"]) - {fact}
    assert result["followup"] == link["followup"]
    assert (fact in result["establishes"]) == in_truth
    assert any(note.startswith(f"E002 {location}") and note.endswith(fact) for note in notes) != in_truth
    after = diagnose_compiled(pruned, PACK)
    assert after.solver_checked and after.tier in (0, 4)
    assert any(fact in issue for issue in dead_facts(after)) == in_truth


@pytest.mark.parametrize("fact_owner", ["debate", "link"])
def test_prune_never_attempts_removing_the_only_fact_of_a_nonfinal_round(fact_owner, monkeypatch):
    debate = {"establishes": [], "links": [{"word": "기록", "expect": "break", "establishes": []}]}
    parent = debate if fact_owner == "debate" else debate["links"][0]
    parent["establishes"].append("only_fact.")
    candidate = {"debates": [debate, {"links": []}]}
    location = "debates[0]" if fact_owner == "debate" else "debates[0].기록"
    attempts = []

    def diagnose(case, *_args, **_kwargs):
        attempts.append(case)
        if len(attempts) == 1:
            return Diagnostics([f"E002 {location}.establishes[0]: 미사용 확정 사실"], solver_checked=True)
        return Diagnostics([], solver_checked=True)

    monkeypatch.setattr(phase4_logic, "diagnose_compiled", diagnose)
    assert prune_t4_deterministic(candidate, PACK) == (candidate, [])
    assert attempts == [candidate]
    assert parent["establishes"] == ["only_fact."]


def test_clingo_missing_required_followup_prevents_t4_pruning(candidate_case):
    candidate = deepcopy(candidate_case)
    link, = [link for debate in candidate["debates"] for link in debate["links"]
             if link["zero_evidence"] and link["followup"] is not None]
    link["followup"] = None
    candidate["rules"]["confirm"]["asp"] += " observed_texture :- first_piece, note(0)."
    candidate["debates"][0]["links"][0]["establishes"].append("observed_texture.")

    before = diagnose_compiled(candidate, PACK)

    assert before.solver_checked and before.tier == 1
    assert any(issue.startswith("E008 ") for issue in before.active)
    assert prune_t4_deterministic(candidate, PACK) == (candidate, [])
