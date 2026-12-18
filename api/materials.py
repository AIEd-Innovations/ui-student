"""Vercel serverless function — POST /api/materials

The lecture material the instructor shared with this lab's students: the text of each shared file. The
Curriculum Designer decides what a student may see (only shared files, and only for an approved lab); this
only checks that the student is signed in and passes the key on. The page searches the text in the
browser, so only the few pieces that match a question are ever sent to the tutor.

Request JSON:  {"key": "instructor_id course_id lab_id quiz_id"}
Response JSON: {"lab_id": ..., "files": [{"file_id", "filename", "text"}], "truncated": false}, or
               {"error": "..."} with the Curriculum Designer's status code.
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
_SESSION_COOKIE = "adfel_session"
_MAX_PAYLOAD = 4 * 1024


# ---- session check (stdlib only, mirrors api/me.py) --------------------------

def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _signed_in(cookie_header: str) -> bool:
    token = ""
    for part in cookie_header.split(";"):
        name, _, value = part.strip().partition("=")
        if name.strip() == _SESSION_COOKIE:
            token = value.strip()
    parts = token.split(".")
    if not SESSION_JWT_SECRET or len(parts) != 3:
        return False
    header, payload, signature = parts
    expected = _b64url(
        hmac.new(SESSION_JWT_SECRET.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    )
    try:
        if not hmac.compare_digest(signature, expected):
            return False
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return claims.get("exp", 0) >= time.time()
    except Exception:
        return False


# ---- the lecture material -----------------------------------------------------------------

def fetch_materials(key: str) -> tuple[int, dict]:
    """(status, body) for the browser."""
    request = urllib.request.Request(
        f"{CURRICULUM_URL.rstrip('/')}/student/materials",
        data=json.dumps({"key": key}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read())["error"]["message"]
        except Exception:
            message = "The lecture notes could not be loaded."
        return exc.code, {"error": message}
    except Exception:
        return 502, {"error": "The lab service could not be reached. Try again in a moment."}


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if not _signed_in(self.headers.get("Cookie", "")):
            self._json({"error": "unauthorized"}, 401)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= _MAX_PAYLOAD:
                raise ValueError
            key = json.loads(self.rfile.read(length))["key"]
            if not isinstance(key, str) or not key.strip():
                raise ValueError
        except (ValueError, TypeError, KeyError):
            self._json({"error": "Paste the lab key from your instructor."}, 400)
            return
        status, body = fetch_materials(key)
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
