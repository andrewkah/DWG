"""Handles mapping between the telco and underlying Engine SessionService."""

import hashlib

from dwg.adapters.ussd.base import (
    CanonicalUSSDRequest,
    CanonicalUSSDResponse,
    USSDAction,
)
from dwg.domain.errors import (
    ConcurrencyConflictError,
    DWGError,
    IdempotencyConflictError,
    SessionNotFoundError,
    SessionTerminatedError,
)
from dwg.engine.services.session_service import SessionService
from dwg.storage.repositories.interfaces import WorkflowRepository


class ShortCodeNotBoundError(DWGError):
    def __init__(self, service_code: str):
        super().__init__(f"Service code '{service_code}' is not bound to any active workflow.")
        self.service_code = service_code


class UssdChannelService:
    def __init__(
        self,
        session_service: SessionService,
        workflow_repository: WorkflowRepository,
    ):
        self.session_service = session_service
        self.workflow_repository = workflow_repository
        # service_code -> workflow_version_id
        self._bindings: dict[str, str] = {}

    def bind_shortcode(self, service_code: str, workflow_version_id: str) -> None:
        """Binds a dailed short code to a specific published workflow version."""
        self._bindings[service_code] = workflow_version_id

    def handle_turn(self, req: CanonicalUSSDRequest) -> CanonicalUSSDResponse:
        session_hash = self._hash(f"{req.provider}:{req.provider_session_id}")
        internal_session_id = f"ussd-{session_hash[:24]}"
        idempotency_scope = f"ussd:{session_hash}"
        request_identity = req.request_identity if req.request_identity is not None else req.raw_input

        if req.is_new_session:
            version_id = self._bindings.get(req.service_code)
            if not version_id:
                return CanonicalUSSDResponse(
                    action=USSDAction.END,
                    message="Service code not configured. Please check and try again.",
                )
            definition = self.workflow_repository.get_version(version_id)
            if not definition:
                return CanonicalUSSDResponse(
                    action=USSDAction.END,
                    message="Service temporarily unavailable.",
                )

            try:
                exec_result = self.session_service.start(
                    definition=definition,
                    session_id=internal_session_id,
                    version_id=version_id,
                    idempotency_key="start",
                    idempotency_scope=f"{idempotency_scope}:start",
                    request_context={
                        "provider": req.provider,
                        "provider_session_id": req.provider_session_id,
                        "service_code": req.service_code,
                        "subscriber_id": req.subscriber_id,
                        "request_identity": request_identity,
                    },
                )
            except IdempotencyConflictError:
                return CanonicalUSSDResponse(
                    action=USSDAction.END,
                    message="This request could not be safely retried. Please dial again.",
                )
            if exec_result.is_terminal:
                return CanonicalUSSDResponse(action=USSDAction.END, message=exec_result.prompt)
            return CanonicalUSSDResponse(action=USSDAction.CON, message=exec_result.prompt)

        try:
            exec_result = self.session_service.execute(
                session_id=internal_session_id,
                input=req.raw_input,
                idempotency_key=self._hash(request_identity),
                idempotency_scope=idempotency_scope,
                request_context={
                    "provider": req.provider,
                    "provider_session_id": req.provider_session_id,
                    "service_code": req.service_code,
                    "subscriber_id": req.subscriber_id,
                    "request_identity": request_identity,
                },
            )
        except SessionNotFoundError:
            return CanonicalUSSDResponse(
                action=USSDAction.END,
                message="Your session has expired. Please Dial again.",
            )
        except SessionTerminatedError:
            return CanonicalUSSDResponse(
                action=USSDAction.END,
                message="Your session has ended. Please dial again.",
            )
        except (ConcurrencyConflictError, IdempotencyConflictError):
            return CanonicalUSSDResponse(
                action=USSDAction.END,
                message="This request could not be safely retried. Please dial again.",
            )

        if exec_result.is_terminal:
            return CanonicalUSSDResponse(action=USSDAction.END, message=exec_result.prompt)

        return CanonicalUSSDResponse(action=USSDAction.CON, message=exec_result.prompt)

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()
