import base64
import hashlib
import io
import json
import stat
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from culprit import llm, siwc
from culprit.cli import main


ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN_ENDPOINT = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
MODELS = RESOURCE + "/models"
RESPONSES = RESOURCE + "/responses"
CALLBACK = "http://127.0.0.1:1455/auth/callback"
CLIENT_ID = "oaiapp" + "_test_registration"
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
DIRECT_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {DIRECT_SCOPE}"
EMAIL = "writer@example.invalid"
SUBJECT = "test-account"
MODEL = "gpt-6.2-sol"
SCHEMA = {
    "type": "object",
    "properties": {"line": {"type": "string"}},
    "required": ["line"],
    "additionalProperties": False,
}

# A fixed test-only RSA key. Signing uses Python's integer arithmetic so these
# fixtures need neither a crypto package nor an openssl executable at runtime.
RSA_N = int(
    "d328c3a97ca7791341ac90d8ce222b632fdcae6c4093f067d7faeaf5a2afc4c026"
    "00bb9909ad8d5a9e387d65bc705ddc5a69f7b1b09ecca908d3857673bdba8b046"
    "cecfc961d33be7ea95ba18be59fe05fead10bce3ed143d82238cec97c56addefb0"
    "d6b248f0f2d5bbaa9135e9209cee1bc34bdffab048f03643d7364dc3d359d3fd50"
    "06e6f4c9758e53d084f58b8704469b2218bc98f6db7199b811e85085a1b44c638"
    "1c531da615503978790b05e8fee07abc37099973f60c8cbe75334c3f7c0f8b716"
    "c57d61dfd0d9e784b850d3f404a924cfa77bcd57f24c5d3cdddf2a0ba7fe424"
    "c1e1e1a1b264688d62b7ffd4e516272d010d244a73a6edf3d12c74bf",
    16,
)
RSA_D = int(
    "79a8afeab3be4ddcd166da617f8a6253185d5e455283a9ec3a9cffc89c7e06aee"
    "a765b9f95dadf694965a4a1fc0b059912a2a12a486785e51207c48a75aee78e76"
    "f3472b5455e8dd255ef0434835f9822de13da63ea324b0a1133e85adc2acb22a999"
    "ca6917eb730dbfbd4b42b359adf0e62004543cbc5a99c3ba1c81d616305b793706"
    "7c49c57ad1a79ea3e5c11aa93934da073c40689a41172a20085953b96fce03f99"
    "6ea8dea050928761f6590b781bb99c249f8b2e4252dd4097112da035fc5fe74963"
    "a24deb1aa97f5ea167ae5fce30d138973f841623aa90d8028e343ba768fbfb1945"
    "980396b73a494c43587adf16352627fab153b7b769a5753eec81",
    16,
)
RSA_E = 65537
RSA_BYTES = (RSA_N.bit_length() + 7) // 8


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


JWKS = {
    "keys": [{
        "kty": "RSA",
        "kid": "culprit-test",
        "use": "sig",
        "alg": "RS256",
        "n": _b64(RSA_N.to_bytes(RSA_BYTES)),
        "e": _b64(RSA_E.to_bytes(3)),
    }],
}


def _claims(now, nonce):
    return {
        "iss": ISSUER, "sub": SUBJECT, "aud": CLIENT_ID, "email": EMAIL,
        "iat": now - 10, "exp": now + 3600, "nonce": nonce,
    }


def _signed_id_token(claims):
    header = {"alg": "RS256", "kid": "culprit-test", "typ": "JWT"}
    signing_input = ".".join(_b64(json.dumps(part).encode()) for part in (header, claims))
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420")
    digest_info += hashlib.sha256(signing_input.encode("ascii")).digest()
    encoded = b"\x00\x01" + b"\xff" * (RSA_BYTES - len(digest_info) - 3) + b"\x00" + digest_info
    signature = pow(int.from_bytes(encoded), RSA_D, RSA_N).to_bytes(RSA_BYTES)
    return f"{signing_input}.{_b64(signature)}"


def _json_response(body):
    return io.BytesIO(json.dumps(body).encode("utf-8"))


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _request_form(request):
    assert request.full_url == TOKEN_ENDPOINT
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/x-www-form-urlencoded"
    return _query(request.data.decode("ascii"))


