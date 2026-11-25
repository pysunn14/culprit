import json

import pytest

from culprit.llm import ModelError, ModelResult
from culprit.compiler.skeleton import build_skeleton, load_shape


@pytest.fixture
def repair_case(case, cast, tmp_path, monkeypatch):
    from culprit.compiler import repair_lines

    shape = load_shape()
    roles = {"b0": "도입과 갈등"}
    slots = build_skeleton(case, roles, shape, cast, "진행")
    case["table"] = {"participants": dict.fromkeys(cast, "citizen")}
    case["scenes"] = [
        {"before_debate": 0, "title": "카드", "at_table": True, "reveals": [], "lines": [
            ["진행", "어서 와요."], ["탐정", "카드를 볼까요?"], ["손님", "공백은   그대로."],
            ["진행", "두 분이 확인해요."], ["탐정", "살펴볼게요."],
        ], "line_refs": [["b0"], [], [], [], []], "line_roles": ["anchor"] * 5},
    ]
    source, output, role_path = [tmp_path / name for name in ("in.json", "out.json", "roles.json")]
    raw = json.dumps(case, ensure_ascii=False, indent=1).replace("\n", "\r\n").replace(
        '"공백은   그대로."', '"\\uacf5백은   그대로."'
    ).encode()
    source.write_bytes(raw)
    role_path.write_text(json.dumps(roles), encoding="utf-8")
    monkeypatch.setattr(repair_lines, "load_voices", lambda _: {
        "host": "진행", "people": [{"short_name": name} for name in cast],
        "table_setting": {"welcome": [], "win": [], "start": []},
    })
    monkeypatch.setattr(repair_lines, "logic_problem", lambda _: None)
    monkeypatch.setenv("CULPRIT_HOME", str(tmp_path / "state"))
    args = [str(source), "--roles", str(role_path), "--out", str(output)]
    return repair_lines, case, slots, source, output, args


def response(*rows):
    return ModelResult({"replacements": [
        {"scene": scene, "line": line, "text": text} for scene, line, text in rows
    ]}, {}, 0)


def test_repair_batches_only_flagged_text_and_preserves_every_other_byte(repair_case, monkeypatch, capsys):
    module, _, _, source, output, args = repair_case
    original = source.read_bytes()
    calls = []

    def run(prompt, schema, call_dir, settings, heartbeat):
        calls.append(prompt)
        assert (settings.provider, settings.model, settings.effort) == ("openai-compat", "gpt-4.1-mini", "high")
        assert "카드를 볼까요?" in prompt
        assert "테이블 인사" in prompt and "진행자 손님 수" in prompt
        assert "anchor" in prompt and "b0" in prompt
        return response((0, 3, "다 같이 확인해요."), (0, 0, "이 카드부터 볼게요."))

    monkeypatch.setattr(module, "run_model", run)
    assert module.main(args) == 0
    assert len(calls) == 1
    expected = original.replace("어서 와요.".encode(), "이 카드부터 볼게요.".encode())
    expected = expected.replace("두 분이 확인해요.".encode(), "다 같이 확인해요.".encode())
    assert output.read_bytes() == expected
    assert source.read_bytes() == original
    assert "장면 0 줄 0" in capsys.readouterr().out


@pytest.mark.parametrize("failure", ["check", "new-check", "unflagged", "speaker", "incomplete", "provider"])
def test_repair_refuses_to_publish_invalid_batches(repair_case, monkeypatch, failure):
    module, _, _, _, output, args = repair_case
    calls = []

    def run(*args):
        calls.append(args)
        result = response((0, 0, "어서 와요." if failure == "check" else "카드를 읽어요."),
                          (0, 3, "다들 확인해요."))
        if failure == "unflagged":
            result.output["replacements"].append({"scene": 0, "line": 2, "text": "다른 줄"})
        elif failure == "speaker":
            result.output["replacements"][0]["speaker"] = "다른 화자"
        elif failure == "incomplete":
            result.output["replacements"].pop()
        elif failure == "new-check":
            result.output["replacements"][0]["text"] = "19시예요."
        elif failure == "provider":
            raise ModelError("테스트 오류")
        return result

    monkeypatch.setattr(module, "run_model", run)
    assert module.main(args) == 1
    assert len(calls) == 2
    assert not output.exists()


def test_retries_only_lines_that_still_fail(repair_case, monkeypatch):
    module, _, _, _, output, args = repair_case
    calls = []

    def run(prompt, *args):
        targets = json.loads(prompt.split("\n\n", 1)[1])["targets"]
        calls.append([(row["scene"], row["line"]) for row in targets])
        if len(calls) == 1:
            return response((0, 0, "카드를 읽어요."), (0, 3, "두 분이 확인해요."))
        return response((0, 3, "함께 확인해요."))

    monkeypatch.setattr(module, "run_model", run)
    assert module.main(args) == 0
    assert calls == [[(0, 0), (0, 3)], [(0, 3)]]
    assert output.exists()


def test_output_paths_are_create_only(repair_case, monkeypatch):
    module, _, _, source, output, args = repair_case
    original = source.read_bytes()
    output.write_bytes(b"keep")
    monkeypatch.setattr(module, "run_model", lambda *args: pytest.fail("unexpected model call"))
    assert module.main(args) == 1
    assert module.main([*args, "--out", str(source)]) == 1
    assert output.read_bytes() == b"keep"
    assert source.read_bytes() == original
