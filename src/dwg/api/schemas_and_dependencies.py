"""FastAPI Dependency Injection (get_db, get_session_repo)"""

from functools import lru_cache
from typing import Any

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from dwg.config import settings
from dwg.domain.dsl import WorkflowDSLModel
from dwg.engine.services.session_service import SessionService
from dwg.engine.state_machine import WorkflowEngine
from dwg.storage.db import get_db
from dwg.storage.redis_session import (
    InMemorySessionRepository,
    InMemoryWorkflowRepository,
)
from dwg.storage.repositories.interfaces import SessionRepository, WorkflowRepository
from dwg.storage.repositories.session_repo import PostgreSQLSessionRepository
from dwg.storage.repositories.workflow_repo import PostgreSQLWorkflowRepository


# API Schemas
class StartSessionRequest(BaseModel):
    workflow_version_id: str = Field(
        ...,
        description="THe immutable version ID of the workflow to execute",
        examples=["wf-v1"],
    )
    session_id: str | None = Field(
        None,
        description="Optional client-provided unique session ID.",
        examples=["sess-100"],
    )


class StepSessionRequest(BaseModel):
    input: str = Field(
        ...,
        description="The raw user submitted for the current turn.",
        examples=["James Grant"],
    )


class SessionResponse(BaseModel):
    session_id: str
    workflow_version_id: str
    current_state_id: str
    status: str
    prompt: str
    is_terminal: bool
    collected_data: dict[str, Any]
    validation_error: str | None = None


class RegisterDevWorkflowRequest(BaseModel):
    version_id: str = Field(..., examples=["wf-v1"])
    definition: WorkflowDSLModel
    service_code: str | None = Field(
        default=None,
        min_length=1,
        description="Optional USSD service code to bind to this workflow version.",
        examples=["*384*100#"],
    )


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


# API Dependencies
@lru_cache(maxsize=1)
def _in_memory_workflow_repository() -> WorkflowRepository:
    return InMemoryWorkflowRepository()


@lru_cache(maxsize=1)
def _in_memory_session_repository() -> SessionRepository:
    return InMemorySessionRepository()


def get_workflow_repository(db: Session | None = Depends(get_db)) -> WorkflowRepository:
    """Use an in-memory repository unless PostgreSQL is explicitly configured."""
    if settings.REPOSITORY_BACKEND.lower() == "postgres":
        if db is None:
            raise RuntimeError("PostgreSQL session is unavailable.")
        return PostgreSQLWorkflowRepository(db)
    return _in_memory_workflow_repository()


def get_session_repository(db: Session | None = Depends(get_db)) -> SessionRepository:
    """Singleton session repository for process lifetime."""
    if settings.REPOSITORY_BACKEND.lower() == "postgres":
        if db is None:
            raise RuntimeError("PostgreSQL session is unavailable.")
        return PostgreSQLSessionRepository(db)
    return _in_memory_session_repository()


def get_workflow_engine() -> WorkflowEngine:
    return WorkflowEngine()


def get_session_service(
    session_repo: SessionRepository = Depends(get_session_repository),
    workflow_repo: WorkflowRepository = Depends(get_workflow_repository),
) -> SessionService:
    return SessionService(
        engine=get_workflow_engine(),
        session_repository=session_repo,
        workflow_repository=workflow_repo,
    )
