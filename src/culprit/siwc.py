"""Sign in with ChatGPT for local culprit runs and stream text through the public Responses API."""

from __future__ import annotations

import base64
import errno
import getpass
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from fcntl import LOCK_EX, flock
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PATH = "/auth/callback"
DYNAMIC_CLIENT = "dynamic_agent_client"
DIRECT_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = ("openid", "profile", "email", "offline_access", "resource.invoke", DIRECT_SCOPE)
REFRESH_WINDOW_S = 120
CLOCK_SKEW_S = 60
HEARTBEAT_S = 15

_JWT_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_SENSITIVE_MESSAGE = re.compile(
    r"\b(?:Bearer\s+[A-Za-z0-9._~+/-]+|s"
    r"k-[A-Za-z0-9_-]+|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"(?:id_token(?:_hint)?|access_token|refresh_token|code_verifier|code)=\S+)",
    re.IGNORECASE,
)
_RSA_DIGESTS = {
    "RS256": (hashlib.sha256, bytes.fromhex("3031300d060960864801650304020105000420")),
    "RS384": (hashlib.sha384, bytes.fromhex("3041300d060960864801650304020205000430")),
    "RS512": (hashlib.sha512, bytes.fromhex("3051300d060960864801650304020305000440")),
}


class SIWCError(RuntimeError):
    def __init__(self, message: str, *, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


SiwcError = SIWCError


@dataclass(frozen=True)
class Credentials:
    email: str | None
    issuer: str
    subject: str
    client_id: str
    ext_agent_host_id: str
    id_token: str = field(repr=False)
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    token_type: str
    expires_in: int
    scopes: tuple[str, ...]
    saved_at: str
    expires_at: float
    earliest_refresh_at: float | None = None


@dataclass(frozen=True)
class StreamResult:
    text: str
    usage: dict[str, int]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


urlopen = build_opener(_NoRedirect()).open


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _secret(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value.isascii() and value.isprintable() and " " not in value


def _contains_secret(value: object, secret: str) -> bool:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and secret in item:
            return True
        if isinstance(item, dict):
            pending.extend(item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _safe_code(value: object, secrets_to_hide: tuple[str, ...] = ()) -> str | None:
    if isinstance(value, str) and _ERROR_CODE.fullmatch(value):
        if all(secret not in value for secret in secrets_to_hide if secret):
            return value
    return None


def _remote_error(body: object, secrets_to_hide: tuple[str, ...]) -> str | None:
    error = _object(body).get("error")
    return _safe_code(_object(error).get("code") if isinstance(error, dict) else error, secrets_to_hide)


def _api_error_message(body: dict, access_token: str) -> str | None:
    message = _object(body.get("error")).get("message") or body.get("message")
    if not isinstance(message, str):
        return None
    message = _SENSITIVE_MESSAGE.sub("[redacted]", message.replace(access_token, "[redacted]"))
    message = " ".join(message.split())[:500]
    return message if message and message.isprintable() else None


def _http_error(exc: HTTPError, secrets_to_hide: tuple[str, ...], *, access_token: str | None = None) -> SIWCError:
    code = message = None
    try:
        with exc:
            body = _object(json.loads(exc.read(65536)))
            code = _remote_error(body, secrets_to_hide)
            if access_token:
                message = _api_error_message(body, access_token)
    except (ValueError, OSError, HTTPException, RecursionError):
        pass
    suffix = f" ({code})" if code else ""
    detail = f" {message}" if message else ""
    return SIWCError(f"OpenAI returned HTTP {exc.code}{suffix}.{detail}", code=code, status=exc.code)


def _request_json(request: Request, timeout_s: float = 30, secrets_to_hide: tuple[str, ...] = (),
                  *, access_token: str | None = None) -> dict:
    try:
        with urlopen(request, timeout=timeout_s) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise _http_error(exc, secrets_to_hide, access_token=access_token) from None
    except (OSError, HTTPException):
        raise SIWCError("Could not reach OpenAI.", code="connection_error") from None
    except (ValueError, RecursionError):
        raise SIWCError("OpenAI returned invalid JSON.", code="invalid_response") from None
    if not isinstance(result, dict):
        raise SIWCError("OpenAI returned an invalid response.", code="invalid_response")
    return result


def _token_exchange(**fields: str) -> dict:
    request = Request(TOKEN_URL, data=urlencode(fields).encode("ascii"), headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    })
    return _request_json(request, secrets_to_hide=tuple(fields.values()))


def _state_dir(home: Path) -> Path:
    return Path(home) / "siwc"


@contextmanager
def _lock(home: Path, filename: str = "credentials.lock") -> Iterator[None]:
    try:
        directory = _state_dir(home)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(directory / filename, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "rb+") as lock:
            flock(lock, LOCK_EX)
            yield
    except OSError:
        raise SIWCError("Could not access local Sign in with ChatGPT state.", code="storage_error") from None


def _read_record(path: Path) -> dict | None:
    try:
        with path.open(encoding="utf-8") as source:
            value = json.load(source)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise SIWCError(f"Could not read the local {path.name} file.", code="storage_error") from None
    if not isinstance(value, dict):
        raise SIWCError(f"The local {path.name} file is invalid.", code="storage_error")
    return value


def _write_record(path: Path, record: dict) -> None:
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(record, output)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        temporary = None
    except OSError:
        raise SIWCError(f"Could not save the local {path.name} file.", code="storage_error") from None
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def load_host_id(home: Path) -> str | None:
    """Read the persisted public host identifier, if this host has started sign-in."""
    path = _state_dir(home) / "host.json"
    record = _read_record(path)
    if record is None:
        return None
    host_id = record.get("ext_agent_host_id")
    try:
        value = uuid.UUID(host_id)
    except (ValueError, AttributeError, TypeError):
        raise SIWCError("The local host identifier is invalid.", code="storage_error") from None
    if value.version != 4 or value.urn != host_id:
        raise SIWCError("The local host identifier is invalid.", code="storage_error")
    return host_id


def _host_id(home: Path) -> str:
    host_id = load_host_id(home)
    if host_id is None:
        host_id = uuid.uuid4().urn
        _write_record(_state_dir(home) / "host.json", {"ext_agent_host_id": host_id})
    return host_id


def _timestamp(value: object) -> float:
    if type(value) in (int, float):
        timestamp = float(value)
    elif isinstance(value, str):
        date = datetime.fromisoformat(value)
        if date.tzinfo is None:
            raise ValueError("timestamp needs a time zone")
        timestamp = date.timestamp()
    else:
        raise ValueError("invalid timestamp")
    if not math.isfinite(timestamp):
        raise ValueError("invalid timestamp")
    return timestamp


def load_credentials(home: Path) -> Credentials | None:
    """Read the active account's credential record without returning secrets in its repr."""
    record = _read_record(_state_dir(home) / "credentials.json")
    if record is None:
        return None
    try:
        scopes = record["scopes"]
        if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
            raise ValueError
        lifetime = record["expires_in"]
        if type(lifetime) is not int or lifetime <= 0:
            raise ValueError
        earliest = record.get("earliest_refresh_at")
        expires_at = record.get("expires_at")
        if expires_at is None:
            expires_at = _timestamp(record["saved_at"]) + lifetime
        credentials = Credentials(
            email=record.get("email"), issuer=record["issuer"], subject=record["subject"],
            client_id=record["client_id"], ext_agent_host_id=record["ext_agent_host_id"],
            id_token=record["id_token"], access_token=record["access_token"], refresh_token=record["refresh_token"],
            token_type=record["token_type"], expires_in=lifetime, scopes=tuple(scopes), saved_at=record["saved_at"],
            expires_at=_timestamp(expires_at), earliest_refresh_at=_timestamp(earliest) if earliest is not None else None,
        )
        if not all(_secret(value) for value in (credentials.id_token, credentials.access_token,
                                               credentials.refresh_token, credentials.client_id)):
            raise ValueError
        if (credentials.issuer != ISSUER or not credentials.subject or not isinstance(credentials.subject, str)
                or credentials.client_id == DYNAMIC_CLIENT or credentials.token_type != "Bearer"
                or (credentials.email is not None and not isinstance(credentials.email, str))
                or not isinstance(credentials.ext_agent_host_id, str)):
            raise ValueError
    except (KeyError, ValueError, OverflowError, OSError):
        raise SIWCError("The local credentials.json file is invalid.", code="storage_error") from None
    return credentials


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _decode(segment: str) -> bytes:
    if not isinstance(segment, str) or not _JWT_SEGMENT.fullmatch(segment):
        raise ValueError("invalid base64url")
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _load_jwks() -> dict:
    metadata = _request_json(Request(DISCOVERY_URL))
    jwks_uri = metadata.get("jwks_uri")
    if metadata.get("issuer") != ISSUER or not isinstance(jwks_uri, str):
        raise SIWCError("OpenAI's OpenID discovery response is invalid.", code="invalid_discovery")
    try:
        url = urlsplit(jwks_uri)
        if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
            raise ValueError
        request = Request(jwks_uri)
    except ValueError:
        raise SIWCError("OpenAI's OpenID key-set address is invalid.", code="invalid_discovery") from None
    return _request_json(request)


def _valid_signature(algorithm: str, key: dict, signed: bytes, signature: bytes) -> bool:
    modulus = int.from_bytes(_decode(key.get("n")), "big")
    exponent = int.from_bytes(_decode(key.get("e")), "big")
    if not 2048 <= modulus.bit_length() <= 8192 or not 3 <= exponent <= (1 << 32) or not exponent % 2:
        return False
    size = (modulus.bit_length() + 7) // 8
    number = int.from_bytes(signature, "big")
    if len(signature) != size or number >= modulus:
        return False
    digest, prefix = _RSA_DIGESTS[algorithm]
    digest_info = prefix + digest(signed).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest_info) - 3) + b"\x00" + digest_info
    return hmac.compare_digest(pow(number, exponent, modulus).to_bytes(size, "big"), expected)


