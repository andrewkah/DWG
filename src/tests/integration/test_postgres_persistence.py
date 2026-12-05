import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session, sessionmaker

from dwg.domain.dsl import (
    FieldModel,
    FieldValidationModel,
    PromptModel,
    StateModel,
    TransitionModel,
    WorkflowDSLModel,
)
from dwg.domain.entities import (
    Base,
    ExecutionEventModel,
    IdempotencyRecordModel,
    SessionModel,
    SubmissionModel,
)
from dwg.domain.errors import (
    ConcurrencyConflictError,
    IdempotencyConflictError,
    SessionNotFoundError,
    SessionTerminatedError,
    WorkflowVersionNotFoundError,
)
from dwg.engine.services.session_service import SessionService
from dwg.engine.state_machine import WorkflowEngine
from dwg.storage.repositories.session_repo import PostgreSQLSessionRepository
from dwg.storage.repositories.workflow_repo import PostgreSQLWorkflowRepository


@pytest.fixture
def postgres_session_factory():
    raw_url = os.getenv("TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests.")

    database_url = make_url(raw_url)
    if not database_url.drivername.startswith("postgresql"):
        pytest.fail("PostgreSQL integration tests require a PostgreSQL connection.")
    database_url = database_url.set(drivername="postgresql+psycopg2")

    bootstrap_engine = create_engine(database_url, pool_pre_ping=True)
    schema = f"dwg_test_{uuid.uuid4().hex}"
    with bootstrap_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    test_engine = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    try:
        Base.metadata.create_all(test_engine)
        yield sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    finally:
        test_engine.dispose()
        with bootstrap_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        bootstrap_engine.dispose()


@pytest.fixture
def workflow() -> WorkflowDSLModel:
    return WorkflowDSLModel(
        dsl_schema_version="1.0",
        workflow_id="postgres_integration",
        name="PostgreSQL integration",
        start_state="name",
        states=[
            StateModel(
                id="name",
                kind="input",
                prompt=PromptModel(default="Name?"),
                field=FieldModel(name="name", type="text", required=True),
                transitions=[TransitionModel(next="age")],
            ),
            StateModel(
                id="age",
                kind="input",
                prompt=PromptModel(default="Age?"),
                field=FieldModel(
                    name="age",
                    type="integer",
                    required=True,
                    validation=FieldValidationModel(min=18),
                ),
                transitions=[TransitionModel(next="done")],
            ),
            StateModel(
                id="done",
                kind="terminal",
                terminal_status="COMPLETED",
                prompt=PromptModel(default="Complete"),
            ),
        ],
    )


def build_service(db: Session, engine: WorkflowEngine | None = None) -> SessionService:
    return SessionService(
        engine=engine or WorkflowEngine(),
        session_repository=PostgreSQLSessionRepository(db),
        workflow_repository=PostgreSQLWorkflowRepository(db),
    )


def register_workflow(db: Session, workflow: WorkflowDSLModel, version_id: str = "pg-v1") -> None:
    PostgreSQLWorkflowRepository(db).save_version(version_id, workflow)


def test_workflow_version_persistence(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)

    with postgres_session_factory() as restarted_db:
        persisted = PostgreSQLWorkflowRepository(restarted_db).get_version("pg-v1")

    assert persisted == workflow


