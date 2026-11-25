from copy import deepcopy
import json

import pytest

from culprit.compiler.case_v2_checks import dialogue_fields
from .test_check_c2_v2 import PACK, logic, pack, trial
from culprit.compiler import write_trial as writer


def model_rows(case, paths):
    return {"dialogue": [
        {"path": path, "lines": [{"speaker": speaker, "text": text} for speaker, text in owner[name]]}
        for path, owner, name, _ in dialogue_fields(case) if path in paths
    ]}


def prompt_data(prompt):
    return json.loads(prompt.split("\n\n", 1)[1])


def schema_paths(schema):
    return schema["properties"]["dialogue"]["items"]["properties"]["path"]["enum"]


@pytest.fixture
def case_args(tmp_path, trial):
    case_path = tmp_path / "trial.json"
    case_path.write_text(json.dumps(trial, ensure_ascii=False), encoding="utf-8")
    return [str(case_path), "--pack", str(PACK)]


def test_list_paths_prints_all_line_bounds_without_output(case_args, trial, monkeypatch, capsys):
    monkeypatch.setattr(writer, "settings_for", lambda *_: pytest.fail("listing configured a model"))
    assert writer.main([*case_args, "--list-paths"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{path}\t{bounds}" for path, _, _, bounds in dialogue_fields(trial)
    ]


def test_out_required_outside_list_mode(case_args, capsys):
    with pytest.raises(SystemExit) as error:
        writer.main([*case_args, "--dry-run"])
    assert error.value.code == 2
    assert "--out is required" in capsys.readouterr().err


def test_exact_selection_preserves_unselected_dialogue_and_case_data(trial, monkeypatch):
    player = trial["player"]
    trial["debates"][1]["bridge"] = [[player, "21:00에 돌아왔어."], [player, "그때 다시 확인했어."]]
    before = deepcopy(trial)
    revised = deepcopy(trial)
    revised["opening"] = [[player, "어디부터 확인할까?"], [player, "처음부터 짚어 보자."]]
    revised["outro"] = [[player, "허용되지 않은 수정이야."]]

    def request(stage, attempt, prompt, schema, root, settings):
        assert attempt == 0
        data = prompt_data(prompt)
        assert data["fields"] == {"opening": [2, None]}
        assert "note" not in data
        assert schema_paths(schema) == ["opening"]
        return model_rows(revised, {"opening", "outro"})

    monkeypatch.setattr(writer, "request", request)
    result = writer.write_trial(trial, PACK, only_paths=["opening"])
    assert trial == before
    assert result == {**before, "opening": revised["opening"]}


@pytest.mark.parametrize(("selector", "changed_path"), [("opening", "opening"), ("debates[0]", "debates[0].bridge")])
def test_cli_writes_only_edited_dialogue(case_args, trial, selector, changed_path, monkeypatch, tmp_path):
    revised = deepcopy(trial)
    for path, owner, name, _ in dialogue_fields(revised):
        if path == changed_path:
            owner[name] = [[trial["player"], "여기서부터 정리하자."], [trial["player"], "순서대로 확인해 보자."]]
            break
    fields = {path: list(bounds) for path, _, _, bounds in dialogue_fields(trial)
              if path == selector or path.startswith(f"{selector}.")}

    def request(stage, attempt, prompt, schema, root, settings):
        assert attempt == 0
        assert prompt_data(prompt)["fields"] == fields
        assert schema_paths(schema) == sorted(fields)
        return model_rows(revised, fields)

    monkeypatch.setattr(writer, "settings_for", lambda _: None)
    monkeypatch.setattr(writer, "request", request)
    out = tmp_path / "rewritten.json"
    assert writer.main([*case_args, "--out", str(out), "--only-path", selector]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == revised
    assert json.loads((tmp_path / "trial.json").read_text(encoding="utf-8")) == trial


def test_dry_run_expands_prefix_and_repeated_selectors(case_args, trial, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(writer, "request", lambda *_: pytest.fail("dry-run called the model"))
    monkeypatch.setattr(writer, "settings_for", lambda *_: pytest.fail("dry-run configured a model"))
    out = tmp_path / "unused.json"
    note = "첫 줄은 차분하게.\n둘째 줄에서 논점을 한 문장으로 짚어 줘."
    assert writer.main([
        *case_args, "--out", str(out), "--dry-run", "--only-path", "debates[0]", "opening",
        "--only-path", "debates[0].bridge", "reveal", "--note", note,
    ]) == 0
    prompt, schema = capsys.readouterr().out.split("\n=== trial schema ===\n", 1)
    data = prompt_data(prompt)
    expected = {path: list(bounds) for path, _, _, bounds in dialogue_fields(trial)
                if path.startswith("debates[0].") or path in {"opening", "reveal"}}
    assert data["fields"] == expected
    assert data["note"] == note
    assert schema_paths(json.loads(schema)) == sorted(expected)
    assert not out.exists()


def test_unknown_selectors_raise_before_generation(trial, monkeypatch):
    monkeypatch.setattr(writer, "request", lambda *_: pytest.fail("unknown selection called the model"))
    with pytest.raises(ValueError) as error:
        writer.write_trial(trial, PACK, only_paths=["opening", "debates[0].links", "debates[99]"])
    message = str(error.value)
    assert "debates[0].links" in message and "debates[99]" in message and "--list-paths" in message


def test_selected_spoken_time_failures_retry_only_failed_path_with_note(trial, monkeypatch):
    player = trial["player"]
    trial["outro"] = [[player, "21:00에 돌아왔어."], [player, "기록은 그대로야."]]
    invalid = deepcopy(trial)
    invalid["opening"] = [[player, "20시 20분에 확인했어."], [player, "이어서 정리해 보자."]]
    valid = deepcopy(invalid)
    valid["opening"] = [[player, "저녁 8시 20분에 확인했어."], [player, "이어서 정리해 보자."]]
    attempts = []
    note = "확인한 시점을 먼저 짚어 줘."

    def request(stage, attempt, prompt, schema, root, settings):
        data = prompt_data(prompt)
        paths = schema_paths(schema)
        attempts.append(paths)
        assert set(data["fields"]) == set(paths)
        assert data["note"] == note
        if attempt == 0:
            return model_rows(invalid, paths)
        assert attempt == 1
        assert data["repair"]["failures"] == [
            "opening: 24시간제 시각은 입말로 써야 함 ('20시 20분에 확인했어.')",
        ]
        return model_rows(valid, paths)

    monkeypatch.setattr(writer, "request", request)
    result = writer.write_trial(trial, PACK, only_paths=["opening", "debates[0].bridge"], note=note)
    assert attempts == [["debates[0].bridge", "opening"], ["opening"]]
    assert result == valid


def test_cli_rejects_invalid_unselected_dialogue_without_writing_output(
    trial, monkeypatch, tmp_path, capsys,
):
    trial["outro"] = []
    case_path = tmp_path / "trial.json"
    out = tmp_path / "rewritten.json"
    case_path.write_text(json.dumps(trial, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(writer, "settings_for", lambda _: None)

    def request(stage, attempt, prompt, schema, root, settings):
        assert attempt == 0
        return model_rows(trial, schema_paths(schema))

    monkeypatch.setattr(writer, "request", request)
    assert writer.main([str(case_path), "--pack", str(PACK), "--out", str(out), "--only-path", "opening"]) == 1
    assert "outro: 2줄" in capsys.readouterr().err
    assert not out.exists()
    assert json.loads(case_path.read_text(encoding="utf-8")) == trial


def test_single_selected_reaction_can_restore_collective_dialogue(trial, monkeypatch):
    target = "debates[0].links[1].reactions"
    valid = deepcopy(trial)
    for link in trial["debates"][0]["links"]:
        link["reactions"] = []
    monkeypatch.setattr(writer, "request", lambda *_: model_rows(valid, {target}))
    result = writer.write_trial(trial, PACK, only_paths=[target])
    assert [link["reactions"] for link in result["debates"][0]["links"]] == [
        [], valid["debates"][0]["links"][1]["reactions"], [],
    ]


def test_no_selectors_still_writes_all_dialogue_from_logic(logic, trial, monkeypatch):
    def request(stage, attempt, prompt, schema, root, settings):
        paths = schema_paths(schema)
        assert paths == sorted(path for path, _, _, _ in dialogue_fields(logic))
        return model_rows(trial, paths)

    monkeypatch.setattr(writer, "request", request)
    assert writer.write_trial(logic, PACK) == trial
