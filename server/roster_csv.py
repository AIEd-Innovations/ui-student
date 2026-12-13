"""Parse an instructor-uploaded roster CSV for bulk enrollment.

Pure module: bytes in, rows + per-line errors out. No store or FastAPI
imports, so the parsing rules are testable on their own.

Expected format: a header row with an ``email`` column (required) and an
optional ``name`` column. Header matching is case-insensitive, column order
doesn't matter, and extra columns are ignored, so most exported spreadsheets
work as long as they include an email column::

    email,name
    jdoe@calpoly.edu,Jane Doe
    asmith@calpoly.edu,Alex Smith

Canvas's built-in roster export (Course Analytics > Reports > Class Roster
> Run Report, downloaded as ``roster MM-DD-YYYY.csv``) works as-is: its
columns are ``Student Name, Student ID, Student SIS ID, Email, Section
Name``, so ``Email`` and ``Student Name`` are picked up and the rest is
ignored. A student listed once per section (e.g. lecture + lab) is
enrolled once; repeat rows for the same email are skipped silently.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

MAX_ROSTER_BYTES = 1024 * 1024  # 1 MiB is far more than any class roster
MAX_ROSTER_ROWS = 1000

_EMAIL_HEADERS = ("email", "e-mail", "email address")
_NAME_HEADERS = ("name", "full name", "student name")
# Intentionally loose: one @, no whitespace, a dot in the domain. The real
# check is the student signing in via SSO later.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RosterFormatError(ValueError):
    """The file as a whole can't be used (encoding, header, size)."""


@dataclass
class RosterRow:
    line: int  # 1-based line number in the file, for error messages
    email: str
    name: str = ""


@dataclass
class RosterParseResult:
    rows: list[RosterRow] = field(default_factory=list)
    # (line, raw email value, reason) for rows that were skipped
    errors: list[tuple[int, str, str]] = field(default_factory=list)


def parse_roster(data: bytes) -> RosterParseResult:
    if len(data) > MAX_ROSTER_BYTES:
        raise RosterFormatError(
            f"File is larger than {MAX_ROSTER_BYTES // 1024} KB"
        )
    try:
        # utf-8-sig strips the BOM Excel adds when saving "CSV UTF-8".
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RosterFormatError("File must be UTF-8 encoded CSV") from None

    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if not header or not any(h.strip() for h in header):
        raise RosterFormatError("File is empty or has no header row")

    normalized = [h.strip().lower() for h in header]
    email_idx = _find_column(normalized, _EMAIL_HEADERS)
    if email_idx is None:
        raise RosterFormatError(
            "Header row must include an 'email' column "
            f"(found: {', '.join(h.strip() for h in header if h.strip())})"
        )
    name_idx = _find_column(normalized, _NAME_HEADERS)

    result = RosterParseResult()
    seen: set[str] = set()
    data_rows = 0
    for record in reader:
        line = reader.line_num
        if not any(cell.strip() for cell in record):
            continue  # blank line
        data_rows += 1
        if data_rows > MAX_ROSTER_ROWS:
            raise RosterFormatError(
                f"File has more than {MAX_ROSTER_ROWS} rows; split it up"
            )

        raw_email = record[email_idx].strip() if email_idx < len(record) else ""
        name = (
            record[name_idx].strip()
            if name_idx is not None and name_idx < len(record)
            else ""
        )
        if not raw_email:
            result.errors.append((line, raw_email, "Missing email"))
            continue
        email = raw_email.lower()
        if not _EMAIL_RE.match(email):
            result.errors.append((line, raw_email, "Invalid email address"))
            continue
        if email in seen:
            # Same student on another row (e.g. listed under each of their
            # sections in a Canvas export). Not an error: they're enrolled once.
            continue
        seen.add(email)
        result.rows.append(RosterRow(line=line, email=email, name=name))

    return result


def _find_column(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    for candidate in candidates:
        if candidate in headers:
            return headers.index(candidate)
    return None
