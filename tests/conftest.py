import json
import struct
from io import BytesIO
from unittest.mock import Mock
from pathlib import Path

import pytest

from culprit.pack import load_pack

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PACK_DIR = ROOT / "content" / "sample"
MANOR_DIR = ROOT / "content" / "manor"


@pytest.fixture
def pack():
    return load_pack(SAMPLE_PACK_DIR)


@pytest.fixture
def manor_pack():
    return load_pack(MANOR_DIR)


@pytest.fixture(scope="session", autouse=True)
def isolated_state(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CULPRIT_HOME", str(tmp_path_factory.mktemp("culprit-home")))
        for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL"):
            patch.delenv(name, raising=False)
        yield


def png_header(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", width, height)


def find(items: list[dict], item_id: str, key: str = "id") -> dict:
    return next(item for item in items if item[key] == item_id)



def request_http(app, path, body=None, *, method=None, headers=None):
    """Send an HTTP request through BaseHTTPRequestHandler with an in-memory connection."""
    from culprit.server import make_handler

    method = method or ("GET" if body is None else "POST")
    data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
    head = {"Host": "localhost", "Content-Length": str(len(data)), **(headers or {})}
    wire = [f"{method} {path} HTTP/1.1", *(f"{name}: {value}" for name, value in head.items()), "", ""]
    socket = Mock()
    socket.makefile.return_value = BytesIO("\r\n".join(wire).encode() + data)
    output = BytesIO()
    socket.sendall.side_effect = output.write
    make_handler(app)(socket, ("127.0.0.1", 0), None)
    header, _, payload = output.getvalue().partition(b"\r\n\r\n")
    status, *fields = header.decode("latin-1").split("\r\n")
    return int(status.split()[1]), dict(field.split(": ", 1) for field in fields), payload
