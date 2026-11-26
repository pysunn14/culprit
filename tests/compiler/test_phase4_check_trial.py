from copy import deepcopy
import json

import pytest

from culprit.story import judge, lint
from culprit.story.case import StoryCase

from .test_check_c2_v2 import PACK, logic, pack, trial
from culprit.compiler.case_v2_checks import dialogue_fields, dialogue_findings
from culprit.compiler.check_c2 import check_case, main
from culprit.compiler.write_trial import merge_dialogue, write_trial


FOLLOWUP = {
    "prompt": "어느 쪽이 맞지?",
    "options": [{"label": "첫째", "correct": True}, {"label": "둘째"}],
}


def agree_round(case, *, combo=False):
    debate = case["debates"][0]
    link, decoy = debate["links"][:2]
    link.update(
        claim=":- not mark(0,new).",
        counter={**link["counter"], "asp": ":- mark(0,new)."},
        expect="block",
        block="lack" if combo else "backed",
        agree={"text": "흉터는 새로 생겼다.", "expect": "agree", "holds": ["mark(0,new)"]},
    )
    decoy["agree"] = {"text": "비밀이 있다.", "expect": "block", "holds": ["choice"]}
    if combo:
        titles = list(case["cards"])
        case["cards"][titles[0]]["asp"] = "clue(0)."
        case["cards"][titles[1]]["asp"] += " clue(1)."
        case["rules"]["pair"] = {"asp": ":- clue(0), clue(1), mark(0,old)."}
        link["agree"]["combo"] = {"mode": "joint", "shift_by_card": {titles[0]: []}}
        debate["links"][2]["block"] = "lack"
    return debate, link, decoy


@pytest.mark.parametrize("followup_owner", ["link", "debate"])
def test_zero_evidence_perjury_checks_followup_and_uses_exact_verdict(logic, followup_owner):
    debate = logic["debates"][0]
    link = debate["links"][0]
    link.update(zero_evidence=True, zero_evidence_mode="perjury")
    logic["open"] = ":- not mark(0,new)."
    owner = link if followup_owner == "link" else debate
    owner["followup"] = deepcopy(FOLLOWUP)
    checks = {"stage": "logic", "v2": True, "pack_dir": PACK}
    assert check_case(logic, **checks) == []
    failures = check_case(logic, slo=True, **checks)
    assert not any("카드 없이도 깨짐" in item or "적힌 판정" in item for item in failures)
    del owner["followup"]
    assert any(item.startswith("E008 ") for item in check_case(logic, **checks))


@pytest.mark.parametrize(("mode", "proof_mode"), [("refute", "lemma"), ("agree", "perjury"), ("agree", "lemma")])
def test_trial_input_rejects_unsupported_zero_evidence_actions(trial, mode, proof_mode):
    debate = trial["debates"][0]
    link = debate["links"][0]
    if mode == "agree":
        _, link, _ = agree_round(trial)
    action = link if mode == "refute" else link["agree"]
    action.update(zero_evidence=True, zero_evidence_mode=proof_mode)
    trial["open"] = ":- not mark(0,new)."
    link["followup"] = deepcopy(FOLLOWUP)

    with pytest.raises(ValueError, match="zero_evidence"):
        write_trial(trial, PACK, dry_run=True, slo=True)
    trial["scenes"] = [{"title": "수사", "before_debate": 0, "lines": [[trial["player"], "수사"]],
                         "pile": {"room": trial["table"]["start_room"]}}]
    with pytest.raises(ValueError, match="zero_evidence"):
        StoryCase.model_validate(trial)
    findings = lint.lint_story_slo(trial)
    location = f"debates[0].{link['word']}" + (".agree" if mode == "agree" else "")
    assert any(finding.code == "E000" and finding.location.startswith(location) for finding in findings)


