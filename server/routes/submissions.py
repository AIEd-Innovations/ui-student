"""Student submission routes.

Students submit work and view their own past submissions and grades.
All reads are automatically scoped to the authenticated student via
the Role.STUDENT guard — the repo enforces it at the DB layer regardless
of what student_id the route passes.

Routes:
  POST   /courses/{cid}/assignments/{aid}/submit   submit work
  GET    /courses/{cid}/submissions                list own submissions
  GET    /courses/{cid}/submissions/{sid}          get one submission (with files)
  GET    /courses/{cid}/grades                     list own grades
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from aied_db import Role, guarded
from aied_db.repos import AssessmentRepo, SubmissionRepo
from server.auth import require_course_member
from server.schemas import SubmitRequest

logger = logging.getLogger(__name__)
router = APIRouter(tags=["submissions"])


def _submission_repo(request: Request, course_id: str, user) -> SubmissionRepo:
    db = guarded(request.app.state.mongo_db, Role.STUDENT, actor_id=user.id)
    return SubmissionRepo(db, course_id=course_id)


def _assessment_repo(request: Request, course_id: str, user) -> AssessmentRepo:
    db = guarded(request.app.state.mongo_db, Role.STUDENT, actor_id=user.id)
    return AssessmentRepo(db, course_id=course_id)


@router.post("/courses/{course_id}/assignments/{assignment_id}/submit", status_code=201)
async def submit_work(
    course_id: str,
    assignment_id: str,
    body: SubmitRequest,
    request: Request,
    pair: tuple = Depends(require_course_member),
):
    user, course = pair
    repo = _submission_repo(request, course["id"], user)
    try:
        row = await asyncio.to_thread(
            repo.submit,
            assignment_id,
            [f.model_dump() for f in body.files],
            student_id=user.id,
            comment=body.comment,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return row


@router.get("/courses/{course_id}/submissions")
async def list_submissions(
    course_id: str,
    request: Request,
    assignment_id: Optional[str] = None,
    pair: tuple = Depends(require_course_member),
):
    user, course = pair
    repo = _submission_repo(request, course["id"], user)
    return await asyncio.to_thread(
        repo.list_submissions,
        student_id=user.id,
        assignment_id=assignment_id,
    )


@router.get("/courses/{course_id}/submissions/{submission_id}")
async def get_submission(
    course_id: str,
    submission_id: str,
    request: Request,
    pair: tuple = Depends(require_course_member),
):
    user, course = pair
    repo = _submission_repo(request, course["id"], user)
    row = await asyncio.to_thread(repo.get_submission, submission_id, student_id=user.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    return row


@router.get("/courses/{course_id}/grades")
async def list_grades(
    course_id: str,
    request: Request,
    assignment_id: Optional[str] = None,
    pair: tuple = Depends(require_course_member),
):
    user, course = pair
    repo = _assessment_repo(request, course["id"], user)
    return await asyncio.to_thread(
        repo.list_results,
        student_id=user.id,
        assignment_id=assignment_id,
    )
