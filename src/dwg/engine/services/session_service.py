import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from dwg.domain.dsl import WorkflowDSLModel
from dwg.domain.errors import (
    SessionNotFoundError,
    SessionTerminatedError,
    WorkflowVersionNotFoundError,
)
from dwg.engine.state_machine import WorkflowEngine
from dwg.engine.workflow_types import EngineResult, SessionState
from dwg.storage.repositories.interfaces import SessionRepository, WorkflowRepository


class SessionService:
    IDEMPOTENCY_TTL = timedelta(hours=24)

    def __init__(
        self,
        engine: WorkflowEngine,
        session_repository: SessionRepository,
        workflow_repository: WorkflowRepository,
    ):
        self.engine = engine
        self.sessions = session_repository
        self.workflows = workflow_repository

    def start(
        self,
        definition: WorkflowDSLModel,
        session_id: str | None,
        version_id: str,
        idempotency_key: str | None = None,
        idempotency_scope: str = "rest.sessions.start",
        request_context: dict[str, Any] | None = None,
    ) -> EngineResult:
        """Starts a new session, registers its pinned version, and persists initial state."""
        request_hash = self._request_hash(
            {
                "version_id": version_id,
                "requested_session_id": session_id,
                "context": request_context or {},
            }
        )
        idempotency = self._idempotency_record(
            idempotency_key,
            idempotency_scope,
            request_hash,
            None,
        )
        if idempotency is not None:
            replay = self.sessions.get_idempotency(
                idempotency_scope,
                idempotency["key"],
                request_hash,
            )
            if replay is not None:
                return self._result_from_payload(replay)

        session_id = session_id or f"sess-{uuid.uuid4().hex[:12]}"
        # 1. Execute engine start
        result = self.engine.start_session(
            definition=definition,
            session_id=session_id,
            version_id=version_id,
        )

        # 2. Persist newly created session
        if idempotency is not None:
            idempotency["response_body"] = self._result_to_payload(result)
            idempotency["session_id"] = session_id
            idempotency["response_status"] = 201
        replay = self.sessions.create(
            result.session,
            execution_event={
                "event_type": "session_started",
                "payload": {"workflow_version_id": version_id},
            },
            idempotency=idempotency,
        )
        if replay is not None:
            return self._result_from_payload(replay)
        return result

    def get_session(self, session_id: str) -> SessionState:
        """Retrieves active session state or raises SessionNotFoundError."""
        session = self.sessions.get(session_id)
        if session is None:
            raise SessionNotFoundError(session_id)
        return session

    def execute(
        self,
        session_id: str,
        input: str,
        idempotency_key: str | None = None,
        idempotency_scope: str | None = None,
        request_context: dict[str, Any] | None = None,
    ) -> EngineResult:
        """Coordinates a single turn of user interaction."""
        scope = idempotency_scope or f"rest.sessions.step:{self._request_hash(session_id)}"
        request_hash = self._request_hash(
            {
                "session_id": session_id,
                "input": input,
                "context": request_context or {},
            }
        )
        idempotency = self._idempotency_record(
            idempotency_key,
            scope,
            request_hash,
            session_id,
        )
        if idempotency is not None:
            replay = self.sessions.get_idempotency(scope, idempotency["key"], request_hash)
            if replay is not None:
                return self._result_from_payload(replay)

        # Load active session
        session = self.get_session(session_id)

        # Guard against executing turns on terminated sessions
        if session.status != "ACTIVE":
            raise SessionTerminatedError(session_id, session.status)

        # Capture expected version before executing for OCC check
        expected_version = session.row_version

        # Resolve the pinned workflow version
        definition = self.workflows.get_version(session.workflow_version_id)
        if definition is None:
            raise WorkflowVersionNotFoundError(session.workflow_version_id)

        # Delegate pure state transition to the Workflow Engine
        result = self.engine.execute_turn(
            definition=definition,
            session=session,
            input=input,
        )

        # Atomically persist updated session
        result.session.row_version = expected_version + 1
        if idempotency is not None:
            idempotency["response_body"] = self._result_to_payload(result)
            idempotency["response_status"] = 422 if result.validation_error is not None else 200
        try:
            replay = self.sessions.update(
                session=result.session,
                expected_version=expected_version,
                submission={
                    "workflow_version_id": session.workflow_version_id,
                    "channel": "rest",
                    "data": {"input": input},
                },
                execution_event={
                    "event_type": "turn_executed",
                    "payload": {
                        "input": input,
                        "current_state_id": result.session.current_state_id,
                        "status": result.session.status,
                        "validation_error": result.validation_error,
                    },
                },
                idempotency=idempotency,
            )
        except Exception:
            result.session.row_version = expected_version
            raise
        if replay is not None:
            return self._result_from_payload(replay)

        # Return latest session state with incremented row_version
        return result

    def cancel(self, session_id: str) -> EngineResult:
        """Explicitly cancels an in-flight session."""
        session = self.get_session(session_id)
        if session.status != "ACTIVE":
            raise SessionTerminatedError(session_id, session.status)

        expected_version = session.row_version
        session.status = "CANCELLED"

        self.sessions.update(
            session=session,
            expected_version=expected_version,
            execution_event={
                "event_type": "session_cancelled",
                "payload": {"previous_status": "ACTIVE"},
            },
        )
        session.row_version = expected_version + 1

        return EngineResult(
            session=session,
            prompt="Session has been cancelled.",
            is_terminal=True,
        )

    @classmethod
    def _request_hash(cls, request: dict[str, Any] | str) -> str:
        serialized = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @classmethod
    def _idempotency_record(
        cls,
        key: str | None,
        scope: str,
        request_hash: str,
        session_id: str | None,
    ) -> dict | None:
        if key is None:
            return None
        return {
            "key": key,
            "scope": scope,
            "request_hash": request_hash,
            "response_body": {},
            "response_status": None,
            "session_id": session_id,
            "expires_at": datetime.now(UTC) + cls.IDEMPOTENCY_TTL,
        }

    @staticmethod
    def _result_to_payload(result: EngineResult) -> dict[str, Any]:
        session = result.session
        return {
            "session": {
                "session_id": session.session_id,
                "current_state_id": session.current_state_id,
                "workflow_version_id": session.workflow_version_id,
                "status": session.status,
                "collected_data": session.collected_data,
                "row_version": session.row_version,
            },
            "prompt": result.prompt,
            "comment": result.comment,
            "is_terminal": result.is_terminal,
            "validation_error": result.validation_error,
        }

    @staticmethod
    def _result_from_payload(payload: dict[str, Any]) -> EngineResult:
        return EngineResult(
            session=SessionState(**payload["session"]),
            prompt=payload["prompt"],
            comment=payload["comment"],
            is_terminal=payload["is_terminal"],
            validation_error=payload["validation_error"],
        )