@pytest.mark.parametrize("combo", [False, True])
def test_card_agreement_uses_runtime_engine_and_checks_answer_title(logic, monkeypatch, combo):
    _, link, decoy = agree_round(logic, combo=combo)
    seen = []
    runtime_judge = judge.judge_action

    def judge_action(case, parsed, held, proven, mode):
        verdict = runtime_judge(case, parsed, held, proven, mode)
        seen.append((parsed.word, mode, verdict))
        return verdict

    monkeypatch.setattr(judge, "judge_action", judge_action)
    checks = {"stage": "logic", "v2": True, "pack_dir": PACK}
    assert check_case(logic, **checks) == []
    assert (link["word"], "agree", "agree") in seen
    assert (decoy["word"], "agree", "lack") in seen
    title = next(iter(logic["cards"]))
    logic["cards"]["흉터 사진"] = logic["cards"].pop(title)
    if combo:
        link["agree"]["combo"]["shift_by_card"] = {"흉터 사진": []}
    assert any(".agree: 정답 카드 '흉터 사진' 제목에 단서가 노출됨" in item for item in check_case(logic, **checks))


def test_card_agreement_detects_two_winning_actions_and_duplicate_cards(logic):
    debate, _, _ = agree_round(logic)
    debate["links"][1].update(
        expect="break", claim=":- not mark(1,old).",
        counter={"text": "사실은 반대다.", "asp": ":- mark(1,old).", "type": "증거"},
    )
    logic["cards"]["방문 기록"]["asp"] = ":- not mark(0,new)."
    failures = check_case(logic, stage="logic", v2=True, pack_dir=PACK)
    assert any("정답 행동이 2개" in item for item in failures)
    assert any(".agree: 정답 카드가 2장" in item for item in failures)


def test_next_round_receives_establishes_from_solved_link_only(logic, monkeypatch):
    debate, winner, decoy = agree_round(logic)
    winner["establishes"] = ["winning_fact."]
    decoy["establishes"] = ["decoy_fact."]
    debate["establishes"] = ["round_fact."]
    seen = set()
    runtime_judge = judge.judge_action

    def judge_action(case, link, held, proven, mode):
        if link.word == case.debates[1].links[0].word:
            seen.add(tuple(proven))
        return runtime_judge(case, link, held, proven, mode)

    monkeypatch.setattr(judge, "judge_action", judge_action)
    assert check_case(logic, stage="logic", v2=True, pack_dir=PACK) == []
    assert seen == {("winning_fact.", "round_fact.")}


def test_slo_warn_reporting_and_strict_mode(logic):
    agree_round(logic)
    report = []
    checks = {"stage": "logic", "v2": True, "pack_dir": PACK, "slo": True}
    errors = check_case(logic, report=report.append, **checks)
    strict_errors = check_case(logic, strict_warn=True, **checks)
    warnings = [item.removeprefix("WARN ") for item in report if item.startswith("WARN W001 ")]
    assert len(warnings) == 1
    assert any(item.startswith("E001 ") for item in errors)
    assert errors == [item for item in strict_errors if item not in warnings]
    assert all(item in strict_errors for item in warnings)


def test_slo_passes_character_names_and_ids_from_pack(logic, pack, monkeypatch):
    lint_arguments = []

    def capture_lint(case, **kwargs):
        lint_arguments.append(kwargs)
        return []

    monkeypatch.setattr(lint, "lint_story_slo", capture_lint)
    assert check_case(logic, stage="logic", v2=True, pack_dir=PACK, slo=True) == []
    received, = lint_arguments
    assert received["player_id"] == pack.table_setting.player
    assert received["speaker_ids"] == {
        name: person.id for person in pack.people for name in (person.short_name, person.name)
    }


@pytest.mark.parametrize("matching_speaker", [True, False])
def test_slo_checks_perjury_event_against_pack_speaker(logic, pack, matching_speaker):
    winner, decoy, _ = logic["debates"][0]["links"]
    speaker = (winner if matching_speaker else decoy)["speaker"]
    person_id = next(person.id for person in pack.people if person.short_name == speaker)
    logic["open"] = ":- not mark(0,new)."
    winner.update(zero_evidence=True, zero_evidence_mode="perjury", followup=deepcopy(FOLLOWUP),
                  establishes=[f"lied({person_id})."])

    failures = check_case(logic, stage="logic", v2=True, pack_dir=PACK, slo=True)
    publication = f"E012 debates[0].{winner['word']}.establishes[0]:"
    assert any(item.startswith(publication) for item in failures) is not matching_speaker, failures


