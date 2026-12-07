import copy
import threading
from datetime import UTC, datetime

from dwg.domain.dsl import WorkflowDSLModel
from dwg.domain.errors import (
    ConcurrencyConflictError,
    IdempotencyConflictError,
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
        self._idempotency: dict[tuple[str, str], dict] = {}
        self._lock = threading.RLock()

    def create(
        self,
        session: SessionState,
        execution_event: dict | None = None,
        idempotency: dict | None = None,
    ) -> dict | None:
        with self._lock:
            replay = self._find_idempotency(idempotency)
            if replay is not None:
                return replay
            self._sessions[session.session_id] = copy.deepcopy(session)
            if execution_event is not None:
                self._execution_events.append(copy.deepcopy({"session_id": session.session_id, **execution_event}))
            self._store_idempotency(idempotency)
            return None

    def get(self, session_id: str) -> SessionState | None:
        with self._lock:
            session = self._sessions.get(session_id)
            return copy.deepcopy(session) if session else None

    def update(
        self,
        session: SessionState,
        expected_version: int,
        submission: dict | None = None,
        execution_event: dict | None = None,
        idempotency: dict | None = None,
    ) -> dict | None:
        with self._lock:
            replay = self._find_idempotency(idempotency)
            if replay is not None:
                return replay
            current = self._sessions.get(session.session_id)
            if not current:
                raise SessionNotFoundError(session.session_id)

            if current.row_version != expected_version:
                raise ConcurrencyConflictError(
                    session_id=session.session_id,
                    expected_version=expected_version,
                    actual_version=current.row_version,
                )

            updated_session = copy.deepcopy(session)
            updated_session.row_version = expected_version + 1
            self._sessions[session.session_id] = updated_session
            if submission is not None:
                self._submissions.append(copy.deepcopy({"session_id": session.session_id, **submission}))
            if execution_event is not None:
                self._execution_events.append(copy.deepcopy({"session_id": session.session_id, **execution_event}))
            self._store_idempotency(idempotency)
            session.row_version = expected_version + 1
            return None

    def get_idempotency(self, scope: str, key: str, request_hash: str) -> dict | None:
        with self._lock:
            identity = (scope, key)
            row = self._idempotency.get(identity)
            if row is None:
                return None
            if row["expires_at"] <= datetime.now(UTC):
                del self._idempotency[identity]
                return None
            if row["request_hash"] != request_hash:
                raise IdempotencyConflictError(scope, key)
            return copy.deepcopy(row["response_body"])

    def _find_idempotency(self, request: dict | None) -> dict | None:
        if request is None:
            return None
        return self.get_idempotency(request["scope"], request["key"], request["request_hash"])

    def _store_idempotency(self, request: dict | None) -> None:
        if request is not None:
            self._idempotency[(request["scope"], request["key"])] = copy.deepcopy(
                {
                    "request_hash": request["request_hash"],
                    "response_body": request["response_body"],
                    "expires_at": request["expires_at"],
                }
            )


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
