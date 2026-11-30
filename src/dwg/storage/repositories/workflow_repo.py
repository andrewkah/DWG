"""PostgreSQL workflow repository."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dwg.domain.dsl import WorkflowDSLModel
from dwg.domain.entities import (
    OrganizationModel,
    WorkflowModel,
    WorkflowVersionsModel,
)
from dwg.domain.errors import WorkflowVersionNotFoundError
from dwg.storage.repositories.interfaces import WorkflowRepository


class PostgreSQLWorkflowRepository(WorkflowRepository):
    def __init__(self, db: Session):
        self.db = db

    def get_version(self, version_id: str) -> WorkflowDSLModel | None:
        row = self.db.scalar(
            select(WorkflowVersionsModel).where(WorkflowVersionsModel.external_id == version_id)
        )
        if row is None:
            raise WorkflowVersionNotFoundError(version_id)
        return WorkflowDSLModel.model_validate(row.definition)

    def save_version(self, version_id: str, definition: WorkflowDSLModel) -> None:
        existing = self.db.scalar(
            select(WorkflowVersionsModel).where(WorkflowVersionsModel.external_id == version_id)
        )
        if existing is not None:
            if existing.definition == definition.model_dump(mode="json"):
                return
            raise ValueError("A published workflow version is immutable.")

        organization = self.db.scalar(
            select(OrganizationModel).where(OrganizationModel.slug == "default")
        )
        if organization is None:
            organization = OrganizationModel(slug="default", name="Default")
            self.db.add(organization)
            self.db.flush()

        workflow = self.db.scalar(
            select(WorkflowModel).where(
                WorkflowModel.organization_id == organization.id,
                WorkflowModel.slug == definition.workflow_id,
            )
        )
        if workflow is None:
            workflow = WorkflowModel(
                slug=definition.workflow_id,
                name=definition.name,
                organization_id=organization.id,
                draft_definition=definition.model_dump(mode="json"),
            )
            self.db.add(workflow)
            self.db.flush()
        else:
            workflow.name = definition.name
            workflow.draft_definition = definition.model_dump(mode="json")

        next_number = (
            self.db.scalar(
                select(func.max(WorkflowVersionsModel.version_number)).where(
                    WorkflowVersionsModel.workflow_id == workflow.id
                )
            )
            or 0
        ) + 1

        self.db.add(
            WorkflowVersionsModel(
                external_id=version_id,
                workflow_id=workflow.id,
                version_number=next_number,
                definition=definition.model_dump(mode="json"),
                published_by="system",
            )
        )
        self.db.commit()