def _query(query):
    return {key: values[0] for key, values in parse_qs(query).items()}


class LoginFlow:
    def __init__(self, home, monkeypatch):
        self.home = home
        self.directory = home / "siwc"
        self.authorizations = []
        self.exchanges = []
        self.callback_fields = None
        self.token_overrides = {}
        self.exchange_error = None
        self.check_pending = False
        self.last_tokens = None
        monkeypatch.setattr(siwc, "_open_browser", self.open_browser)
        monkeypatch.setattr(siwc, "_read_manual_callback", self.callback)
        monkeypatch.setattr(siwc, "urlopen", self.exchange)

    def open_browser(self, url):
        parsed = urlsplit(url)
        assert parsed._replace(query="").geturl() == AUTHORIZE
        self.authorizations.append(_query(parsed.query))
        return True

    def callback(self):
        authorize = self.authorizations[-1]
        fields = {"state": authorize["state"], "code": "one-time-code"}
        if authorize["client_id"] == DYNAMIC_CLIENT_ID:
            fields["client_id"] = CLIENT_ID
        if self.callback_fields is not None:
            fields = self.callback_fields(fields)
        return authorize["redirect_uri"] + "?" + urlencode(fields)

    def exchange(self, request, *, timeout):
        form = _request_form(request)
        self.exchanges.append(form)
        if self.check_pending:
            pending = self.directory / "registration.json"
            assert _read_json(pending)["client_id"] == CLIENT_ID
            assert stat.S_IMODE(pending.stat().st_mode) == 0o600
        if self.exchange_error:
            raise HTTPError(request.full_url, 400, "Bad Request", {},
                            _json_response({"error": self.exchange_error}))
        authorize = self.authorizations[-1]
        token = _signed_id_token(_claims(int(time.time()), authorize["nonce"]))
        self.last_tokens = {
            "access_token": "fixture-access-token",
            "refresh_token": "fixture-refresh-token",
            "id_token": token,
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": SCOPES,
            **self.token_overrides,
        }
        return _json_response(self.last_tokens)

    def login(self, **options):
        return siwc.login(self.home, manual_callback=True, jwks=JWKS, **options)


@pytest.fixture
def login_flow(tmp_path, monkeypatch):
    return LoginFlow(tmp_path / "state", monkeypatch)


def test_first_registration_and_returning_authorization(login_flow):
    first_credentials = login_flow.login()
    first_authorize = login_flow.authorizations[0]
    first_exchange = login_flow.exchanges[0]
    assert first_authorize == {
        "client_id": DYNAMIC_CLIENT_ID,
        "agent_name_hint": "culprit",
        "ext_agent_host_id": first_credentials.ext_agent_host_id,
        "response_type": "code",
        "redirect_uri": CALLBACK,
        "scope": first_authorize["scope"],
        "resource": RESOURCE,
        "state": first_authorize["state"],
        "nonce": first_authorize["nonce"],
        "code_challenge_method": "S256",
        "code_challenge": _b64(hashlib.sha256(first_exchange["code_verifier"].encode("ascii")).digest()),
    }
    assert set(first_authorize["scope"].split()) == set(SCOPES.split())
    assert 43 <= len(first_exchange["code_verifier"]) <= 128
    assert first_exchange == {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": "one-time-code",
        "code_verifier": first_exchange["code_verifier"],
        "redirect_uri": CALLBACK,
        "resource": RESOURCE,
    }
    first_id_token = login_flow.last_tokens["id_token"]

    returned = login_flow.login(port=1456)
    second_authorize = login_flow.authorizations[1]
    second_exchange = login_flow.exchanges[1]
    assert second_authorize["client_id"] == CLIENT_ID
    assert second_authorize["id_token_hint"] == first_id_token
    assert "agent_name_hint" not in second_authorize
    assert second_authorize["ext_agent_host_id"] == first_authorize["ext_agent_host_id"]
    assert second_authorize["redirect_uri"] == "http://127.0.0.1:1456/auth/callback"
    assert second_exchange["redirect_uri"] == second_authorize["redirect_uri"]
    assert second_exchange["client_id"] == CLIENT_ID
    for field in ("state", "nonce", "code_challenge"):
        assert second_authorize[field] != first_authorize[field]
    assert second_exchange["code_verifier"] != first_exchange["code_verifier"]
    assert returned.email == EMAIL
    assert returned.subject == SUBJECT


