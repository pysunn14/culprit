"""Tool-free structured model calls over HTTP or optional CLI adapters."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_HOME = Path.home() / ".local" / "state" / "culprit"
HEARTBEAT_S = 15
PROVIDERS = ("openai-compat", "claude", "codex", "siwc")
DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODELS = {"openai-compat": "gpt-4.1-mini", "claude": "claude-opus-5-5", "siwc": "gpt-6.2-sol"}
DEFAULT_EFFORT = "high"
SYSTEM_PROMPT = ("You write structured data for a mystery and trial game. Follow the user's instructions and "
                 "answer only through the structured output, matching its schema.")


class ModelError(RuntimeError):
    pass


def _home() -> Path:
    return Path(os.environ.get("CULPRIT_HOME", DEFAULT_HOME))


@dataclass(frozen=True)
class ModelSettings:
    model: str
    effort: str
    timeout_s: int
    provider: str = "openai-compat"
    home: Path = field(default_factory=_home)
    base_url: str | None = None
    api_key_env: str = "OPENAI_API_KEY"


@dataclass
class ModelResult:
    output: dict
    usage: dict  # input_tokens (cached ones included) and output_tokens
    elapsed_s: float


def model_settings(
    provider: str, model: str | None, effort: str, timeout_s: int, *,
    base_url: str | None = None, api_key_env: str = "OPENAI_API_KEY",
) -> ModelSettings:
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider}; choose one of {PROVIDERS}")
    model = model or DEFAULT_MODELS.get(provider)
    if not model:
        raise ValueError(f"name the {provider} model to write with (--model)")
    return ModelSettings(model=model, effort=effort, timeout_s=timeout_s, provider=provider,
                         base_url=base_url, api_key_env=api_key_env)


def run_model(
    prompt: str,
    schema: dict,
    call_dir: Path,
    settings: ModelSettings,
    heartbeat: Callable[[float], None] = lambda elapsed: None,
) -> ModelResult:
    """Run one structured call and keep its artifacts in ``call_dir``."""
    if settings.provider == "openai-compat":
        return _openai_compat(prompt, schema, call_dir, settings)
    work = call_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    (call_dir / "prompt.md").write_text(prompt, encoding="utf-8")
    schema_path = call_dir / "schema.json"
    schema_path.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    if settings.provider == "claude":
        return _claude(prompt, schema, call_dir, settings, heartbeat)
    if settings.provider == "siwc":
        return _siwc(prompt, schema, call_dir, settings, heartbeat)
    if settings.provider == "codex":
        return _codex(prompt, schema_path, call_dir, settings, heartbeat)
    raise ModelError("Unknown model provider")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _completion_url(settings: ModelSettings) -> str:
    base_url = settings.base_url or os.environ.get("OPENAI_BASE_URL") or DEFAULT_BASE_URL
    try:
        url = urlsplit(base_url)
        valid = url.scheme in {"http", "https"} and url.hostname and not (
            url.username is not None or url.password is not None or url.query or url.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise ModelError("OpenAI-compatible base URL must be an HTTP(S) URL without credentials, query, or fragment")
    return base_url.rstrip("/") + "/chat/completions"


def _openai_usage(value: object) -> dict:
    usage = value if isinstance(value, dict) else {}
    prompt = usage.get("prompt_tokens_details")
    completion = usage.get("completion_tokens_details")
    counts = {
        "input_tokens": usage.get("prompt_tokens"),
        "cached_input_tokens": prompt.get("cached_tokens") if isinstance(prompt, dict) else None,
        "output_tokens": usage.get("completion_tokens"),
        "reasoning_output_tokens": completion.get("reasoning_tokens") if isinstance(completion, dict) else None,
        "total_tokens": usage.get("total_tokens"),
    }
    return {name: count for name, count in counts.items() if type(count) is int and count >= 0}


def _openai_compat(prompt: str, schema: dict, call_dir: Path, settings: ModelSettings) -> ModelResult:
    url = _completion_url(settings)
    try:
        key = os.environ.get(settings.api_key_env, "").strip()
    except (ValueError, OSError):
        raise ModelError("Invalid API key environment variable") from None
    if key and (not key.isascii() or not key.isprintable() or any(char.isspace() for char in key)):
        raise ModelError("Invalid API key value")
    if not key and url == DEFAULT_BASE_URL + "/chat/completions":
        raise ModelError("Set the provider API key environment variable before calling OpenAI")

    payload = {
        "model": settings.model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "structured_output", "strict": True, "schema": schema},
        },
    }
    if settings.effort:
        payload["reasoning_effort"] = settings.effort
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    call_dir.mkdir(parents=True, exist_ok=True)
    for name in ("request_payload.json", "output.json", "meta.json"):
        (call_dir / name).unlink(missing_ok=True)

    encoded_key = json.dumps(key, ensure_ascii=False)[1:-1]

    def serialize(value):
        data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
        if key and (key in data or encoded_key in data):
            raise ModelError("OpenAI-compatible provider data contains an API key")
        return data

    opener = build_opener(_NoRedirect())
    started = time.monotonic()
    for attempt in range(2):
        body = serialize(payload)
        (call_dir / "request_payload.json").write_text(body + "\n", encoding="utf-8")
        remaining = settings.timeout_s - (time.monotonic() - started)
        if remaining <= 0:
            raise ModelError("OpenAI-compatible provider request timed out")
        try:
            request = Request(url, data=body.encode(), headers=headers, method="POST")
            with opener.open(request, timeout=remaining) as response:
                data = json.load(response)
            break
        except HTTPError as error:
            with error:
                rejected_effort = (attempt == 0 and "reasoning_effort" in payload and error.code in (400, 422)
                                   and (url != DEFAULT_BASE_URL + "/chat/completions"
                                        or b"reasoning_effort" in error.read(64 * 1024).lower()))
            if rejected_effort:
                del payload["reasoning_effort"]
                continue
            raise ModelError(f"OpenAI-compatible provider returned HTTP {error.code}") from None
        except (HTTPException, OSError, URLError, ValueError):
            raise ModelError("OpenAI-compatible provider request or response failed") from None

    elapsed = round(time.monotonic() - started, 3)
    usage = _openai_usage(data.get("usage")) if isinstance(data, dict) else {}
    meta = {"model": settings.model, "effort": payload.get("reasoning_effort"), "elapsed_s": elapsed,
            "usage": usage, "tools_count": 0, "provider": "openai-compat"}
    (call_dir / "meta.json").write_text(serialize(meta) + "\n", encoding="utf-8")
    try:
        choice = data["choices"][0]
        message = choice["message"]
        if message.get("tool_calls") or message.get("function_call") or message.get("refusal"):
            raise ValueError
        if choice.get("finish_reason") not in (None, "stop"):
            raise ValueError
        output = _parse_json_object(message["content"])
        encoded_output = serialize(output)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError):
        raise ModelError("OpenAI-compatible response did not contain a complete structured JSON object") from None

    (call_dir / "output.json").write_text(encoded_output + "\n", encoding="utf-8")
    return ModelResult(output=output, usage=usage, elapsed_s=elapsed)


def _wait(command: list[str], prompt: str, call_dir: Path, settings: ModelSettings, env: dict | None,
          stdout_name: str, heartbeat: Callable[[float], None]) -> tuple[int, float]:
    """Run the CLI on ``prompt`` in the call's work directory until it exits or times out."""
    started = time.monotonic()
    with open(call_dir / stdout_name, "wb") as out, open(call_dir / "stderr.txt", "wb") as err:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=out, stderr=err, env=env, cwd=call_dir / "work")
        assert proc.stdin is not None
        proc.stdin.write(prompt.encode("utf-8"))
        proc.stdin.close()  # an open stdin makes the CLI wait for more input forever
        last_beat = started
        while proc.poll() is None:
            time.sleep(1)
            now = time.monotonic()
            if now - started > settings.timeout_s:
                proc.kill()
                proc.wait()
                raise ModelError(f"{settings.provider} call timed out after {settings.timeout_s}s ({call_dir})")
            if now - last_beat >= HEARTBEAT_S:
                heartbeat(now - started)
                last_beat = now
    return proc.returncode, round(time.monotonic() - started, 1)