def verify_id_token(id_token: str, *, client_id: str, nonce: str, jwks: dict | None = None,
                    now: float | None = None) -> dict:
    """Verify a signed OIDC ID token before accepting its identity or account details."""
    try:
        header_part, claims_part, signature_part = id_token.split(".")
        header = _object(json.loads(_decode(header_part)))
        algorithm = header.get("alg")
        kid = header.get("kid")
        if not isinstance(algorithm, str) or algorithm not in _RSA_DIGESTS or not isinstance(kid, str) or not kid:
            raise ValueError
        if header.get("crit"):
            raise ValueError
        key_set = _load_jwks() if jwks is None else jwks
        keys = key_set.get("keys")
        if not isinstance(keys, list):
            raise ValueError
        matches = [key for key in keys if isinstance(key, dict) and key.get("kid") == kid]
        if len(matches) != 1:
            raise ValueError
        key = matches[0]
        if (key.get("kty") != "RSA" or key.get("alg", algorithm) != algorithm or key.get("use", "sig") != "sig"
                or ("key_ops" in key and (not isinstance(key["key_ops"], list) or "verify" not in key["key_ops"]))):
            raise ValueError
        signed = f"{header_part}.{claims_part}".encode("ascii")
        if not _valid_signature(algorithm, key, signed, _decode(signature_part)):
            raise ValueError

        claims = _object(json.loads(_decode(claims_part)))
        audience = claims.get("aud")
        audiences = [audience] if isinstance(audience, str) else audience
        if (not isinstance(audiences, list) or not all(isinstance(value, str) for value in audiences)
                or client_id not in audiences
                or ("azp" in claims and claims["azp"] != client_id)):
            raise ValueError
        now = time.time() if now is None else now
        expires = claims.get("exp")
        if type(expires) not in (int, float) or _timestamp(expires) <= now - CLOCK_SKEW_S:
            raise ValueError
        for name in ("nbf", "iat"):
            if name in claims:
                value = claims[name]
                if type(value) not in (int, float) or _timestamp(value) > now + CLOCK_SKEW_S:
                    raise ValueError
        if (claims.get("iss") != ISSUER or not isinstance(claims.get("sub"), str) or not claims["sub"]
                or claims.get("nonce") != nonce):
            raise ValueError
    except (AttributeError, ValueError, TypeError, OverflowError, RecursionError):
        raise SIWCError("OpenAI's ID token failed verification.", code="invalid_id_token") from None
    return claims