def test_browser_launcher_passes_the_hint_by_stdin_and_discards_child_output(monkeypatch):
    hint = "fixture-id-token"
    url = f"{AUTHORIZE}?id_token_hint={hint}"
    monkeypatch.setenv("BROWSER", "fixture-browser")

    def launch(command, **options):
        assert all(hint not in arg for arg in command)
        assert options["input"] == url
        assert options["text"] is True
        assert options["stdout"] == options["stderr"] == siwc.subprocess.DEVNULL
        assert "BROWSER" not in options["env"]
        return siwc.subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(siwc.subprocess, "run", launch)
    assert siwc._open_browser(url) is True


def test_manual_reauthorization_does_not_print_the_previous_id_token(login_flow, monkeypatch, capsys):
    existing = login_flow.login()
    capsys.readouterr()
    printed = []

    def manual_callback():
        message = capsys.readouterr().err
        printed.append(message)
        url = next(line for line in message.splitlines() if line.startswith(AUTHORIZE))
        login_flow.open_browser(url)
        return login_flow.callback()

    def unexpected_browser(url):
        pytest.fail("no-browser login opened a browser")

    monkeypatch.setattr(siwc, "_read_manual_callback", manual_callback)
    monkeypatch.setattr(siwc, "_open_browser", unexpected_browser)
    assert login_flow.login(no_browser=True).client_id == existing.client_id
    assert existing.id_token not in printed[0]
    assert "id_token_hint" not in login_flow.authorizations[-1]
    assert login_flow.authorizations[-1]["client_id"] == CLIENT_ID


@pytest.mark.parametrize(
    ("callback_changes", "error_code"),
    [
        ({"state": "wrong-state"}, "state_mismatch"),
        ({"error": "access_denied"}, "access_denied"),
        ({"state": "wrong-state", "error": "access_denied"}, "state_mismatch"),
    ],
)
def test_invalid_callback_is_rejected_before_exchange(login_flow, callback_changes, error_code):
    login_flow.callback_fields = lambda fields: fields | callback_changes
    with pytest.raises(siwc.SIWCError) as raised:
        login_flow.login()
    assert raised.value.code == error_code
    assert login_flow.exchanges == []
    assert not (login_flow.directory / "credentials.json").exists()


def test_issued_client_is_persisted_before_exchange_and_reused_after_invalid_grant(login_flow):
    login_flow.check_pending = True
    login_flow.exchange_error = "invalid_grant"
    with pytest.raises(siwc.SIWCError) as raised:
        login_flow.login()
    assert raised.value.status == 400
    assert raised.value.code == "invalid_grant"
    assert not (login_flow.directory / "credentials.json").exists()

    login_flow.exchange_error = None
    assert login_flow.login().client_id == CLIENT_ID
    retry = login_flow.authorizations[-1]
    assert retry["client_id"] == CLIENT_ID
    assert retry["state"] != login_flow.authorizations[0]["state"]
    assert "agent_name_hint" not in retry


def test_returning_callback_cannot_replace_the_registered_client(login_flow):
    login_flow.login()
    credentials_path = login_flow.directory / "credentials.json"
    before = credentials_path.read_bytes()
    login_flow.callback_fields = lambda fields: fields | {"client_id": "oaiapp" + "_other_registration"}
    with pytest.raises(siwc.SIWCError):
        login_flow.login()
    assert len(login_flow.exchanges) == 1
    assert credentials_path.read_bytes() == before


@pytest.mark.parametrize("audience", [CLIENT_ID, [CLIENT_ID, "test-other-audience"]])
def test_verify_id_token_accepts_the_signed_claims(audience):
    now = 1_790_000_000
    claims = _claims(now, "nonce-for-this-attempt") | {"aud": audience}
    result = siwc.verify_id_token(_signed_id_token(claims), client_id=CLIENT_ID,
                                  nonce=claims["nonce"], jwks=JWKS, now=now)
    assert result == claims


