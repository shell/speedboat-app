"""Who is calling (Identity) and which upstream credential their org uses (OrgKey)."""

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID


@dataclass(frozen=True)
class Identity:
    user_id: UUID
    org_id: UUID
    role: Literal["admin", "member"]
    email: str
    org_name: str


@dataclass(frozen=True)
class OrgKey:
    key_id: UUID
    secret: str = field(repr=False)  # never logged; kept out of repr so tracebacks and debug prints stay clean
