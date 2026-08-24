"""Deterministic broad-discovery domain seams."""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from toeflex_cloud.corpus_intelligence import (
    CorpusSnapshot,
    DiscoveryAssetStatus,
    DiscoveryAssignmentStatus,
    DiscoveryFindingCode,
    DiscoverySection,
    discover_snapshot,
    freeze_corpus,
)


def _write_docx(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in text.splitlines())
    document = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)


def _fixture(tmp_path: Path) -> tuple[Path, CorpusSnapshot]:
    root = tmp_path / "corpus"
    _write_docx(root / "reading" / "reading.docx", "Question 1\nPassage: a short text")
    _write_docx(root / "reading" / "reading-conflict.docx", "Writing prompt\nQuestion 2")
    (root / "Listening" / "lecture.mp3").parent.mkdir(parents=True)
    (root / "Listening" / "lecture.mp3").write_bytes(b"media")
    (root / "mystery.pdf").write_bytes(b"pdf bytes")
    (root / "notes.txt").write_text("no section token", encoding="utf-8")
    return root, freeze_corpus(root)


def test_discovery_is_deterministic_and_accounts_for_every_eligible_asset(
    tmp_path: Path,
) -> None:
    root, snapshot = _fixture(tmp_path)
    first = discover_snapshot(snapshot, root=root)
    second = discover_snapshot(snapshot, root=root)

    assert first == second
    assert first.complete is True
    assert first.run_id == second.run_id
    assert {result.relative_path for result in first.results} == {
        asset.relative_path for asset in snapshot.assets if asset.status.value == "eligible"
    }
    assert str(root) not in first.model_dump_json()
    reading = next(
        result for result in first.results if result.relative_path == "reading/reading.docx"
    )
    assert reading.assigned_section is DiscoverySection.READING
    assert reading.assignment_status is DiscoveryAssignmentStatus.PROPOSED
    assert reading.status is DiscoveryAssetStatus.COMPLETED
    assert reading.boundaries

    media = next(
        result for result in first.results if result.relative_path == "Listening/lecture.mp3"
    )
    assert media.assigned_section is DiscoverySection.LISTENING
    assert media.status is DiscoveryAssetStatus.DEGRADED
    assert any(fact.key == "media_type" for fact in media.media_metadata)

    conflict = next(
        result
        for result in first.results
        if result.relative_path == "reading/reading-conflict.docx"
    )
    assert conflict.assigned_section is None
    assert conflict.assignment_status is DiscoveryAssignmentStatus.CONFLICTING
    assert conflict.status is DiscoveryAssetStatus.UNRESOLVED
    assert any(
        finding.code is DiscoveryFindingCode.CONFLICTING_SECTION
        for finding in first.findings
        if finding.relative_path == conflict.relative_path
    )

    unknown = next(result for result in first.results if result.relative_path == "notes.txt")
    assert unknown.assigned_section is None
    assert unknown.assignment_status is DiscoveryAssignmentStatus.UNASSIGNED
    assert any(
        finding.code is DiscoveryFindingCode.UNASSIGNED_SECTION
        for finding in first.findings
        if finding.relative_path == unknown.relative_path
    )
    assert first.counts_by_section["unassigned"] >= 2


def test_discovery_rejects_source_digest_mutation_as_a_partial_run(tmp_path: Path) -> None:
    root, snapshot = _fixture(tmp_path)
    (root / "reading" / "reading.docx").write_bytes(b"changed after snapshot")

    run = discover_snapshot(snapshot, root=root)

    changed = next(
        result for result in run.results if result.relative_path == "reading/reading.docx"
    )
    assert changed.status is DiscoveryAssetStatus.FAILED
    assert run.complete is False
    assert any(
        finding.code is DiscoveryFindingCode.SOURCE_DIGEST_MISMATCH
        for finding in run.findings
        if finding.relative_path == changed.relative_path
    )
