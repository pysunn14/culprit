import json
import os
import stat

import pytest

from culprit.llm import ModelError, model_settings, run_model


def _fake(tmp_path, monkeypatch, name, body):
    """A stand-in for a model CLI on PATH: it records its arguments and stdin, then runs ``body``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / name
    script.write_text("#!/bin/sh\n"
                      f'printf "%s\\n" "$@" > "{tmp_path}/args.txt"\n'
                      f'cat > "{tmp_path}/stdin.txt"\n'
                      f"{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


SCHEMA = {"type": "object", "properties": {"line": {"type": "string"}}, "required": ["line"]}


def test_the_claude_cli_runs_clean_and_hands_back_its_structured_output(tmp_path, monkeypatch):
    result = {"type": "result", "subtype": "success", "is_error": False, "structured_output": {"line": "기록을 확인했어."},
              "usage": {"input_tokens": 2, "cache_creation_input_tokens": 1500, "cache_read_input_tokens": 500,
                        "output_tokens": 40}, "total_cost_usd": 0.02}
    _fake(tmp_path, monkeypatch, "claude", f"echo '{json.dumps(result, ensure_ascii=False)}'")
    call_dir = tmp_path / "call"
    out = run_model("대사를 써.", SCHEMA, call_dir, model_settings("claude", None, "high", 60))
    assert out.output == {"line": "기록을 확인했어."}
    assert out.usage["input_tokens"] == 2002 and out.usage["output_tokens"] == 40
    args = (tmp_path / "args.txt").read_text(encoding="utf-8").splitlines()
    # No personal CLAUDE.md, memory, hooks or skills, no tools but the structured output, no saved session.
    assert {"-p", "--safe-mode", "--no-session-persistence"} <= set(args)
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--model") + 1] == "claude-opus-5-5" and args[args.index("--effort") + 1] == "high"
    assert json.loads(args[args.index("--json-schema") + 1]) == SCHEMA
    assert (tmp_path / "stdin.txt").read_text(encoding="utf-8") == "대사를 써."
    assert json.loads((call_dir / "output.json").read_text(encoding="utf-8")) == {"line": "기록을 확인했어."}


def test_a_claude_call_that_fails_says_why(tmp_path, monkeypatch):
    result = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "usage limit reached"}
    _fake(tmp_path, monkeypatch, "claude", f"echo '{json.dumps(result)}'; exit 1")
    with pytest.raises(ModelError, match="usage limit reached"):
        run_model("x", SCHEMA, tmp_path / "call", model_settings("claude", None, "high", 60))


def test_a_codex_run_names_its_model():
    with pytest.raises(ValueError, match="--model"):
        model_settings("codex", None, "high", 60)
    assert model_settings("codex", "gpt-6-luna", "high", 60).model == "gpt-6-luna"
