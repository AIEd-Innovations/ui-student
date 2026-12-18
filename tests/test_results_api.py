"""api/results.py: who may read grades, and what it asks of the other two services."""
import base64
import hashlib
import hmac
import importlib.util
import json
import time
from pathlib import Path

import pytest

SECRET = "session-secret"
SOURCE = Path(__file__).resolve().parent.parent / "api" / "results.py"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def cookie(email="Sam@calpoly.edu", exp=None, secret=SECRET) -> str:
    header = b64(json.dumps({"alg": "HS256"}).encode())
    payload = b64(json.dumps({"email": email, "exp": exp or time.time() + 3600}).encode())
    sig = b64(hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
    return f"adfel_session={header}.{payload}.{sig}"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SESSION_JWT_SECRET", SECRET)
    monkeypatch.setenv("ASSESSMENT_URL", "https://assessment.test")
    monkeypatch.setenv("STUDENT_SERVICE_TOKEN", "shared")
    monkeypatch.setenv("CURRICULUM_URL", "https://curriculum.test")
    spec = importlib.util.spec_from_file_location("results_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.calls = []
    module.lab_reply = (200, {"course_id": "c1", "lab_id": "l1", "quiz_id": "q"})
    module.replies = {"l1": (200, {"attempts": [{"attempt": 1, "state": "released", "score": 8, "max_score": 10}]}),
                      "l1-quiz": (200, {"attempts": []})}

    def fake_post(url, body, headers=None):
        module.calls.append((url, body, headers))
        if url.endswith("/student/lab"):
            return module.lab_reply
        return module.replies[body["assignment_id"]]

    monkeypatch.setattr(module, "_post", fake_post)
    return module


KEY = {"key": "i c l1 q"}


def test_a_student_sees_their_attempts_for_the_lab_and_the_quiz(api):
    status, body = api.results(cookie(), KEY)
    assert status == 200 and body["lab"][0]["score"] == 8 and body["quiz"] == []
    asked = [(c[1]["assignment_id"], c[1]["student_email"], c[2]) for c in api.calls[1:]]
    assert asked == [("l1", "sam@calpoly.edu", {"X-Service-Token": "shared"}), ("l1-quiz", "sam@calpoly.edu", {"X-Service-Token": "shared"})]
    assert api.calls[1][1]["course_id"] == "c1" and api.calls[1][0] == "https://assessment.test/student/results"


def test_the_student_cannot_ask_about_someone_else(api):
    api.results(cookie("sam@calpoly.edu"), {**KEY, "student_email": "pat@calpoly.edu"})
    assert all(c[1]["student_email"] == "sam@calpoly.edu" for c in api.calls[1:])


@pytest.mark.parametrize("header", ["", "adfel_session=a.b.c", cookie(secret="other"), cookie(exp=time.time() - 5)])
def test_a_missing_forged_or_expired_session_is_401_and_calls_nothing(api, header):
    assert api.results(header, KEY)[0] == 401 and api.calls == []


def test_it_is_off_without_the_two_settings(api):
    api.STUDENT_SERVICE_TOKEN = ""
    assert api.results(cookie(), KEY)[0] == 503 and api.calls == []


@pytest.mark.parametrize("payload", [{}, {"key": ""}, {"key": 3}])
def test_a_missing_key_is_400(api, payload):
    assert api.results(cookie(), payload)[0] == 400 and api.calls == []


def test_a_wrong_lab_key_is_reported_and_the_assessment_agent_is_not_asked(api):
    api.lab_reply = (404, {"error": "No lab matches that key."})
    assert api.results(cookie(), KEY) == (404, {"error": "No lab matches that key."})
    assert len(api.calls) == 1


def test_a_lab_not_sent_for_grading_just_has_no_attempts(api):
    api.replies = {"l1": (404, {"error": "no such assignment"}), "l1-quiz": (404, {"error": "no such assignment"})}
    assert api.results(cookie(), KEY) == (200, {"lab": [], "quiz": []})


def test_a_secret_mismatch_is_a_server_problem(api):
    api.replies["l1"] = (401, {"error": "Not allowed"})
    assert api.results(cookie(), KEY)[0] == 502
