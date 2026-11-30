from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from dwg.domain.dsl import WorkflowDSLModel
from dwg.engine.workflow_types import SessionState


class SessionRepository(ABC):
    @abstractmethod
    def create(self, session: SessionState, execution_event: dict | None = None) -> None:
        """Persists a new active session."""
        pass

    @abstractmethod
    def get(self, session_id: str) -> SessionState | None:
        """Retrieves a session by its ID, returning None if not found or expired."""
        pass

    @abstractmethod
    def update(
        self,
        session: SessionState,
        expected_version: int,
        submission: dict | None = None,
        execution_event: dict | None = None,
    ) -> None:
        """Updates an existing session if and only if its current row_version matched expected_version.
        Raises ConcurrencyConflictError on version mismatch.
        """
        pass

    @abstractmethod
    def persist_idempotency(
        self,
        key: str,
        scope: str,
        session_id: str | None,
        response_status: int,
        response_body: dict[str, Any],
        expires_at: datetime,
    ) -> None:
        """Persists an idempotency result for a completed request."""
        pass


class WorkflowRepository(ABC):
    @abstractmethod
    def get_version(self, version_id: str) -> WorkflowDSLModel | None:
        """Retrieves the immutable workflow definition for a specific version."""
        pass

    @abstractmethod
    def save_version(self, version_id: str, definition: WorkflowDSLModel) -> None:
        """Saves a published workflow definition version."""
        pass
