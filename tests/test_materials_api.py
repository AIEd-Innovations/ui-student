"""api/materials.py only checks the sign-in and passes the key to the Curriculum Designer."""
import base64
import hashlib
import hmac
import importlib.util
import json
import time
from pathlib import Path

import pytest

SECRET = "session-secret"
SOURCE = Path(__file__).resolve().parent.parent / "api" / "materials.py"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def cookie(secret=SECRET, exp=None) -> str:
    header = b64(json.dumps({"alg": "HS256"}).encode())
    payload = b64(json.dumps({"email": "sam@calpoly.edu", "exp": exp or time.time() + 3600}).encode())
    sig = b64(hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
    return f"adfel_session={header}.{payload}.{sig}"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SESSION_JWT_SECRET", SECRET)
    monkeypatch.setenv("CURRICULUM_URL", "https://curriculum.test")
    spec = importlib.util.spec_from_file_location("materials_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_signed_in_student_is_passed_through_to_the_materials_route(api, monkeypatch):
    seen = {}

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"lab_id": "l", "files": [{"file_id": "1", "filename": "n.pdf", "text": "t"}]}).encode()

    def fake_urlopen(request, timeout=0):
        seen["url"], seen["body"] = request.full_url, json.loads(request.data)
        return Reply()

    monkeypatch.setattr(api.urllib.request, "urlopen", fake_urlopen)
    status, body = api.fetch_materials("a b c d")
    assert status == 200 and body["files"][0]["text"] == "t"
    assert seen == {"url": "https://curriculum.test/student/materials", "body": {"key": "a b c d"}}


@pytest.mark.parametrize("header", ["", "adfel_session=a.b.c", cookie(secret="other"), cookie(exp=time.time() - 5)])
def test_a_missing_forged_or_expired_session_is_not_signed_in(api, header):
    assert api._signed_in(header) is False


def test_a_valid_session_is_signed_in(api):
    assert api._signed_in(cookie()) is True
