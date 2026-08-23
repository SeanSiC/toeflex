"""Shared versioned contracts for the TOEFLex cloud and Processing Node.

The package deliberately exposes only vendor-neutral identifiers, digests,
source-evidence locators, quality findings, and safe diagnostics.  Runtime
adapters may add their own data outside these models, but cannot change the
contract shape exchanged between deployables.
"""

from .models import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    ArtifactEntry,
    ArtifactManifest,
    ContractModel,
    DigestRef,
    ErrorOutcome,
    EvidenceLocator,
    IdempotencyContext,
    Progress,
    QualityFinding,
    RetentionPolicy,
    RunManifest,
    SourceAssetRef,
    SourceEvidence,
    StructuringJob,
    TraceContext,
    VersionRef,
)
from .validation import (
    ContractName,
    ContractValidationError,
    contract_model,
    load_contract,
    load_contract_json,
    schema_document,
    schema_path,
    validate_contract,
)

__all__ = [
    "CONTRACT_VERSION",
    "SCHEMA_VERSION",
    "ArtifactEntry",
    "ArtifactManifest",
    "ContractModel",
    "ContractName",
    "ContractValidationError",
    "DigestRef",
    "ErrorOutcome",
    "EvidenceLocator",
    "IdempotencyContext",
    "Progress",
    "QualityFinding",
    "RetentionPolicy",
    "RunManifest",
    "SourceAssetRef",
    "SourceEvidence",
    "StructuringJob",
    "TraceContext",
    "VersionRef",
    "contract_model",
    "load_contract",
    "load_contract_json",
    "schema_document",
    "schema_path",
    "validate_contract",
]
