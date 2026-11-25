import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from culprit import llm
from culprit.compiler.pipeline_support import run_recorded_model


SCHEMA = {
    "type": "object",
    "properties": {"line": {"type": "string"}},
    "required": ["line"],
    "additionalProperties": False,
}
KEY = "fixture-api-value"


def response(content='{"line":"Check the ledger."}', **overrides):
    return {
        "choices": [{"message": {"content": content, **overrides}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19,
            "prompt_tokens_details": {"cached_tokens": 3},
            "completion_tokens_details": {"reasoning_tokens": 2},
        },
    }


def transport(monkeypatch, *responses):
    calls = []
    pending = iter(responses)

    class Opener:
        def open(self, request, timeout):
            calls.append((request, timeout))
            item = next(pending)
            if isinstance(item, Exception):
                raise item
            return BytesIO(json.dumps(item).encode())

    def build(*handlers):
        assert handlers[0].redirect_request(None, None, 307, None, None, None) is None
        return Opener()

    monkeypatch.setattr(llm, "build_opener", build)
    return calls


def model(**options):
    return llm.model_settings("openai-compat", None, "medium", 30, **options)


def read(call_dir, name):
    return json.loads((call_dir / name).read_text())


def test_tool_free_schema_request_endpoint_precedence_and_metadata(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.example/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "another-fixture-value")
    monkeypatch.setenv("CUSTOM_API_KEY", KEY)
    calls = transport(monkeypatch, response())
    settings = model(base_url="https://custom.example/compatible/v1/", api_key_env="CUSTOM_API_KEY")
    result = llm.run_model("Write a line.", SCHEMA, tmp_path, settings)
    request, timeout = calls[0]
    assert request.get_method() == "POST" and 0 < timeout <= 30
    assert request.full_url == "https://custom.example/compatible/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer " + KEY
    body = json.loads(request.data)
    assert body == read(tmp_path, "request_payload.json")
    assert body == {
        "model": settings.model,
        "messages": [
            {"role": "system", "content": llm.SYSTEM_PROMPT},
            {"role": "user", "content": "Write a line."},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "structured_output", "strict": True, "schema": SCHEMA},
        },
        "reasoning_effort": "medium",
    }
    assert result.output == read(tmp_path, "output.json") == {"line": "Check the ledger."}
    assert result.usage == {
        "input_tokens": 12, "output_tokens": 7, "cached_input_tokens": 3,
        "reasoning_output_tokens": 2, "total_tokens": 19,
    }
    assert read(tmp_path, "meta.json") == {
        "model": settings.model, "effort": "medium", "elapsed_s": result.elapsed_s,
        "usage": result.usage, "tools_count": 0, "provider": "openai-compat",
    }
    assert all(KEY not in path.read_text() for path in tmp_path.iterdir())
    assert KEY not in str(capsys.readouterr())


def test_default_endpoint_and_missing_key(tmp_path, monkeypatch):
    calls = transport(monkeypatch, response())
    with pytest.raises(llm.ModelError, match="API key environment variable"):
        llm.run_model("Write a line.", SCHEMA, tmp_path, model())
    assert not calls
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    llm.run_model("Write a line.", SCHEMA, tmp_path, model())
    request = calls[0][0]
    assert request.full_url == llm.DEFAULT_BASE_URL + "/chat/completions"
    assert request.get_header("Authorization") == "Bearer " + KEY


def test_custom_endpoint_effort_retry_and_anonymous_access(tmp_path, monkeypatch):
    url = "http://fixture.example/v1"
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    error = HTTPError(url, 400, "Bad Request", {}, BytesIO(b'{"error":{"param":"reasoning_effort"}}'))
    calls = transport(monkeypatch, error, response())
    run_recorded_model("Write a line.", SCHEMA, tmp_path, model(), lambda _: None)
    assert [request.full_url for request, _ in calls] == [url + "/chat/completions"] * 2
    assert all(request.get_header("Authorization") is None for request, _ in calls)
    assert json.loads(calls[0][0].data)["reasoning_effort"] == "medium"
    assert "reasoning_effort" not in json.loads(calls[1][0].data)
    assert "reasoning_effort" not in read(tmp_path, "request_payload.json")
    assert read(tmp_path, "meta.json")["effort"] is None


@pytest.mark.parametrize("message", [
    {"content": "not JSON"},
    {"content": "[]"},
    {"content": '{"line":"one","line":"two"}'},
    {"content": '{"line":NaN}'},
    {"tool_calls": [{"id": "example"}]},
    {"refusal": "refused"},
])
def test_invalid_or_tool_call_results_do_not_publish_output(tmp_path, monkeypatch, message):
    bad = response()
    bad["choices"][0]["message"] = message
    transport(monkeypatch, bad)
    with pytest.raises(llm.ModelError, match="complete structured JSON object"):
        llm.run_model("Write a line.", SCHEMA, tmp_path, model(base_url="https://example.org/v1"))
    assert not (tmp_path / "output.json").exists()


@pytest.mark.parametrize("failure", ["http", "transport", "echo", "prompt"])
def test_provider_errors_and_echoes_do_not_expose_the_api_key(tmp_path, monkeypatch, failure, capsys):
    url = "https://example.org/v1"
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    error = HTTPError(url, 401, KEY, {}, BytesIO(KEY.encode()))
    fake = {"http": error, "transport": URLError(KEY), "echo": response(json.dumps({"line": KEY})),
            "prompt": response()}
    calls = transport(monkeypatch, fake[failure])
    with pytest.raises(llm.ModelError) as raised:
        run_recorded_model(KEY if failure == "prompt" else "Write a line.", SCHEMA, tmp_path,
                           model(base_url=url), lambda _: None)
    assert KEY not in str(raised.value) and KEY not in str(capsys.readouterr())
    assert len(calls) == int(failure != "prompt")
    assert not (tmp_path / "output.json").exists()
    assert all(KEY not in file.read_text() for file in tmp_path.iterdir())
