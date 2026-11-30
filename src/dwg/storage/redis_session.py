import copy
from datetime import datetime
from typing import Any

from dwg.domain.dsl import WorkflowDSLModel
from dwg.domain.errors import (
    ConcurrencyConflictError,
    SessionNotFoundError,
    WorkflowVersionNotFoundError,
)
from dwg.engine.workflow_types import SessionState
from dwg.storage.repositories.interfaces import SessionRepository, WorkflowRepository


class InMemorySessionRepository(SessionRepository):
    def __init__(self):
        self._sessions: dict[str, SessionState] = {}
        self._submissions: list[dict] = []
        self._execution_events: list[dict] = []
        self._idempotency: dict[str, dict] = {}

    def create(self, session: SessionState, execution_event: dict | None = None) -> None:
        # Deepcopy simulates serializing to external storage
        self._sessions[session.session_id] = copy.deepcopy(session)
        if execution_event is not None:
            self._execution_events.append(copy.deepcopy({"session_id": session.session_id, **execution_event}))

    def persist_idempotency(
        self,
        key: str,
        scope: str,
        session_id: str | None,
        response_status: int,
        response_body: dict[str, Any],
        expires_at: datetime,
    ) -> None:
        self._idempotency[key] = copy.deepcopy(
            {
                "scope": scope,
                "session_id": session_id,
                "response_status": response_status,
                "response_body": response_body,
                "expires_at": expires_at,
            }
        )

    def get(self, session_id: str) -> SessionState | None:
        session = self._sessions.get(session_id)
        return copy.deepcopy(session) if session else None

    def update(
        self,
        session: SessionState,
        expected_version: int,
        submission: dict | None = None,
        execution_event: dict | None = None,
    ) -> None:
        current = self._sessions.get(session.session_id)
        if not current:
            raise SessionNotFoundError(session.session_id)

        # Optimistic locking check
        if current.row_version != expected_version:
            raise ConcurrencyConflictError(
                session_id=session.session_id,
                expected_version=expected_version,
                actual_version=current.row_version,
            )

        # Increment version on atomic write
        updated_session = copy.deepcopy(session)
        updated_session.row_version = expected_version + 1
        self._sessions[session.session_id] = updated_session
        if submission is not None:
            self._submissions.append(copy.deepcopy({"session_id": session.session_id, **submission}))
        if execution_event is not None:
            self._execution_events.append(copy.deepcopy({"session_id": session.session_id, **execution_event}))


class InMemoryWorkflowRepository(WorkflowRepository):
    def __init__(self):
        self._definitions: dict[str, WorkflowDSLModel] = {}

    def get_version(self, version_id: str) -> WorkflowDSLModel | None:
        definition = self._definitions.get(version_id)
        if not definition:
            raise WorkflowVersionNotFoundError(version_id)
        return copy.deepcopy(definition)

    def save_version(self, version_id: str, definition: WorkflowDSLModel) -> None:
        self._definitions[version_id] = copy.deepcopy(definition)