@pytest.mark.parametrize(
    "claims_changes",
    [
        {"aud": "oaiapp" + "_other_registration"},
        {"aud": [CLIENT_ID, "test-other-audience"], "azp": "test-other-audience"},
        {"nonce": "nonce-from-another-attempt"},
        {"exp": 1_789_996_400},
        {"iss": "https://auth.example.invalid"},
    ],
    ids=["audience", "authorized-party", "nonce", "expiry", "issuer"],
)
def test_verify_id_token_rejects_incorrect_signed_claims(claims_changes):
    now = 1_790_000_000
    nonce = "nonce-for-this-attempt"
    token = _signed_id_token(_claims(now, nonce) | claims_changes)
    with pytest.raises(siwc.SIWCError):
        siwc.verify_id_token(token, client_id=CLIENT_ID, nonce=nonce, jwks=JWKS, now=now)


def test_verify_id_token_rejects_invalid_signature():
    now = 1_790_000_000
    nonce = "nonce-for-this-attempt"
    signed, signature = _signed_id_token(_claims(now, nonce)).rsplit(".", 1)
    altered = ("B" if signature[0] == "A" else "A") + signature[1:]
    with pytest.raises(siwc.SIWCError):
        siwc.verify_id_token(f"{signed}.{altered}", client_id=CLIENT_ID, nonce=nonce, jwks=JWKS, now=now)


def test_callback_scope_does_not_override_token_response_scope(login_flow):
    login_flow.callback_fields = lambda fields: fields | {"scope": SCOPES}
    login_flow.token_overrides = {"scope": SCOPES.replace(DIRECT_SCOPE, "")}
    with pytest.raises(siwc.SIWCError) as raised:
        login_flow.login()
    assert raised.value.code == "missing_direct_scope"
    assert len(login_flow.exchanges) == 1
    assert not (login_flow.directory / "credentials.json").exists()


