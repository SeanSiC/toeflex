"""Read-only source and safe-output checks for controlled UAT runs.

The preflight intentionally receives policy decisions through a small seam.
The repository does not assume a particular Git client, filesystem provider,
or deployment layout, and tests can therefore make tracking and write
assumptions deterministic without touching real source material.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .diagnostics import (
    Diagnostic,
    DiagnosticCode,
    FoundationPreflightError,
)


class PreflightPolicy(Protocol):
    """Injected repository/storage policy used by :func:`preflight`."""

    def is_tracked(self, path: Path) -> bool:
        """Return whether a path is already tracked or under a tracked root."""

    def source_write_required(self, path: Path) -> bool:
        """Return whether the proposed workflow would write to a source path."""

    def output_allowed(self, path: Path) -> bool:
        """Return whether output may be written below this path."""


@dataclass(frozen=True, slots=True)
class DefaultPreflightPolicy:
    """Simple path-set policy suitable for local runs and deterministic tests."""

    tracked_paths: frozenset[Path] = frozenset()
    write_required_paths: frozenset[Path] = frozenset()
    blocked_output_paths: frozenset[Path] = frozenset()
    tracked_checker: Callable[[Path], bool] | None = None
    write_required_checker: Callable[[Path], bool] | None = None
    output_checker: Callable[[Path], bool] | None = None

    def _under(self, path: Path, roots: frozenset[Path]) -> bool:
        candidate = path.absolute()
        return any(
            candidate == root.absolute() or root.absolute() in candidate.parents for root in roots
        )

    def is_tracked(self, path: Path) -> bool:
        if self.tracked_checker is not None:
            return self.tracked_checker(path)
        return self._under(path, self.tracked_paths)

    def source_write_required(self, path: Path) -> bool:
        if self.write_required_checker is not None:
            return self.write_required_checker(path)
        return self._under(path, self.write_required_paths)

    def output_allowed(self, path: Path) -> bool:
        if self.output_checker is not None:
            return self.output_checker(path)
        return not self._under(path, self.blocked_output_paths)


@dataclass(frozen=True, slots=True)
class SourceInput:
    """One immutable source file and its expected digest."""

    path: Path
    expected_sha256: str | None

    def __init__(
        self,
        path: str | os.PathLike[str],
        expected_sha256: str | None = None,
        *,
        expected_hash: str | None = None,
    ) -> None:
        if (
            expected_sha256 is not None
            and expected_hash is not None
            and expected_sha256 != expected_hash
        ):
            raise ValueError("expected_sha256 and expected_hash disagree")
        object.__setattr__(self, "path", Path(path))
        object.__setattr__(self, "expected_sha256", expected_sha256 or expected_hash)

    @property
    def expected_hash(self) -> str | None:
        return self.expected_sha256


@dataclass(frozen=True, slots=True)
class PreflightRequest:
    """Inputs and policy used for one deterministic preflight."""

    inputs: tuple[SourceInput, ...]
    output_root: Path
    policy: PreflightPolicy = field(default_factory=DefaultPreflightPolicy)
    allowed_output_files: frozenset[str] = frozenset()
    require_hashes: bool = True

    def __init__(
        self,
        inputs: Iterable[SourceInput],
        output_root: str | os.PathLike[str],
        *,
        policy: PreflightPolicy | None = None,
        allowed_output_files: Iterable[str] = (),
        require_hashes: bool = True,
    ) -> None:
        object.__setattr__(self, "inputs", tuple(inputs))
        object.__setattr__(self, "output_root", Path(output_root))
        object.__setattr__(self, "policy", policy or DefaultPreflightPolicy())
        object.__setattr__(self, "allowed_output_files", frozenset(allowed_output_files))
        object.__setattr__(self, "require_hashes", require_hashes)


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """Observable result of a preflight; no source bytes are retained."""

    input_hashes: dict[str, str]
    diagnostics: tuple[Diagnostic, ...]
    checked_output_files: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.diagnostics

    def raise_if_rejected(self) -> None:
        if self.ok:
            return
        first = self.diagnostics[0]
        raise FoundationPreflightError(
            first.message,
            code=first.code,
            severity=first.severity,
            trace_id=first.trace_id,
            details=first.details,
        )


def sha256_file(path: Path) -> str:
    """Hash a file in bounded chunks after path checks have completed."""

    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _display_path(path: Path) -> str:
    """Use a stable path label without embedding source bytes in diagnostics."""

    return path.as_posix()


def _iter_files(root: Path) -> Iterable[Path]:
    if not root.exists():
        return ()
    if root.is_file():
        return (root,)
    return (candidate for candidate in root.rglob("*") if candidate.is_file())


def _is_allowed_output(relative: str, allowed: frozenset[str]) -> bool:
    if not allowed:
        return True
    if relative in allowed:
        return True
    return relative.startswith("artifacts/") and ("artifacts" in allowed or "artifacts/" in allowed)


def _policy_bool(
    policy: PreflightPolicy,
    names: tuple[str, ...],
    path: Path,
    default: bool,
) -> bool:
    """Call the canonical policy method with a small compatibility seam."""

    for name in names:
        checker = getattr(policy, name, None)
        if callable(checker):
            return bool(checker(path))
    return default


def _output_diagnostics(
    request: PreflightRequest,
) -> tuple[tuple[Diagnostic, ...], tuple[str, ...]]:
    output = request.output_root
    diagnostics: list[Diagnostic] = []
    checked: list[str] = []
    if _policy_bool(request.policy, ("is_tracked", "is_output_tracked"), output, False):
        diagnostics.append(
            Diagnostic.create(
                DiagnosticCode.PREFLIGHT_TRACKED_OUTPUT,
                "output root is tracked or below a tracked path",
                details={"path": _display_path(output)},
            )
        )
    if not _policy_bool(request.policy, ("output_allowed", "is_safe_output"), output, True):
        diagnostics.append(
            Diagnostic.create(
                DiagnosticCode.PREFLIGHT_UNSAFE_OUTPUT,
                "output root is not allowed by the injected policy",
                details={"path": _display_path(output)},
            )
        )
    if not output.exists():
        return tuple(diagnostics), tuple(checked)
    if not output.is_dir():
        diagnostics.append(
            Diagnostic.create(
                DiagnosticCode.PREFLIGHT_UNSAFE_OUTPUT,
                "output root is not a directory",
                details={"path": _display_path(output)},
            )
        )
        return tuple(diagnostics), tuple(checked)

    # Scan names before any artifact digest work.  An unexpected file makes a
    # run unsafe and must be reported without hashing its contents.
    for candidate in sorted(_iter_files(output)):
        relative = candidate.relative_to(output).as_posix()
        checked.append(relative)
        if candidate.name == ".DS_Store":
            diagnostics.append(
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_DOTFILE,
                    "operating-system metadata is not allowed in run output",
                    details={"path": relative},
                )
            )
        elif not _is_allowed_output(relative, request.allowed_output_files):
            diagnostics.append(
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_UNEXPECTED_FILE,
                    "unexpected output file exists before publication",
                    details={"path": relative},
                )
            )
    return tuple(diagnostics), tuple(checked)


def preflight(
    request: PreflightRequest | Iterable[SourceInput],
    output_root: str | os.PathLike[str] | None = None,
    *,
    policy: PreflightPolicy | None = None,
    allowed_output_files: Iterable[str] = (),
    require_hashes: bool = True,
) -> PreflightReport:
    """Validate source identity and output policy without mutating either.

    Output names are inspected before source files are hashed.  Callers can
    pass a custom policy that integrates Git status, a sandbox, or an object
    lifecycle check without coupling this package to those systems.
    """

    if not isinstance(request, PreflightRequest):
        if output_root is None:
            raise TypeError("output_root is required when preflight receives source inputs")
        request = PreflightRequest(
            request,
            output_root,
            policy=policy,
            allowed_output_files=allowed_output_files,
            require_hashes=require_hashes,
        )
    diagnostics, checked_output = _output_diagnostics(request)
    if any(
        item.code in {DiagnosticCode.PREFLIGHT_DOTFILE, DiagnosticCode.PREFLIGHT_UNEXPECTED_FILE}
        for item in diagnostics
    ):
        # Output rejection is terminal before any source digest work.  This
        # ordering prevents a stray .DS_Store or tracked destination from
        # being hidden behind an expensive source read.
        return PreflightReport({}, diagnostics, checked_output)
    hashes: dict[str, str] = {}
    output_path = request.output_root.absolute()

    for source in request.inputs:
        path = source.path
        display = _display_path(path)
        if path.name == ".DS_Store" or ".DS_Store" in path.parts:
            diagnostics += (
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_DOTFILE,
                    "operating-system metadata is not an eligible source input",
                    details={"path": display},
                ),
            )
            continue
        if not path.exists() or not path.is_file():
            diagnostics += (
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_MISSING_INPUT,
                    "source input is missing or is not a regular file",
                    details={"path": display},
                ),
            )
            continue
        if _policy_bool(
            request.policy,
            ("source_write_required", "requires_write", "writes_source"),
            path,
            False,
        ):
            diagnostics += (
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_WRITE_REQUIRED,
                    "source input would require a write",
                    details={"path": display},
                ),
            )
            continue
        if output_path == path.absolute() or output_path in path.absolute().parents:
            diagnostics += (
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_UNSAFE_OUTPUT,
                    "output root overlaps a read-only source input",
                    details={"path": _display_path(request.output_root)},
                ),
            )
            continue
        if source.expected_sha256 is None and request.require_hashes:
            diagnostics += (
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_MISSING_HASH,
                    "source input has no expected SHA-256 digest",
                    details={"path": display},
                ),
            )
            continue
        actual = sha256_file(path)
        hashes[display] = actual
        if source.expected_sha256 is not None and actual != source.expected_sha256:
            diagnostics += (
                Diagnostic.create(
                    DiagnosticCode.PREFLIGHT_HASH_MISMATCH,
                    "source input digest differs from the frozen expected digest",
                    details={
                        "path": display,
                        "expected_hash": source.expected_sha256,
                        "actual_hash": actual,
                    },
                ),
            )
    return PreflightReport(hashes, tuple(diagnostics), checked_output)


def preflight_or_raise(
    request: PreflightRequest | Iterable[SourceInput],
    output_root: str | os.PathLike[str] | None = None,
    *,
    policy: PreflightPolicy | None = None,
    allowed_output_files: Iterable[str] = (),
    require_hashes: bool = True,
) -> PreflightReport:
    """Run :func:`preflight` and raise one stable error on rejection."""

    report = preflight(
        request,
        output_root,
        policy=policy,
        allowed_output_files=allowed_output_files,
        require_hashes=require_hashes,
    )
    report.raise_if_rejected()
    return report


__all__ = [
    "DefaultPreflightPolicy",
    "PreflightPolicy",
    "SourceInput",
    "PreflightRequest",
    "PreflightReport",
    "sha256_file",
    "preflight",
    "preflight_or_raise",
    "run_preflight",
]


run_preflight = preflight
