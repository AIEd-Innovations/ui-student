"""Lazy per-course `LabHarness` cache.

The server holds one ``HarnessRegistry`` and asks it for a harness whenever
a request is scoped to a course (e.g. ``POST /api/v1/courses/{id}/sessions``).
Each entry is constructed once and cached. Participant and guardian data are stored in MongoDB scoped by course_id.
Azure AI Search index name, derived from the base ``SystemConfig`` via
``dataclasses.replace`` (no env reads here — that rule still belongs to
``SystemConfig.from_env``).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Optional

from aied_db.stores import MongoGuardianStore, MongoParticipantStore

from agentic_system import LabHarness, SystemConfig

logger = logging.getLogger(__name__)


class HarnessRegistry:
    """Thread-safe cache: course_id → LabHarness."""

    def __init__(self, *, base_config: SystemConfig, participant_db, guardian_db,) -> None:
        self._base = base_config
        self._participant_db = participant_db
        self._guardian_db = guardian_db
        self._cache: dict[str, LabHarness] = {}
        self._lock = threading.Lock()

    def get_or_create(self, course_id: str, course: dict) -> LabHarness:
        with self._lock:
            cached = self._cache.get(course_id)
            if cached is not None:
                return cached
            harness = self._build_for_course(course_id, course)
            self._cache[course_id] = harness
            return harness

    def evict(self, course_id: str) -> None:
        with self._lock:
            self._cache.pop(course_id, None)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def _build_for_course(self, course_id: str, course: dict) -> LabHarness:

        per_course_cfg = replace(
            self._base,
            course_id=course_id,
            azure_search_index=course.get("search_index_name", self._base.azure_search_index),
            azure_search_indexer_name=course.get(
                "search_indexer_name", self._base.azure_search_indexer_name
            ),
            azure_blob_container=course.get(
                "blob_container_name", self._base.azure_blob_container
            ),
        )


        logger.info(
            "Building LabHarness for course %s (kb_index=%s container=%s)",
            course_id,
            per_course_cfg.azure_search_index or "<none>",
            per_course_cfg.azure_blob_container or "<none>",
        )

        participant_store = MongoParticipantStore(self._participant_db, course_id=course_id)
        guardian_store = MongoGuardianStore(self._guardian_db, course_id=course_id)

        return LabHarness.build(config=per_course_cfg,
                                participant_store=participant_store,
                                guardian_store=guardian_store)

    # ----- helpers for routes -----------------------------------------------
    def peek(self, course_id: str) -> Optional[LabHarness]:
        with self._lock:
            return self._cache.get(course_id)