def test_cli_warn_changes_exit_status_only_in_strict_mode(logic, monkeypatch, tmp_path, capsys):
    path = tmp_path / "logic.json"
    path.write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(lint, "lint_story_slo", lambda *args, **kwargs: [
        lint.LintError("W001", "case", "경고", "WARN"),
    ])
    args = [str(path), "--stage", "logic", "--v2", "--slo", "--pack", str(PACK)]
    assert main(args) == 0
    assert "WARN W001 case: 경고" in capsys.readouterr().out
    assert main([*args, "--strict-warn"]) == 1
    assert "FAIL W001 case: 경고" in capsys.readouterr().out


def test_logic_stage_lints_planned_exposure_and_preserves_chronicle_gate(logic):
    logic["open"] = "surface(scuff)."
    logic["rules"]["scuff"] = {"asp": ":- surface(scuff), clue(0), mark(0,old)."}
    logic["cards"]["오래된 코트"]["asp"] = "clue(0)."
    logic["debates"][0]["links"][2]["block"] = "backed"
    logic["chronicle"] = [{"time": "19시", "summary": "코트를 살폈다.", "after_scene": 8}]
    logic["premise_glosses"] = {"surface(scuff)": "긁힌 흔적"}
    logic["roles"]["b0"]["exposes"] = []
    checks = {"stage": "logic", "v2": True, "pack_dir": PACK, "slo": True}
    assert any(item.startswith("E003 ") for item in check_case(logic, **checks))
    logic["roles"]["b0"]["exposes"] = ["surface(scuff)"]
    failures = check_case(logic, **checks)
    assert not any(item.startswith("E003 ") for item in failures)
    assert not any("after_scene" in item for item in failures)
    logic["chronicle"][0]["after_card"] = "없는 카드"
    assert any("after_card" in item for item in check_case(logic, **checks))
    del logic["chronicle"][0]["after_card"]
    logic["chronicle"][0]["after_scene"] = 999
    assert any("after_scene" in item for item in check_case(logic, **checks))


@pytest.mark.parametrize(("kwarg", "message"), [
    ("require_zero_evidence", r"zero_perjury 반박 정답"),
    ("require_agree", r"agree_\* 동의 정답"),
])
def test_write_trial_checks_required_mode_before_prompt(logic, kwarg, message):
    with pytest.raises(ValueError, match=message):
        write_trial(logic, PACK, dry_run=True, **{kwarg: True})


@pytest.mark.parametrize(("mode", "combo", "zero"), [
    ("refute", True, False), ("refute", False, True),
    ("agree", False, False), ("agree", True, False),
])
def test_dialogue_paths_and_merge(trial, mode, combo, zero):
    debate = trial["debates"][0]
    link = debate["links"][0]
    if mode == "agree":
        debate, link, _ = agree_round(trial, combo=combo)
    elif zero:
        link.update(zero_evidence=True, zero_evidence_mode="perjury")
    elif combo:
        link["combo"] = {"mode": "joint"}
    if mode == "refute":
        link["agree"] = {"text": "다시 생각해 보자.", "expect": "block"}
    debate["followup"] = deepcopy(FOLLOWUP)
    link["followup"] = deepcopy(FOLLOWUP)
    fields = {path: bounds for path, _, _, bounds in dialogue_fields(trial)}
    base = "debates[0].links[0]"
    winner = f"{base}.agree" if mode == "agree" else base
    loser = base if mode == "agree" else f"{base}.agree"
    assert fields[f"{winner}.right"] == (2, None)
    assert fields[f"{loser}.rebuttal"] == (3, None)
    assert (f"{winner}.lead" in fields) is not zero
    assert (f"{winner}.wrong_card" in fields) is not zero
    assert (f"{winner}.combo.shift" in fields) is combo
    assert (f"{winner}.combo.wrong_card" in fields) is combo
    for prefix in (base, "debates[0]"):
        for option in range(2):
            assert fields[f"{prefix}.followup.options[{option}].reply"] == (1, None)
    target = f"{base}.followup.options[0].reply"
    lines = [{"speaker": trial["player"], "text": "21:00에 확인했어."}]
    updated, problems = merge_dialogue(trial, {"dialogue": [{"path": target, "lines": lines}]}, {target})
    assert not problems
    findings = {path for path, _ in dialogue_findings(updated, None, set())}
    assert target not in findings
    assert f"{base}.followup.options[1].reply" in findings
    assert f"{loser}.rebuttal" in findings
    assert any(path == target and "21:00" in message
               for path, message in dialogue_findings(updated, None, set(), check_spoken_time=True))
