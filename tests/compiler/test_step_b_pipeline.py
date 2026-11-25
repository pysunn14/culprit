from copy import deepcopy
import json

import pytest

from culprit import llm
from culprit.story.case import StoryCase, load_story
from culprit.types import Status

from culprit.compiler import generate_case
from culprit.compiler import write_trial
from culprit.compiler.pipeline_support import check_case, summarize_run_stats
from .test_check_c2_v2 import PACK, pack, trial
from .test_generate_pipeline import base_logic, cli, fake_model, logic, trial_rows
from culprit.compiler.phase4_logic import normalize_to_card_ids


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def counts(calls, elapsed, inputs, cached, outputs, reasoning):
    return {
        "calls": calls, "elapsed_s": elapsed, "input_tokens": inputs, "cached_input_tokens": cached,
        "output_tokens": outputs, "reasoning_output_tokens": reasoning,
    }


def test_stats_reconcile_call_artifacts_without_double_counting(tmp_path, capsys):
    first = tmp_path / "logic-blueprint" / "1"
    write_json(first / "meta.json", {"elapsed_s": 0.2, "usage": {"input_tokens": 100, "output_tokens": 7}})
    (first / "events.jsonl").write_text(
        '{"usage":{"input_tokens":3}}\n'
        '{"type":"turn.completed","usage":{"input_tokens":200,"cached_input_tokens":28,'
        '"output_tokens":8,"reasoning_output_tokens":5}}\npartial', encoding="utf-8",
    )
    second = tmp_path / "scenes" / "investigation-1" / "1"
    write_json(second / "result.json", {"duration_ms": 1700, "usage": {
        "input_tokens": 2, "cache_read_input_tokens": 4, "cache_creation_input_tokens": 6, "output_tokens": 3,
    }})
    third = tmp_path / "scenes" / "investigation-1" / "2"
    third.mkdir()
    (third / "events.jsonl").write_text(
        '{"response":{"elapsed_s":0.5,"usage":{"input_tokens":13,"output_tokens":4,'
        '"output_tokens_details":{"reasoning_tokens":2}}}}\n', encoding="utf-8",
    )
    expected = {
        "stages": {"logic-blueprint": counts(1, 0.2, 100, 28, 7, 5),
                   "scenes/investigation-1": counts(2, 2.2, 25, 4, 7, 2)},
        "totals": counts(3, 2.4, 125, 32, 14, 7),
    }
    assert summarize_run_stats(tmp_path) == expected
    assert json.loads((tmp_path / "stats.json").read_text(encoding="utf-8")) == expected
    output = capsys.readouterr().out
    assert "stage" in output and "cached_input" in output and "scenes/investigation-1" in output and "total" in output


@pytest.mark.parametrize(("flags", "expected"), [([], ["high", "medium"]),
                                                (["--logic-effort", "xhigh", "--dialogue-effort", "low"],
                                                 ["xhigh", "low"])])
def test_pipeline_efforts_and_stats_on_success(tmp_path, logic, trial, monkeypatch, flags, expected):
    fake_model(monkeypatch, logic, trial)
    model = llm.run_model
    actual_efforts = []

    def run(prompt, schema, call_dir, settings, heartbeat):
        actual_efforts.append(settings.effort)
        output = model(prompt, schema, call_dir, settings, heartbeat).output
        return llm.ModelResult(output, {
            "input_tokens": 17, "cached_input_tokens": 5, "output_tokens": 9, "reasoning_output_tokens": 3,
        }, 1.4)

    monkeypatch.setattr(llm, "run_model", run)
    assert generate_case.main([*cli(tmp_path), *flags]) == 0
    assert actual_efforts == [expected[0], *[expected[1]] * 4]
    path, = tmp_path.glob(".case-*/stats.json")
    stats = json.loads(path.read_text(encoding="utf-8"))
    assert stats == {"stages": dict.fromkeys([
        "logic", "trial", "scenes/intro-discovery", "scenes/investigation-1", "scenes/investigation-2",
    ], counts(1, 1.4, 17, 5, 9, 3)), "totals": counts(5, 7.0, 85, 25, 45, 15)}


@pytest.mark.parametrize("error", [llm.ModelError, KeyboardInterrupt])
def test_pipeline_writes_partial_stats_on_failure_or_interruption(tmp_path, logic, trial, monkeypatch, error):
    fake_model(monkeypatch, logic, trial)
    model = llm.run_model

    def run(prompt, schema, call_dir, settings, heartbeat):
        if call_dir.parent.name == "logic":
            return model(prompt, schema, call_dir, settings, heartbeat)
        write_json(call_dir / "meta.json", {"elapsed_s": 1.5})
        (call_dir / "events.jsonl").write_text('{"usage":{"input_tokens":40,"output_tokens":2}}\n{', encoding="utf-8")
        raise error("fixture failure")

    monkeypatch.setattr(llm, "run_model", run)
    if error is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            generate_case.main(cli(tmp_path))
    else:
        assert generate_case.main(cli(tmp_path)) == 1
    path, = tmp_path.glob(".case-*/stats.json")
    stats = json.loads(path.read_text(encoding="utf-8"))
    assert stats == {"stages": {"logic": counts(1, 0, 0, 0, 0, 0), "trial": counts(1, 1.5, 40, 0, 2, 0)},
                     "totals": counts(2, 1.5, 40, 0, 2, 0)}
    assert not (tmp_path / "case.json").exists()


def test_missing_source_still_writes_empty_stats(tmp_path):
    assert generate_case.main([*cli(tmp_path), "--from-logic", str(tmp_path / "missing.json")]) == 1
    path, = tmp_path.glob(".case-*/stats.json")
    assert json.loads(path.read_text(encoding="utf-8")) == {"stages": {}, "totals": counts(0, 0, 0, 0, 0, 0)}