def test_session_creation_and_retrieval(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        result = build_service(db).start(workflow, "pg-session-create", "pg-v1")

    with postgres_session_factory() as restarted_db:
        session = PostgreSQLSessionRepository(restarted_db).get("pg-session-create")

    assert result.session.workflow_version_id == "pg-v1"
    assert session is not None
    assert session.current_state_id == "name"
    assert session.row_version == 1


def test_session_continuation_persists_state(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        service = build_service(db)
        service.start(workflow, "pg-session-step", "pg-v1")
        result = service.execute("pg-session-step", "Taylor")

    assert result.session.current_state_id == "age"
    assert result.session.collected_data["name"] == "Taylor"
    assert result.session.row_version == 2


def test_session_and_workflow_survive_new_repository_session(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        build_service(db).start(workflow, "pg-session-restart", "pg-v1")
        schema = db.scalar(text("SELECT current_schema()"))
        database_url = db.get_bind().url

    restarted_engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    try:
        with sessionmaker(bind=restarted_engine, class_=Session, expire_on_commit=False)() as restarted_db:
            restarted_service = build_service(restarted_db)
            session = restarted_service.get_session("pg-session-restart")
            definition = restarted_service.workflows.get_version(session.workflow_version_id)
    finally:
        restarted_engine.dispose()

    assert session.workflow_version_id == "pg-v1"
    assert definition.name == workflow.name


def test_session_remains_pinned_after_a_new_version_is_published(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        repository = PostgreSQLWorkflowRepository(db)
        repository.save_version("pg-v1", workflow)
        v2 = workflow.model_copy(deep=True)
        v2.states[0].prompt.default = "New version prompt"
        repository.save_version("pg-v2", v2)
        service = build_service(db)
        service.start(workflow, "pg-session-pinned", "pg-v1")
        continued = service.execute("pg-session-pinned", "Morgan")
        pinned_definition = repository.get_version(continued.session.workflow_version_id)

    assert continued.session.workflow_version_id == "pg-v1"
    assert pinned_definition.states[0].prompt.default == "Name?"


def test_optimistic_concurrency_rejects_stale_session_update(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        build_service(db).start(workflow, "pg-session-occ", "pg-v1")

    with postgres_session_factory() as db_a, postgres_session_factory() as db_b:
        repo_a = PostgreSQLSessionRepository(db_a)
        repo_b = PostgreSQLSessionRepository(db_b)
        session_a = repo_a.get("pg-session-occ")
        session_b = repo_b.get("pg-session-occ")
        session_a.collected_data["name"] = "First"
        session_b.collected_data["name"] = "Stale"

        repo_a.update(session_a, expected_version=1)
        with pytest.raises(ConcurrencyConflictError) as error:
            repo_b.update(session_b, expected_version=1)

    assert error.value.expected_version == 1
    assert error.value.actual_version == 2


def test_duplicate_request_replays_committed_result_once(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        service = build_service(db)
        service.start(workflow, "pg-session-idempotent", "pg-v1")
        first = service.execute("pg-session-idempotent", "Taylor", idempotency_key="turn-1")
        replay = service.execute("pg-session-idempotent", "Taylor", idempotency_key="turn-1")
        with pytest.raises(IdempotencyConflictError):
            service.execute("pg-session-idempotent", "Different input", idempotency_key="turn-1")

        events = db.scalar(
            select(func.count()).select_from(ExecutionEventModel).where(
                ExecutionEventModel.session_id == "pg-session-idempotent"
            )
        )
        submissions = db.scalar(
            select(func.count()).select_from(SubmissionModel).where(
                SubmissionModel.session_id == "pg-session-idempotent"
            )
        )

    assert replay == first
    assert events == 2
    assert submissions == 1


def test_concurrent_duplicate_requests_are_committed_once(postgres_session_factory, workflow):
    barrier = threading.Barrier(2)

    class BarrierEngine(WorkflowEngine):
        def execute_turn(self, definition, session, input):
            result = super().execute_turn(definition, session, input)
            barrier.wait(timeout=10)
            return result

    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        build_service(db).start(workflow, "pg-session-concurrent-idem", "pg-v1")

    def execute_duplicate():
        with postgres_session_factory() as db:
            return build_service(db, BarrierEngine()).execute(
                "pg-session-concurrent-idem",
                "Taylor",
                idempotency_key="concurrent-turn",
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(execute_duplicate) for _ in range(2)]
        first, second = [future.result(timeout=20) for future in futures]

    with postgres_session_factory() as db:
        state = PostgreSQLSessionRepository(db).get("pg-session-concurrent-idem")
        event_count = db.scalar(
            select(func.count()).select_from(ExecutionEventModel).where(
                ExecutionEventModel.session_id == "pg-session-concurrent-idem"
            )
        )
        submission_count = db.scalar(
            select(func.count()).select_from(SubmissionModel).where(
                SubmissionModel.session_id == "pg-session-concurrent-idem"
            )
        )

    assert first == second
    assert state.row_version == 2
    assert event_count == 2
    assert submission_count == 1


def test_failed_transaction_rolls_back_session_and_event(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        build_service(db).start(workflow, "pg-session-rollback", "pg-v1")
        repository = PostgreSQLSessionRepository(db)
        session = repository.get("pg-session-rollback")
        session.current_state_id = "age"

        with pytest.raises(StatementError):
            repository.update(
                session,
                expected_version=1,
                execution_event={
                    "event_type": "invalid",
                    "payload": {"not_json_serializable": object()},
                },
            )

    with postgres_session_factory() as verification_db:
        state = PostgreSQLSessionRepository(verification_db).get("pg-session-rollback")
        event_count = verification_db.scalar(
            select(func.count()).select_from(ExecutionEventModel).where(
                ExecutionEventModel.session_id == "pg-session-rollback"
            )
        )

    assert state.current_state_id == "name"
    assert state.row_version == 1
    assert event_count == 1


def test_submission_is_persisted_with_execution(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        service = build_service(db)
        service.start(workflow, "pg-session-submission", "pg-v1")
        service.execute("pg-session-submission", "Taylor")

        submission = db.scalar(
            select(SubmissionModel).where(SubmissionModel.session_id == "pg-session-submission")
        )

    assert submission.workflow_version_id is not None
    assert submission.data == {"input": "Taylor"}
    assert submission.channel == "rest"


def test_execution_events_are_persisted(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        service = build_service(db)
        service.start(workflow, "pg-session-events", "pg-v1")
        service.execute("pg-session-events", "Taylor")

        event_types = db.scalars(
            select(ExecutionEventModel.event_type)
            .where(ExecutionEventModel.session_id == "pg-session-events")
            .order_by(ExecutionEventModel.row_version)
        ).all()

    assert event_types == ["session_started", "turn_executed"]


def test_missing_version_and_inactive_or_expired_session_errors(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        repository = PostgreSQLWorkflowRepository(db)
        with pytest.raises(WorkflowVersionNotFoundError):
            repository.get_version("unknown-pg-version")

        repository.save_version("pg-v1", workflow)
        service = build_service(db)
        with pytest.raises(SessionNotFoundError):
            service.execute("expired-pg-session", "Taylor")

        service.start(workflow, "pg-session-inactive", "pg-v1")
        db.execute(
            update(SessionModel)
            .where(SessionModel.session_id == "pg-session-inactive")
            .values(status="COMPLETED")
        )
        db.commit()
        with pytest.raises(SessionTerminatedError):
            service.execute("pg-session-inactive", "Taylor")


def test_expired_idempotency_record_allows_key_reuse(postgres_session_factory, workflow):
    with postgres_session_factory() as db:
        register_workflow(db, workflow)
        service = build_service(db)
        service.start(workflow, "pg-session-expired-idem", "pg-v1")
        first = service.execute("pg-session-expired-idem", "Taylor", idempotency_key="reusable")
        scope = f"rest.sessions.step:{SessionService._request_hash('pg-session-expired-idem')}"
        db.execute(
            update(IdempotencyRecordModel)
            .where(
                IdempotencyRecordModel.scope == scope,
                IdempotencyRecordModel.key == "reusable",
            )
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        db.commit()
        second = service.execute("pg-session-expired-idem", "Taylor", idempotency_key="reusable")

    assert second.session.row_version == first.session.row_version + 1