def test_private_credentials_rotate_in_one_atomic_replacement(login_flow, monkeypatch):
    original = login_flow.login()
    host_path = login_flow.directory / "host.json"
    credentials_path = login_flow.directory / "credentials.json"
    assert stat.S_IMODE(host_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(credentials_path.stat().st_mode) == 0o600
    host_bytes = host_path.read_bytes()
    old_bytes = credentials_path.read_bytes()
    rotated = {
        "access_token": "rotated-access-token",
        "refresh_token": "rotated-refresh-token",
        "token_type": "Bearer",
        "expires_in": 7200,
        "scope": f"offline_access resource.invoke {DIRECT_SCOPE}",
    }

    def exchange_refresh(request, *, timeout):
        assert _request_form(request) == {
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "refresh_token": "fixture-refresh-token",
            "resource": RESOURCE,
        }
        return _json_response(rotated)

    monkeypatch.setattr(siwc, "urlopen", exchange_refresh)
    replace = siwc.os.replace
    replacements = []

    def check_replace(source, target):
        source, target = Path(source), Path(target)
        if target == credentials_path:
            assert source.parent == target.parent
            assert stat.S_IMODE(source.stat().st_mode) == 0o600
            assert target.read_bytes() == old_bytes
            replacements.append(target)
        replace(source, target)

    monkeypatch.setattr(siwc.os, "replace", check_replace)
    refreshed = siwc.refresh_credentials(login_flow.home)
    assert replacements == [credentials_path]
    assert stat.S_IMODE(credentials_path.stat().st_mode) == 0o600
    assert host_path.read_bytes() == host_bytes
    assert refreshed.expires_at > original.expires_at
    assert refreshed.ext_agent_host_id == original.ext_agent_host_id
    assert set(refreshed.scopes) == set(rotated["scope"].split())
    assert refreshed.access_token == rotated["access_token"]
    assert refreshed.refresh_token == rotated["refresh_token"]
    assert refreshed.id_token == original.id_token
    assert siwc.load_credentials(login_flow.home) == refreshed


def test_refresh_without_replacement_token_retains_previous_refresh_token(login_flow, monkeypatch):
    original = login_flow.login()

    def exchange_refresh(request, *, timeout):
        assert _request_form(request)["refresh_token"] == original.refresh_token
        return _json_response({
            "access_token": "renewed-access-token",
            "token_type": "Bearer",
            "expires_in": 3600,
        })

    monkeypatch.setattr(siwc, "urlopen", exchange_refresh)
    assert siwc.refresh_credentials(login_flow.home).access_token == "renewed-access-token"
    refreshed = siwc.load_credentials(login_flow.home)
    assert refreshed.refresh_token == original.refresh_token
    assert refreshed.scopes == original.scopes


def _payload(**options):
    return siwc.responses_payload(model=MODEL, instructions=llm.SYSTEM_PROMPT, prompt="Write a line.",
                                  **options)


def test_responses_payload_has_only_supported_fields_and_user_input():
    plain = {
        "model": MODEL,
        "instructions": llm.SYSTEM_PROMPT,
        "input": [{"role": "user", "content": "Write a line."}],
        "tools": [],
        "tool_choice": "none",
        "store": False,
        "stream": True,
    }
    assert _payload() == plain
    assert _payload(effort="high", schema=SCHEMA) == plain | {
        "reasoning": {"effort": "high"},
        "text": {
            "format": {
                "type": "json_schema",
                "name": "structured_output",
                "strict": True,
                "schema": SCHEMA,
            },
        },
    }


def test_models_request_uses_bearer_and_the_public_catalog(monkeypatch):
    catalog = {"models": [{"slug": MODEL, "display_name": "Sol", "visibility": "list"}]}

    def open_catalog(request, *, timeout):
        assert request.full_url == MODELS
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == "Bearer " + "fixture-access-token"
        assert request.data is None
        return _json_response(catalog)

    monkeypatch.setattr(siwc, "urlopen", open_catalog)
    assert siwc.list_models("fixture-access-token") == catalog


def _sse(*events):
    rows = [f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events]
    return io.BytesIO("".join(rows).encode("utf-8"))


def _delta(text):
    return {"type": "response.output_text.delta", "delta": text}


API_USAGE = {
    "input_tokens": 7, "input_tokens_details": {"cached_tokens": 2},
    "output_tokens": 3, "output_tokens_details": {"reasoning_tokens": 1},
}
USAGE = {"input_tokens": 7, "cached_input_tokens": 2, "output_tokens": 3, "reasoning_output_tokens": 1}


def _completed(**extra):
    return {"type": "response.completed", "response": {"status": "completed", "usage": API_USAGE, **extra}}


def _assert_events_log(events_path, *types):
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    assert [event["type"] for event in events] == list(types)
    assert events[-1]["usage"] == USAGE


def _assert_responses_request(request, bearer):
    assert request.full_url == RESPONSES
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == f"Bearer {bearer}"
    assert request.get_header("Accept") == "text/event-stream"
    assert request.get_header("Content-type") == "application/json"
    return json.loads(request.data)


def test_stream_reads_multiline_sse_utf8_deltas_and_completed_usage(tmp_path, monkeypatch):
    multiline = (
        ": keep-alive\r\n\r\n"
        "event: response.output_text.delta\r\n"
        'data: {"type":"response.output_text.delta",\r\n'
        'data: "delta":"첫 문장"}\r\n\r\n'
    ).encode("utf-8")
    events = [_delta("첫 문장"), _delta("입니다."), _completed()]
    payload = _payload()

    def open_stream(request, *, timeout):
        assert _assert_responses_request(request, "fixture-access-token") == payload
        return io.BytesIO(multiline + _sse(*events[1:]).getvalue())

    monkeypatch.setattr(siwc, "urlopen", open_stream)
    events_path = tmp_path / "events.jsonl"
    result = siwc.stream_response("fixture-access-token", payload, events_path=events_path)
    assert result.text == "첫 문장입니다."
    assert result.usage == USAGE
    _assert_events_log(events_path, "response.output_text.delta", "response.output_text.delta", "response.completed")


def test_stream_uses_completed_output_after_ignoring_done_marker(monkeypatch):
    final_output = [{"type": "message", "content": [{"type": "output_text", "text": "Final answer."}]}]
    stream = b"data: [DONE]\n\n" + _sse(_completed(output=final_output)).getvalue()
    monkeypatch.setattr(siwc, "urlopen", lambda request, timeout: io.BytesIO(stream))
    result = siwc.stream_response("fixture-access-token", _payload())
    assert result.text == "Final answer."
    assert result.usage == USAGE


@pytest.mark.parametrize(
    ("terminal", "expected_code"),
    [
        ({"type": "response.failed", "response": {
            "error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "Limit reached"}
        }}, "subscription_sharing_usage_limit_exceeded"),
        ({"type": "response.incomplete", "response": {
            "incomplete_details": {"reason": "max_output_tokens"}
        }}, "max_output_tokens"),
        ({"type": "error", "code": "test_stream_error", "message": "Request failed"}, "test_stream_error"),
        (None, "stream_interrupted"),
    ],
    ids=["usage-limit", "incomplete", "explicit-error", "unexpected-eof"],
)
def test_stream_rejects_incomplete_output(monkeypatch, terminal, expected_code):
    events = [_delta("partial answer")]
    if terminal:
        events.append(terminal)
    monkeypatch.setattr(siwc, "urlopen", lambda request, timeout: _sse(*events))
    with pytest.raises(siwc.SIWCError) as raised:
        siwc.stream_response("fixture-access-token", _payload())
    assert raised.value.code == expected_code


@pytest.mark.parametrize(
    "events",
    [
        [{"type": "response.output_item.added", "item": {"type": "function_call"}}, _completed()],
        [{"type": "response.function_call_arguments.delta", "delta": "{}"}, _completed()],
        [_completed(output=[{"type": "web_search_call"}])],
    ],
    ids=["tool-item", "tool-arguments", "tool-in-completed-response"],
)
def test_stream_rejects_unexpected_tool_output(monkeypatch, events):
    monkeypatch.setattr(siwc, "urlopen", lambda request, timeout: _sse(*events))
    with pytest.raises(siwc.SIWCError) as raised:
        siwc.stream_response("fixture-access-token", _payload())
    assert raised.value.code == "unexpected_tool"


def _model_settings(home, monkeypatch):
    monkeypatch.setenv("CULPRIT_HOME", str(home))
    settings = llm.model_settings("siwc", None, "high", 60)
    assert settings.model == MODEL
    return settings


def test_llm_siwc_writes_structured_result_and_safe_call_artifacts(login_flow, tmp_path, monkeypatch):
    login_flow.login()
    tokens = login_flow.last_tokens
    settings = _model_settings(login_flow.home, monkeypatch)
    call_dir = tmp_path / "call"
    output = {"line": "수사를 시작하자."}
    events = [_delta(json.dumps(output, ensure_ascii=False)), _completed()]
    requests = []

    def open_stream(request, *, timeout):
        requests.append(_assert_responses_request(request, tokens["access_token"]))
        return _sse(*events)

    monkeypatch.setattr(siwc, "urlopen", open_stream)
    result = llm.run_model("Write a line.", SCHEMA, call_dir, settings)
    assert result.output == output
    assert result.usage == USAGE
    assert result.elapsed_s >= 0
    assert requests == [_payload(effort="high", schema=SCHEMA)]
    assert _read_json(call_dir / "request_payload.json") == requests[0]
    assert _read_json(call_dir / "output.json") == output
    _assert_events_log(call_dir / "events.jsonl", "response.output_text.delta", "response.completed")
    meta = _read_json(call_dir / "meta.json")
    assert meta == {
        "model": MODEL,
        "effort": "high",
        "elapsed_s": result.elapsed_s,
        "usage": USAGE,
        "tools_count": 0,
        "tool_choice": "none",
    }
    artifacts = "\n".join(path.read_text(encoding="utf-8") for path in call_dir.rglob("*") if path.is_file())
    for field in ("access_token", "refresh_token", "id_token"):
        assert tokens[field] not in artifacts
    assert "Authorization" not in artifacts


@pytest.mark.parametrize("retry_ok", [True, False], ids=["retry-succeeds", "retry-unauthorized"])
def test_llm_siwc_recovers_from_unauthorized_with_at_most_one_refresh(
    login_flow, tmp_path, monkeypatch, retry_ok
):
    login_flow.login()
    settings = _model_settings(login_flow.home, monkeypatch)
    old_access = login_flow.last_tokens["access_token"]
    new_access = "rotated-access-token"
    new_refresh = "rotated-refresh-token"
    operations = []
    output = {"line": "Continue."}

    def request_inference_or_refresh(request, *, timeout):
        if request.full_url == TOKEN_ENDPOINT:
            previous = _request_form(request)["refresh_token"]
            operations.append(("refresh", previous))
            return _json_response({
                "access_token": new_access,
                "refresh_token": new_refresh,
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": SCOPES,
            })
        access = old_access if not operations else new_access
        _assert_responses_request(request, access)
        operations.append(("infer", access))
        if access == old_access or not retry_ok:
            raise HTTPError(request.full_url, 401, "Unauthorized", {},
                            _json_response({"error": {"code": "invalid_token", "message": "Rejected"}}))
        return _sse(_delta(json.dumps(output)), _completed())

    monkeypatch.setattr(siwc, "urlopen", request_inference_or_refresh)
    call = tmp_path / "call"
    if retry_ok:
        assert llm.run_model("Write a line.", SCHEMA, call, settings).output == output
    else:
        with pytest.raises(llm.ModelError):
            llm.run_model("Write a line.", SCHEMA, call, settings)
        assert not (call / "output.json").exists()
    assert operations == [("infer", old_access), ("refresh", "fixture-refresh-token"), ("infer", new_access)]
    assert siwc.load_credentials(login_flow.home).refresh_token == new_refresh


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_existing_model_providers_still_dispatch_to_their_cli(tmp_path, monkeypatch, provider):
    home = tmp_path / "state"
    monkeypatch.setenv("CULPRIT_HOME", str(home))
    codex_home = home / "codex-home"
    codex_home.mkdir(parents=True)
    (codex_home / "auth.json").write_text("{}", encoding="utf-8")
    settings = llm.model_settings(provider, MODEL if provider == "codex" else None, "high", 60)
    output = {"line": "Still works."}
    monkeypatch.setattr(llm.shutil, "which", lambda name: f"/fixture/bin/{name}")
    calls = []

    def fake_cli(command, prompt, call_dir, settings, env, stdout_name, heartbeat):
        assert command[0] == f"/fixture/bin/{provider}"
        assert prompt == "Write a line."
        calls.append(command)
        if provider == "claude":
            assert stdout_name == "result.json"
            assert {"-p", "--safe-mode", "--no-session-persistence"} <= set(command)
            assert env is None
            (call_dir / stdout_name).write_text(json.dumps({"structured_output": output}), encoding="utf-8")
        else:
            assert stdout_name == "events.jsonl"
            assert {"exec", "--ephemeral", "--output-schema", "--json"} <= set(command)
            assert env["CODEX_HOME"] == str(codex_home)
            assert env["HOME"] == str(home / "home")
            (call_dir / stdout_name).write_text(json.dumps({"usage": USAGE}) + "\n", encoding="utf-8")
            (call_dir / "output.json").write_text(json.dumps(output), encoding="utf-8")
        return 0, 0.1

    monkeypatch.setattr(llm, "_wait", fake_cli)
    result = llm.run_model("Write a line.", SCHEMA, tmp_path / "call", settings)
    assert result.output == output
    assert len(calls) == 1


def test_siwc_status_reads_public_registration_fields_only(login_flow, capsys, monkeypatch):
    monkeypatch.setenv("CULPRIT_HOME", str(login_flow.home))
    assert main(["siwc", "status"]) == 0
    before = json.loads(capsys.readouterr().out)
    assert before["registered"] is False
    assert before["client_id"] is None and before["subject"] is None

    credentials = login_flow.login()
    capsys.readouterr()
    assert main(["siwc", "status"]) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed) == {
        "registered": True,
        "email": EMAIL,
        "subject": SUBJECT,
        "client_id": CLIENT_ID,
        "ext_agent_host_id": credentials.ext_agent_host_id,
        "scopes": list(credentials.scopes),
        "expires_at": credentials.expires_at,
    }
    assert all(login_flow.last_tokens[key] not in printed
               for key in ("access_token", "refresh_token", "id_token"))


