import unittest

from toeflex_foundation.diagnostics import (
    Diagnostic,
    DiagnosticCode,
    FoundationValidationError,
)


class FoundationDiagnosticsTests(unittest.TestCase):
    def test_allow_list_is_json_safe_and_stable(self) -> None:
        diagnostic = Diagnostic.create(
            DiagnosticCode.PREFLIGHT_HASH_MISMATCH,
            "source input digest differs",
            details={"path": "fixture.txt", "expected_hash": "a", "actual_hash": "b"},
        )
        self.assertEqual(diagnostic.to_dict()["code"], "foundation.preflight.hash_mismatch")
        self.assertEqual(list(diagnostic.details), ["actual_hash", "expected_hash", "path"])

    def test_private_payload_fields_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Diagnostic.create(
                DiagnosticCode.VALIDATION_ERROR,
                "unsafe",
                details={"learner_response": "answer text"},
            )

    def test_stable_error_exposes_structured_diagnostic(self) -> None:
        error = FoundationValidationError("invalid input", details={"field": "run_id"})
        self.assertEqual(error.code, DiagnosticCode.VALIDATION_ERROR)
        self.assertEqual(error.to_dict()["details"], {"field": "run_id"})


if __name__ == "__main__":
    unittest.main()
