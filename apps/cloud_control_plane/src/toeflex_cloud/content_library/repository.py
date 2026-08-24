"""Relational persistence for the controlled, Institution-private content bundle.

The repository is deliberately an adapter around the migrated relational schema.  It
does not own authorization or lifecycle policy; callers provide already validated
domain values and explicit lifecycle evidence.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import IntegrityError
from toeflex_contracts import QualityFinding, SourceEvidence

from toeflex_cloud.identity_institution.authorization import PrivateResourceNotFound
from toeflex_cloud.relational import relational_engine

from .domain import (
    AssessmentItem,
    ContentLifecycleEvent,
    ContentState,
    ContentVersion,
    SourceAsset,
    SourcePackage,
    StructuredDraft,
    StructuringDraftConversion,
    StructuringDraftReceipt,
)


class RepositoryConflict(ValueError):
    """A retry or exact identity conflicts with an immutable stored value."""

    code = "content_repository_conflict"
    message = "content repository conflict"

    def __init__(self) -> None:
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class ContentBundle:
    """The complete controlled input persisted as one relational unit."""

    source_package: SourcePackage
    source_assets: tuple[SourceAsset, ...]
    structured_draft: StructuredDraft
    assessment_item: AssessmentItem
    content_version: ContentVersion

    def __post_init__(self) -> None:
        # The tuple boundary keeps callers from replacing the inventory after
        # constructing a bundle, even when a list was supplied ergonomically.
        object.__setattr__(self, "source_assets", tuple(self.source_assets))


class ContentRepository(Protocol):
    """Public persistence port used by the content lifecycle seam."""

    def store_bundle(
        self,
        bundle: ContentBundle,
        *,
        audit_event: ContentLifecycleEvent,
    ) -> ContentBundle: ...

    def store_structuring_draft(
        self,
        receipt: StructuringDraftReceipt,
    ) -> StructuringDraftReceipt: ...

    def get_structuring_draft(
        self,
        result_id: str,
        institution_id: str,
    ) -> StructuringDraftReceipt: ...

    def get_bundle(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> ContentBundle: ...

    def get_content(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> ContentVersion: ...

    def list_content(
        self,
        institution_id: str,
        state: ContentState | None = None,
    ) -> tuple[ContentVersion, ...]: ...

    def count_content(self, institution_id: str, state: ContentState | None = None) -> int: ...

    def append_event(self, event: ContentLifecycleEvent) -> ContentVersion: ...

    def append_event_and_update_state(self, event: ContentLifecycleEvent) -> ContentVersion: ...

    def event_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
    ) -> ContentLifecycleEvent | None: ...

    def events(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> tuple[ContentLifecycleEvent, ...]: ...


_EVENT_ACTIONS = ("accept", "submit", "return", "approve", "publish", "supersede", "withdraw")
_TRANSITION_ACTIONS = ("submit", "return", "approve", "publish", "supersede", "withdraw")


def _dump(value: object) -> str:
    """Encode validated values with stable key and whitespace ordering."""

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _model_json(model: BaseModel) -> str:
    """Serialize a frozen domain model without exposing Python-only objects."""

    data = model.model_dump(mode="json")
    if isinstance(model, SourcePackage):
        # Pydantic serializes a frozenset as a list; make the set order stable.
        data["asset_ids"] = sorted(model.asset_ids)
    return _dump(data)


def _sequence_json(values: Sequence[BaseModel]) -> str:
    return _dump([value.model_dump(mode="json") for value in values])


def _parse[TModel: BaseModel](model_type: type[TModel], payload: object) -> TModel:
    if not isinstance(payload, str):
        raise RepositoryConflict
    return model_type.model_validate_json(payload)


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("lifecycle timestamps require an explicit UTC offset")
    return value.astimezone(UTC).isoformat()


def _scoped_identifier(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PrivateResourceNotFound
    return value


def _scoped_version(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PrivateResourceNotFound
    return value


class SQLAlchemyContentRepository:
    """SQLAlchemy Core adapter for the migrated content tables.

    The constructor intentionally does not create tables or hold a canonical
    in-memory copy.  Migrations must be applied by the application boundary.
    """

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _validate_evidence(
        evidence: SourceEvidence,
        assets: Mapping[str, SourceAsset],
        evidence_by_id: dict[str, SourceEvidence],
    ) -> None:
        asset = assets.get(evidence.asset_id)
        if asset is None or asset.source_sha256 != evidence.source_sha256:
            raise ValueError("source evidence must reference an exact source asset digest")
        previous = evidence_by_id.get(evidence.evidence_id)
        if previous is not None and previous != evidence:
            raise ValueError("source evidence identities must be immutable")
        evidence_by_id[evidence.evidence_id] = evidence

    @classmethod
    def _validate_bundle(cls, bundle: ContentBundle, *, initial: bool) -> None:
        package = bundle.source_package
        assets = bundle.source_assets
        draft = bundle.structured_draft
        item = bundle.assessment_item
        content = bundle.content_version
        if not assets:
            raise ValueError("source package inventory cannot be empty")
        if len({(asset.source_asset_id, asset.version) for asset in assets}) != len(assets):
            raise ValueError("source asset identities must be unique")
        if {asset.source_asset_id for asset in assets} != set(package.asset_ids):
            raise ValueError("source package inventory does not match source assets")
        for asset in assets:
            if asset.source_package_id != package.source_package_id:
                raise ValueError("source asset package identity does not match")
        if draft.source_package_id != package.source_package_id:
            raise ValueError("structured draft package identity does not match")
        if item.version != content.assessment_item_version:
            raise ValueError("assessment item version does not match content reference")
        if item.assessment_item_id != content.assessment_item_id:
            raise ValueError("assessment item identity does not match content reference")
        if content.institution_id != package.institution_id:
            raise ValueError("content Institution does not match source package")
        if draft.quality_findings != content.quality_findings:
            raise ValueError("content quality findings must match the linked structured draft")
        if initial and content.state is not ContentState.DRAFT:
            raise ValueError("new content bundles must begin in DRAFT")

        asset_index = {asset.source_asset_id: asset for asset in assets}
        evidence_by_id: dict[str, SourceEvidence] = {}
        for evidence in draft.source_evidence:
            cls._validate_evidence(evidence, asset_index, evidence_by_id)
        for evidence in item.source_evidence:
            cls._validate_evidence(evidence, asset_index, evidence_by_id)
        for evidence in content.source_evidence:
            cls._validate_evidence(evidence, asset_index, evidence_by_id)
        for stimulus in item.stimuli:
            for evidence in stimulus.source_evidence:
                cls._validate_evidence(evidence, asset_index, evidence_by_id)

        draft_evidence_ids = {evidence.evidence_id for evidence in draft.source_evidence}
        for raw_value in draft.raw_values:
            if any(evidence_id not in draft_evidence_ids for evidence_id in raw_value.evidence_ids):
                raise ValueError("draft values must reference draft source evidence")
        for model_value in draft.model_values:
            if any(
                evidence_id not in draft_evidence_ids for evidence_id in model_value.evidence_ids
            ):
                raise ValueError("draft values must reference draft source evidence")
        for finding in draft.quality_findings:
            cls._validate_finding(finding, evidence_by_id, asset_index)
        for finding in content.quality_findings:
            cls._validate_finding(finding, evidence_by_id, asset_index)

    @staticmethod
    def _validate_finding(
        finding: QualityFinding,
        evidence_by_id: Mapping[str, SourceEvidence],
        assets: Mapping[str, SourceAsset],
    ) -> None:
        if any(evidence_id not in evidence_by_id for evidence_id in finding.evidence_ids):
            raise ValueError("quality findings must reference known source evidence")
        if any(asset_id not in assets for asset_id in finding.asset_ids):
            raise ValueError("quality findings must reference known source assets")

    @classmethod
    def _validate_conversion(cls, conversion: StructuringDraftConversion) -> None:
        assets = {asset.source_asset_id: asset for asset in conversion.source_assets}
        evidence_by_id: dict[str, SourceEvidence] = {}
        draft = conversion.structured_draft
        for evidence in draft.source_evidence:
            cls._validate_evidence(evidence, assets, evidence_by_id)
        evidence_ids = set(evidence_by_id)
        for raw_value in draft.raw_values:
            if any(item not in evidence_ids for item in raw_value.evidence_ids):
                raise ValueError("draft raw values must reference exact source evidence")
        for model_value in draft.model_values:
            if any(item not in evidence_ids for item in model_value.evidence_ids):
                raise ValueError("draft model values must reference exact source evidence")
        for finding in draft.quality_findings:
            cls._validate_finding(finding, evidence_by_id, assets)

    @staticmethod
    def _content_row(conn: Connection, content_version_id: str, version: int) -> RowMapping | None:
        result = conn.execute(
            text(
                "SELECT content_version_id, version, institution_id, source_package_id, "
                "source_package_version, structured_draft_id, structured_draft_version, "
                "assessment_item_id, assessment_item_version, state, source_evidence_json, "
                "quality_findings_json, payload_json FROM content_versions "
                "WHERE content_version_id = :content_version_id AND version = :version"
            ),
            {"content_version_id": content_version_id, "version": version},
        )
        return result.mappings().first()

    @staticmethod
    def _structuring_receipt_row(
        conn: Connection,
        *,
        result_id: str | None = None,
        institution_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> RowMapping | None:
        if result_id is not None:
            statement = (
                "SELECT result_id, institution_id, idempotency_key, payload_json "
                "FROM structuring_result_drafts WHERE result_id = :result_id"
            )
            values: dict[str, object] = {"result_id": result_id}
            if institution_id is not None:
                statement += " AND institution_id = :institution_id"
                values["institution_id"] = institution_id
        elif institution_id is not None and idempotency_key is not None:
            statement = (
                "SELECT result_id, institution_id, idempotency_key, payload_json "
                "FROM structuring_result_drafts WHERE institution_id = :institution_id "
                "AND idempotency_key = :idempotency_key"
            )
            values = {
                "institution_id": institution_id,
                "idempotency_key": idempotency_key,
            }
        else:
            raise ValueError("receipt lookup requires an exact identity")
        return conn.execute(text(statement), values).mappings().first()

    @staticmethod
    def _event_row_by_idempotency(
        conn: Connection,
        idempotency_key: str,
        institution_id: str,
    ) -> RowMapping | None:
        result = conn.execute(
            text(
                "SELECT event_order, event_id, action, actor_user_id, institution_id, "
                "content_version_id, content_version_version, before_state, after_state, "
                "trace_id, idempotency_key, occurred_at, payload_json "
                "FROM content_lifecycle_events WHERE idempotency_key = :idempotency_key "
                "AND institution_id = :institution_id"
            ),
            {
                "idempotency_key": idempotency_key,
                "institution_id": institution_id,
            },
        )
        return result.mappings().first()

    @staticmethod
    def _event_row_by_id(conn: Connection, event_id: str) -> RowMapping | None:
        result = conn.execute(
            text(
                "SELECT event_order, event_id, action, actor_user_id, institution_id, "
                "content_version_id, content_version_version, before_state, after_state, "
                "trace_id, idempotency_key, occurred_at, payload_json "
                "FROM content_lifecycle_events WHERE event_id = :event_id"
            ),
            {"event_id": event_id},
        )
        return result.mappings().first()

    @staticmethod
    def _event_from_row(row: Mapping[Any, Any]) -> ContentLifecycleEvent:
        event = _parse(ContentLifecycleEvent, row["payload_json"])
        relational = (
            row["event_id"],
            row["action"],
            row["actor_user_id"],
            row["institution_id"],
            row["content_version_id"],
            row["content_version_version"],
            ContentState(str(row["before_state"])),
            ContentState(str(row["after_state"])),
            row["trace_id"],
            row["idempotency_key"],
        )
        serialized = (
            event.event_id,
            event.action,
            event.actor_user_id,
            event.institution_id,
            event.content_version_id,
            event.content_version_version,
            event.before_state,
            event.after_state,
            event.trace_id,
            event.idempotency_key,
        )
        if relational != serialized:
            raise RepositoryConflict
        return event

    @staticmethod
    def _same_event_operation(
        existing: ContentLifecycleEvent,
        retry: ContentLifecycleEvent,
    ) -> bool:
        """A later server timestamp does not change an otherwise identical retry."""

        return existing.model_copy(update={"occurred_at": retry.occurred_at}) == retry

    @staticmethod
    def _lifecycle_state(
        conn: Connection,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> ContentState:
        row = (
            conn.execute(
                text(
                    "SELECT state FROM content_version_lifecycle_heads "
                    "WHERE content_version_id = :content_version_id "
                    "AND content_version_version = :version "
                    "AND institution_id = :institution_id"
                ),
                {
                    "content_version_id": content_version_id,
                    "version": version,
                    "institution_id": institution_id,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            raise RepositoryConflict
        return ContentState(str(row["state"]))

    @classmethod
    def _current_content(
        cls,
        conn: Connection,
        content: ContentVersion,
    ) -> ContentVersion:
        state = cls._lifecycle_state(
            conn,
            content.content_version_id,
            content.version,
            content.institution_id,
        )
        return content if content.state is state else content.model_copy(update={"state": state})

    @classmethod
    def _bundle_from_row(cls, conn: Connection, row: Mapping[Any, Any]) -> ContentBundle:
        package_row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM source_packages "
                    "WHERE source_package_id = :source_package_id AND version = :version"
                ),
                {
                    "source_package_id": row["source_package_id"],
                    "version": row["source_package_version"],
                },
            )
            .mappings()
            .first()
        )
        draft_row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM structured_drafts "
                    "WHERE structured_draft_id = :structured_draft_id AND version = :version"
                ),
                {
                    "structured_draft_id": row["structured_draft_id"],
                    "version": row["structured_draft_version"],
                },
            )
            .mappings()
            .first()
        )
        item_row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM assessment_items "
                    "WHERE assessment_item_id = :assessment_item_id AND version = :version"
                ),
                {
                    "assessment_item_id": row["assessment_item_id"],
                    "version": row["assessment_item_version"],
                },
            )
            .mappings()
            .first()
        )
        if package_row is None or draft_row is None or item_row is None:
            raise RepositoryConflict
        package = _parse(SourcePackage, package_row["payload_json"])
        draft = _parse(StructuredDraft, draft_row["payload_json"])
        item = _parse(AssessmentItem, item_row["payload_json"])
        asset_rows = conn.execute(
            text(
                "SELECT payload_json FROM source_assets "
                "WHERE source_package_id = :source_package_id "
                "AND source_package_version = :source_package_version "
                "ORDER BY source_asset_id, version"
            ),
            {
                "source_package_id": package.source_package_id,
                "source_package_version": package.version,
            },
        ).mappings()
        assets = tuple(_parse(SourceAsset, asset_row["payload_json"]) for asset_row in asset_rows)
        content = _parse(ContentVersion, row["payload_json"])
        if (
            content.content_version_id != row["content_version_id"]
            or content.version != row["version"]
            or content.institution_id != row["institution_id"]
            or content.state.value != row["state"]
        ):
            raise RepositoryConflict
        bundle = ContentBundle(
            source_package=package,
            source_assets=assets,
            structured_draft=draft,
            assessment_item=item,
            content_version=content,
        )
        cls._validate_bundle(bundle, initial=False)
        return bundle

    @classmethod
    def _event_content(cls, conn: Connection, event: ContentLifecycleEvent) -> ContentVersion:
        row = cls._content_row(
            conn,
            event.content_version_id,
            event.content_version_version,
        )
        if row is None or row["institution_id"] != event.institution_id:
            raise PrivateResourceNotFound
        stored = cls._bundle_from_row(conn, row).content_version
        return cls._current_content(conn, stored)

    @staticmethod
    def _existing_model[TExisting: BaseModel](
        conn: Connection,
        table: str,
        identity_column: str,
        identity: str,
        version: int,
        model_type: type[TExisting],
    ) -> TExisting | None:
        # Table and column names are fixed call-site constants, never user input.
        result = (
            conn.execute(
                text(
                    f"SELECT payload_json FROM {table} "
                    f"WHERE {identity_column} = :identity AND version = :version"
                ),
                {"identity": identity, "version": version},
            )
            .mappings()
            .first()
        )
        return None if result is None else _parse(model_type, result["payload_json"])

    @staticmethod
    def _insert_package(conn: Connection, package: SourcePackage) -> None:
        conn.execute(
            text(
                "INSERT INTO source_packages "
                "(source_package_id, version, institution_id, asset_ids_json, payload_json) "
                "VALUES (:source_package_id, :version, :institution_id, :asset_ids_json, "
                ":payload_json)"
            ),
            {
                "source_package_id": package.source_package_id,
                "version": package.version,
                "institution_id": package.institution_id,
                "asset_ids_json": _dump(sorted(package.asset_ids)),
                "payload_json": _model_json(package),
            },
        )

    @staticmethod
    def _insert_asset(
        conn: Connection,
        asset: SourceAsset,
        institution_id: str,
        package_version: int,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO source_assets "
                "(source_asset_id, version, institution_id, source_package_id, "
                "source_package_version, source_sha256, payload_json) "
                "VALUES (:source_asset_id, :version, :institution_id, :source_package_id, "
                ":source_package_version, :source_sha256, :payload_json)"
            ),
            {
                "source_asset_id": asset.source_asset_id,
                "version": asset.version,
                "institution_id": institution_id,
                "source_package_id": asset.source_package_id,
                "source_package_version": package_version,
                "source_sha256": asset.source_sha256,
                "payload_json": _model_json(asset),
            },
        )

    @staticmethod
    def _insert_draft(
        conn: Connection,
        draft: StructuredDraft,
        institution_id: str,
        package_version: int,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO structured_drafts "
                "(structured_draft_id, version, institution_id, source_package_id, "
                "source_package_version, raw_values_json, model_values_json, "
                "source_evidence_json, quality_findings_json, payload_json) "
                "VALUES (:structured_draft_id, :version, :institution_id, :source_package_id, "
                ":source_package_version, :raw_values_json, :model_values_json, "
                ":source_evidence_json, :quality_findings_json, :payload_json)"
            ),
            {
                "structured_draft_id": draft.structured_draft_id,
                "version": draft.version,
                "institution_id": institution_id,
                "source_package_id": draft.source_package_id,
                "source_package_version": package_version,
                "raw_values_json": _sequence_json(draft.raw_values),
                "model_values_json": _sequence_json(draft.model_values),
                "source_evidence_json": _sequence_json(draft.source_evidence),
                "quality_findings_json": _sequence_json(draft.quality_findings),
                "payload_json": _model_json(draft),
            },
        )

    @staticmethod
    def _insert_item(conn: Connection, item: AssessmentItem, institution_id: str) -> None:
        conn.execute(
            text(
                "INSERT INTO assessment_items "
                "(assessment_item_id, version, institution_id, source_evidence_json, payload_json) "
                "VALUES (:assessment_item_id, :version, :institution_id, "
                ":source_evidence_json, :payload_json)"
            ),
            {
                "assessment_item_id": item.assessment_item_id,
                "version": item.version,
                "institution_id": institution_id,
                "source_evidence_json": _sequence_json(item.source_evidence),
                "payload_json": _model_json(item),
            },
        )

    @staticmethod
    def _insert_content(
        conn: Connection,
        content: ContentVersion,
        package: SourcePackage,
        draft: StructuredDraft,
        item: AssessmentItem,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO content_versions "
                "(content_version_id, version, institution_id, source_package_id, "
                "source_package_version, structured_draft_id, structured_draft_version, "
                "assessment_item_id, assessment_item_version, state, source_evidence_json, "
                "quality_findings_json, payload_json) VALUES (:content_version_id, :version, "
                ":institution_id, :source_package_id, :source_package_version, "
                ":structured_draft_id, :structured_draft_version, :assessment_item_id, "
                ":assessment_item_version, :state, :source_evidence_json, "
                ":quality_findings_json, :payload_json)"
            ),
            {
                "content_version_id": content.content_version_id,
                "version": content.version,
                "institution_id": content.institution_id,
                "source_package_id": package.source_package_id,
                "source_package_version": package.version,
                "structured_draft_id": draft.structured_draft_id,
                "structured_draft_version": draft.version,
                "assessment_item_id": item.assessment_item_id,
                "assessment_item_version": item.version,
                "state": content.state.value,
                "source_evidence_json": _sequence_json(content.source_evidence),
                "quality_findings_json": _sequence_json(content.quality_findings),
                "payload_json": _model_json(content),
            },
        )
        conn.execute(
            text(
                "INSERT INTO content_version_lifecycle_heads "
                "(content_version_id, content_version_version, institution_id, state) "
                "VALUES (:content_version_id, :content_version_version, :institution_id, :state)"
            ),
            {
                "content_version_id": content.content_version_id,
                "content_version_version": content.version,
                "institution_id": content.institution_id,
                "state": content.state.value,
            },
        )

    @staticmethod
    def _insert_event(conn: Connection, event: ContentLifecycleEvent) -> None:
        conn.execute(
            text(
                "INSERT INTO content_lifecycle_events "
                "(event_id, action, actor_user_id, institution_id, content_version_id, "
                "content_version_version, before_state, after_state, trace_id, "
                "idempotency_key, occurred_at, payload_json) VALUES (:event_id, :action, "
                ":actor_user_id, :institution_id, :content_version_id, "
                ":content_version_version, :before_state, :after_state, :trace_id, "
                ":idempotency_key, :occurred_at, :payload_json)"
            ),
            {
                "event_id": event.event_id,
                "action": event.action,
                "actor_user_id": event.actor_user_id,
                "institution_id": event.institution_id,
                "content_version_id": event.content_version_id,
                "content_version_version": event.content_version_version,
                "before_state": event.before_state.value,
                "after_state": event.after_state.value,
                "trace_id": event.trace_id,
                "idempotency_key": event.idempotency_key,
                "occurred_at": _timestamp(event.occurred_at),
                "payload_json": _model_json(event),
            },
        )

    def store_structuring_draft(
        self,
        receipt: StructuringDraftReceipt,
    ) -> StructuringDraftReceipt:
        """Atomically persist a Processing Node result as a review-only draft."""

        conversion = receipt.conversion
        self._validate_conversion(conversion)
        package = conversion.source_package
        draft = conversion.structured_draft
        if receipt.institution_id != package.institution_id:
            raise RepositoryConflict
        try:
            with self._engine.begin() as conn:
                existing_row = self._structuring_receipt_row(
                    conn,
                    result_id=receipt.result_id,
                )
                if existing_row is not None:
                    existing = _parse(StructuringDraftReceipt, existing_row["payload_json"])
                    if existing.model_copy(update={"accepted_at": receipt.accepted_at}) != receipt:
                        raise RepositoryConflict
                    return existing
                idempotent_row = self._structuring_receipt_row(
                    conn,
                    institution_id=receipt.institution_id,
                    idempotency_key=receipt.idempotency_key,
                )
                if idempotent_row is not None:
                    raise RepositoryConflict

                existing_package = self._existing_model(
                    conn,
                    "source_packages",
                    "source_package_id",
                    package.source_package_id,
                    package.version,
                    SourcePackage,
                )
                if existing_package is not None and existing_package != package:
                    raise RepositoryConflict
                if existing_package is None:
                    self._insert_package(conn, package)

                for asset in conversion.source_assets:
                    existing_asset = self._existing_model(
                        conn,
                        "source_assets",
                        "source_asset_id",
                        asset.source_asset_id,
                        asset.version,
                        SourceAsset,
                    )
                    if existing_asset is not None and existing_asset != asset:
                        raise RepositoryConflict
                    if existing_asset is None:
                        self._insert_asset(conn, asset, package.institution_id, package.version)

                existing_draft = self._existing_model(
                    conn,
                    "structured_drafts",
                    "structured_draft_id",
                    draft.structured_draft_id,
                    draft.version,
                    StructuredDraft,
                )
                if existing_draft is not None and existing_draft != draft:
                    raise RepositoryConflict
                if existing_draft is None:
                    self._insert_draft(conn, draft, package.institution_id, package.version)

                manifest = conversion.result_manifest
                conn.execute(
                    text(
                        "INSERT INTO structuring_result_drafts "
                        "(result_id, institution_id, job_id, attempt_id, source_package_id, "
                        "source_package_version, structured_draft_id, structured_draft_version, "
                        "structured_artifact_id, structured_artifact_sha256, manifest_sha256, "
                        "accepted_by_user_id, trace_id, idempotency_key, accepted_at, "
                        "payload_json) "
                        "VALUES (:result_id, :institution_id, :job_id, :attempt_id, "
                        ":source_package_id, :source_package_version, :structured_draft_id, "
                        ":structured_draft_version, :structured_artifact_id, "
                        ":structured_artifact_sha256, :manifest_sha256, :accepted_by_user_id, "
                        ":trace_id, :idempotency_key, :accepted_at, :payload_json)"
                    ),
                    {
                        "result_id": receipt.result_id,
                        "institution_id": receipt.institution_id,
                        "job_id": manifest.job_id,
                        "attempt_id": manifest.attempt_id,
                        "source_package_id": package.source_package_id,
                        "source_package_version": package.version,
                        "structured_draft_id": draft.structured_draft_id,
                        "structured_draft_version": draft.version,
                        "structured_artifact_id": conversion.structured_artifact_id,
                        "structured_artifact_sha256": conversion.structured_artifact_sha256,
                        "manifest_sha256": conversion.manifest_sha256,
                        "accepted_by_user_id": receipt.accepted_by_user_id,
                        "trace_id": receipt.trace_id,
                        "idempotency_key": receipt.idempotency_key,
                        "accepted_at": _timestamp(receipt.accepted_at),
                        "payload_json": _model_json(receipt),
                    },
                )
                return receipt
        except IntegrityError as exc:
            raise RepositoryConflict from exc

    def get_structuring_draft(
        self,
        result_id: str,
        institution_id: str,
    ) -> StructuringDraftReceipt:
        """Return a result draft only within its exact Institution scope."""

        result = _scoped_identifier(result_id)
        institution = _scoped_identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._structuring_receipt_row(
                conn,
                result_id=result,
                institution_id=institution,
            )
            if row is None:
                raise PrivateResourceNotFound
            receipt = _parse(StructuringDraftReceipt, row["payload_json"])
            if receipt.result_id != result or receipt.institution_id != institution:
                raise RepositoryConflict
            self._validate_conversion(receipt.conversion)
            return receipt

    def store_bundle(
        self,
        bundle: ContentBundle,
        *,
        audit_event: ContentLifecycleEvent,
    ) -> ContentBundle:
        """Atomically persist one exact bundle and its initial audit event."""

        self._validate_bundle(bundle, initial=True)
        content = bundle.content_version
        if (
            audit_event.action != "accept"
            or audit_event.actor_user_id == ""
            or audit_event.institution_id != content.institution_id
            or audit_event.content_version_id != content.content_version_id
            or audit_event.content_version_version != content.version
            or audit_event.before_state is not ContentState.DRAFT
            or audit_event.after_state is not ContentState.DRAFT
            or audit_event.reason is not None
        ):
            raise RepositoryConflict
        try:
            with self._engine.begin() as conn:
                existing_content = self._content_row(
                    conn,
                    bundle.content_version.content_version_id,
                    bundle.content_version.version,
                )
                if existing_content is not None:
                    existing_bundle = self._bundle_from_row(conn, existing_content)
                    if existing_bundle != bundle:
                        raise RepositoryConflict
                    existing_event = self._event_row_by_idempotency(
                        conn,
                        audit_event.idempotency_key,
                        audit_event.institution_id,
                    )
                    if existing_event is None or not self._same_event_operation(
                        self._event_from_row(existing_event),
                        audit_event,
                    ):
                        raise RepositoryConflict
                    return existing_bundle

                existing_package = self._existing_model(
                    conn,
                    "source_packages",
                    "source_package_id",
                    bundle.source_package.source_package_id,
                    bundle.source_package.version,
                    SourcePackage,
                )
                if existing_package is not None and existing_package != bundle.source_package:
                    raise RepositoryConflict
                if existing_package is None:
                    self._insert_package(conn, bundle.source_package)

                for asset in bundle.source_assets:
                    existing_asset = self._existing_model(
                        conn,
                        "source_assets",
                        "source_asset_id",
                        asset.source_asset_id,
                        asset.version,
                        SourceAsset,
                    )
                    if existing_asset is not None and existing_asset != asset:
                        raise RepositoryConflict
                    if existing_asset is None:
                        self._insert_asset(
                            conn,
                            asset,
                            bundle.source_package.institution_id,
                            bundle.source_package.version,
                        )

                existing_draft = self._existing_model(
                    conn,
                    "structured_drafts",
                    "structured_draft_id",
                    bundle.structured_draft.structured_draft_id,
                    bundle.structured_draft.version,
                    StructuredDraft,
                )
                if existing_draft is not None and existing_draft != bundle.structured_draft:
                    raise RepositoryConflict
                if existing_draft is None:
                    self._insert_draft(
                        conn,
                        bundle.structured_draft,
                        bundle.source_package.institution_id,
                        bundle.source_package.version,
                    )

                existing_item = self._existing_model(
                    conn,
                    "assessment_items",
                    "assessment_item_id",
                    bundle.assessment_item.assessment_item_id,
                    bundle.assessment_item.version,
                    AssessmentItem,
                )
                if existing_item is not None and existing_item != bundle.assessment_item:
                    raise RepositoryConflict
                if existing_item is None:
                    self._insert_item(
                        conn,
                        bundle.assessment_item,
                        bundle.source_package.institution_id,
                    )

                self._insert_content(
                    conn,
                    bundle.content_version,
                    bundle.source_package,
                    bundle.structured_draft,
                    bundle.assessment_item,
                )
                self._insert_event(conn, audit_event)
                stored = self._content_row(
                    conn,
                    bundle.content_version.content_version_id,
                    bundle.content_version.version,
                )
                if stored is None:
                    raise RepositoryConflict
                return self._bundle_from_row(conn, stored)
        except IntegrityError as exc:
            raise RepositoryConflict from exc

    def save_bundle(
        self,
        bundle: ContentBundle,
        *,
        audit_event: ContentLifecycleEvent,
    ) -> ContentBundle:
        """Compatibility alias for callers using save terminology."""

        return self.store_bundle(bundle, audit_event=audit_event)

    def get_bundle(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> ContentBundle:
        """Return the exact stored version, including its immutable published snapshot."""

        content_id = _scoped_identifier(content_version_id)
        content_version = _scoped_version(version)
        institution = _scoped_identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._content_row(conn, content_id, content_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._bundle_from_row(conn, row)

    def get_content(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> ContentVersion:
        content_id = _scoped_identifier(content_version_id)
        content_version = _scoped_version(version)
        institution = _scoped_identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._content_row(conn, content_id, content_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            stored = self._bundle_from_row(conn, row).content_version
            return self._current_content(conn, stored)

    def get(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> ContentVersion:
        """Short public alias for exact Institution-scoped content reads."""

        return self.get_content(content_version_id, version, institution_id)

    def list_content(
        self,
        institution_id: str,
        state: ContentState | None = None,
    ) -> tuple[ContentVersion, ...]:
        institution = _scoped_identifier(institution_id)
        query = (
            "SELECT content_versions.payload_json, content_version_lifecycle_heads.state "
            "AS current_state FROM content_versions JOIN content_version_lifecycle_heads ON "
            "content_version_lifecycle_heads.content_version_id = "
            "content_versions.content_version_id AND "
            "content_version_lifecycle_heads.content_version_version = content_versions.version "
            "WHERE content_versions.institution_id = :institution_id "
            "AND content_version_lifecycle_heads.institution_id = :institution_id "
            + ("AND content_version_lifecycle_heads.state = :state " if state is not None else "")
            + "ORDER BY content_versions.content_version_id, content_versions.version"
        )
        params: dict[str, object] = {"institution_id": institution}
        if state is not None:
            params["state"] = state.value
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), params).mappings()
            return tuple(
                _parse(ContentVersion, row["payload_json"]).model_copy(
                    update={"state": ContentState(str(row["current_state"]))}
                )
                for row in rows
            )

    def count_content(self, institution_id: str, state: ContentState | None = None) -> int:
        institution = _scoped_identifier(institution_id)
        query = (
            "SELECT COUNT(*) AS count FROM content_version_lifecycle_heads "
            "WHERE institution_id = :institution_id "
            + ("AND state = :state" if state is not None else "")
        )
        params: dict[str, object] = {"institution_id": institution}
        if state is not None:
            params["state"] = state.value
        with self._engine.connect() as conn:
            row = conn.execute(text(query), params).mappings().one()
            return int(row["count"])

    def count(self, institution_id: str, state: ContentState | None = None) -> int:
        return self.count_content(institution_id, state)

    def list(
        self,
        institution_id: str,
        state: ContentState | None = None,
    ) -> tuple[ContentVersion, ...]:
        return self.list_content(institution_id, state)

    def append_event(self, event: ContentLifecycleEvent) -> ContentVersion:
        """Append an event and advance the mutable lifecycle projection atomically."""

        if event.action not in _TRANSITION_ACTIONS:
            raise ValueError("unsupported content lifecycle action")
        try:
            with self._engine.begin() as conn:
                existing = self._event_row_by_idempotency(
                    conn,
                    event.idempotency_key,
                    event.institution_id,
                )
                if existing is not None:
                    if not self._same_event_operation(self._event_from_row(existing), event):
                        raise RepositoryConflict
                    current = self._event_content(conn, event)
                    return current.model_copy(update={"state": event.after_state})
                existing_id = self._event_row_by_id(conn, event.event_id)
                if existing_id is not None:
                    if self._event_from_row(existing_id) != event:
                        raise RepositoryConflict
                    current = self._event_content(conn, event)
                    return current.model_copy(update={"state": event.after_state})

                row = self._content_row(
                    conn,
                    event.content_version_id,
                    event.content_version_version,
                )
                if row is None or row["institution_id"] != event.institution_id:
                    raise PrivateResourceNotFound
                stored = self._bundle_from_row(conn, row).content_version
                current = self._current_content(conn, stored)
                if current.state is not event.before_state:
                    raise RepositoryConflict
                updated = current.model_copy(update={"state": event.after_state})
                head_result = conn.execute(
                    text(
                        "UPDATE content_version_lifecycle_heads SET state = :state "
                        "WHERE content_version_id = :content_version_id "
                        "AND content_version_version = :version "
                        "AND institution_id = :institution_id AND state = :before_state"
                    ),
                    {
                        "state": event.after_state.value,
                        "content_version_id": event.content_version_id,
                        "version": event.content_version_version,
                        "institution_id": event.institution_id,
                        "before_state": event.before_state.value,
                    },
                )
                if head_result.rowcount != 1:
                    raise RepositoryConflict

                freezes_published_snapshot = (
                    current.state is ContentState.PUBLISHED
                    and event.after_state in {ContentState.SUPERSEDED, ContentState.WITHDRAWN}
                )
                if not freezes_published_snapshot:
                    result = conn.execute(
                        text(
                            "UPDATE content_versions SET state = :state, "
                            "payload_json = :payload_json "
                            "WHERE content_version_id = :content_version_id "
                            "AND version = :version AND institution_id = :institution_id "
                            "AND state = :before_state"
                        ),
                        {
                            "state": event.after_state.value,
                            "payload_json": _model_json(updated),
                            "content_version_id": event.content_version_id,
                            "version": event.content_version_version,
                            "institution_id": event.institution_id,
                            "before_state": event.before_state.value,
                        },
                    )
                    if result.rowcount != 1:
                        raise RepositoryConflict
                self._insert_event(conn, event)
                return updated
        except IntegrityError as exc:
            raise RepositoryConflict from exc

    def append_event_and_update_state(self, event: ContentLifecycleEvent) -> ContentVersion:
        """Explicitly named alias for the atomic event/state operation."""

        return self.append_event(event)

    def event_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
    ) -> ContentLifecycleEvent | None:
        """Return only an event owned by the requested Institution."""

        key = _scoped_identifier(idempotency_key)
        institution = _scoped_identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._event_row_by_idempotency(conn, key, institution)
            if row is None:
                return None
            return self._event_from_row(row)

    def events(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> tuple[ContentLifecycleEvent, ...]:
        content_id = _scoped_identifier(content_version_id)
        content_version = _scoped_version(version)
        institution = _scoped_identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._content_row(conn, content_id, content_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            rows = conn.execute(
                text(
                    "SELECT event_id, action, actor_user_id, institution_id, content_version_id, "
                    "content_version_version, before_state, after_state, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM content_lifecycle_events "
                    "WHERE content_version_id = :content_version_id "
                    "AND content_version_version = :version AND institution_id = :institution_id "
                    "ORDER BY event_order"
                ),
                {
                    "content_version_id": content_id,
                    "version": content_version,
                    "institution_id": institution,
                },
            ).mappings()
            return tuple(self._event_from_row(event_row) for event_row in rows)

    def get_events(
        self,
        content_version_id: str,
        version: int,
        institution_id: str,
    ) -> tuple[ContentLifecycleEvent, ...]:
        return self.events(content_version_id, version, institution_id)

    def list_events(self, institution_id: str) -> tuple[ContentLifecycleEvent, ...]:
        institution = _scoped_identifier(institution_id)
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT event_id, action, actor_user_id, institution_id, content_version_id, "
                    "content_version_version, before_state, after_state, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM content_lifecycle_events "
                    "WHERE institution_id = :institution_id ORDER BY event_order"
                ),
                {"institution_id": institution},
            ).mappings()
            return tuple(self._event_from_row(event_row) for event_row in rows)


SQLiteContentRepository = SQLAlchemyContentRepository
RelationalContentRepository = SQLAlchemyContentRepository

__all__ = [
    "ContentBundle",
    "ContentRepository",
    "RelationalContentRepository",
    "RepositoryConflict",
    "SQLAlchemyContentRepository",
    "SQLiteContentRepository",
]
