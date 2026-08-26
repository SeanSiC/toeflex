"""Atomic publication and output-safety tests for the S3-01 CLI seam."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import run_slice3_inventory


def test_inventory_run_publishes_one_complete_idempotent_bundle(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "reading.pdf").write_bytes(b"reading")
    output = tmp_path / "runs" / "accepted"

    first = run_slice3_inventory.run(root=root, output=output, verify=True)
    second = run_slice3_inventory.run(root=root, output=output, verify=True)

    assert second == first
    assert first["source_verified"] is True
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "run_manifest.json",
        "snapshot.json",
    }


def test_inventory_run_leaves_no_visible_partial_bundle_on_rename_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "reading.pdf").write_bytes(b"reading")
    output = tmp_path / "runs" / "failed"

    def fail_rename(source: Path, destination: Path) -> None:
        raise OSError(f"cannot rename {source} to {destination}")

    monkeypatch.setattr("tools.run_slice3_inventory.os.rename", fail_rename)
    with pytest.raises(OSError, match="cannot rename"):
        run_slice3_inventory.run(root=root, output=output)

    assert not output.exists()
    assert not list(output.parent.glob(f".{output.name}.staging-*"))


def test_inventory_run_rejects_source_and_tracked_repository_outputs(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "reading.pdf").write_bytes(b"reading")

    with pytest.raises(ValueError, match="read-only source root"):
        run_slice3_inventory.run(root=root, output=root / "output")
    with pytest.raises(ValueError, match="must be under .local"):
        run_slice3_inventory.run(
            root=root,
            output=run_slice3_inventory.REPOSITORY_ROOT / "slice3-inventory-output",
        )
