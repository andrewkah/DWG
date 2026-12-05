"""PostgreSQL session repository."""

import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from dwg.domain.entities import (
    ExecutionEventModel,
    IdempotencyRecordModel,
    SessionModel,
    SubmissionModel,
    WorkflowModel,
    WorkflowVersionsModel,
)
from dwg.domain.errors import (
    ConcurrencyConflictError,
    IdempotencyConflictError,
    SessionNotFoundError,
    WorkflowVersionNotFoundError,
)
from dwg.engine.workflow_types import SessionState
from dwg.storage.repositories.interfaces import SessionRepository


class PostgreSQLSessionRepository(SessionRepository):
    def __init__(self, db: Session):
        self.db = db

    def create(
        self,
        session: SessionState,
        execution_event: dict | None = None,
        idempotency: dict | None = None,
    ) -> dict | None:
        replay = self._find_idempotency(idempotency)
        if replay is not None:
            return replay
        row = SessionModel(
            session_id=session.session_id,
            workflow_version_id=session.workflow_version_id,
            current_state_id=session.current_state_id,
            status=session.status,
            collected_data=dict(session.collected_data),
            row_version=session.row_version,
        )
        self.db.add(row)
        self.db.flush()
        if execution_event is not None:
            self.db.add(
                ExecutionEventModel(
                    session_id=session.session_id,
                    event_type=execution_event["event_type"],
                    payload=execution_event.get("payload", {}),
                    row_version=session.row_version,
                )
            )
        self._add_idempotency(idempotency)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            replay = self._find_idempotency(idempotency)
            if replay is not None:
                return replay
            raise
        except Exception:
            self.db.rollback()
            raise
        return None

    def get(self, session_id: str) -> SessionState | None:
        row = self.db.scalar(
            select(SessionModel).where(SessionModel.session_id == session_id)
        )
        if row is None:
            return None
        return SessionState(
            session_id=row.session_id,
            current_state_id=row.current_state_id,
            workflow_version_id=row.workflow_version_id,
            status=row.status,
            collected_data=dict(row.collected_data),
            row_version=row.row_version,
        )

    def update(
        self,
        session: SessionState,
        expected_version: int,
        submission: dict | None = None,
        execution_event: dict | None = None,
        idempotency: dict | None = None,
    ) -> dict | None:
        replay = self._find_idempotency(idempotency)
        if replay is not None:
            return replay
        new_version = expected_version + 1
        result = self.db.execute(
            update(SessionModel)
            .where(
                SessionModel.session_id == session.session_id,
                SessionModel.row_version == expected_version,
            )
            .values(
                current_state_id=session.current_state_id,
                status=session.status,
                collected_data=dict(session.collected_data),
                row_version=new_version,
            )
            .returning(SessionModel.session_id)
        )
        updated_session_id = result.scalar_one_or_none()
        if updated_session_id != session.session_id:
            self.db.rollback()
            replay = self._find_idempotency(idempotency)
            if replay is not None:
                return replay
            row = self.db.scalar(
                select(SessionModel).where(SessionModel.session_id == session.session_id)
            )
            if row is None:
                raise SessionNotFoundError(session.session_id)
            raise ConcurrencyConflictError(
                session.session_id,
                expected_version,
                row.row_version,
            )

        if submission is not None:
            workflow_version = submission["workflow_version_id"]
            version_row = self.db.scalar(
                select(WorkflowVersionsModel).where(
                    WorkflowVersionsModel.external_id == workflow_version
                )
            )
            if version_row is None:
                self.db.rollback()
                raise WorkflowVersionNotFoundError(workflow_version)
            workflow_row = (
                self.db.scalar(
                    select(WorkflowModel).where(WorkflowModel.id == version_row.workflow_id)
                )
            )
            if workflow_row is None:
                self.db.rollback()
                raise WorkflowVersionNotFoundError(workflow_version)
            self.db.add(
                SubmissionModel(
                    organization_id=workflow_row.organization_id,
                    workflow_version_id=version_row.id,
                    session_id=session.session_id,
                    channel=submission.get("channel", "rest"),
                    data=submission.get("data", {}),
                    subscriber_id_hash=submission.get("subscriber_id_hash", ""),
                )
            )

        if execution_event is not None:
            self.db.add(
                ExecutionEventModel(
                    session_id=session.session_id,
                    event_type=execution_event["event_type"],
                    payload=execution_event.get("payload", {}),
                    row_version=new_version,
                )
            )
        self._add_idempotency(idempotency)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            replay = self._find_idempotency(idempotency)
            if replay is not None:
                return replay
            raise
        except Exception:
            self.db.rollback()
            raise
        session.row_version = new_version
        return None

    def get_idempotency(self, scope: str, key: str, request_hash: str) -> dict | None:
        row = self.db.scalar(
            select(IdempotencyRecordModel).where(
                IdempotencyRecordModel.scope == scope,
                IdempotencyRecordModel.key == key,
            )
        )
        if row is None:
            return None
        if row.expires_at <= datetime.datetime.now(datetime.UTC):
            self.db.delete(row)
            self.db.commit()
            return None
        if row.request_hash != request_hash:
            raise IdempotencyConflictError(scope, key)
        return row.response_body

    def _find_idempotency(self, request: dict | None) -> dict | None:
        if request is None:
            return None
        return self.get_idempotency(request["scope"], request["key"], request["request_hash"])

    def _add_idempotency(self, request: dict | None) -> None:
        if request is not None:
            self.db.add(
                IdempotencyRecordModel(
                    key=request["key"],
                    scope=request["scope"],
                    request_hash=request["request_hash"],
                    session_id=request.get("session_id"),
                    response_status=request.get("response_status"),
                    response_body=request["response_body"],
                    expires_at=request["expires_at"],
                )
            )