def _failure(settings: ModelSettings, code: int, call_dir: Path, detail: str = "") -> ModelError:
    tail = detail or (call_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace")[-1500:]
    return ModelError(f"{settings.provider} exited with {code} ({call_dir}):\n{tail}")


def _claude(prompt: str, schema: dict, call_dir: Path, settings: ModelSettings,
            heartbeat: Callable[[float], None]) -> ModelResult:
    claude = shutil.which("claude")
    if claude is None:
        raise ModelError("claude CLI not found on PATH")
    command = [
        claude, "-p", "--safe-mode", "--no-session-persistence", "--tools", "", "--output-format", "json",
        "--model", settings.model, "--effort", settings.effort, "--system-prompt", SYSTEM_PROMPT,
        "--json-schema", json.dumps(schema, ensure_ascii=False),
    ]
    code, elapsed = _wait(command, prompt, call_dir, settings, None, "result.json", heartbeat)
    try:
        result = json.loads((call_dir / "result.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise _failure(settings, code, call_dir) from None
    if code != 0 or result.get("is_error") or not isinstance(result.get("structured_output"), dict):
        raise _failure(settings, code, call_dir, f"{result.get('subtype')}: {str(result.get('result'))[-1500:]}")
    (call_dir / "output.json").write_text(json.dumps(result["structured_output"], ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    usage = result.get("usage") or {}
    read = sum(usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return ModelResult(output=result["structured_output"],
                       usage={"input_tokens": read, "output_tokens": usage.get("output_tokens", 0),
                              "cost_usd": result.get("total_cost_usd", 0)},
                       elapsed_s=elapsed)


def _codex(prompt: str, schema_path: Path, call_dir: Path, settings: ModelSettings,
           heartbeat: Callable[[float], None]) -> ModelResult:
    codex = shutil.which("codex")
    if codex is None:
        raise ModelError("codex CLI not found on PATH")
    if not (settings.home / "codex-home" / "auth.json").is_file():
        raise ModelError(f"no login in {settings.home / 'codex-home'}; run: "
                         f"HOME={settings.home / 'home'} CODEX_HOME={settings.home / 'codex-home'} codex login --device-auth")
    output_path = call_dir / "output.json"
    output_path.unlink(missing_ok=True)
    env = {**os.environ, "HOME": str(settings.home / "home"), "CODEX_HOME": str(settings.home / "codex-home")}
    command = [
        codex, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-C", str(call_dir / "work"),
        "--ignore-user-config", "--ignore-rules", "--disable", "shell_tool", "--disable", "plugins",
        "--disable", "multi_agent", "--disable", "multi_agent_v2", "--disable", "sleep_tool",
        "-c", 'web_search="disabled"', "-c", 'approval_policy="never"',
        "-m", settings.model, "-c", f'model_reasoning_effort={json.dumps(settings.effort)}',
        "--output-schema", str(schema_path), "-o", str(output_path), "--json", "-",
    ]
    code, elapsed = _wait(command, prompt, call_dir, settings, env, "events.jsonl", heartbeat)
    if code != 0 or not output_path.is_file():
        raise _failure(settings, code, call_dir)
    try:
        output = json.loads(output_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ModelError(f"codex output is not JSON ({output_path}): {exc}") from exc
    return ModelResult(output=output, usage=_codex_usage(call_dir / "events.jsonl"), elapsed_s=elapsed)


def _codex_usage(events_path: Path) -> dict:
    usage: dict = {}
    for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and isinstance(event.get("usage"), dict):
            usage = event["usage"]
    return usage


def _with_siwc_token[T](home: Path, call: Callable[[str], T]) -> T:
    """Run with a current bearer token and retry once if the server rejects it."""
    from . import siwc

    token = siwc.ensure_access_token(home)
    try:
        return call(token)
    except siwc.SIWCError as error:
        if error.status != 401:
            raise
    token = siwc.ensure_access_token(home, force_refresh=True, rejected_access_token=token)
    return call(token)


def _parse_json_object(text: str) -> dict:
    def unique_keys(pairs):
        values = dict(pairs)
        if len(pairs) != len(values):
            raise ValueError("duplicate JSON property")
        return values

    def reject_constant(_):
        raise ValueError("non-JSON numeric constant")

    output = json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject_constant)
    if not isinstance(output, dict):
        raise ValueError("the JSON root must be an object")
    return output


def _siwc(prompt: str, schema: dict, call_dir: Path, settings: ModelSettings,
          heartbeat: Callable[[float], None]) -> ModelResult:
    from . import siwc

    request_path = call_dir / "request_payload.json"
    events_path = call_dir / "events.jsonl"
    output_path = call_dir / "output.json"
    meta_path = call_dir / "meta.json"
    for path in (request_path, events_path, output_path, meta_path):
        path.unlink(missing_ok=True)
    started = time.monotonic()
    try:
        payload = siwc.responses_payload(model=settings.model, instructions=SYSTEM_PROMPT, prompt=prompt,
                                         schema=schema, effort=settings.effort)
        request_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        result = _with_siwc_token(settings.home, lambda token: siwc.stream_response(
            token, payload, timeout_s=settings.timeout_s, heartbeat=heartbeat, events_path=events_path,
        ))
    except siwc.SIWCError as error:
        code = f" [{error.code}]" if error.code else ""
        raise ModelError(f"siwc{code} ({call_dir}): {error}") from None
    elapsed = round(time.monotonic() - started, 1)
    meta = {"model": settings.model, "effort": settings.effort, "elapsed_s": elapsed, "usage": result.usage,
            "tools_count": 0, "tool_choice": "none"}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        output = _parse_json_object(result.text)
        serialized = json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False)
    except (ValueError, RecursionError):
        raise ModelError(f"siwc output is not a valid JSON object ({call_dir})") from None
    output_path.write_text(serialized, encoding="utf-8")
    return ModelResult(output=output, usage=result.usage, elapsed_s=elapsed)
