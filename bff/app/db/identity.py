"""Mirror of IdP identities (orgs, users, memberships) keyed by their IdP external ids."""

import asyncpg

from ..auth.identity import Identity


async def upsert_identity(
    conn: asyncpg.Connection, *, org_ext_id: str, org_name: str, user_ext_id: str, email: str, role: str
) -> Identity:
    """Create or refresh the org, user and membership. A user belongs to one org: if the IdP
    moved them, the membership moves and sessions minted for the old org are deleted."""
    role = "admin" if role == "admin" else "member"
    async with conn.transaction():
        org_id = await conn.fetchval(
            "INSERT INTO orgs (external_id, name) VALUES ($1, $2) "
            "ON CONFLICT (external_id) DO UPDATE SET name = EXCLUDED.name RETURNING id",
            org_ext_id,
            org_name,
        )
        user_id = await conn.fetchval(
            "INSERT INTO users (external_id, email) VALUES ($1, $2) "
            "ON CONFLICT (external_id) DO UPDATE SET email = EXCLUDED.email RETURNING id",
            user_ext_id,
            email,
        )
        await conn.execute(
            "INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, $3) "
            "ON CONFLICT (user_id) DO UPDATE SET org_id = EXCLUDED.org_id, role = EXCLUDED.role, "
            "updated_at = now()",
            org_id,
            user_id,
            role,
        )
        # Sessions minted for any other org end with the move.
        await conn.execute("DELETE FROM sessions WHERE user_id = $1 AND org_id <> $2", user_id, org_id)
    return Identity(user_id=user_id, org_id=org_id, role=role, email=email, org_name=org_name)
