"""PostgreSQL session repository."""

import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from dwg.domain.entities import (
    ExecutionEventModel,
    IdempotencyRecordModel,
    SessionModel,
    SubmissionModel,
    WorkflowModel,
    WorkflowVersionsModel,
)
from dwg.domain.errors import ConcurrencyConflictError, SessionNotFoundError
from dwg.engine.workflow_types import SessionState
from dwg.storage.repositories.interfaces import SessionRepository


class PostgreSQLSessionRepository(SessionRepository):
    def __init__(self, db: Session):
        self.db = db

    def create(self, session: SessionState, execution_event: dict | None = None) -> None:
        row = SessionModel(
            session_id=session.session_id,
            workflow_version_id=session.workflow_version_id,
            current_state_id=session.current_state_id,
            status=session.status,
            collected_data=dict(session.collected_data),
            row_version=session.row_version,
        )
        self.db.add(row)
        if execution_event is not None:
            self.db.add(
                ExecutionEventModel(
                    session_id=session.session_id,
                    event_type=execution_event["event_type"],
                    payload=execution_event.get("payload", {}),
                    row_version=session.row_version,
                )
            )
        self.db.commit()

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
    ) -> None:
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
        )
        if result.rowcount != 1:
            self.db.rollback()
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

        session.row_version = new_version

        if submission is not None:
            workflow_version = submission["workflow_version_id"]
            version_row = self.db.scalar(
                select(WorkflowVersionsModel).where(
                    WorkflowVersionsModel.external_id == workflow_version
                )
            )
            workflow_row = (
                self.db.scalar(
                    select(WorkflowModel).where(WorkflowModel.id == version_row.workflow_id)
                )
                if version_row is not None
                else None
            )
            if version_row is not None and workflow_row is not None:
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
        self.db.commit()

    def persist_idempotency(
        self,
        key: str,
        scope: str,
        session_id: str | None,
        response_status: int,
        response_body: dict[str, Any],
        expires_at: datetime.datetime,
    ) -> None:
        record = IdempotencyRecordModel(
            key=key,
            scope=scope,
            session_id=session_id,
            response_status=response_status,
            response_body=response_body,
            expires_at=expires_at,
        )
        self.db.merge(record)
        self.db.commit()
