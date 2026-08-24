"""Domain and read-only invariants for the Slice-3 corpus inventory."""

from __future__ import annotations

from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    CorpusSnapshot,
    InventoryFindingCode,
    InventoryStatus,
    SnapshotVerificationError,
    freeze_corpus,
    verify_snapshot,
)


def test_snapshot_identity_is_order_independent_and_has_no_absolute_root(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    (root / "pack-b").mkdir(parents=True)
    (root / "pack-a").mkdir()
    (root / "pack-b" / "b.pdf").write_bytes(b"b")
    (root / "pack-a" / "a.docx").write_bytes(b"a")
    (root / "notes.xyz").write_bytes(b"unsupported")

    first = freeze_corpus(root)
    second = freeze_corpus(root)
    assert first.snapshot_id == second.snapshot_id
    assert str(root) not in first.canonical_bytes().decode("utf-8")
    assert all(not package.relative_path.startswith("/") for package in first.packages)

    reordered = CorpusSnapshot.create(
        source_root_label="another-root",
        schema_version=first.schema_version,
        policy_version=first.policy_version,
        packages=tuple(reversed(first.packages)),
        assets=tuple(reversed(first.assets)),
        findings=tuple(reversed(first.findings)),
    )
    assert reordered.snapshot_id == first.snapshot_id


def test_rejected_and_unsupported_paths_remain_explicit_findings(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    (root / "__MACOSX").mkdir(parents=True)
    (root / "__MACOSX" / "._answer.pdf").write_bytes(b"sidecar")
    (root / ".DS_Store").write_bytes(b"metadata")
    (root / "draft.tmp").write_bytes(b"temporary")
    (root / "source.rar").write_bytes(b"archive")
    (root / "recording.rmvb").write_bytes(b"codec")
    (root / "question.pdf").write_bytes(b"pdf")

    snapshot = freeze_corpus(root)
    statuses = {asset.relative_path: asset.status for asset in snapshot.assets}
    assert statuses["question.pdf"] is InventoryStatus.ELIGIBLE
    assert statuses[".DS_Store"] is InventoryStatus.REJECTED
    assert statuses["__MACOSX/._answer.pdf"] is InventoryStatus.REJECTED
    assert statuses["draft.tmp"] is InventoryStatus.REJECTED
    assert statuses["source.rar"] is InventoryStatus.UNSUPPORTED
    assert statuses["recording.rmvb"] is InventoryStatus.UNSUPPORTED
    codes = {finding.relative_path: finding.code for finding in snapshot.findings}
    assert codes[".DS_Store"] is InventoryFindingCode.MACOS_METADATA
    assert codes["__MACOSX/._answer.pdf"] is InventoryFindingCode.UNPACKED_ARCHIVE_DEBRIS
    assert codes["source.rar"] is InventoryFindingCode.UNSUPPORTED_ARCHIVE
    assert codes["recording.rmvb"] is InventoryFindingCode.UNSUPPORTED_CODEC


def test_verification_rejects_changed_missing_and_unexpected_paths(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    source = root / "source.pdf"
    source.write_bytes(b"original")
    snapshot = freeze_corpus(root)

    source.write_bytes(b"changed")
    with pytest.raises(SnapshotVerificationError, match="digest_or_size_changed"):
        verify_snapshot(snapshot, root)

    source.write_bytes(b"original")
    source.unlink()
    with pytest.raises(SnapshotVerificationError, match="missing_file"):
        verify_snapshot(snapshot, root)

    source.write_bytes(b"original")
    (root / "unexpected.pdf").write_bytes(b"new")
    with pytest.raises(SnapshotVerificationError, match="unexpected_file"):
        verify_snapshot(snapshot, root)
