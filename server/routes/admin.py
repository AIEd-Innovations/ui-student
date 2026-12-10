"""Admin / multi-tenant CRUD routes.

* ``/admin/users``  — admin-only user lifecycle.
* ``/admin/courses`` — instructor-owned course lifecycle. Course creation
  side-effects provision per-course resources (blob container).
  Course deletion tears them down.
* ``/admin/courses/{cid}/enroll`` — instructor adds a student by email.
  If the email isn't on the system yet, a placeholder ``student`` row is
  created with ``sso_subject=NULL`` — it binds on first SSO login.
* ``/admin/courses/{cid}/enroll/csv`` — same, for a whole roster CSV
  (format in ``server/roster_csv.py``). Per-row results; one bad row
  doesn't fail the upload.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request, UploadFile

from agentic_system.store import SystemStore
from server.system_store import user_system_store
from server.auth import (
    AuthedUser,
    require_admin,
    require_course_instructor,
    require_instructor,
)
from server.roster_csv import (
    MAX_ROSTER_BYTES,
    RosterFormatError,
    parse_roster,
)
from server.provisioning import (
    create_course_resources,
    delete_course_resources,
    derive_resource_names,
)
from server.schemas import (
    BulkEnrollResponse,
    BulkEnrollRowError,
    CourseCreate,
    CourseDeleteResponse,
    CourseOut,
    CoursePatch,
    EnrollRequest,
    EnrollmentOut,
    UserCreate,
    UserOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])


# ============================================================ users
@router.post("/users", response_model=UserOut, status_code=201)
async def create_user(
    body: UserCreate,
    request: Request,
    user: AuthedUser = Depends(require_admin),
):
    store: SystemStore = user_system_store(request, user)
    if store.get_user_by_email(body.email) is not None:
        raise HTTPException(status_code=409, detail="Email already registered")
    row = {
        "id": str(uuid.uuid4()),
        "email": body.email,
        "name": body.name,
        "sso_subject": None,
        "role": body.role,
        "created_at": _now_iso(),
    }
    store.insert_user(row)
    return _user_out(row)


@router.get("/users", response_model=list[UserOut])
async def list_users(
    request: Request,
    user: AuthedUser = Depends(require_admin),
):
    store: SystemStore = user_system_store(request, user)
    return [_user_out(u) for u in store.list_users()]


@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(
    user_id: str,
    request: Request,
    user: AuthedUser = Depends(require_admin),
):
    store: SystemStore = user_system_store(request, user)
    row = store.get_user(user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    return _user_out(row)


@router.delete("/users/{user_id}", status_code=204)
async def delete_user(
    user_id: str,
    request: Request,
    user: AuthedUser = Depends(require_admin),
):
    store: SystemStore = user_system_store(request, user)
    if store.get_user(user_id) is None:
        raise HTTPException(status_code=404, detail="User not found")
    store.delete_user(user_id)


# ============================================================ courses
@router.post("/courses", response_model=CourseOut, status_code=201)
async def create_course(
    body: CourseCreate,
    request: Request,
    user: AuthedUser = Depends(require_instructor),
):
    store: SystemStore = user_system_store(request, user)

    course_id = str(uuid.uuid4())
    names = derive_resource_names(
        course_id,
        overrides={
            "blob_container_name": body.blob_container_name,
            "search_index_name": body.search_index_name,
            "search_indexer_name": body.search_indexer_name,
            "search_datasource_name": body.search_datasource_name,
        },
    )

    row = {
        "id": course_id,
        "name": body.name,
        "instructor_id": user.id,
        "blob_container_name": names["blob_container_name"],
        "search_index_name": names["search_index_name"],
        "search_indexer_name": names["search_indexer_name"],
        "search_datasource_name": names["search_datasource_name"],
        "created_at": _now_iso(),
    }

    cfg = request.app.state.config
    try:
        await asyncio.to_thread(create_course_resources, cfg, row)
    except Exception as e:
        logger.exception("Course resource provisioning failed for %s", course_id)
        raise HTTPException(status_code=502, detail=f"Resource provisioning failed: {e}")

    try:
        store.insert_course(row)
    except Exception:
        logger.exception("Insert course row failed for %s; rolling back blob container", course_id)
        try:
            await asyncio.to_thread(delete_course_resources, cfg, row, cfg.data_root)
        except Exception:  # pragma: no cover
            logger.exception("Rollback of blob container failed for %s", course_id)
        raise

    # Eagerly build the MongoDB harness files so configuration errors
    # surface here instead of on the first student turn.
    request.app.state.harnesses.get_or_create(course_id, row)

    return _course_out(row)


@router.get("/courses", response_model=list[CourseOut])
async def list_courses(
    request: Request,
    user: AuthedUser = Depends(require_instructor),
):
    store: SystemStore = user_system_store(request, user)
    if user.role == "admin":
        rows = store.list_courses()
    else:
        rows = store.list_courses(instructor_id=user.id)
    return [_course_out(r) for r in rows]


@router.get("/courses/{course_id}", response_model=CourseOut)
async def get_course(
    course_id: str,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    _, course = pair
    return _course_out(course)


@router.patch("/courses/{course_id}", response_model=CourseOut)
async def patch_course(
    course_id: str,
    body: CoursePatch,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    user, course = pair
    store: SystemStore = user_system_store(request, user)

    patch: dict = {}
    if body.name is not None:
        patch["name"] = body.name
    if patch:
        store.update_course(course_id, patch)
        course = store.get_course(course_id) or course
    return _course_out(course)


@router.delete("/courses/{course_id}", response_model=CourseDeleteResponse)
async def delete_course(
    course_id: str,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    user, course = pair
    store: SystemStore = user_system_store(request, user)

    request.app.state.harnesses.evict(course_id)

    cfg = request.app.state.config
    leftover = await asyncio.to_thread(delete_course_resources, cfg, course, cfg.data_root)
    store.delete_course(course_id)

    return CourseDeleteResponse(id=course_id, leftover_resources=leftover)


# ============================================================ enrollments
@router.post(
    "/courses/{course_id}/enroll",
    response_model=EnrollmentOut,
    status_code=201,
)
async def enroll_student(
    course_id: str,
    body: EnrollRequest,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    instructor, _course = pair
    store: SystemStore = user_system_store(request, instructor)

    student, _created = _get_or_create_student(store, body.email, body.name)

    enrolled_at = _now_iso()
    store.insert_enrollment(course_id, student["id"], enrolled_at)
    return EnrollmentOut(
        course_id=course_id,
        user=_user_out(student),
        enrolled_at=enrolled_at,
    )


@router.post(
    "/courses/{course_id}/enroll/csv",
    response_model=BulkEnrollResponse,
)
async def bulk_enroll_csv(
    course_id: str,
    file: UploadFile,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    """Enroll every student in an uploaded roster CSV.

    Returns 400 if the file as a whole is unusable (encoding, missing
    email header, too large). Otherwise returns 200 with per-row outcomes;
    invalid or failing rows land in ``errors`` and the rest still enroll.
    Re-uploading the same roster is safe: existing enrollments are
    reported as ``already_enrolled``.
    """
    instructor, _course = pair
    store: SystemStore = user_system_store(request, instructor)

    # Read one byte past the cap so oversize files are rejected without
    # buffering an arbitrarily large upload.
    data = await file.read(MAX_ROSTER_BYTES + 1)
    try:
        parsed = parse_roster(data)
    except RosterFormatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    # Store calls are sync; run the loop off the event loop thread.
    result = await asyncio.to_thread(
        _enroll_rows, store, course_id, parsed.rows
    )
    result.errors = [
        BulkEnrollRowError(line=line, email=email, detail=detail)
        for line, email, detail in parsed.errors
    ] + result.errors
    result.errors.sort(key=lambda e: e.line)
    logger.info(
        "Bulk enroll into %s by %s: %d enrolled, %d already, %d errors",
        course_id, instructor.id, len(result.enrolled),
        len(result.already_enrolled), len(result.errors),
    )
    return result


def _enroll_rows(store: SystemStore, course_id: str, rows) -> BulkEnrollResponse:
    result = BulkEnrollResponse(
        course_id=course_id,
        enrolled=[], already_enrolled=[], created_users=[], errors=[],
    )
    for row in rows:
        try:
            student, created = _get_or_create_student(store, row.email, row.name)
            if store.is_enrolled(course_id, student["id"]):
                result.already_enrolled.append(row.email)
                continue
            store.insert_enrollment(course_id, student["id"], _now_iso())
            result.enrolled.append(row.email)
            if created:
                result.created_users.append(row.email)
        except Exception:
            logger.exception("Bulk enroll failed for %s (line %d)", row.email, row.line)
            result.errors.append(
                BulkEnrollRowError(
                    line=row.line, email=row.email, detail="Could not enroll this student"
                )
            )
    return result


@router.get(
    "/courses/{course_id}/enrollments",
    response_model=list[UserOut],
)
async def list_enrollments(
    course_id: str,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    instructor, _course = pair
    store: SystemStore = user_system_store(request, instructor)
    return [_user_out(u) for u in store.list_enrolled_users(course_id)]


@router.delete(
    "/courses/{course_id}/enrollments/{user_id}",
    status_code=204,
)
async def unenroll_student(
    course_id: str,
    user_id: str,
    request: Request,
    pair: tuple = Depends(require_course_instructor),
):
    instructor, _course = pair
    store: SystemStore = user_system_store(request, instructor)

    if not store.is_enrolled(course_id, user_id):
        raise HTTPException(status_code=404, detail="Enrollment not found")
    store.delete_enrollment(course_id, user_id)


# ----------------------------------------------------------- helpers
def _get_or_create_student(
    store: SystemStore, email: str, name: str
) -> tuple[dict, bool]:
    """Look up a user by email, creating a placeholder student if absent.

    Placeholder rows have ``sso_subject=None`` and bind on first SSO login.
    Returns ``(user_row, created)``.
    """
    student = store.get_user_by_email(email)
    if student is not None:
        return student, False
    student = {
        "id": str(uuid.uuid4()),
        "email": email,
        "name": name,
        "sso_subject": None,
        "role": "student",
        "created_at": _now_iso(),
    }
    store.insert_user(student)
    logger.info("Created placeholder student %s on enrollment", email)
    return student, True


def _user_out(row: dict) -> UserOut:
    return UserOut(
        id=row["id"],
        email=row["email"],
        name=row.get("name", ""),
        role=row["role"],
        sso_subject=row.get("sso_subject"),
        created_at=row["created_at"],
    )


def _course_out(row: dict) -> CourseOut:
    return CourseOut(
        id=row["id"],
        name=row["name"],
        instructor_id=row["instructor_id"],
        blob_container_name=row["blob_container_name"],
        search_index_name=row["search_index_name"],
        search_indexer_name=row["search_indexer_name"],
        search_datasource_name=row["search_datasource_name"],
        created_at=row["created_at"],
    )


def _now_iso() -> str:
    return _dt.datetime.utcnow().isoformat() + "Z"
