"""Looking up a user for sign-in."""

from dataclasses import dataclass, field

import asyncpg

from ..auth.identity import Identity


@dataclass(frozen=True)
class LoginRecord:
    password_hash: str | None = field(repr=False)  # None: the account cannot sign in
    identity: Identity | None  # None: the user belongs to no org


async def find_login(conn: asyncpg.Connection, email: str) -> LoginRecord | None:
    """The user with this email (case-insensitive) and their org membership, or None."""
    row = await conn.fetchrow(
        "SELECT u.id AS user_id, u.email, u.password_hash, m.org_id, m.role, o.name AS org_name "
        "FROM users u "
        "LEFT JOIN memberships m ON m.user_id = u.id "
        "LEFT JOIN orgs o ON o.id = m.org_id "
        "WHERE u.email = lower($1)",
        email.strip(),
    )
    if row is None:
        return None
    identity = None
    if row["org_id"] is not None:
        identity = Identity(
            user_id=row["user_id"],
            org_id=row["org_id"],
            role=row["role"],
            email=row["email"],
            org_name=row["org_name"],
        )
    return LoginRecord(password_hash=row["password_hash"], identity=identity)