def _parse_callback(callback_url: str, redirect_uri: str, state: str, client_id: str) -> tuple[str, str]:
    try:
        url = urlsplit(callback_url)
        expected = urlsplit(redirect_uri)
        if (url.scheme, url.netloc, url.path) != (expected.scheme, expected.netloc, expected.path) or url.fragment:
            raise ValueError
        query = parse_qs(url.query, keep_blank_values=True, max_num_fields=32)
        for field_name in ("state", "error", "code", "client_id"):
            if len(query.get(field_name, ())) > 1:
                raise ValueError
    except ValueError:
        raise SIWCError("The authorization callback is invalid.", code="invalid_callback") from None
    given_state = query.get("state", [""])[0]
    if not given_state.isascii() or not hmac.compare_digest(given_state, state):
        raise SIWCError("The authorization callback did not match this sign-in attempt.", code="state_mismatch")
    code = query.get("code", [""])[0]
    if "error" in query:
        error = _safe_code(query["error"][0], (code, state))
        if error == "access_denied":
            raise SIWCError("ChatGPT plan access was declined.", code=error)
        suffix = f" ({error})" if error else ""
        raise SIWCError(f"OpenAI rejected authorization{suffix}.", code=error or "authorization_error")
    issued = query.get("client_id", [client_id])[0]
    if not _secret(code) or not _secret(issued) or issued == DYNAMIC_CLIENT:
        raise SIWCError("The authorization callback is missing a code or issued client ID.", code="invalid_callback")
    if client_id != DYNAMIC_CLIENT and issued != client_id:
        raise SIWCError("The authorization callback returned a different client ID.", code="client_id_mismatch")
    return code, issued


