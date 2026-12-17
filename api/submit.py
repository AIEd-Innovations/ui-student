"""Vercel serverless function — POST /api/submit

Hands the student's lab work or quiz answers in to the instructor. The student page has no database access, so this
function does three things and nothing else:

1. checks that the student is signed in (the session cookie) and takes their email from it,
2. checks the lab key with the Curriculum Designer, which also says which course and lab it is for, and
3. passes the work to the Assessment Agent, which stores it, with a shared secret in `X-Service-Token`.

Request JSON:  {"key": "instructor_id course_id lab_id quiz_id", "kind": "lab" | "quiz", "content": "..."}
Response JSON: {"attempt": 1, "submitted_at": "..."}, or {"error": "..."} with a status code the page can show.

Set ASSESSMENT_URL (the Assessment Agent) and STUDENT_SERVICE_TOKEN (the same secret the Assessment Agent has).
Without them the function answers 503 and nothing is sent.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

SESSION_JWT_SECRET = os.environ.get("SESSION_JWT_SECRET", "")
CURRICULUM_URL = os.environ.get("CURRICULUM_URL", "https://curriculum-designer-virid.vercel.app")
ASSESSMENT_URL = os.environ.get("ASSESSMENT_URL", "")
STUDENT_SERVICE_TOKEN = os.environ.get("STUDENT_SERVICE_TOKEN", "")
_SESSION_COOKIE = "adfel_session"
_MAX_PAYLOAD = 64 * 1024
_MAX_CONTENT = 40_000  # the Assessment Agent grades at most MAX_SUBMISSION_CHARS (60,000) of a submission
_FILES = {"lab": ("work.md", ""), "quiz": ("answers.md", "-quiz")}  # kind -> (file name, assignment id suffix)


# ---- session (stdlib only, mirrors api/me.py) --------------------------------

def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def student_email(cookie_header: str) -> str | None:
    """The signed-in student's email, or None when the session is missing, forged or expired."""
    token = ""
    for part in cookie_header.split(";"):
        name, _, value = part.strip().partition("=")
        if name.strip() == _SESSION_COOKIE:
            token = value.strip()
    parts = token.split(".")
    if not SESSION_JWT_SECRET or len(parts) != 3:
        return None
    header, payload, signature = parts
    expected = _b64url(hmac.new(SESSION_JWT_SECRET.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
    try:
        if not hmac.compare_digest(signature, expected):
            return None
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if claims.get("exp", 0) < time.time():
            return None
        email = str(claims.get("email") or "").strip().lower()
        return email or None
    except Exception:
        return None


# ---- the two services --------------------------------------------------------

def _post(url: str, body: dict, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            raw = json.loads(exc.read())
            detail = raw.get("error", {}).get("message") if isinstance(raw.get("error"), dict) else raw.get("detail")
        except Exception:
            detail = None
        return exc.code, {"error": detail if isinstance(detail, str) else "That could not be done."}
    except Exception:
        return 502, {"error": "The service could not be reached. Try again in a moment."}


def submit(cookie_header: str, payload: dict) -> tuple[int, dict]:
    """(status, body) for the browser. Everything the function does, so it can be tested without a server."""
    email = student_email(cookie_header)
    if not email:
        return 401, {"error": "unauthorized"}
    if not ASSESSMENT_URL or not STUDENT_SERVICE_TOKEN:
        return 503, {"error": "Handing work in is not set up yet. Ask your instructor."}

    key, kind, content = payload.get("key"), payload.get("kind"), payload.get("content")
    if not isinstance(key, str) or not key.strip() or kind not in _FILES or not isinstance(content, str):
        return 400, {"error": "Open your lab first, then submit."}
    if not content.strip():
        return 400, {"error": "There is nothing to submit yet."}
    if len(content) > _MAX_CONTENT:
        return 413, {"error": "That is too long to submit."}

    # The key proves the student was given this lab, and says which course and lab it is.
    status, lab = _post(f"{CURRICULUM_URL.rstrip('/')}/student/lab", {"key": key})
    if status != 200:
        return status, {"error": lab.get("error", "That lab could not be opened.")}
    filename, suffix = _FILES[kind]
    status, stored = _post(
        f"{ASSESSMENT_URL.rstrip('/')}/student/submit",
        {
            "course_id": lab["course_id"],
            "assignment_id": f"{lab['lab_id']}{suffix}",
            "student_email": email,
            "files": [{"filename": filename, "content": content}],
        },
        {"X-Service-Token": STUDENT_SERVICE_TOKEN},
    )
    if status != 201 and status != 200:
        # 401 here means the two deployments disagree about the secret: not the student's fault or sign-in.
        return (502 if status == 401 else status), {"error": stored.get("error", "That could not be submitted.")}
    return 201, {"attempt": stored.get("attempt"), "submitted_at": stored.get("submitted_at")}


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= _MAX_PAYLOAD:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, TypeError):
            self._json({"error": "Open your lab first, then submit."}, 400)
            return
        status, body = submit(self.headers.get("Cookie", ""), payload)
        self._json(body, status)

    def _json(self, data: dict, status: int) -> None:
        payload = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args) -> None:
        pass
