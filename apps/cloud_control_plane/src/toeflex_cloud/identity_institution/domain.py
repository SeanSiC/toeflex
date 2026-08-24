"""Immutable identity and institution contracts used by the private loop."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import Field, StringConstraints, field_validator
from toeflex_contracts import ContractModel

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    ),
]
NonBlankText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=512, pattern=r"(?s).*\S.*"),
]
PositiveVersion = Annotated[int, Field(gt=0, strict=True)]


class Role(StrEnum):
    """Roles recognised by the Slice-1 identity boundary."""

    PLATFORM_ADMINISTRATOR = "platform_administrator"
    PLATFORM_REVIEWER = "platform_reviewer"
    INSTITUTION_ADMINISTRATOR = "institution_administrator"
    INSTITUTION_CONTENT_EDITOR = "institution_content_editor"
    INSTITUTION_REVIEWER = "institution_reviewer"
    INSTRUCTOR = "instructor"
    LEARNER = "learner"


class Institution(ContractModel):
    """An isolated ownership scope for private content and learner records."""

    institution_id: Identifier
    version: PositiveVersion
    name: NonBlankText


class User(ContractModel):
    """A platform identity that may participate in multiple institutions."""

    user_id: Identifier
    version: PositiveVersion
    display_name: NonBlankText


class Membership(ContractModel):
    """The immutable role assignment of one User within one Institution."""

    membership_id: Identifier
    version: PositiveVersion
    institution_id: Identifier
    user_id: Identifier
    roles: frozenset[Role]

    @field_validator("roles")
    @classmethod
    def validate_roles(cls, value: frozenset[Role]) -> frozenset[Role]:
        if not value:
            raise ValueError("membership must contain at least one role")
        return value


__all__ = ["Identifier", "Institution", "Membership", "NonBlankText", "Role", "User"]
