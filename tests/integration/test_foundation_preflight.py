import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from toeflex_foundation.diagnostics import DiagnosticCode
from toeflex_foundation.preflight import (
    DefaultPreflightPolicy,
    PreflightRequest,
    SourceInput,
    preflight,
)


class FoundationPreflightTests(unittest.TestCase):
    def test_matching_hash_passes_without_mutation(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.txt"
            source.write_bytes(b"immutable fixture")
            output = root / "runs"
            expected = hashlib.sha256(source.read_bytes()).hexdigest()
            report = preflight(PreflightRequest([SourceInput(source, expected)], output))
            self.assertTrue(report.ok)
            self.assertEqual(source.read_bytes(), b"immutable fixture")

    def test_changed_hash_and_dotstore_are_rejected(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.txt"
            source.write_bytes(b"changed")
            output = root / "runs"
            output.mkdir()
            (output / ".DS_Store").write_bytes(b"metadata")
            report = preflight(
                PreflightRequest(
                    [SourceInput(source, hashlib.sha256(b"original").hexdigest())],
                    output,
                )
            )
            codes = {diagnostic.code for diagnostic in report.diagnostics}
            self.assertIn(DiagnosticCode.PREFLIGHT_DOTFILE, codes)
            output.joinpath(".DS_Store").unlink()
            mismatch = preflight(
                PreflightRequest(
                    [SourceInput(source, hashlib.sha256(b"original").hexdigest())],
                    output,
                )
            )
            self.assertIn(
                DiagnosticCode.PREFLIGHT_HASH_MISMATCH,
                {item.code for item in mismatch.diagnostics},
            )

    def test_injected_policy_rejects_write_assumption_and_tracked_output(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.txt"
            source.write_bytes(b"fixture")
            output = root / "runs"
            policy = DefaultPreflightPolicy(
                tracked_paths=frozenset({output}),
                write_required_paths=frozenset({source}),
            )
            report = preflight(
                PreflightRequest(
                    [SourceInput(source, hashlib.sha256(b"fixture").hexdigest())],
                    output,
                    policy=policy,
                )
            )
            codes = {diagnostic.code for diagnostic in report.diagnostics}
            self.assertIn(DiagnosticCode.PREFLIGHT_TRACKED_OUTPUT, codes)
            self.assertIn(DiagnosticCode.PREFLIGHT_WRITE_REQUIRED, codes)


if __name__ == "__main__":
    unittest.main()