@pytest.mark.parametrize(("flags", "effort"), [([], "medium"), (["--effort", "high"], "high")])
def test_standalone_trial_effort(tmp_path, trial, monkeypatch, flags, effort):
    source = tmp_path / "trial.json"
    write_json(source, trial)

    def run(_prompt, _schema, _call_dir, settings, _heartbeat):
        assert settings.effort == effort
        return llm.ModelResult({"dialogue": trial_rows(trial, {"opening"})}, {}, 0)

    monkeypatch.setattr(llm, "run_model", run)
    assert write_trial.main([str(source), *cli(tmp_path, generation=False), "--only-path", "opening", *flags]) == 0


def test_checker_looks_for_display_title_and_not_card_id(trial):
    case = normalize_to_card_ids(trial)
    player = case["player"]
    debate = case["debates"][0]
    debate["loop_lines"] = [[player, "(c1이 무엇을 가리키지?)"]]
    assert check_case(case, v2=True, pack_dir=PACK) == []
    debate["loop_lines"] = [[player, f"({case['cards']['c1']['title']}부터 확인할까?)"]]
    assert any("loop_lines: 금지 표현 또는 정답 힌트" in finding for finding in check_case(case, v2=True, pack_dir=PACK))
    case["cards"]["c1"]["title"] = "안감 확대 기록"
    assert any("정답 카드 '안감 확대 기록' 제목에 단서가 노출됨" in finding
               for finding in check_case(case, stage="logic", v2=True, pack_dir=PACK))


@pytest.mark.parametrize("mode", ["refute", "agree"])
def test_combo_draft_path_resolves_title_and_saves_card_key(trial, monkeypatch, mode):
    case = normalize_to_card_ids(trial)
    case["cards"]["c5"]["title"] = "c4"
    link = case["debates"][0]["links"][0]
    case["cards"]["c1"]["asp"] = "note(0)."
    case["rules"]["pair"] = {"asp": ":- mark(0,old), note(3), note(4). confirmed :- note(3), note(4)."}
    target = "debates[0].links[0]"
    if mode == "agree":
        link["agree"] = {"text": "그 상태가 확인됐다.", "expect": "agree", "holds": ["confirmed"],
                         **{key: link.pop(key) for key in ("lead", "right", "wrong_card")}}
        link.update(claim=":- not choice.", expect="block", block="lack",
                    rebuttal=case["debates"][0]["links"][1]["rebuttal"])
        link["counter"]["asp"] = ":- choice."
        case["debates"][0]["links"][2]["block"] = "lack"
        target += ".agree"
    action = link if mode == "refute" else link["agree"]
    title = case["cards"]["c4"]["title"]
    first = [[case["player"], "남은 흔적도 확인할게."]]
    action["combo"] = {"mode": "joint", "shift": first, "shift_by_card": {title: first},
                       "wrong_card": deepcopy(action["wrong_card"])}
    target += ".combo.shift_by_card."
    selected = target + "c4"
    alias = target + title
    updated = "다른 표면에도 남았는지 볼게."
    assert check_case(case, v2=True, pack_dir=PACK) == []

    def request(_stage, _attempt, prompt, schema, _root, _settings):
        data = json.loads(prompt.split("\n\n", 1)[1])
        assert set(data["fields"]) == {selected}
        assert data["card_titles"]["c4"] == title
        assert schema["properties"]["dialogue"]["items"]["properties"]["path"]["enum"] == [selected]
        return {"dialogue": [{"path": alias, "lines": [{"speaker": case["player"], "text": updated}]}]}

    monkeypatch.setattr(write_trial, "request", request)
    written = write_trial.write_trial(case, PACK, only_paths=[alias])
    written_action = written["debates"][0]["links"][0]
    if mode == "agree":
        written_action = written_action["agree"]
    assert written_action["combo"]["shift_by_card"] == {"c4": [[case["player"], updated]]}
    assert action["combo"]["shift_by_card"] == {title: first}
    duplicated = deepcopy(case)
    duplicate_link = duplicated["debates"][0]["links"][0]
    duplicate_action = duplicate_link if mode == "refute" else duplicate_link["agree"]
    duplicate_action["combo"]["shift_by_card"]["c4"] = first
    assert any("같은 카드 중복 참조" in item for item in check_case(duplicated, stage="logic", v2=True, pack_dir=PACK))


def test_trial_move_uses_explicit_card_id_or_resolves_its_display_title(logic):
    case = normalize_to_card_ids(logic)
    case["scenes"] = [{"title": "조사", "before_debate": 0, "lines": [[case["player"], "기록을 확인했어."]],
                       "pile": {"room": case["table"]["start_room"]}, "reveals": list(case["cards"])}]
    story = StoryCase.model_validate(case)
    word = case["debates"][0]["links"][0]["word"]
    state = {"debate_index": 0, "followup": None, "selected_word": word, "combo_card": None}
    for face in ({"id": "c1", "name": "다른 제목"}, {"id": "card-0", "name": story.card_title("c1")}):
        move, expected = generate_case.trial_move(story, {**state, "cards": [face]}, [])
        assert move["card"] == "c1" and expected == "correct"


def test_play_sample_keeps_legacy_title_keys():
    from culprit.pack import load_pack

    sample = PACK.with_name("sample")
    pack = load_pack(sample)
    path = sample / "story.json"
    case = json.loads(path.read_text(encoding="utf-8"))
    story = load_story(path)
    assert set(story.cards) == set(case["cards"])
    assert check_case(case) == []
    assert generate_case.playthrough(story, pack)["status"] is Status.WON
