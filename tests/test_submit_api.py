"""api/submit.py: who may submit, what is checked, and what is sent on. Run with `python -m pytest tests`."""
import base64
import hashlib
import hmac
import importlib.util
import json
import time
from pathlib import Path

import pytest

SECRET = "session-secret"
SOURCE = Path(__file__).resolve().parent.parent / "api" / "submit.py"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def cookie(email="Sam@calpoly.edu", exp=None, secret=SECRET) -> str:
    header = b64(json.dumps({"alg": "HS256"}).encode())
    payload = b64(json.dumps({"email": email, "exp": exp or time.time() + 3600}).encode())
    sig = b64(hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
    return f"theme=dark; adfel_session={header}.{payload}.{sig}"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SESSION_JWT_SECRET", SECRET)
    monkeypatch.setenv("ASSESSMENT_URL", "https://assessment.test/")
    monkeypatch.setenv("STUDENT_SERVICE_TOKEN", "shared")
    monkeypatch.setenv("CURRICULUM_URL", "https://curriculum.test")
    spec = importlib.util.spec_from_file_location("submit_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.calls = []

    def fake_post(url, body, headers=None):
        module.calls.append((url, body, headers))
        if url.endswith("/student/lab"):
            return module.lab_reply
        return module.submit_reply

    module.lab_reply = (200, {"course_id": "alice_1_csc_2", "lab_id": "alice_1_csc_2_lab_3", "quiz_id": "q"})
    module.submit_reply = (201, {"submission_id": "s1", "attempt": 2, "submitted_at": "2026-12-17T10:00:00Z"})
    monkeypatch.setattr(module, "_post", fake_post)
    return module


GOOD = {"key": "alice_1 alice_1_csc_2 alice_1_csc_2_lab_3 q", "kind": "lab", "content": "my work"}


def test_signed_in_student_hands_in_lab_work_as_their_email(api):
    status, body = api.submit(cookie(), GOOD)
    assert (status, body["attempt"]) == (201, 2)
    (lab_url, lab_body, _), (url, sent, headers) = api.calls
    assert lab_url == "https://curriculum.test/student/lab" and lab_body == {"key": GOOD["key"]}
    assert url == "https://assessment.test/student/submit"
    assert headers == {"X-Service-Token": "shared"}
    assert sent == {
        "course_id": "alice_1_csc_2", "assignment_id": "alice_1_csc_2_lab_3", "student_email": "sam@calpoly.edu",
        "files": [{"filename": "work.md", "content": "my work"}],
    }


def test_quiz_answers_go_to_the_quiz_assignment(api):
    api.submit(cookie(), {**GOOD, "kind": "quiz", "content": "1. q\na"})
    sent = api.calls[-1][1]
    assert sent["assignment_id"] == "alice_1_csc_2_lab_3-quiz"
    assert sent["files"][0]["filename"] == "answers.md"


@pytest.mark.parametrize("header", ["", "adfel_session=a.b.c", cookie(secret="other"), cookie(exp=time.time() - 5)])
def test_a_missing_forged_or_expired_session_is_401_and_calls_nothing(api, header):
    assert api.submit(header, GOOD)[0] == 401
    assert api.calls == []


def test_the_student_cannot_choose_whose_work_it_is(api):
    api.submit(cookie("sam@calpoly.edu"), {**GOOD, "student_email": "someone-else@calpoly.edu"})
    assert api.calls[-1][1]["student_email"] == "sam@calpoly.edu"


def test_it_is_off_until_both_settings_exist(api):
    api.ASSESSMENT_URL = ""
    assert api.submit(cookie(), GOOD)[0] == 503
    assert api.calls == []


@pytest.mark.parametrize("change", [{"key": ""}, {"key": 5}, {"kind": "exam"}, {"content": 7}, {"content": "  \n"}])
def test_bad_requests_are_400_and_call_nothing(api, change):
    assert api.submit(cookie(), {**GOOD, **change})[0] == 400
    assert api.calls == []


def test_content_that_is_too_long_is_413(api):
    assert api.submit(cookie(), {**GOOD, "content": "x" * 40_001})[0] == 413


def test_a_wrong_lab_key_is_reported_and_nothing_is_stored(api):
    api.lab_reply = (404, {"error": "No lab matches that key. Check it with your instructor."})
    status, body = api.submit(cookie(), GOOD)
    assert (status, "No lab matches" in body["error"]) == (404, True)
    assert len(api.calls) == 1  # never reached the Assessment Agent


def test_a_lab_that_is_not_sent_for_grading_is_explained(api):
    api.submit_reply = (404, {"error": "Your instructor has not sent this lab for grading yet."})
    assert api.submit(cookie(), GOOD) == (404, {"error": "Your instructor has not sent this lab for grading yet."})


def test_a_secret_mismatch_is_a_server_problem_not_a_sign_in_problem(api):
    api.submit_reply = (401, {"error": "Not allowed"})
    assert api.submit(cookie(), GOOD)[0] == 502