class _CallbackHandler(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, format, *args):
        pass

    def _page(self, status: int, text: str) -> None:
        html = f'<!doctype html><html lang="en"><meta charset="utf-8"><title>culprit</title><p>{text}</p></html>'
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        self._page(code, "The callback request could not be processed.")

    def do_GET(self):
        server = self.server
        origin = f"{CALLBACK_HOST}:{server.server_port}"
        if self.headers.get("Host") != origin or self.path.partition("?")[0] != CALLBACK_PATH:
            self._page(404, "This is the culprit sign-in callback.")
            return
        try:
            server.result = server.parse(f"http://{origin}{self.path}")
        except SIWCError as exc:
            if exc.code != "state_mismatch":
                server.result = exc
            self._page(400, "The callback could not complete sign-in. Check your culprit terminal.")
        else:
            self._page(200, "The callback was received. Return to your culprit terminal to finish sign-in.")


class _CallbackServer(HTTPServer):
    result: tuple[str, str] | SIWCError | None = None
    parse: Callable[[str], tuple[str, str]]

    def handle_error(self, request, client_address):
        pass


def _bind_callback(port: int) -> _CallbackServer:
    try:
        try:
            return _CallbackServer((CALLBACK_HOST, port), _CallbackHandler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or port == 0:
                raise
            return _CallbackServer((CALLBACK_HOST, 0), _CallbackHandler)
    except OSError:
        raise SIWCError("Could not start the loopback callback listener. Try --manual.",
                        code="callback_unavailable") from None


def _read_manual_callback() -> str:
    try:
        if not sys.stdin.isatty():
            print("Paste the full callback URL through standard input.", file=sys.stderr)
            return sys.stdin.readline().strip()
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("Paste the full callback URL (hidden): ").strip()
    except (EOFError, OSError, getpass.GetPassWarning):
        raise SIWCError("Could not read the callback URL without echoing it.", code="callback_unavailable") from None


def _open_browser(url: str) -> bool:
    # Some browser launchers echo a failed URL to stderr. Pass the URL on stdin
    # in a separate process so its diagnostics cannot display the ID-token hint.
    environment = os.environ.copy()
    environment.pop("BROWSER", None)
    try:
        result = subprocess.run(
            [sys.executable, "-IB", "-c", "import sys, webbrowser; sys.exit(not webbrowser.open(sys.stdin.read()))"],
            input=url, text=True, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _authorize(*, client_id: str, host_id: str, agent_name: str, id_token_hint: str | None, login_hint: str | None,
               no_browser: bool, manual_callback: bool, port: int, timeout_s: float) -> tuple[str, str, str, str, str]:
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    with (nullcontext() if manual_callback else _bind_callback(port)) as server:
        selected_port = port if server is None else server.server_port
        redirect_uri = f"http://{CALLBACK_HOST}:{selected_port}{CALLBACK_PATH}"
        params = {
            "client_id": client_id, "ext_agent_host_id": host_id, "response_type": "code",
            "redirect_uri": redirect_uri, "scope": " ".join(SCOPES), "resource": RESOURCE, "state": state,
            "nonce": nonce, "code_challenge_method": "S256",
            "code_challenge": _b64url(hashlib.sha256(verifier.encode("ascii")).digest()),
        }
        if client_id == DYNAMIC_CLIENT:
            params["agent_name_hint"] = agent_name
        elif login_hint:
            params["login_hint"] = login_hint

        def parse(url: str) -> tuple[str, str]:
            return _parse_callback(url, redirect_uri, state, client_id)

        if server is not None:
            server.parse = parse
        opened = False
        if not no_browser:
            browser_params = {**params, "id_token_hint": id_token_hint} if id_token_hint else params
            opened = _open_browser(f"{AUTHORIZE_URL}?{urlencode(browser_params)}")
        if not opened:
            print(f"Open this sign-in URL in your browser:\n{AUTHORIZE_URL}?{urlencode(params)}",
                  file=sys.stderr, flush=True)

        if server is None:
            code, issued = parse(_read_manual_callback())
        else:
            deadline = time.monotonic() + timeout_s
            while server.result is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SIWCError("Timed out waiting for the authorization callback.", code="callback_timeout")
                server.timeout = remaining
                server.handle_request()
            if isinstance(server.result, SIWCError):
                raise server.result
            code, issued = server.result
    return code, issued, verifier, redirect_uri, nonce


def _token_fields(response: dict, prior: Credentials | None = None) -> dict:
    scope = response.get("scope")
    scopes = tuple(scope.split()) if isinstance(scope, str) else ()
    if "scope" not in response and prior is not None:
        scopes = prior.scopes
    if DIRECT_SCOPE not in scopes:
        raise SIWCError("ChatGPT plan usage was not granted for this sign-in.", code="missing_direct_scope")
    access = response.get("access_token")
    refresh = response.get("refresh_token")
    if "refresh_token" not in response and prior is not None:
        refresh = prior.refresh_token
    lifetime = response.get("expires_in")
    token_type = response.get("token_type")
    if (not _secret(access) or not _secret(refresh) or type(lifetime) is not int or lifetime <= 0
            or not isinstance(token_type, str) or token_type.lower() != "bearer"):
        raise SIWCError("OpenAI returned an invalid set of tokens.", code="invalid_token_response")
    received = time.time()
    try:
        earliest = response.get("earliest_refresh_at")
        expires_at = _timestamp(received + lifetime)
        earliest_refresh_at = _timestamp(earliest) if earliest is not None else None
    except (ValueError, OverflowError, OSError):
        raise SIWCError("OpenAI returned invalid token expiry information.", code="invalid_token_response") from None
    return {
        "access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": lifetime,
        "scopes": scopes, "saved_at": datetime.fromtimestamp(received, UTC).isoformat(), "expires_at": expires_at,
        "earliest_refresh_at": earliest_refresh_at,
    }


def login(home: Path, *, no_browser: bool = False, manual_callback: bool = False, new_registration: bool = False,
          login_hint: str | None = None, port: int = 1455, agent_name: str = "culprit", timeout_s: float = 180,
          jwks: dict | None = None, verifier: Callable[..., dict] | None = None) -> Credentials:
    """Authorize a ChatGPT account and activate it only after validating its identity and scopes."""
    if not 0 <= port <= 65535 or (manual_callback and port == 0):
        raise SIWCError("Choose a valid callback port for this sign-in.", code="invalid_callback_port")
    pending_path = _state_dir(home) / "registration.json"
    with _lock(home, "login.lock"):
        with _lock(home):
            host_id = _host_id(home)
            active = load_credentials(home)
            pending = _read_record(pending_path)
        returning = active if not new_registration else None
        if returning:
            client_id = returning.client_id
        elif pending is not None:
            client_id = pending.get("client_id")
            if not _secret(client_id) or client_id == DYNAMIC_CLIENT:
                raise SIWCError("The pending registration is invalid.", code="storage_error")
        else:
            client_id = DYNAMIC_CLIENT
        code, issued, pkce, redirect_uri, nonce = _authorize(
            client_id=client_id, host_id=host_id, agent_name=agent_name,
            id_token_hint=returning.id_token if returning else None,
            login_hint=login_hint or (returning.email if returning else None),
            no_browser=no_browser, manual_callback=manual_callback, port=port, timeout_s=timeout_s,
        )
        if client_id == DYNAMIC_CLIENT:
            _write_record(pending_path, {"client_id": issued})

        response = _token_exchange(grant_type="authorization_code", client_id=issued, code=code, code_verifier=pkce,
                                   redirect_uri=redirect_uri, resource=RESOURCE)
        tokens = _token_fields(response)
        id_token = response.get("id_token")
        if not _secret(id_token):
            raise SIWCError("OpenAI did not return an ID token.", code="invalid_id_token")
        verify = verifier or verify_id_token
        claims = verify(id_token, client_id=issued, nonce=nonce, jwks=jwks)
        if returning and claims["sub"] != returning.subject:
            raise SIWCError("OpenAI returned a different account for this registration.", code="subject_mismatch")
        email = claims.get("email")
        credentials = Credentials(email=email if isinstance(email, str) else None, issuer=ISSUER,
                                  subject=claims["sub"], client_id=issued, ext_agent_host_id=host_id,
                                  id_token=id_token, **tokens)
        with _lock(home):
            _write_record(_state_dir(home) / "credentials.json", asdict(credentials))
            if not returning:
                pending_path.unlink(missing_ok=True)
        return credentials


def _require_credentials(home: Path) -> Credentials:
    credentials = load_credentials(home)
    if credentials is None:
        raise SIWCError("Sign in first with `culprit siwc login`.", code="sign_in_required")
    if DIRECT_SCOPE not in credentials.scopes:
        raise SIWCError("ChatGPT plan usage was not granted. Run `culprit siwc login`.", code="missing_direct_scope")
    return credentials


def _refresh(home: Path, credentials: Credentials) -> Credentials:
    response = _token_exchange(grant_type="refresh_token", client_id=credentials.client_id,
                               refresh_token=credentials.refresh_token, resource=RESOURCE)
    # The previous verified ID token is sufficient to identify the account on reauthorization.
    tokens = _token_fields(response, credentials)
    renewed = Credentials(**{**asdict(credentials), **tokens})
    _write_record(_state_dir(home) / "credentials.json", asdict(renewed))
    return renewed


def refresh_credentials(home: Path) -> Credentials:
    """Refresh the active account and replace its rotating token set in one write."""
    with _lock(home):
        return _refresh(home, _require_credentials(home))


def ensure_access_token(home: Path, *, force_refresh: bool = False, rejected_access_token: str | None = None) -> str:
    """Recheck credentials under the refresh lock, including when another request handled a 401."""
    with _lock(home):
        credentials = _require_credentials(home)
        if rejected_access_token is not None:
            if credentials.access_token != rejected_access_token:
                return credentials.access_token
            force_refresh = True
        now = time.time()
        near_expiry = credentials.expires_at <= now + REFRESH_WINDOW_S
        if force_refresh or near_expiry:
            credentials = _refresh(home, credentials)
        return credentials.access_token


def _bearer(access_token: str) -> dict[str, str]:
    if not _secret(access_token):
        raise SIWCError("The saved access token is invalid.", code="invalid_token")
    return {"Authorization": f"Bearer {access_token}"}


def list_models(access_token: str, timeout_s: float = 30) -> dict:
    """Return the account's model catalog in the provider's response format."""
    request = Request(f"{RESOURCE}/models", headers={**_bearer(access_token), "Accept": "application/json"})
    catalog = _request_json(request, timeout_s=timeout_s, secrets_to_hide=(access_token,), access_token=access_token)
    if _contains_secret(catalog, access_token):
        raise SIWCError("OpenAI returned sensitive content in the model catalog.", code="invalid_response")
    return catalog


def responses_payload(*, model: str, instructions: str, prompt: str, schema: dict | None = None,
                      effort: str | None = None) -> dict:
    payload = {
        "model": model, "instructions": instructions, "input": [{"role": "user", "content": prompt}],
        "tools": [], "tool_choice": "none", "store": False, "stream": True,
    }
    if effort:
        payload["reasoning"] = {"effort": effort}
    if schema is not None:
        payload["text"] = {"format": {"type": "json_schema", "name": "structured_output", "strict": True, "schema": schema}}
    return payload


def _sse_events(response) -> Iterator[dict]:
    data: list[bytes] = []
    name = None
    for raw in response:
        line = raw.rstrip(b"\r\n")
        if not line:
            if data:
                block = b"\n".join(data)
                if block.strip() != b"[DONE]":
                    try:
                        event = json.loads(block)
                    except (ValueError, RecursionError):
                        raise SIWCError("OpenAI sent an invalid streaming event.", code="invalid_response") from None
                    if not isinstance(event, dict):
                        raise SIWCError("OpenAI sent an invalid streaming event.", code="invalid_response")
                    if "type" not in event and name:
                        event["type"] = name
                    yield event
            data.clear()
            name = None
            continue
        key, _, value = line.partition(b":")
        if key == b"data":
            data.append(value.removeprefix(b" "))
        elif key == b"event":
            name = value.removeprefix(b" ").decode("utf-8", errors="replace")


def _read_stream(request: Request, timeout_s: float, access_token: str, send: Callable[[object], bool]) -> None:
    try:
        with urlopen(request, timeout=timeout_s) as response:
            for event in _sse_events(response):
                if not send(event) or event.get("type") in ("response.completed", "response.failed",
                                                           "response.incomplete", "error"):
                    return
    except HTTPError as exc:
        send(_http_error(exc, (access_token,), access_token=access_token))
    except SIWCError as exc:
        send(exc)
    except TimeoutError:
        send(SIWCError("The Responses stream timed out.", code="timeout"))
    except (OSError, HTTPException, ValueError):
        send(SIWCError("The Responses stream was interrupted.", code="connection_error"))
    else:
        send(None)


def _usage(response: dict) -> dict[str, int]:
    usage = _object(response.get("usage"))
    values = {
        "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
        "cached_input_tokens": _object(usage.get("input_tokens_details")).get("cached_tokens"),
        "reasoning_output_tokens": _object(usage.get("output_tokens_details")).get("reasoning_tokens"),
    }
    return {name: value for name, value in values.items() if type(value) is int and value >= 0}


def _output_items(event: dict, response: dict) -> list[dict]:
    output = response.get("output") or []
    items = [event.get("item")] if event.get("type") in ("response.output_item.added", "response.output_item.done") else output
    if not isinstance(items, list) or any(_object(item).get("type") not in ("message", "reasoning") for item in items):
        raise SIWCError("The Responses stream contained an unexpected output item.", code="unexpected_tool")
    return items


def _output_text(items: list[dict]) -> str:
    parts = []
    for item in items:
        if item["type"] != "message":
            continue
        content = item.get("content")
        if not isinstance(content, list):
            continue
        for part in map(_object, content):
            if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                parts.append(part["text"])
    return "".join(parts)


def _event_details(event: dict, access_token: str) -> tuple[str, dict, str | None]:
    kind = event.get("type")
    if not isinstance(kind, str):
        kind = ""
    response = _object(event.get("response"))
    secret = (access_token,)
    code = None
    if kind == "response.incomplete":
        code = _safe_code(_object(response.get("incomplete_details")).get("reason"), secret)
    elif kind in ("response.failed", "error"):
        code = (_remote_error(response, secret) or _remote_error(event, secret)
                or _safe_code(event.get("code"), secret))
    return kind, response, code


def _write_event(output, kind: str, response: dict, code: str | None) -> None:
    known_types = {
        "error", "response.created", "response.in_progress", "response.completed", "response.failed",
        "response.incomplete", "response.output_item.added", "response.output_item.done",
        "response.content_part.added", "response.content_part.done", "response.output_text.delta",
        "response.output_text.done", "response.refusal.delta", "response.refusal.done",
        "response.reasoning_summary_part.added", "response.reasoning_summary_part.done",
        "response.reasoning_summary_text.delta", "response.reasoning_summary_text.done",
    }
    diagnostic: dict = {"type": kind if kind in known_types else "unknown"}
    if kind == "response.completed":
        diagnostic["usage"] = _usage(response)
    if code:
        diagnostic["code"] = code
    output.write(json.dumps(diagnostic) + "\n")
    output.flush()


def _has_bearer_text(text: str, token: str, *, structured: bool) -> bool:
    if token in text:
        return True
    if not structured:
        return False
    try:
        decoded = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return _contains_secret(decoded, token)


def stream_response(access_token: str, payload: dict, *, timeout_s: float = 600,
                    heartbeat: Callable[[float], None] | None = None, events_path: Path | None = None) -> StreamResult:
    """Run one tool-free Responses request and return text only after a completed event."""
    request = Request(f"{RESOURCE}/responses", data=json.dumps(payload).encode("utf-8"), headers={
        **_bearer(access_token), "Content-Type": "application/json", "Accept": "text/event-stream",
    })
    started = time.monotonic()
    structured = _object(_object(payload.get("text")).get("format")).get("type") == "json_schema"
    deadline = started + timeout_s
    next_beat = started + HEARTBEAT_S
    received: Queue = Queue(maxsize=32)
    cancelled = Event()

    def send(value: object) -> bool:
        while not cancelled.is_set():
            try:
                received.put(value, timeout=0.1)
                return True
            except Full:
                continue
        return False

    deltas: list[str] = []
    done_text: list[str] = []
    try:
        with (Path(events_path).open("w", encoding="utf-8") if events_path is not None else nullcontext()) as log:
            Thread(target=_read_stream, args=(request, timeout_s, access_token, send), daemon=True).start()
            while True:
                now = time.monotonic()
                if now >= deadline:
                    raise SIWCError(f"The Responses stream timed out after {timeout_s}s.", code="timeout")
                if heartbeat and now >= next_beat:
                    heartbeat(now - started)
                    next_beat = now + HEARTBEAT_S
                wait_until = min(deadline, next_beat) if heartbeat else deadline
                try:
                    event = received.get(timeout=max(0, wait_until - time.monotonic()))
                except Empty:
                    continue
                if event is None:
                    raise SIWCError("The Responses stream ended before response.completed.", code="stream_interrupted")
                if isinstance(event, SIWCError):
                    raise event

                kind, response, code = _event_details(event, access_token)
                if log is not None:
                    _write_event(log, kind, response, code)
                if kind in ("response.failed", "response.incomplete", "error"):
                    suffix = f" ({code})" if code else ""
                    message = _api_error_message(response, access_token) or _api_error_message(event, access_token)
                    detail = f" {message}" if message else ""
                    raise SIWCError(f"The Responses stream ended with {kind}{suffix}.{detail}",
                                    code=code or kind.split(".")[-1])
                if "_call" in kind or "_tool" in kind or ".mcp_" in kind:
                    raise SIWCError("The Responses stream attempted to use a tool.", code="unexpected_tool")
                items = _output_items(event, response)
                if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
                    deltas.append(event["delta"])
                elif kind == "response.output_text.done" and isinstance(event.get("text"), str):
                    done_text.append(event["text"])
                elif kind == "response.completed":
                    final_text = _output_text(items)
                    if not final_text and isinstance(response.get("output_text"), str):
                        final_text = response["output_text"]
                    result = "".join(deltas) or final_text or "".join(done_text)
                    if any(_has_bearer_text(text, access_token, structured=structured) for text in (result, final_text)):
                        raise SIWCError("OpenAI returned sensitive content in the response.", code="invalid_response")
                    return StreamResult(result, _usage(response))
    finally:
        cancelled.set()
