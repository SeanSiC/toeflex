import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from toeflex_foundation.diagnostics import DiagnosticCode, FoundationRunBundleError
from toeflex_foundation.run_bundle import REQUIRED_FILES, AtomicRunBundlePublisher, RunBundle


def bundle(run_id: str, *, metrics: str = "{}") -> RunBundle:
    files = {
        "run_manifest.json": json.dumps({"schema_version": "1", "run_id": run_id}),
        "input_manifest.json": "{}",
        "artifact_manifest.json": "{}",
        "quality_findings.json": "[]",
        "errors.json": "[]",
        "audit_events.jsonl": '{"event":"started"}\n',
        "metrics.json": metrics,
    }
    return RunBundle(run_id, files, {"result.json": b'{"ok":true}\n'})


class FoundationRunBundleTests(unittest.TestCase):
    def test_atomic_publish_creates_required_integrity_bundle_and_retries_identically(self) -> None:
        with TemporaryDirectory() as temp:
            publisher = AtomicRunBundlePublisher(Path(temp) / "runs")
            first = publisher.publish(bundle("run-1"))
            second = publisher.publish(bundle("run-1"))
            self.assertEqual(first, second)
            self.assertTrue(publisher.is_complete("run-1"))
            self.assertEqual(
                set(REQUIRED_FILES),
                {path.name for path in first.path.iterdir() if path.is_file()},
            )
            manifest = json.loads((first.path / "artifact_manifest.json").read_text())
            self.assertEqual(manifest["bundle_sha256"], first.bundle_sha256)

    def test_changed_retry_is_rejected_without_overwriting_existing_bundle(self) -> None:
        with TemporaryDirectory() as temp:
            publisher = AtomicRunBundlePublisher(Path(temp) / "runs")
            first = publisher.publish(bundle("run-1"))
            with self.assertRaises(FoundationRunBundleError) as context:
                publisher.publish(bundle("run-1", metrics='{"count":1}'))
            self.assertEqual(context.exception.code, DiagnosticCode.RUN_BUNDLE_CONFLICT)
            self.assertEqual(
                first.bundle_sha256,
                json.loads((first.path / "artifact_manifest.json").read_text())["bundle_sha256"],
            )

    def test_missing_required_content_leaves_no_complete_bundle(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp) / "runs"
            publisher = AtomicRunBundlePublisher(root)
            incomplete = bundle("run-1")
            files = dict(incomplete.files)
            del files["metrics.json"]
            with self.assertRaises(FoundationRunBundleError) as context:
                publisher.publish(RunBundle("run-1", files, incomplete.artifacts))
            self.assertEqual(context.exception.code, DiagnosticCode.RUN_BUNDLE_INVALID)
            self.assertFalse((root / "run-1").exists())
            self.assertTrue(not root.exists() or not any(root.glob(".*.staging-*")))

    def test_dotstore_artifact_rejected_before_publication(self) -> None:
        with TemporaryDirectory() as temp:
            publisher = AtomicRunBundlePublisher(Path(temp) / "runs")
            candidate = bundle("run-1")
            with self.assertRaises(FoundationRunBundleError) as context:
                publisher.publish(
                    RunBundle(candidate.run_id, candidate.files, {".DS_Store": b"bad"})
                )
            self.assertEqual(context.exception.code, DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE)
            self.assertFalse(publisher.is_complete("run-1"))


if __name__ == "__main__":
    unittest.main()