def test_siwc_login_cli_forwards_options(login_flow, capsys, monkeypatch):
    credentials = login_flow.login()
    capsys.readouterr()
    monkeypatch.setenv("CULPRIT_HOME", str(login_flow.home))
    calls = []

    def capture_login(home, **options):
        calls.append((home, options))
        return credentials

    monkeypatch.setattr(siwc, "login", capture_login)
    assert main(["siwc", "login", "--no-browser", "--manual", "--port", "1456",
                 "--agent-name", "culprit", "--new-registration"]) == 0
    assert calls == [(login_flow.home, {
        "no_browser": True,
        "manual_callback": True,
        "port": 1456,
        "agent_name": "culprit",
        "new_registration": True,
    })]
    assert json.loads(capsys.readouterr().out)["client_id"] == CLIENT_ID


@pytest.mark.parametrize("successful", [True, False], ids=["all-checks-pass", "independent-check-failures"])
def test_siwc_smoke_exercises_four_independent_checks(login_flow, capsys, monkeypatch, successful):
    login_flow.login()
    capsys.readouterr()
    monkeypatch.setenv("CULPRIT_HOME", str(login_flow.home))
    bearer = login_flow.last_tokens["access_token"]
    visible = [{"slug": MODEL, "display_name": "Sol"}, {"slug": "test-other", "display_name": "Other"}]
    catalog = {"models": [
        visible[0] | {"visibility": "list"},
        {"slug": "test-hidden", "display_name": "Hidden", "visibility": "hidden"},
        visible[1] | {"visibility": "list"},
    ]}
    structured_output = {"ok": True, "echo": "Hello, world!", "items": ["smoke"]}
    catalog_calls = []
    payloads = []

    def smoke_transport(request, *, timeout):
        if request.full_url == MODELS:
            assert request.get_header("Authorization") == f"Bearer {bearer}"
            catalog_calls.append(request.full_url)
            if not successful:
                raise HTTPError(request.full_url, 503, "Unavailable", {},
                                _json_response({"error": {"code": "catalog_unavailable",
                                                          "message": f"Rejected {bearer}"}}))
            return _json_response(catalog)
        payload = _assert_responses_request(request, bearer)
        payloads.append(payload)
        if "text" in payload:
            text = json.dumps(structured_output if successful else structured_output | {"ok": "true"})
        else:
            text = "Hello, world!"
        return _sse(_delta(text), _completed())

    monkeypatch.setattr(siwc, "urlopen", smoke_transport)
    assert main(["siwc", "smoke", "--model", MODEL, "--effort", "high"]) == (0 if successful else 1)
    printed = capsys.readouterr().out
    assert bearer not in printed
    report = json.loads(printed)
    assert report["ok"] is successful
    assert report["model"] == MODEL and report["effort"] == "high"
    checks = {key: value for key, value in report.items() if key.endswith("_check")}
    assert set(checks) == {"models_check", "plain_check", "effort_check", "structured_output_check"}
    assert catalog_calls == [MODELS]
    plain, effort, structured = payloads
    assert plain == {
        "model": MODEL,
        "instructions": plain["instructions"],
        "input": [{"role": "user", "content": "Say exactly: Hello, world!"}],
        "tools": [],
        "tool_choice": "none",
        "store": False,
        "stream": True,
    }
    assert isinstance(plain["instructions"], str) and plain["instructions"]
    assert effort == plain | {"reasoning": {"effort": "high"}}
    assert "reasoning" not in structured
    schema_format = structured["text"]["format"]
    assert schema_format["type"] == "json_schema"
    assert schema_format["name"] == "smoke_schema"
    assert schema_format["strict"] is True
    schema = schema_format["schema"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert set(schema["required"]) == {"ok", "echo", "items"}
    assert schema["properties"]["ok"]["type"] == "boolean"
    assert schema["properties"]["echo"]["type"] == "string"
    assert schema["properties"]["items"]["type"] == "array"
    assert schema["properties"]["items"]["items"]["type"] == "string"
    for check in ("plain_check", "effort_check"):
        assert checks[check]["ok"]
        assert checks[check]["usage"] == USAGE
        assert checks[check]["tools_count"] == 0
    assert checks["models_check"]["ok"] is successful
    assert checks["structured_output_check"]["ok"] is successful
    if successful:
        assert checks["models_check"]["visible"] == visible
        assert checks["structured_output_check"]["output"] == structured_output
    else:
        assert checks["models_check"]["code"] == "catalog_unavailable"
        assert checks["models_check"]["status"] == 503
        assert checks["models_check"]["message"] == (
            "OpenAI returned HTTP 503 (catalog_unavailable). Rejected [redacted]"
        )
        assert checks["structured_output_check"]["code"] == "invalid_structured_output"
