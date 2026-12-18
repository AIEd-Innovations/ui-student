"""Vercel serverless function — POST /api/results

A student's own submissions for the lab they have open, and, once the instructor releases them, their grades and
feedback. Like api/submit.py it checks the sign-in (the email comes from the session cookie, never from the
browser), re-checks the lab key with the Curriculum Designer, and asks the Assessment Agent with a shared secret.

Request JSON:  {"key": "instructor_id course_id lab_id quiz_id"}
Response JSON: {"lab": [attempt, ...], "quiz": [attempt, ...]}, each attempt
               {"attempt", "submitted_at", "state": "waiting" | "in_review" | "released", ...grade when released}
               or {"error": "..."} with a status code the page can show.

Uses ASSESSMENT_URL and STUDENT_SERVICE_TOKEN, as api/submit.py does; without them it answers 503.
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


def results(cookie_header: str, payload: dict) -> tuple[int, dict]:
    """(status, body) for the browser, so it can be tested without a server."""
    email = student_email(cookie_header)
    if not email:
        return 401, {"error": "unauthorized"}
    if not ASSESSMENT_URL or not STUDENT_SERVICE_TOKEN:
        return 503, {"error": "Grades are not set up yet. Ask your instructor."}
    key = payload.get("key")
    if not isinstance(key, str) or not key.strip():
        return 400, {"error": "Open your lab first."}

    status, lab = _post(f"{CURRICULUM_URL.rstrip('/')}/student/lab", {"key": key})
    if status != 200:
        return status, {"error": lab.get("error", "That lab could not be opened.")}
    out: dict = {}
    for name, suffix in (("lab", ""), ("quiz", "-quiz")):
        status, found = _post(
            f"{ASSESSMENT_URL.rstrip('/')}/student/results",
            {"course_id": lab["course_id"], "assignment_id": f"{lab['lab_id']}{suffix}", "student_email": email},
            {"X-Service-Token": STUDENT_SERVICE_TOKEN},
        )
        if status == 200:
            out[name] = found.get("attempts", [])
        elif status == 401:
            return 502, {"error": "That could not be loaded. Try again later."}   # the two deployments disagree about the secret
        else:
            out[name] = []   # most often: the lab has not been sent for grading, so there is nothing yet
    return 200, out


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
            self._json({"error": "Open your lab first."}, 400)
            return
        status, body = results(self.headers.get("Cookie", ""), payload)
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
