
"""Helpers for creating role-scoped MongoDB system stores."""

from fastapi import Request

from aied_db import Role, guarded
from aied_db.stores import MongoSystemStore


def system_store_for(request: Request, role: Role, actor_id: str) -> MongoSystemStore:
    """Create a system store with permissions for one role and actor."""
    mongo_db = request.app.state.mongo_db
    db = guarded(mongo_db, role, actor_id=actor_id)
    return MongoSystemStore(db)


def user_system_store(request: Request, user) -> MongoSystemStore:
    """Create a system store scoped to the authenticated user's role.

    Unlike the previous SQLite implementation, MongoDB enforces role-based permissions at the database level. Each authenticated user's operations must therefore use a store backed by a role-scoped database handle."""
    return system_store_for(request, Role(user.role), user.id)
